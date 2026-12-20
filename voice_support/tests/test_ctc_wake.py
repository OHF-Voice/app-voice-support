"""Parakeet one call at a time, including when Home Assistant hangs up on a
run while its call is in a thread.

The model itself is scripted: what is tested is who holds it when.
"""

import asyncio
import dataclasses
import sys
import threading
import time

import pytest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parent.parent))

from voice import ctc_wake  # noqa: E402
from voice.wake_ratio import RIVAL_MARGIN, WakeRatio  # noqa: E402

THREAD_SECONDS = 0.3


class Model:
    """Records how many calls are in the model at once, and which ran."""

    def __init__(self):
        self._guard = threading.Lock()
        self.inside = 0
        self.most_inside = 0
        self.ran = []

    def call(self, name):
        with self._guard:
            self.inside += 1
            self.most_inside = max(self.most_inside, self.inside)
        time.sleep(THREAD_SECONDS)
        with self._guard:
            self.inside -= 1
        self.ran.append(name)
        return (1.0, name)


def ctc(monkeypatch, model):
    """A CtcWake whose encoder is ``model``: each call's audio is its name."""
    monkeypatch.setattr(ctc_wake, "release_memory", lambda: None)
    monkeypatch.setattr(ctc_wake, "to_float", lambda pcm: pcm)
    wake = ctc_wake.CtcWake(model=None, wake_words={})
    wake.model = SimpleNamespace(log_probs=model.call)
    return wake


async def test_a_run_hung_up_on_keeps_the_model_until_its_thread_is_done(monkeypatch):
    model = Model()
    wake = ctc(monkeypatch, model)

    first = asyncio.create_task(wake.encode("test", "first"))
    while not model.inside:
        await asyncio.sleep(0.01)
    first.cancel()
    await asyncio.gather(first, return_exceptions=True)

    assert await wake.encode("test", "second") == ctc_wake.Encoded(1.0, "second")
    assert model.most_inside == 1
    assert model.ran == ["first", "second"]


async def test_a_run_hung_up_on_before_it_got_the_model_never_uses_it(monkeypatch):
    model = Model()
    wake = ctc(monkeypatch, model)

    holding = asyncio.create_task(wake.encode("test", "holding"))
    while not model.inside:
        await asyncio.sleep(0.01)
    waiting = asyncio.create_task(wake.encode("test", "waiting"))
    await asyncio.sleep(0.05)
    waiting.cancel()
    await asyncio.gather(waiting, return_exceptions=True)

    assert await holding == ctc_wake.Encoded(1.0, "holding")
    await asyncio.sleep(THREAD_SECONDS + 0.1)
    assert model.ran == ["holding"]
    assert not wake._working


class Ratio:
    """The second opinion's score, scripted: every window scores ``score``.
    Records the threshold each judgement was made at."""

    def __init__(self, score):
        self.score = score
        self.thresholds = []

    def judge_log_probs(self, log_probs, rivals=True, threshold=None):
        self.thresholds.append(threshold)
        limit = 1.1 if threshold is None else threshold
        return ctc_wake.RatioVerdict(self.score <= limit, self.score)


def scored(score, wake_id="okay_nabu", settings=None):
    """A CtcWake with the shipped settings for ``wake_id`` (or ``settings``)
    whose second opinion scores every window ``score``."""
    wake = ctc_wake.CtcWake(model=None, wake_words={})
    wake.wake_words = {wake_id: settings or ctc_wake.WAKE_WORDS[wake_id]}
    wake._ratios = {wake_id: Ratio(score)}
    return wake


ENCODED = ctc_wake.Encoded(log_probs=None, frame_seconds=0.08)

NO_VETO = dataclasses.replace(
    ctc_wake.WAKE_WORDS["hey_mycroft"],
    veto_any=None,
    overrides=ctc_wake.OVERRIDABLE,
    second_look=False,
)
"""A wake word the second opinion only overturns `prefix` and `last`
refusals for, once, as Hey Mycroft was before its veto."""

ONE_LOOK = dataclasses.replace(ctc_wake.WAKE_WORDS["okay_nabu"], second_look=False)
"""Okay Nabu's thresholds and vetoes on the window at the detection alone."""


def test_okay_nabu_lets_parakeet_overturn_a_confusable_and_veto():
    assert scored(0.5).overrides("okay_nabu") == {"last", "prefix", "confusable"}
    assert scored(0.5).vetoes("okay_nabu")


def test_hey_jarvis_lets_parakeet_overturn_a_confusable_and_veto():
    assert scored(0.5, "hey_jarvis").overrides("hey_jarvis") == {"last", "prefix", "confusable"}
    assert scored(0.5, "hey_jarvis").vetoes("hey_jarvis")


def test_hey_mycroft_lets_parakeet_overturn_a_confusable_and_veto():
    assert scored(0.5, "hey_mycroft").overrides("hey_mycroft") == {"last", "prefix", "confusable"}
    assert scored(0.5, "hey_mycroft").vetoes("hey_mycroft")


def test_which_wake_words_look_again_at_a_refusal():
    assert scored(0.5).looks_again("okay_nabu")
    assert scored(0.5, "hey_mycroft").looks_again("hey_mycroft")
    assert not scored(0.5, "hey_jarvis").looks_again("hey_jarvis")
    # No second opinion for it (yet): nothing to look again with
    assert not ctc_wake.CtcWake(model=None, wake_words={}).looks_again("okay_nabu")


async def test_each_refusal_has_its_own_threshold():
    # hey mycroft: prefix 1.4, last 1.2, confusable 1.0
    for refusal, scores in (("prefix", (1.35, 1.45)), ("last", (1.15, 1.25)), ("confusable", (0.95, 1.05))):
        under, over = scores
        assert (await scored(under, "hey_mycroft").second_opinion("hey_mycroft", refusal, ENCODED)).overturned
        assert not (await scored(over, "hey_mycroft").second_opinion("hey_mycroft", refusal, ENCODED)).overturned


async def test_no_sensitivity_overturns_above_the_ceiling():
    from voice.verify import BALANCED, FEWER_FALSE_WAKES, FEWER_MISSES

    wake = scored(1.0)
    for sensitivity in (FEWER_FALSE_WAKES, BALANCED, FEWER_MISSES):
        await wake.second_opinion("okay_nabu", "prefix", ENCODED, sensitivity)
    # 1.3 at balanced, and fewer misses' 1.5 stops at the ceiling
    assert wake._ratios["okay_nabu"].thresholds == pytest.approx([1.1, 1.3, 1.3])

    wake = scored(1.0, "hey_mycroft")
    for sensitivity in (FEWER_FALSE_WAKES, BALANCED, FEWER_MISSES):
        await wake.second_opinion("hey_mycroft", "prefix", ENCODED, sensitivity)
    # 1.4 at balanced, and fewer misses' 1.6 stops at the ceiling
    assert wake._ratios["hey_mycroft"].thresholds == pytest.approx([1.2, 1.4, 1.5])

    wake = scored(1.0, "hey_mycroft")
    for sensitivity in (FEWER_FALSE_WAKES, BALANCED, FEWER_MISSES):
        await wake.second_opinion("hey_mycroft", "last", ENCODED, sensitivity)
    assert wake._ratios["hey_mycroft"].thresholds == pytest.approx([1.0, 1.2, 1.4])


async def test_hey_mycroft_vetoes_only_above_its_any_limit():
    from voice.verify import FEWER_FALSE_WAKES, FEWER_MISSES

    # Its false wakes scored 1.80-2.26; the real wake words Kaldi accepted,
    # 1.63 at most but one
    for sensitivity in (FEWER_FALSE_WAKES, FEWER_MISSES):
        assert (await scored(1.8, "hey_mycroft").veto("hey_mycroft", None, ENCODED, sensitivity)).overturned
        assert not (await scored(1.63, "hey_mycroft").veto("hey_mycroft", 0.06, ENCODED, sensitivity)).overturned
    assert (await scored(2.26, "hey_mycroft").veto("hey_mycroft", -0.1, ENCODED)).overturned
    assert not (await scored(1.75, "hey_mycroft").veto("hey_mycroft", 0.06, ENCODED)).overturned


async def test_hey_jarvis_vetoes_only_above_its_any_limit():
    # Its false wakes scored 2.13-2.71; the real wake words Kaldi accepted, 1.38 at most
    assert (await scored(2.13, "hey_jarvis").veto("hey_jarvis", 0.06, ENCODED)).overturned
    assert (await scored(2.13, "hey_jarvis").veto("hey_jarvis", None, ENCODED)).overturned
    assert not (await scored(1.9, "hey_jarvis").veto("hey_jarvis", 0.06, ENCODED)).overturned
    assert not (await scored(1.38, "hey_jarvis").veto("hey_jarvis", 0.0, ENCODED)).overturned


async def test_hey_jarvis_overturns_a_confusable_below_its_threshold():
    # Real wake words Kaldi refused as confusables scored 0.06-0.22; the
    # closest not-wake-word 1.07, over balanced's 1.0
    assert (await scored(0.22, "hey_jarvis").second_opinion("hey_jarvis", "confusable", ENCODED)).overturned
    assert not (await scored(1.07, "hey_jarvis").second_opinion("hey_jarvis", "confusable", ENCODED)).overturned


def test_without_a_second_opinion_nothing_is_overturned_or_vetoed():
    wake = ctc_wake.CtcWake(model=None, wake_words={})
    assert wake.overrides("okay_nabu") == frozenset()
    assert not wake.vetoes("okay_nabu")


async def test_the_sensitivity_moves_the_overturn_threshold():
    from voice.verify import BALANCED, FEWER_FALSE_WAKES, FEWER_MISSES

    wake = scored(1.2)
    verdicts = [
        await wake.second_opinion("okay_nabu", "confusable", ENCODED, sensitivity)
        for sensitivity in (FEWER_FALSE_WAKES, BALANCED, FEWER_MISSES)
    ]
    assert [v.overturned for v in verdicts] == [False, False, True]
    assert wake._ratios["okay_nabu"].thresholds == pytest.approx([0.9, 1.1, 1.3])


async def test_a_refusal_the_wake_word_keeps_is_not_scored():
    wake = scored(0.1, "hey_mycroft")
    verdict = await wake.second_opinion("hey_mycroft", "no_alignment", ENCODED)
    assert not verdict.overturned
    assert wake._ratios["hey_mycroft"].thresholds == []


async def test_the_veto_needs_a_confusable_margin_below_the_any_limit():
    # 1.5 is over the veto (1.3) but under veto_any (1.6)
    assert (await scored(1.5).veto("okay_nabu", 0.05, ENCODED)).overturned
    assert not (await scored(1.5).veto("okay_nabu", 0.01, ENCODED)).overturned
    assert not (await scored(1.5).veto("okay_nabu", None, ENCODED)).overturned
    # Over veto_any, whatever Kaldi's margin
    assert (await scored(1.7).veto("okay_nabu", None, ENCODED)).overturned
    assert (await scored(1.7).veto("okay_nabu", -0.2, ENCODED)).overturned
    # Under the veto
    assert not (await scored(1.25).veto("okay_nabu", 0.05, ENCODED)).overturned


async def test_the_sensitivity_moves_the_veto_but_not_the_any_limit():
    from voice.verify import FEWER_FALSE_WAKES, FEWER_MISSES

    # 1.1: vetoed only where false wakes matter most (1.05)
    assert (await scored(1.1).veto("okay_nabu", 0.05, ENCODED, FEWER_FALSE_WAKES)).overturned
    assert not (await scored(1.1).veto("okay_nabu", 0.05, ENCODED)).overturned
    # 1.33: let through where misses matter most (1.35), not at balanced (1.3)
    assert not (await scored(1.33).veto("okay_nabu", 0.05, ENCODED, FEWER_MISSES)).overturned
    assert (await scored(1.33).veto("okay_nabu", 0.05, ENCODED)).overturned
    # 1.7 is over veto_any at every sensitivity
    assert (await scored(1.7).veto("okay_nabu", 0.0, ENCODED, FEWER_MISSES)).overturned


async def test_a_wake_word_without_a_veto_gets_none():
    assert await scored(3.0, "hey_mycroft", NO_VETO).veto("hey_mycroft", 0.1, ENCODED) is None


class RivalRatio:
    """A second opinion whose every window scores ``score``, with the
    closest rival ``rival_margin`` ahead, judged by the real rule."""

    rival_margin = RIVAL_MARGIN
    kept_by = WakeRatio.kept_by

    def __init__(self, score, rival_margin):
        self.score = score
        self.margin = rival_margin

    def judge_log_probs(self, log_probs, rivals=True, threshold=None):
        if self.score is None:
            return ctc_wake.RatioVerdict(False)
        kept_by = self.kept_by(self.score, self.margin, 1.1 if threshold is None else threshold)
        return ctc_wake.RatioVerdict(
            kept_by is None, self.score, "okay natalie", self.margin, kept_by
        )


async def live(wake, wake_id, rejected_by, margin, sensitivity):
    """What ``wake_kaldi._judged`` makes of one Kaldi result: whether it is
    accepted, and the detail it keeps."""
    detail = {"accepted": rejected_by is None, "rejected_by": rejected_by,
              "confusable_margin": margin, "error": None}
    if rejected_by is None:
        if not wake.vetoes(wake_id):
            return True, detail
        veto = await wake.veto(wake_id, margin, ENCODED, sensitivity)
        if veto is not None:
            detail["second_opinion"] = {"vetoed": veto.overturned, "score": veto.score,
                                        "rival": veto.rival, "rival_margin": veto.rival_margin}
        return not (veto is not None and veto.overturned), detail
    if rejected_by not in wake.overrides(wake_id):
        return False, detail
    opinion = await wake.second_opinion(wake_id, rejected_by, ENCODED, sensitivity)
    detail["second_opinion"] = {"overturned": opinion.overturned, "score": opinion.score,
                                "rival": opinion.rival, "rival_margin": opinion.rival_margin}
    return opinion.overturned, detail


async def test_a_kept_verdict_is_judged_again_as_it_would_have_been():
    from voice.verify import BALANCED, SENSITIVITIES

    checked = 0
    for wake_id, settings in (("okay_nabu", ONE_LOOK), ("hey_jarvis", None), ("hey_mycroft", NO_VETO)):
        for score in (None, 0.8, 0.95, 1.05, 1.15, 1.25, 1.35, 1.45, 1.6, 1.67, 1.69, 1.72, 1.9, 2.1):
            for rival_margin in (None, -0.2, 0.25, 0.35):
                for margin in (None, -0.1, 0.0, 0.029, 0.03, 0.2):
                    for rejected_by in (None, "last", "prefix", "confusable", "short"):
                        wake = scored(0.0, wake_id, settings)
                        wake._ratios = {wake_id: RivalRatio(score, rival_margin)}
                        _, detail = await live(wake, wake_id, rejected_by, margin, BALANCED)
                        for sensitivity in SENSITIVITIES:
                            accepted, _ = await live(wake, wake_id, rejected_by, margin, sensitivity)
                            assert wake.judged_at(wake_id, detail, sensitivity) is accepted, (
                                wake_id, score, rival_margin, margin, rejected_by, sensitivity)
                            checked += 1
    assert checked > 10000


async def looks(wake_id, grid):
    """For each (score, rival margin, Kaldi margin, refusal) of ``grid``:
    what one look at such a window comes to at each sensitivity."""
    from voice.verify import SENSITIVITIES

    made = []
    for score, rival_margin, margin, rejected_by in grid:
        wake = scored(0.0, wake_id)
        wake._ratios = {wake_id: RivalRatio(score, rival_margin)}
        made.append(
            {s: await live(wake, wake_id, rejected_by, margin, s) for s in SENSITIVITIES}
        )
    return made


def looked_twice(first, second, sensitivity, reported):
    """What ``wake_kaldi._looked_twice`` makes of two looks (``looks``) at
    ``sensitivity``: whether it wakes, and the detail it keeps. ``second`` is
    None when it did not look again; ``reported``: the later window has a
    phrase to report, so a refusal is reported from it."""
    from voice.verify import Verdict
    from voice.wake_kaldi import KaldiVerifier

    accepted, detail = first[sensitivity]
    detail = dict(detail)
    if accepted:
        return True, detail
    if second is None:
        return False, dict(detail, no_second_look="refused after 900 ms")
    again, later = second[sensitivity]
    later = dict(later)
    if again or reported:
        later["first_look"] = KaldiVerifier._look(Verdict(False, None, detail=detail))
        return again, later
    detail["second_look"] = KaldiVerifier._look(Verdict(False, None, detail=later))
    return False, detail


async def test_a_verdict_from_two_looks_is_judged_again_from_both():
    from itertools import product

    from voice.verify import BALANCED, SENSITIVITIES

    scores = (None, 0.8, 0.95, 1.05, 1.15, 1.25, 1.35, 1.45, 1.6, 1.67, 1.72, 1.9)
    refusals = (None, "last", "prefix", "confusable", "short")
    exact = unknown = 0
    for wake_id in ("okay_nabu", "hey_mycroft"):
        judge = scored(0.0, wake_id)
        judge._ratios = {wake_id: RivalRatio(None, None)}
        firsts = await looks(wake_id, product(scores, (None, 0.35), (None, 0.029, 0.03), refusals))
        seconds = await looks(
            wake_id, product((None, 1.05, 1.35, 1.9), (None,), (0.03,), (None, "prefix", "short"))
        )
        for first in firsts:
            for second, reported in [(None, False)] + [
                (second, reported) for second in seconds for reported in (False, True)
            ]:
                woke, detail = looked_twice(first, second, BALANCED, reported)
                both_kept = "first_look" in detail or "second_look" in detail
                assert both_kept or woke or "no_second_look" in detail
                for sensitivity in SENSITIVITIES:
                    accepted, _ = looked_twice(first, second, sensitivity, reported)
                    judged = judge.judged_at(wake_id, detail, sensitivity)
                    if judged is None:
                        # Only an acceptance at first that this sensitivity
                        # would have refused: the later window was never
                        # looked at, so nothing says what it held
                        assert woke and not both_kept and not first[sensitivity][0]
                        unknown += 1
                    else:
                        assert judged is accepted, (wake_id, detail, sensitivity)
                        exact += 1
    assert exact > 50000 and unknown > 0


def test_a_verdict_kept_without_its_score_cannot_be_judged_again():
    from voice.verify import FEWER_MISSES

    wake = scored(1.0)
    # From before the veto, and before confusable refusals were scored
    assert wake.judged_at("okay_nabu", {"accepted": True, "confusable_margin": 0.0}, FEWER_MISSES) is None
    assert wake.judged_at("okay_nabu", {"accepted": False, "rejected_by": "confusable"}, FEWER_MISSES) is None
    # Never scored, and never would be: Kaldi's verdict at every sensitivity
    one_look = scored(1.0, "okay_nabu", ONE_LOOK)
    assert one_look.judged_at("okay_nabu", {"accepted": False, "rejected_by": "short"}, FEWER_MISSES) is False
    # ...unless a refusal is looked at again, and this one is not known to
    # have been: a verdict from before the second look
    short = {"accepted": False, "rejected_by": "short"}
    assert wake.judged_at("okay_nabu", short, FEWER_MISSES) is None
    assert wake.judged_at("okay_nabu", dict(short, no_second_look="1 more waiting"), FEWER_MISSES) is False
    mycroft = scored(1.0, "hey_mycroft", NO_VETO)
    assert mycroft.judged_at("hey_mycroft", {"accepted": True}, FEWER_MISSES) is True
    assert mycroft.judged_at("hey_mycroft", {"accepted": False, "rejected_by": "confusable"}, FEWER_MISSES) is False
    # Accepted before Hey Mycroft had a veto, so never scored
    assert scored(1.0, "hey_mycroft").judged_at("hey_mycroft", {"accepted": True}, FEWER_MISSES) is None
    # Not a Kaldi verdict, or one that failed
    assert wake.judged_at("okay_nabu", {}, FEWER_MISSES) is None
    assert wake.judged_at("okay_nabu", {"accepted": False, "error": "decode failed"}, FEWER_MISSES) is None
    # No second opinion for it at all: no sensitivity either
    assert ctc_wake.CtcWake(model=None, wake_words={}).judged_at(
        "okay_nabu", {"accepted": False, "rejected_by": "last"}, FEWER_MISSES) is False
