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
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .ctc.model import CtcModel
from .ctc.runtime import release_memory
from .ctc.wake import LEAD, WakeConfig, WakeVerifier
from .kaldi import ListEdit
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
    prefers, not confusables. It has no word "nabu". The first is also the
    phrase the second opinion scores, which a person cannot take out
    (``edited_spellings``): ``threshold`` and ``veto`` were set for it.

    A spelling may be only the start of the wake word ("okay now" of "okay
    na|bu"). voice-incubator marked those, to end the phrase no earlier than
    Kaldi did; here placement never ends it before Kaldi's end anyway
    (``KALDI_LEAD``), so there is nothing to mark."""

    threshold: float | None = None
    """The second opinion's (``wake_ratio``) at the balanced sensitivity;
    None for none."""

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
threshold and to its veto. ``veto_any`` stays where it is. The veto's steps
are uneven: balanced's sits above real wake words that reach 1.6, and moving
fewer misses' up with it lets through false wakes scored 1.78 and 1.80."""


def _overturn_limit(wake: WakeWordCtc, sensitivity: str) -> float | None:
    """The score at or below which the second opinion overturns a refusal."""
    if wake.threshold is None:
        return None
    return wake.threshold + SENSITIVITY_SHIFTS[sensitivity][0]


def _veto_limit(wake: WakeWordCtc, margin: Any, sensitivity: str) -> float | None:
    """The score above which an acceptance with Kaldi's confusable
    ``margin`` is refused; None when it cannot be."""
    limits = [] if wake.veto_any is None else [wake.veto_any]
    if (
        wake.veto is not None
        and isinstance(margin, (int, float))
        and margin >= VETO_MARGIN
    ):
        limits.append(wake.veto + SENSITIVITY_SHIFTS[sensitivity][1])
    return min(limits) if limits else None


WAKE_WORDS: dict[str, WakeWordCtc] = {
    "okay_nabu": WakeWordCtc(
        spellings=("okay nabu", "okay naboo", "ok nabu", "ok naboo", "okay now"),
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
        threshold=1.1,
        overrides=OVERRIDABLE | {"confusable"},
        # 1.5 at first, which refused two of one household's real wake
        # words (1.54, 1.61). Between 1.5 and 1.65 it refused 3 of the 1,868
        # real wake words, one detector-fired near miss ("okay okay"), and 2
        # of the 10 speech and television windows it refuses below veto_any.
        # Raising VETO_MARGIN instead lets through more television.
        veto=1.65,
        # Only television and overheard speech got near: costs none of the
        # real wake words, and halves what the veto alone leaves of the
        # speech and television windows.
        veto_any=2.0,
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
    # The threshold is voice-incubator's. The veto is from one household's
    # 327 tagged recordings (35 wake words, 292 not; 21 and 283 once the
    # copies other satellites heard are counted once), the only Hey Mycroft
    # measured here. Its detector fired on Hey Mycroft about 20 times a day
    # when nobody said it; Kaldi refused all but 4 of those, which Parakeet
    # scored 1.80-2.26, against 1.63 at most for the real wake words Kaldi
    # accepted but one (3.28). Above 1.75 refuses all 4 and that one: 21 of
    # 21 spoken wake words served and 3 of 283 false wakes before, 20 and 0
    # with it, at every sensitivity. Above 2.0, as for the others, refused
    # only one of the 3 for the same cost.
    "hey_mycroft": WakeWordCtc(
        spellings=(
            "hey mycroft", "hey my craft", "hey microsoft", "hi mycroft",
            "hey my croft",
        ),
        threshold=1.2,
        veto_any=1.75,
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


def _normalized(phrase: str) -> str:
    return " ".join(phrase.split()).casefold()


SPELLING = re.compile(r"[a-z']+(?: [a-z']+)*")
"""A spelling or a rival as the page may give one: words of letters, as
Parakeet writes them (``wake_ratio`` spells them in its lowercase pieces)."""


def check_spelling(text: str) -> str:
    """``text`` as a spelling or a rival, or ValueError."""
    spelled = _normalized(text)
    if not SPELLING.fullmatch(spelled):
        raise ValueError(f"{text.strip()!r} is not written in letters a to z")
    return spelled


def edited_spellings(wake: WakeWordCtc, edit: ListEdit) -> tuple[str, ...]:
    """The wake word's spellings with a person's ``edit``. The first, the one
    the second opinion scores, stays first whatever the edit says: its
    thresholds were set for it, and the next one could be a spelling the
    score must never be read as ("okay now", ``wake_ratio``)."""
    scored = _normalized(wake.spellings[0])
    edited = (_normalized(s) for s in edit.apply(list(wake.spellings)))
    return (scored, *dict.fromkeys(s for s in edited if s != scored))


def edited_rivals(
    wake: WakeWordCtc, edit: ListEdit, spellings: tuple[str, ...]
) -> tuple[str, ...]:
    """The wake word's rivals with a person's ``edit``; a spelling of the
    wake word is never its own rival."""
    spelled = {_normalized(s) for s in spellings}
    return tuple(
        dict.fromkeys(
            _normalized(r) for r in edit.apply(list(wake.rivals)) if _normalized(r) not in spelled
        )
    )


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
        self._words: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {}
        """Each wake word's spellings and rivals, as its graphs were built."""
        for wake_id, wake in wake_words.items():
            self._build(wake_id, wake, wake.spellings, wake.rivals)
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

    def edit(
        self,
        wake_id: str,
        spellings: ListEdit | None = None,
        rivals: ListEdit | None = None,
    ) -> None:
        """The second opinion's words for ``wake_id`` as ``WAKE_WORDS`` has
        them, with a person's changes (``wake_edits.WakeEdit``): how Parakeet
        spells the wake word, and the rivals that keep a refusal. Blocking:
        the graphs are built again when the words changed."""
        wake = self.wake_words.get(wake_id)
        if wake is None:
            return
        spelled = edited_spellings(wake, spellings or ListEdit())
        self._build(wake_id, wake, spelled, edited_rivals(wake, rivals or ListEdit(), spelled))

    def spellings(self, wake_id: str) -> tuple[str, ...]:
        return self._words[wake_id][0]

    def rivals(self, wake_id: str) -> tuple[str, ...]:
        return self._words[wake_id][1]

    def _build(
        self,
        wake_id: str,
        wake: WakeWordCtc,
        spellings: tuple[str, ...],
        rivals: tuple[str, ...],
    ) -> None:
        if self._words.get(wake_id) == (spellings, rivals):
            return
        # Built aside and then put in place: a second opinion being judged
        # meanwhile keeps the graphs it started with.
        if wake.threshold is not None:
            ratio = WakeRatio(spellings[0], threshold=wake.threshold, rivals=rivals)
            ratio.train(self.model)
            self._ratios[wake_id] = ratio
        self._placers[wake_id] = WakeVerifier(
            WakeConfig(spellings, scoring="best"), self.model.vocab, "en"
        )
        self._words[wake_id] = (spellings, rivals)

    async def encode(self, stage: str, pcm: bytes) -> Encoded:
        """The encoder over ``pcm``: what the second opinion and placement
        need of the model. It reads no verdict, so it can run while Kaldi is
        still deciding."""
        log_probs, frame_seconds = await self._in_thread(
            stage, self.model.log_probs, to_float(pcm)
        )
        return Encoded(log_probs, frame_seconds)

    def overrides(self, wake_id: str) -> frozenset[str]:
        """The Kaldi refusals of this wake word the second opinion may
        overturn: none without a second opinion for it."""
        if wake_id not in self._ratios:
            return frozenset()
        return self.wake_words[wake_id].overrides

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
        threshold = _overturn_limit(wake, sensitivity)
        if rejected_by not in wake.overrides or threshold is None:
            return RatioVerdict(False)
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
        limit = _veto_limit(wake, margin, sensitivity)
        if limit is None:
            return None
        judged = await asyncio.to_thread(ratio.judge_log_probs, encoded.log_probs)
        if judged.score is None:
            # Too short to hold the phrase: nothing to refuse it on.
            return RatioVerdict(False)
        return RatioVerdict(
            judged.score > limit, judged.score, judged.rival, judged.rival_margin
        )

    def judged_at(
        self, wake_id: str, detail: dict[str, Any], sensitivity: str
    ) -> bool | None:
        """Whether a verdict the Kaldi verifier gave would have been an
        acceptance at ``sensitivity``, from what it kept of it (``detail``:
        Kaldi's result, and the score and rival behind a second opinion or a
        veto) -- by the rules ``second_opinion`` and ``veto`` apply, without
        hearing the audio again. None when it kept too little to tell: a
        verdict from before the veto, or from before ``confusable`` refusals
        were put to the score."""
        kaldi = detail.get("accepted")
        if not isinstance(kaldi, bool) or detail.get("error") is not None:
            return None
        wake = self.wake_words.get(wake_id)
        ratio = self._ratios.get(wake_id)
        if wake is None or ratio is None:
            # No second opinion, so no sensitivity: Kaldi's verdict stands.
            return kaldi
        opinion = detail.get("second_opinion")
        if not isinstance(opinion, dict):
            opinion = None
        score = None if opinion is None else opinion.get("score")
        if kaldi:
            if not self.vetoes(wake_id):
                return True
            margin = detail.get("confusable_margin")
            if opinion is None or "vetoed" not in opinion:
                # Nothing was scored: it could not have been vetoed, unless
                # the verdict is older than the veto.
                return None if _veto_limit(wake, margin, BALANCED) is not None else True
            if score is None:
                return True  # too short to hold the phrase
            limit = _veto_limit(wake, margin, sensitivity)
            return limit is None or score <= limit
        rejected_by = detail.get("rejected_by")
        threshold = _overturn_limit(wake, sensitivity)
        if rejected_by not in wake.overrides or threshold is None:
            return False
        if opinion is None or "overturned" not in opinion:
            return None
        if score is None:
            return False  # too short to hold the phrase
        return ratio.kept_by(score, opinion.get("rival_margin"), threshold) is None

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
        return await asyncio.to_thread(
            self._place, self._placers[wake_id], encoded, offset, kaldi_end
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
        encoded: Encoded,
        offset: float,
        kaldi_end: float,
    ) -> tuple[float, str | None]:
        log_probs, frame_seconds = encoded.log_probs, encoded.frame_seconds
        bound = int((kaldi_end - offset + SPLIT_BOUND) / frame_seconds)
        found = placer.verify_log_probs(log_probs, frame_seconds, max_end=bound)
        end = int((kaldi_end - offset) / frame_seconds) - 1
        if found.phrase is not None:
            end = found.end
        placed = offset + (end + 1) * frame_seconds
        return max(placed, kaldi_end + KALDI_LEAD), found.phrase
