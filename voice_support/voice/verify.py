"""What a verifier is, and which one this app runs.

A verifier answers one question -- was that window really the wake word --
and, when it can, says where the wake phrase ended. Everything else in the
app is transport.

The question is worth asking because the two stages fail differently. The
on-device detector is a small streaming classifier run on every frame, tuned
to fire cheaply; a verifier is told which wake word to look for and gets a
bounded window to look at, so it can afford a decode that the device cannot.

The backend is chosen once at startup and never configured by hand: whichever
one finds its models reports the wake words it can verify, and an app that
finds nothing reports none, which is how Home Assistant is told not to ask.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .protocol import WakeWordInfo, named_wake_word

_LOGGER = logging.getLogger(__name__)

UNKNOWN_WAKE_WORD = "unknown_wake_word"
"""Why a wake word was accepted unchecked: this app has no verifier for it."""

FEWER_FALSE_WAKES = "fewer_false_wakes"
BALANCED = "balanced"
FEWER_MISSES = "fewer_misses"
SENSITIVITIES = (FEWER_FALSE_WAKES, BALANCED, FEWER_MISSES)
"""How readily a wake word is let through where Kaldi and Parakeet's second
opinion are near their thresholds, chosen on the app's page
(``settings.py``). A household that mostly hears false wakes and one that
mostly goes unanswered want the same thresholds moved in opposite
directions; what each step moves is ``ctc_wake.SENSITIVITY_SHIFTS``."""


@dataclass(frozen=True)
class VerifyRequest:
    """One detection, as the verifier is asked about it. None of this is on
    the wire: the app assembles it from the run."""

    wake_word_phrase: str
    """Matched loosely, so "okay nabu" and "okay_nabu" are the same."""

    satellite_id: str | None = None
    wake_word_audio_ms: int = 0
    """The detection sits at the end of this much of the window."""

    arrived: float | None = None
    """When the run reached the app, on ``time.monotonic``'s clock: what the
    verifier may still take is counted from here, since Home Assistant
    accepts a detection it has no verdict for after 2 s. None when nobody is
    waiting (a recording replayed), and then nothing is cut short."""

    held_up: Callable[[], int] | None = None
    """How many other satellites' runs a slower verdict would hold up, asked
    when the verifier is about to take longer: they heard the same wake word
    and are verified after this one, or beside it (``arbitration.py``)."""


@dataclass(frozen=True)
class Verdict:
    """What the verifier made of the window."""

    accepted: bool

    reason: str | None = None
    """The verifier's own vocabulary ("prefix", "last", "confusable")."""

    confusable: str | None = None
    """What was heard instead of the wake word, when a confusable beat it."""

    wake_word_audio_ms: int | None = None
    """Where the wake phrase really ends, when the verifier aligned it;
    None leaves the boundary where the satellite put it."""

    detail: dict[str, Any] = field(default_factory=dict)
    """Scores and timings for the log. Nothing branches on it."""


@dataclass(frozen=True)
class MoreAudio:
    """The verifier asking to hear further into the run. It never reaches
    Home Assistant: audio is already arriving, so the app waits."""

    ms: int


class Verifier(ABC):
    """A second opinion on a wake word detection."""

    sensitivity: str = BALANCED
    """One of ``SENSITIVITIES``, for a verifier that has thresholds to move:
    every wake word's, except one given its own."""

    _wake_word_sensitivity: dict[str, str] | None = None

    def set_sensitivity(self, sensitivity: str) -> None:
        if sensitivity not in SENSITIVITIES:
            raise ValueError(f"sensitivity must be one of {', '.join(SENSITIVITIES)}")
        self.sensitivity = sensitivity

    def set_wake_word_sensitivity(self, wake_id: str, sensitivity: str | None) -> None:
        """Give ``wake_id`` a sensitivity of its own; None: the rest's."""
        if sensitivity is not None and sensitivity not in SENSITIVITIES:
            raise ValueError(f"sensitivity must be one of {', '.join(SENSITIVITIES)}")
        own = dict(self._wake_word_sensitivity or {})
        if sensitivity is None:
            own.pop(wake_id, None)
        else:
            own[wake_id] = sensitivity
        self._wake_word_sensitivity = own

    @property
    def wake_word_sensitivity(self) -> dict[str, str]:
        """The wake words given a sensitivity of their own, and theirs."""
        return dict(self._wake_word_sensitivity or {})

    def sensitivity_for(self, wake_id: str) -> str:
        """The sensitivity ``wake_id`` is verified at."""
        return (self._wake_word_sensitivity or {}).get(wake_id, self.sensitivity)

    @property
    @abstractmethod
    def wake_words(self) -> list[WakeWordInfo]:
        """The wake words this can verify. Empty: nothing is verified here."""

    def knows(self, wake_word: str) -> bool:
        """Whether this verifier has a model for this wake word.

        Home Assistant names it by the phrase said; the configuration names
        it by an id. Both spellings resolve to the same wake word.
        """
        return self.wake_word_id(wake_word) is not None

    def wake_word_id(self, phrase: str) -> str | None:
        """The id of the wake word a phrase names, None when it names none
        this verifier has a model for. The phrase may have more text around
        the wake word (``protocol.wake_word_matches``), as a satellite's
        "Internal - MWW - Okay Nabu" does."""
        return named_wake_word(phrase, [w.id for w in self.wake_words])

    async def start(self) -> None:
        """Load whatever has to be resident. Raises to refuse to run."""

    async def stop(self) -> None:
        """Release it again."""

    @abstractmethod
    async def verify(
        self, request: VerifyRequest, pcm: bytes, final: bool
    ) -> Verdict | MoreAudio:
        """Judge one window of 16 kHz 16-bit mono PCM.

        The detection sits ``request.wake_word_audio_ms`` into the window;
        anything after that is command audio Home Assistant was asked for.

        ``MoreAudio`` asks to be shown further into the run and offered the
        whole window again. ``final`` means none is coming, so a verdict
        must come back.
        """

    def attach_ctc(self, ctc: Any) -> None:
        """Parakeet's CTC head (``ctc_wake.CtcWake``), once it is loaded: a
        second opinion and a better boundary, for a verifier that uses
        them."""

    def judged_at(
        self, wake_id: str, detail: dict[str, Any], sensitivity: str
    ) -> bool | None:
        """Whether a verdict this verifier gave, from its ``detail``, would
        have been an acceptance at ``sensitivity`` -- without hearing the
        audio again. None when that cannot be told. The Debug page suggests a
        sensitivity from this (``wake_debug.suggest_sensitivity``)."""
        return None

    def describe(self) -> dict[str, Any]:
        """What this verifier is and how it is set up right now, kept with
        each recording in debug mode (``wake_debug.py``)."""
        return {"name": type(self).__name__}


class NoVerifier(Verifier):
    """The app with nothing installed to verify with.

    It reports no wake words rather than accepting everything, so that a
    missing model looks like a missing model instead of like a verifier that
    never refuses anything.
    """

    @property
    def wake_words(self) -> list[WakeWordInfo]:
        return []

    async def verify(
        self, request: VerifyRequest, pcm: bytes, final: bool
    ) -> Verdict | MoreAudio:
        return Verdict(accepted=True, reason="no_verifier")


SPLIT_NONE = "none"
SPLIT_KALDI = "kaldi"
SPLIT_PLACED = "placed"
SPLITS = (SPLIT_PLACED, SPLIT_KALDI, SPLIT_NONE)
"""Which boundary a verdict carries back as ``wake_word_audio_ms``: where
Home Assistant starts speech-to-text.

``placed`` (the default) is where Parakeet's CTC head finds the wake phrase
ending, looking 0.3 s past the detection, and never earlier than 20 ms after
Kaldi's end of it; Kaldi's end plus 20 ms until the CTC model is there.
``kaldi`` is where the Kaldi decode aligned the end of the wake phrase.
``none`` keeps the satellite's own number: the detection.

The detection lands where a short pause after the wake word ends, so a
command said straight after it loses its first word. Measured with
Parakeet's transducer starting cold at the cut, on the office-multicap
corpus's accepted wake words: at the detection, 77% of commands came out
starting with their first word, 16% without it and 7% with a stray word
before it; at Kaldi's end 77/11/12; placed, 81/12/7.
"""


def load_verifier(
    config_path: Path | None,
    train_dir: Path | None = None,
    split: str = SPLIT_PLACED,
    edits_dir: Path | None = None,
) -> Verifier:
    """The verifier this install can run.

    Kaldi is the only backend today, and it needs a config naming its models
    and the tools to decode with. Nothing here is fatal: an install without
    those runs as an app that verifies nothing, which is a running app Home
    Assistant can discover and ignore rather than a crash loop.
    """
    if config_path is None or not config_path.exists():
        _LOGGER.warning("No wake verifier config (%s): nothing will be verified", config_path)
        return NoVerifier()

    try:
        from .wake_kaldi import KaldiVerifier
    except ImportError as err:
        _LOGGER.warning("Kaldi verifier unavailable (%s): nothing will be verified", err)
        return NoVerifier()

    try:
        return KaldiVerifier(
            config_path, train_dir=train_dir, split=split, edits_dir=edits_dir
        )
    except Exception:  # pylint: disable=broad-except
        _LOGGER.exception("Cannot load %s: nothing will be verified", config_path)
        return NoVerifier()
