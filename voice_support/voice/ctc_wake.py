"""What Parakeet's CTC head adds to the Kaldi verifier.

Two things, both from voice-incubator, where they run on every call:

* **a second opinion** on a wake word Kaldi refused on its `prefix` or `last`
  test (``wake_ratio``): those ask whether the window is the wake word or
  just speech, which a speech model answers well and Kaldi's thresholds
  answer badly for some voices. For "okay nabu", also on a `confusable`
  refusal, and on an acceptance: a score far above the threshold refuses
  a wake word Kaldi let through (the veto, ``WakeWordCtc.veto``).
* **where the wake phrase ends**, found again in the CTC evidence, so that
  speech-to-text starts where the command does.

Measured on the office-multicap corpus (four Voice PEs, six speakers, the
detector at 0.40, 1.5 s of pre-roll), Kaldi alone verified 69% of the wake
words the detector caught, a child's 25%; with the second opinion at 1.2,
91% (88%). Of near misses the detector fired on ("okay natalie", "okay
now", in a room, synthesized), Kaldi accepted 10.1% and the two together
21.9%; of 1.5 s windows of overheard speech and television, 0.19% and 0.29%.

Neither does the other's job. Parakeet's score alone, without Kaldi, matches
the two together only where both accept about 88% of real wake words; to
accept 91.5% it lets through 25 detector-fired near misses of 787 where the
two let through 17, and 17 windows of speech and television of 4,732 where
they let through 6. Kaldi tests the phrase in parts, so "nabu nabu" fails
its `prefix` test, and it accepts outright wake words Parakeet scores 1.0-1.5.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .ctc.model import CtcModel
from .ctc.runtime import release_memory
from .ctc.wake import LEAD, WakeConfig, WakeVerifier
from .priority import PriorityLock
from .timing import timed_lock
from .verify import BALANCED, FEWER_FALSE_WAKES, FEWER_MISSES
from .wake_ratio import OVERRIDABLE, RatioVerdict, WakeRatio

_LOGGER = logging.getLogger(__name__)



@dataclass(frozen=True)
class WakeWordCtc:
    """What the CTC head knows of one wake word."""

    spellings: tuple[str, ...]
    """How Parakeet writes it, for finding where it ends. Placement only --
    Kaldi has decided it was the wake word -- so these are the readings it
    prefers, not confusables. It has no word "nabu"."""

    partial: tuple[str, ...] = ()
    """Spellings that may be only the start of the wake word's last word
    ("okay now" of "okay na|bu"): there the end is the later of where they
    end and where Kaldi ended the phrase."""

    threshold: float | None = None
    """The second opinion's (``wake_ratio``) at the balanced sensitivity;
    None for none."""

    thresholds: Mapping[str, float] = field(default_factory=dict)
    """The same per Kaldi refusal (``prefix``, ``last``, ``confusable``),
    where it is not ``threshold``. The three refusals are not equally good
    evidence: a `prefix` refusal of a wake word said from across the room is
    Kaldi's commonest mistake, and a `confusable` one its rarest."""

    ceiling: float | None = None
    """The highest any sensitivity overturns at: fewer misses adds 0.2 to
    each threshold, and a threshold already near the scores of overheard
    speech has less room than that."""

    second_look: bool = False
    """A refusal is looked at again, Kaldi and Parakeet both, on the window
    ``wake_kaldi.TAIL_MS`` later, and an acceptance there wakes. Where the
    detector fires before the phrase is over, the first window holds a
    truncated wake word and both refuse it; a little later both hear all
    of it."""

    rivals: tuple[str, ...] = field(default_factory=tuple)
    """Near misses that keep a rejection the score alone would overturn."""

    overrides: frozenset[str] = OVERRIDABLE
    """The Kaldi refusals the second opinion may overturn."""

    veto: float | None = None
    """At the balanced sensitivity, a score above which a Kaldi acceptance is
    refused after all, when a confusable explained the window at least
    ``VETO_MARGIN`` per frame better than the wake phrase (short of the
    margin that refuses it)."""

    veto_any: float | None = None
    """A score above which any Kaldi acceptance is refused."""


VETO_MARGIN = 0.03
"""Kaldi's confusable margin from which ``WakeWordCtc.veto`` applies. Real
wake words are mostly below it, so the veto rarely has the chance to cost
one; near misses Kaldi accepts are mostly above it."""

SENSITIVITY_SHIFTS: dict[str, tuple[float, float]] = {
    FEWER_FALSE_WAKES: (-0.2, -0.25),
    BALANCED: (0.0, 0.0),
    FEWER_MISSES: (0.2, 0.05),
}
"""What each sensitivity (``verify.SENSITIVITIES``) adds to a wake word's
thresholds (up to its ``ceiling``) and to its veto. ``veto_any`` stays where
it is. The veto's steps
are uneven: balanced's sits above real wake words that reach 1.6, and moving
fewer misses' up with it lets through false wakes scored 1.78 and 1.80."""


WAKE_WORDS: dict[str, WakeWordCtc] = {
    "okay_nabu": WakeWordCtc(
        spellings=("okay nabu", "okay naboo", "ok nabu", "ok naboo", "okay now"),
        partial=("okay now",),
        # 1.3 in voice-incubator, 1.2 here until `confusable` refusals were
        # overturned too and the veto came. Against 1,868 real wake words
        # (Voice PE NS and AEC taps, people and Wake Word Collective and TTS
        # playback), 787 synthesized near misses the detector fired on, and
        # 4,732 windows of speech, music, a quiet room and television (the
        # detector never fires on them; cut where it would at a 0.05 cutoff,
        # and every 10 s), at each sensitivity:
        #
        #                      overturn veto  real   near misses  speech/tv
        #   fewer false wakes  0.9      1.4   88.0%  12            4
        #   balanced           1.1      1.65  91.9%  18            8
        #   fewer misses       1.3      1.7   95.0%  37           24
        #   0.3.1: last/prefix at 1.2, no veto: 87.7%, 21, 39
        #
        # Raising Kaldi's theta_competitor instead admits the far-field near
        # misses users reported, and capping the rival margin at 0.1 more
        # than doubles the near misses let through.
        #
        # Since 0.4.0 the vetoes are lower, a `prefix` refusal is overturned
        # up to 1.3, and a refusal is looked at again 0.3 s later
        # (``second_look``, its score read from placement's encoding as
        # ``wake_kaldi.py`` does). Measured on 781 recordings people reported from
        # 27 satellites (426 wake words, 355 not), on four speakers' 1,632
        # wake words across a room on Voice PE taps with a command spoken
        # straight after (the detector hears 829 of them at its 0.85 cutoff),
        # on 1,200 synthesized near misses played over those taps, and on
        # 116 h of dinner-table speech, read speech and an office, where the
        # detector was let fire at a 0.05 cutoff (1,746 times) to have
        # something to count:
        #
        #                       reported     room   near    reported   116 h
        #                       wake words   wake   misses  not wake   at 0.05
        #   0.4.0               320 (75.1%)  802    16      24         21
        #   vetoes 1.6 / 1.3    315 (73.9%)  800    14      14          8
        #   + second look       331 (77.7%)  810    14      18         13
        #   + prefix at 1.3     354 (83.1%)  810    14      24         19
        #   + prefix at 1.5     371 (87.1%)  810    14      35         55
        #
        # It is not one household's gain: on either random half of the
        # clips, 81.1% and 85.2% of reported wake words against 71.4% and
        # 78.9%, and 12 of 170 and 12 of 185 reported false wakes against
        # 12 and 12. Fewer false wakes then has `prefix` at 1.1 and
        # the veto at 1.05: 75.4% and 12 of the 355, against 69.5% and 10.
        # Fewer misses stops at the ceiling: 85.7% and 31, against 82.9% and
        # 33; without it, 89.4% and 42.
        #
        # This is with every refusal looked at again. On a Home Assistant
        # Green a fifth come too late for that (``wake_kaldi.SECOND_LOOK_BY``),
        # and with another satellite waiting only a phrase against the
        # window's edge is looked at again, as in 0.4.0: 334 reported wake
        # words, 800, 14, 18 and 15 then.
        threshold=1.1,
        thresholds={"prefix": 1.3},
        ceiling=1.3,
        overrides=OVERRIDABLE | {"confusable"},
        second_look=True,
        # 1.5 at first, then 1.65 for two of one household's real wake words
        # (1.54, 1.61). At 1.3 it refuses 3 more of the 426 reported wake
        # words, which the second look more than brings back, and 6 of the
        # 20 reported false wakes that veto_any leaves; at 1.4, with the
        # second look, 26 reported false wakes are accepted where 0.4.0
        # accepted 24. Raising VETO_MARGIN instead lets through more
        # television.
        veto=1.3,
        # 2.0 until the second look: of what Kaldi accepted and Parakeet
        # scored 1.6-2.0, 2 were reported wake words and 4 were not, and of
        # the 21 windows of overheard speech the two let through, 7.
        veto_any=1.6,
        # The verifier's confusables (wake.yaml) less the 25 that beat "okay
        # nabu" by more than 0.3 per frame on over 1% of the real wake words
        # the score overturns ("now", "new", "near", "night", "boo", "maybe").
        rivals=tuple(
            f"okay {word}"
            for word in (
                "bamboo", "dabu", "knobby", "labu", "mabu", "naba", "nabil",
                "nabo", "nadia", "nadu", "nagu", "nahbu", "nalu", "namu",
                "nancy", "nanu", "naomi", "napkin", "napu", "naru", "naruto",
                "nasu", "natalie", "natasha", "nature", "navu", "nebula",
                "neighbor", "nemo", "nina", "nolan", "noodle", "north", "nova",
                "nozzle", "nugget", "taboo",
            )
        ),
    ),
    # The threshold is voice-incubator's. The rest is from one household's
    # 120 tagged recordings (52 wake words, 68 not), the only Hey Jarvis
    # measured here: there is no corpus like Okay Nabu's. Kaldi accepted its
    # 3 false wakes ("jar", "jars", "guys") and Parakeet scored them 2.13-2.71,
    # against 1.38 at most for the real wake words Kaldi accepted. Kaldi
    # refused 3 real wake words as confusables that Parakeet scored 0.06-0.22;
    # the closest not-wake-word it refused that way scored 1.07, so fewer
    # misses (1.2) lets that one through. 110 of the 120 right before, 116
    # with both. Of 33 synthesized "hey jarvis" Kaldi accepted, Parakeet
    # scored 3 above 2.0.
    "hey_jarvis": WakeWordCtc(
        spellings=("hey jarvis", "hi jarvis", "hey jervis", "a jarvis"),
        threshold=1.0,
        overrides=OVERRIDABLE | {"confusable"},
        veto_any=2.0,
    ),
    # Measured on 3,036 recorded "hey mycroft" (1,200 close, 1,200 across a
    # room, 600 with a command straight after, 36 on a Voice PE), 2,430
    # recorded phrases that are not it plus 292 on a Voice PE, 328 recordings
    # reported from three satellites (36 wake words, 292 not), and the 116 h
    # of speech described for "okay nabu" with the detector let fire at a
    # 0.10 cutoff. Percent of all wake words, heard by the detector or not,
    # at its 0.95 cutoff:
    #
    #                          close  room   then a   reported  not it  reported  116 h
    #                                        command                    not wake  at 0.10
    #   0.4.0 (1.2, no veto)   90.9   38.2   90.5     24 of 36  66      4         74
    #   + second look          94.4   42.3   94.5     26        78      5        105
    #   + prefix at 1.5        95.6   47.7   96.0     35        86      6        150
    #   + confusable at 1.0    96.2   48.2   96.5     35        87      6        150
    #   + veto_any 1.8         95.3   47.3   95.7     34        62      2         63
    #
    # So the looser overturns are paid for by the veto, which "hey mycroft"
    # did not have: it takes back 87 of the 150 windows of overheard speech
    # for a point of the close wake words. Kaldi's thresholds
    # (wake.yaml) were searched too, and moving them bought nothing more.
    # On either random half of the clips: 94.4 / 48.5 / 94.8 and 96.3 /
    # 46.0 / 96.6 against 90.0 / 38.9 / 88.1 and 91.9 / 37.4 / 93.1. With
    # `prefix` at 1.7 for fewer misses, 8 reported false wakes are accepted
    # where 1.5 accepts 2, for the same reported wake words: the ceiling.
    # As for "okay nabu", a Green looks again at about four refusals in
    # five, and while another satellite waits only at a phrase against the
    # window's edge: 90.8 / 42.3 / 90.7, 34, 53, 1 and 43 then.
    #
    # The detector's cutoff is the other half of this. At 0.87 instead of
    # 0.95, with the settings below: 95.9 / 50.8 / 96.3, the same 34 of 36,
    # 66 not-it phrases, 2 reported false wakes, and none in the 116 h
    # against one.
    "hey_mycroft": WakeWordCtc(
        spellings=(
            "hey mycroft", "hey my craft", "hey microsoft", "hi mycroft",
            "hey my croft",
        ),
        threshold=1.2,
        thresholds={"prefix": 1.5, "confusable": 1.0},
        ceiling=1.5,
        overrides=OVERRIDABLE | {"confusable"},
        second_look=True,
        veto_any=1.8,
    ),
}

PLACE_AFTER_SECONDS = 0.3
"""Audio past the detection that placement is given. With none, the phrase
cannot be found ending after the detection, which it often does; past
0.3 s, nothing changed."""

PLACE_BEFORE_SECONDS = 1.0 + LEAD
"""How far before the detection placement starts reading: 1.0 s, where it
anchored the phrase when Kaldi gave no start for it, and the placer's lead
before that. Fixed rather than taken from Kaldi's alignment, so that the
encoder can start before Kaldi has answered."""

SPLIT_BOUND = 0.3
"""Seconds past Kaldi's end of the phrase that the CTC head may still end it."""

KALDI_LEAD = 0.02
"""Seconds added to Kaldi's end when the CTC head does not end the phrase
later. Speech-to-text started cold there lost the command's first word less
often than at the detection, and gained a stray word less often than at
Kaldi's end itself."""


def _released[T](function: Callable[..., T], *args: Any) -> T:
    """``function``, then the encoder's activations handed back to the system:
    glibc would otherwise keep them, about 60 MB."""
    try:
        return function(*args)
    finally:
        release_memory()


def to_float(pcm: bytes) -> np.ndarray:
    return np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0


@dataclass(frozen=True)
class Encoded:
    """What the encoder made of a slice of audio: the expensive part of both
    the second opinion and placement, and the only part that needs the
    model."""

    log_probs: np.ndarray
    """``[T, V]`` natural-log probabilities."""

    frame_seconds: float


class CtcWake:
    """The CTC model and, per wake word, its second opinion and placer.

    Every use of the model runs in a thread, one at a time: it is a 110M
    parameter encoder, and the event loop is serving satellites.
    """

    def __init__(self, model: CtcModel, wake_words: dict[str, WakeWordCtc]) -> None:
        self.model = model
        self.wake_words = wake_words
        self._ratios: dict[str, WakeRatio] = {}
        self._placers: dict[str, WakeVerifier] = {}
        for wake_id, wake in wake_words.items():
            if wake.threshold is not None:
                ratio = WakeRatio(wake.spellings[0], threshold=wake.threshold, rivals=wake.rivals)
                ratio.train(model)
                self._ratios[wake_id] = ratio
            self._placers[wake_id] = WakeVerifier(
                WakeConfig(wake.spellings, scoring="best"), model.vocab, "en"
            )
        # The clearest satellite's encodes first (priority.py).
        self._lock = PriorityLock()
        self._working: set[asyncio.Task[Any]] = set()

    @classmethod
    def load(cls, model_dir: Path, wake_ids: list[str], threads: int = 2) -> CtcWake:
        """Load the model and build the graphs; blocking, a second or two."""
        model = CtcModel(model_dir, num_threads=threads)
        model.warm_up()
        release_memory()
        return cls(model, {w: WAKE_WORDS[w] for w in wake_ids if w in WAKE_WORDS})

    def knows(self, wake_id: str) -> bool:
        return wake_id in self._placers

    async def encode(self, stage: str, pcm: bytes) -> Encoded:
        """The encoder over ``pcm``: what the second opinion and placement
        need of the model. It reads no verdict, so it can run while Kaldi is
        still deciding."""
        log_probs, frame_seconds = await self._in_thread(
            stage, self.model.log_probs, to_float(pcm)
        )
        return Encoded(log_probs, frame_seconds)

    @staticmethod
    def without_lead(encoded: Encoded, seconds: float) -> Encoded:
        """``encoded`` less its first ``seconds``, to the nearest frame: the
        end of a longer slice read as the encoding of a shorter one."""
        drop = max(0, round(seconds / encoded.frame_seconds))
        return Encoded(encoded.log_probs[drop:], encoded.frame_seconds)

    def overrides(self, wake_id: str) -> frozenset[str]:
        """The Kaldi refusals of this wake word the second opinion may
        overturn: none without a second opinion for it."""
        if wake_id not in self._ratios:
            return frozenset()
        return self.wake_words[wake_id].overrides

    def looks_again(self, wake_id: str) -> bool:
        """Whether a refusal of this wake word is put to the window
        ``wake_kaldi.TAIL_MS`` later as well (``WakeWordCtc.second_look``)."""
        wake = self.wake_words.get(wake_id)
        return wake_id in self._ratios and wake is not None and wake.second_look

    def vetoes(self, wake_id: str) -> bool:
        """Whether a Kaldi acceptance of this wake word is put to the score
        as well (``veto``)."""
        wake = self.wake_words.get(wake_id)
        return (
            wake_id in self._ratios
            and wake is not None
            and (wake.veto is not None or wake.veto_any is not None)
        )

    async def second_opinion(
        self,
        wake_id: str,
        rejected_by: str | None,
        encoded: Encoded,
        sensitivity: str = BALANCED,
    ) -> RatioVerdict | None:
        """Whether a Kaldi rejection is overturned, from the encoder's view of
        the second opinion's window; None when it may not be."""
        ratio = self._ratios.get(wake_id)
        if ratio is None:
            return None
        wake = self.wake_words[wake_id]
        if rejected_by not in wake.overrides or wake.threshold is None:
            return RatioVerdict(False)
        threshold = (
            wake.thresholds.get(rejected_by, wake.threshold)
            + SENSITIVITY_SHIFTS[sensitivity][0]
        )
        if wake.ceiling is not None:
            threshold = min(threshold, wake.ceiling)
        return await asyncio.to_thread(
            ratio.judge_log_probs, encoded.log_probs, True, threshold
        )

    async def veto(
        self,
        wake_id: str,
        margin: float | None,
        encoded: Encoded,
        sensitivity: str = BALANCED,
    ) -> RatioVerdict | None:
        """Whether a Kaldi acceptance is refused after all (``overturned``),
        given Kaldi's confusable margin for it; None when it cannot be."""
        ratio = self._ratios.get(wake_id)
        wake = self.wake_words.get(wake_id)
        if ratio is None or wake is None:
            return None
        limits = [] if wake.veto_any is None else [wake.veto_any]
        if wake.veto is not None and margin is not None and margin >= VETO_MARGIN:
            limits.append(wake.veto + SENSITIVITY_SHIFTS[sensitivity][1])
        if not limits:
            return None
        judged = await asyncio.to_thread(ratio.judge_log_probs, encoded.log_probs)
        if judged.score is None:
            # Too short to hold the phrase: nothing to refuse it on.
            return RatioVerdict(False)
        return RatioVerdict(
            judged.score > min(limits), judged.score, judged.rival, judged.rival_margin
        )

    async def place(
        self, wake_id: str, encoded: Encoded, offset: float, kaldi_end: float
    ) -> tuple[float, str | None]:
        """Where the command starts, in seconds from the start of the run,
        and the spelling the wake phrase was found as (None: Kaldi's end).

        ``encoded`` is the audio from ``offset`` seconds into the run --
        ``PLACE_BEFORE_SECONDS`` before the detection -- to
        ``PLACE_AFTER_SECONDS`` past it. voice-incubator's placement
        (engine.py ``_place``), then never before Kaldi's end plus
        ``KALDI_LEAD``.
        """
        placer = self._placers[wake_id]
        wake = self.wake_words[wake_id]
        return await asyncio.to_thread(
            self._place, placer, wake, encoded, offset, kaldi_end
        )

    async def _in_thread[T](self, stage: str, function: Callable[..., T], *args: Any) -> T:
        """``function`` in a thread, holding the model until the thread is done.

        A thread cannot be cancelled. A run Home Assistant hangs up on leaves
        its model call running, and releasing the lock with the caller would
        start the next run's beside it: two encoders sharing the cores of a
        Green, each slower, so that every run cut off at the satellite's
        deadline made the next one miss it too. So the lock belongs to the
        work, not to the caller, as the Kaldi decode's does; and work whose
        caller is gone before it got the model is not started at all.
        """
        began = False

        async def locked() -> T:
            nonlocal began
            async with timed_lock(self._lock, stage):
                began = True
                return await asyncio.to_thread(_released, function, *args)

        task = asyncio.ensure_future(locked())
        self._working.add(task)
        task.add_done_callback(self._finished)
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            if not began:
                task.cancel()
            raise

    def _finished(self, task: asyncio.Task[Any]) -> None:
        self._working.discard(task)
        # Read here as well, since the caller may have gone: an error nobody
        # reads is otherwise reported at exit as never retrieved.
        if (not task.cancelled()) and (error := task.exception()) is not None:
            _LOGGER.debug("Parakeet failed: %r", error)

    @staticmethod
    def _place(
        placer: WakeVerifier,
        wake: WakeWordCtc,
        encoded: Encoded,
        offset: float,
        kaldi_end: float,
    ) -> tuple[float, str | None]:
        log_probs, frame_seconds = encoded.log_probs, encoded.frame_seconds
        bound = int((kaldi_end - offset + SPLIT_BOUND) / frame_seconds)
        found = placer.verify_log_probs(log_probs, frame_seconds, max_end=bound)
        end = int((kaldi_end - offset) / frame_seconds) - 1
        if found.phrase is not None:
            end = (
                max(found.end, end) if found.phrase in wake.partial else found.end
            )
        placed = offset + (end + 1) * frame_seconds
        return max(placed, kaldi_end + KALDI_LEAD), found.phrase
