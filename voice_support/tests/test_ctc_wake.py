"""Parakeet one call at a time, including when Home Assistant hangs up on a
run while its call is in a thread.

The model itself is scripted: what is tested is who holds it when.
"""

import asyncio
import sys
import threading
import time

import pytest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parent.parent))

from voice import ctc_wake  # noqa: E402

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


def scored(score, wake_id="okay_nabu"):
    """A CtcWake with the shipped settings for ``wake_id`` whose second
    opinion scores every window ``score``."""
    wake = ctc_wake.CtcWake(model=None, wake_words={})
    wake.wake_words = {wake_id: ctc_wake.WAKE_WORDS[wake_id]}
    wake._ratios = {wake_id: Ratio(score)}
    return wake


ENCODED = ctc_wake.Encoded(log_probs=None, frame_seconds=0.08)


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
    # hey mycroft: prefix 1.5, last 1.2, confusable 1.0
    for refusal, scores in (("prefix", (1.45, 1.55)), ("last", (1.15, 1.25)), ("confusable", (0.95, 1.05))):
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
        await wake.second_opinion("hey_mycroft", "last", ENCODED, sensitivity)
    assert wake._ratios["hey_mycroft"].thresholds == pytest.approx([1.0, 1.2, 1.4])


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
    plain = ctc_wake.WakeWordCtc(spellings=("hey mycroft",), threshold=1.2)
    wake = scored(3.0, "hey_mycroft")
    wake.wake_words = {"hey_mycroft": plain}
    assert await wake.veto("hey_mycroft", 0.1, ENCODED) is None
