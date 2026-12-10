"""Wake words people reported the verifier got wrong, replayed through it.

None of the audio is in git: it is people's voices, and this repository is
public. It goes in ``var/wake-audio/`` (``WAKE_AUDIO_DIR`` to look
elsewhere), by wake word and by what it really is::

    var/wake-audio/
      okay-nabu/           any spelling of a wake word the verifier has
        positives/*.wav    the wake word: must be accepted
        negatives/*.wav    not the wake word: must be rejected

The WAVs are 16 kHz, 16-bit, mono, as the debug page keeps them. The
verifier judges the 1.4 s before the satellite's detection (and peeks past
it), so where the detection is matters: moving it 100-700 ms turns some
rejected near misses into accepted ones. It is 1500 ms into the WAV unless
said otherwise, which is where it is in every recording the debug page
keeps: Home Assistant hands the app 1.5 s of audio before an ESPHome
satellite's detection, and the page keeps the run from its start. For a WAV
made some other way, trim it to the same shape, the phrase ending about
1.3 s in, or put a ``<name>.json`` beside it: ``{"detection_ms": 2300}``,
or the debug page's own JSON for that recording, whose ``outcome`` is then
shown beside the verdict.

A table of every clip's verdict is printed at the end of the run
(``conftest.py``).

The verifier is the app's own, set up as the app sets it up: ``wake.yaml``,
its graphs in ``var/wake-train``, and Parakeet's second opinion from
``var/models``, at the balanced sensitivity unless ``WAKE_AUDIO_SENSITIVITY``
names another (``verify.SENSITIVITIES``). Each clip is fed to it as a run's
audio would arrive: up to the detection, then further whenever it asks.
Without Kaldi staged (``script/stage_build``) or Parakeet downloaded, these
are skipped.
"""

import asyncio
import json
import os
import sys
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

APP_DIR = Path(__file__).parent.parent
sys.path.insert(0, str(APP_DIR))

from voice.downloads import FILES, MODEL  # noqa: E402
from voice.protocol import (  # noqa: E402
    SAMPLE_CHANNELS,
    SAMPLE_RATE,
    SAMPLE_WIDTH,
    bytes_to_ms,
    ms_to_bytes,
)
from voice.verify import (  # noqa: E402
    BALANCED,
    MoreAudio,
    Verdict,
    Verifier,
    VerifyRequest,
    load_verifier,
)

pytestmark = pytest.mark.audio

CLIPS_DIR = Path(os.environ.get("WAKE_AUDIO_DIR") or APP_DIR / "var" / "wake-audio")
WAKE_CONFIG = APP_DIR / "wake.yaml"
TRAIN_DIR = APP_DIR / "var" / "wake-train"
PARAKEET_DIR = APP_DIR / "var" / "models" / MODEL
SENSITIVITY = os.environ.get("WAKE_AUDIO_SENSITIVITY") or BALANCED

POSITIVES = "positives"
NEGATIVES = "negatives"
DETECTION_MS = 1500
"""Where the detection is in a WAV the debug page kept."""


@dataclass(frozen=True)
class Clip:
    id: str
    """``<wake word>/<positives|negatives>/<name>``, as the test is named."""

    wav: Path
    wake_word: str = ""
    positive: bool = False
    detection_ms: int = DETECTION_MS
    """Into the WAV; past its end means its end."""

    was: str | None = None
    """What the app made of it when it was recorded, from the debug page's
    JSON beside it."""

    problem: str | None = None
    """Why it cannot be judged where it is."""


def _was(record: dict[str, Any]) -> str | None:
    outcome = record.get("outcome")
    if outcome and record.get("reason"):
        outcome += f" ({record['reason']})"
    return outcome


def _clip(root: Path, wav: Path) -> Clip:
    parts = wav.relative_to(root).parts
    clip_id = "/".join((*parts[:-1], wav.stem))
    if len(parts) != 3 or parts[1] not in (POSITIVES, NEGATIVES):
        return Clip(
            clip_id,
            wav,
            problem=f"put it in <wake word>/{POSITIVES}/ or <wake word>/{NEGATIVES}/",
        )

    detection_ms, was = DETECTION_MS, None
    sidecar = wav.with_suffix(".json")
    if sidecar.is_file():
        try:
            record = json.loads(sidecar.read_text(encoding="utf-8"))
            start_ms = (record.get("audio") or {}).get("start_ms") or 0
            detection_ms = int(record["detection_ms"]) - int(start_ms)
            was = _was(record)
        except (OSError, KeyError, TypeError, ValueError) as err:
            return Clip(clip_id, wav, problem=f"{sidecar.name}: {type(err).__name__}: {err}")
    return Clip(
        clip_id,
        wav,
        wake_word=parts[0],
        positive=parts[1] == POSITIVES,
        detection_ms=detection_ms,
        was=was,
    )


def _clips(root: Path) -> list[Clip]:
    if not root.is_dir():
        return []
    return [_clip(root, wav) for wav in sorted(root.rglob("*.wav"))]


def _pcm(path: Path) -> bytes:
    try:
        with wave.open(str(path), "rb") as wav:
            shape = (wav.getframerate(), wav.getsampwidth(), wav.getnchannels())
            pcm = wav.readframes(wav.getnframes())
    except (wave.Error, EOFError) as err:
        pytest.fail(f"{path}: not a WAV the verifier can read ({err})")
    if shape != (SAMPLE_RATE, SAMPLE_WIDTH, SAMPLE_CHANNELS):
        pytest.fail(
            f"{path} is {shape[0]} Hz, {8 * shape[1]}-bit, {shape[2]} channel(s); "
            "the verifier takes 16 kHz, 16-bit mono: sox in.wav -r 16000 -b 16 -c 1 out.wav"
        )
    return pcm


async def _replay(verifier: Verifier, clip: Clip, pcm: bytes) -> Verdict:
    """As ``server.py``'s ``_judge`` runs the verifier, with the run's audio
    there as soon as it is asked for, and no time limit."""
    detection_ms = min(clip.detection_ms, bytes_to_ms(len(pcm)))
    request = VerifyRequest(
        wake_word_phrase=clip.wake_word,
        satellite_id="wake-audio",
        wake_word_audio_ms=detection_ms,
    )
    wanted = ms_to_bytes(detection_ms)
    while True:
        final = wanted >= len(pcm)
        answer = await verifier.verify(request, pcm[:wanted], final)
        if isinstance(answer, Verdict):
            return answer
        if final:
            return Verdict(accepted=True, reason="no_more_audio")
        assert isinstance(answer, MoreAudio)
        wanted += ms_to_bytes(answer.ms)


def _describe(verdict: Verdict) -> str:
    said = "accepted" if verdict.accepted else "rejected"
    reason = verdict.reason
    if reason is not None and verdict.confusable:
        reason = f"{reason}: '{verdict.confusable}'"
    return said if reason is None else f"{said} ({reason})"


def _scores(verdict: Verdict) -> str:
    detail = verdict.detail or {}
    parts = [
        f"{name} {detail[key]:.2f}"
        for name, key in (("prefix", "lr_prefix"), ("last", "lr_last"))
        if isinstance(detail.get(key), (int, float))
    ]
    if isinstance(detail.get("confusable_margin"), (int, float)):
        rival = f"rival {detail['confusable_margin']:.3f}"
        if detail.get("confusable_words"):
            rival += f" '{detail['confusable_words']}'"
        parts.append(rival)
    return ", ".join(parts)


CLIPS = _clips(CLIPS_DIR)
if not CLIPS:
    pytest.skip(f"no wake word audio in {CLIPS_DIR}", allow_module_level=True)


@pytest.fixture(scope="module")
def judge():
    """Judges a clip with the app's verifier, started once for all of them."""
    missing = [f.name for f in FILES if not (PARAKEET_DIR / f.name).is_file()]
    if missing:
        pytest.skip(
            f"Parakeet is not in {PARAKEET_DIR} (missing {', '.join(missing)}); "
            "README.md, 'Wake words people reported', says how to get it"
        )
    try:
        from voice.ctc_wake import CtcWake
    except ImportError as err:
        pytest.skip(f"Parakeet cannot run here: {err}")

    with asyncio.Runner() as runner:
        verifier = load_verifier(WAKE_CONFIG, TRAIN_DIR)
        verifier.set_sensitivity(SENSITIVITY)
        try:
            runner.run(verifier.start())
        except Exception as err:  # pylint: disable=broad-except
            runner.run(verifier.stop())
            pytest.skip(f"the verifier did not start ({err}); is local/ staged? script/stage_build")
        try:
            if not verifier.wake_words:
                pytest.skip("the verifier has no wake words; is local/ staged? script/stage_build")
            verifier.attach_ctc(
                CtcWake.load(PARAKEET_DIR, [w.id for w in verifier.wake_words])
            )
            yield verifier, lambda clip, pcm: runner.run(_replay(verifier, clip, pcm))
        finally:
            runner.run(verifier.stop())


@pytest.mark.parametrize("clip", CLIPS, ids=[clip.id for clip in CLIPS])
def test_verdict(clip: Clip, judge, record_property) -> None:
    if clip.problem is not None:
        pytest.fail(clip.problem)
    verifier, run = judge
    if not verifier.knows(clip.wake_word):
        pytest.fail(
            f"no verifier for {clip.wake_word!r}; there is one for "
            + ", ".join(w.id for w in verifier.wake_words)
        )
    verdict = run(clip, _pcm(clip.wav))

    right = verdict.accepted == clip.positive
    record_property(
        "wake_audio",
        {
            "result": "ok" if right else "MISSED" if clip.positive else "FALSE WAKE",
            "clip": clip.id,
            "now": _describe(verdict),
            "scores": _scores(verdict),
            "was": clip.was or "",
        },
    )
    assert right, (
        f"{_describe(verdict)} [{_scores(verdict)}]"
        + (f"; was {clip.was}" if clip.was else "")
    )
