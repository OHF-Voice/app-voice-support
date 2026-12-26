"""Debug mode for wake word verification: the audio of every wake word the
app is asked about, accepted or refused, kept beside what the app made of it,
for someone to listen to, say whether the wake word was really there, and
take away as an archive.

Off until it is turned on, on the app's page (``ui/server.py``). Nothing here
is on the path a verdict takes: a run notes what happened as it goes
(``Recording``), and the audio is written once the run has answered, in the
background, so a slow disk costs nobody a wake word.

What is kept is the satellite's wake word audio -- up to ``KEEP_BEFORE_MS``
of it -- and ``KEEP_AFTER_MS`` past the detection: enough to hear whether the
detector fired early, and to hear whatever came straight after, but not the
command. At most ``LIMIT`` recordings are kept; past that, the oldest one
nobody has tagged makes room, and a tagged one only once every one is
tagged.

On disk, in ``<data>/wake_debug``: ``settings.json``, and in
``recordings/`` one WAV and one JSON file per wake word, the JSON being
exactly what the page is sent and what the archive lists.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
import secrets
import time
import wave
import zipfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any, Protocol

from .arbitration import Utterance, levels
from .protocol import (
    SAMPLE_CHANNELS,
    SAMPLE_RATE,
    SAMPLE_WIDTH,
    RunStart,
    WakeWordEnd,
    WakeWordRejected,
    bytes_to_ms,
    ms_to_bytes,
    normalize_wake_word,
)
from .verify import SENSITIVITIES, Verdict, Verifier

_LOGGER = logging.getLogger(__name__)

FOLDER = "wake_debug"
"""Under the data directory."""

LIMIT = 500
"""Recordings kept. About 4 s each at 32 kB/s, so some 60 MB at most."""

KEEP_BEFORE_MS = 5000
"""Wake word audio kept, back from the detection. Satellites send a second
or two; this only bounds a run that sends more."""

KEEP_AFTER_MS = 1000
"""Audio kept past the detection: the end of a wake word the detector fired
on early, and whatever was said after it."""

TAIL_WAIT_SECONDS = 3.0
"""How long to wait for the audio past the detection, which arrives in real
time behind an accepted wake word and not at all behind a refused one."""

HEARD_BY_WAIT_SECONDS = 5.0
"""How long to wait for Home Assistant to say what heard a wake word
(``home_assistant.py``) before keeping it without."""

STOP_WAIT_SECONDS = 5.0

TAGS = ("wake_word", "not_wake_word")
"""What a person says the recording holds. Untagged is None."""

ACCEPTED = "accepted"
REJECTED = "rejected"
UNANSWERED = "unanswered"
"""The run ended before the app said anything: Home Assistant, or the
satellite, gave up waiting."""

FORMAT = 1
"""Of the recordings' JSON and the archive's ``metadata.json``."""

_ID = re.compile(r"^\d{8}-\d{6}-\d{3}-[0-9a-f]{4}$")
"""When it was heard, to the millisecond, so that ids sort as the
recordings were made, and a little at random for two heard at once."""

Listener = Callable[[str, Any], None]

HeardBy = Callable[[str | None], Awaitable[dict[str, Any]]]
"""For a satellite: ``home_assistant_version``, ``server`` and
``satellite_device`` (``HomeAssistantInfo.heard_by``)."""

NOT_ASKED: dict[str, Any] = {
    "home_assistant_version": None,
    "server": None,
    "satellite_device": None,
}


class Audio(Protocol):
    """A run's audio, as the server buffers it (``server._Audio``)."""

    async def wait_for(self, num_bytes: int) -> bool: ...

    def data(self, start: int = 0, end: int | None = None) -> bytes: ...


@dataclass
class Recording:
    """One wake word the app was asked about, noted as the run goes."""

    id: str
    time: datetime
    start: RunStart
    verifier: dict[str, Any]
    began: float = field(default_factory=time.monotonic)
    clarity: float | None = None
    utterance: Utterance | None = None
    verdict: Verdict | None = None
    """The verifier's. None when it was never decoded: another satellite
    answered first, or the run ended before the decode did."""

    answer: WakeWordEnd | WakeWordRejected | None = None
    """What Home Assistant was told."""

    unchecked: str | None = None
    """Why it was accepted without being verified, such as
    ``unknown_wake_word``; None when it was verified."""

    answered_after: float | None = None

    wake_word_id: str | None = None
    """The id of the wake word the phrase names; None to go by the phrase."""

    app_version: str | None = None
    """This app's, when it heard it."""

    def heard(self, clarity: float | None, utterance: Utterance) -> None:
        self.clarity = clarity
        self.utterance = utterance

    def answered(self, event: WakeWordEnd | WakeWordRejected) -> None:
        if self.answer is None:
            self.answer = event
            self.answered_after = time.monotonic() - self.began

    @property
    def detection_ms(self) -> int:
        return self.start.wake_word_audio_ms

    def to_json(
        self, audio_start: int, pcm: bytes, heard_by: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """The recording as it is kept, sent to the page and archived.
        ``pcm`` is the WAV's audio, ``audio_start`` bytes into the run;
        ``heard_by`` what Home Assistant says heard it."""
        heard_by = heard_by or NOT_ASKED
        # How loud it is, measured as arbitration measures clarity. The page
        # plays every recording at about one loudness from this: a far
        # satellite's wake word can be 40 dB below a near one's.
        found = levels(pcm)
        answer = self.answer
        verdict = self.verdict
        if isinstance(answer, WakeWordEnd):
            outcome = ACCEPTED
            reason = self.unchecked if verdict is None else verdict.reason
            boundary = answer.wake_word_audio_ms
        elif isinstance(answer, WakeWordRejected):
            outcome, reason, boundary = REJECTED, answer.reason, None
        else:
            outcome, reason, boundary = UNANSWERED, None, None

        return _finite(
            {
                "id": self.id,
                "time": self.time.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
                "satellite_id": self.start.satellite_id,
                "wake_word": self.start.wake_word_phrase,
                "wake_word_id": self.wake_word_id
                or normalize_wake_word(self.start.wake_word_phrase or ""),
                "detection_ms": self.detection_ms,
                "silence_seconds": self.start.silence_seconds,
                "outcome": outcome,
                "reason": reason,
                "boundary_ms": boundary,
                "answer_ms": None
                if self.answered_after is None
                else round(self.answered_after * 1000),
                "verdict": None
                if verdict is None
                else {
                    "accepted": verdict.accepted,
                    "reason": verdict.reason,
                    "confusable": verdict.confusable,
                    "wake_word_audio_ms": verdict.wake_word_audio_ms,
                    "detail": verdict.detail,
                },
                "clarity_db": None if self.clarity is None else round(self.clarity, 1),
                "utterance": None if self.utterance is None else self.utterance.id,
                "satellites": None if self.utterance is None else self.utterance.summary(),
                "verifier": self.verifier,
                "app_version": self.app_version,
                "home_assistant_version": heard_by.get("home_assistant_version"),
                "server": heard_by.get("server"),
                "satellite_device": heard_by.get("satellite_device"),
                "audio": {
                    "start_ms": bytes_to_ms(audio_start),
                    "duration_ms": bytes_to_ms(len(pcm)),
                    "sample_rate": SAMPLE_RATE,
                    "bytes": len(pcm) + _WAV_HEADER_BYTES,
                    "level_db": None if found is None else round(found[0], 1),
                    "background_db": None if found is None else round(found[1], 1),
                },
                "tag": None,
                "tagged_at": None,
            }
        )


_WAV_HEADER_BYTES = 44


class WakeDebugError(Exception):
    """A request the page made that cannot be done; ``code`` says why."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class WakeDebug:
    """Debug mode: whether it is on, and the recordings it has kept.

    Everything that changes here changes on the event loop; the files are
    written off it, one change at a time.
    """

    def __init__(
        self,
        folder: Path,
        limit: int = LIMIT,
        about: Callable[[], dict[str, Any]] | None = None,
        config_files: list[Path] | None = None,
        app_version: str | None = None,
        heard_by: HeardBy | None = None,
    ) -> None:
        self.folder = Path(folder)
        self.limit = limit
        self._about = about or dict
        self._app_version = app_version
        self._heard_by = heard_by
        self._config_files = [Path(path) for path in config_files or []]
        self.enabled = False
        self._recordings: dict[str, dict[str, Any]] = {}
        self._listeners: list[Listener] = []
        self._saving: set[asyncio.Task[None]] = set()
        self._writing = asyncio.Lock()

    @property
    def _recordings_dir(self) -> Path:
        return self.folder / "recordings"

    def load(self) -> None:
        """What was kept before the app last stopped, and whether debug mode
        was on. Unreadable files are left where they are, and skipped."""
        settings = _read_json(self.folder / "settings.json")
        self.enabled = bool(settings.get("enabled", False)) if settings else False
        found: dict[str, dict[str, Any]] = {}
        if self._recordings_dir.is_dir():
            for path in sorted(self._recordings_dir.glob("*.json")):
                data = _read_json(path)
                if (
                    (data is None)
                    or (data.get("id") != path.stem)
                    or not path.with_suffix(".wav").is_file()
                ):
                    _LOGGER.warning("Skipping debug recording %s", path.name)
                    continue
                found[path.stem] = data
        self._recordings = found
        if self.enabled:
            _LOGGER.info(
                "Debug mode is on: keeping wake word audio (%d kept)", len(found)
            )

    async def stop(self) -> None:
        """Let recordings being written finish."""
        if self._saving:
            await asyncio.wait(set(self._saving), timeout=STOP_WAIT_SECONDS)

    # ------------------------------------------------------------------
    # What the page sees

    def state(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "limit": self.limit,
            "count": len(self._recordings),
            "bytes": sum(r["audio"]["bytes"] for r in self._recordings.values()),
        }

    def recordings(self, tagged_only: bool = False) -> list[dict[str, Any]]:
        """Newest first."""
        found = sorted(self._recordings.values(), key=lambda r: r["id"], reverse=True)
        return [r for r in found if r["tag"] is not None] if tagged_only else found

    def subscribe(self, listener: Listener) -> Callable[[], None]:
        """Call ``listener(event, data)`` on every change: ``state``,
        ``recording`` (new or retagged) and ``removed`` (their ids)."""
        self._listeners.append(listener)

        def unsubscribe() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return unsubscribe

    def audio_file(self, recording_id: str) -> Path | None:
        if (not _ID.match(recording_id)) or (recording_id not in self._recordings):
            return None
        return self._recordings_dir / f"{recording_id}.wav"

    # ------------------------------------------------------------------
    # What the page changes

    async def set_enabled(self, enabled: bool) -> dict[str, Any]:
        async with self._writing:
            await asyncio.to_thread(
                _write_json, self.folder / "settings.json", {"enabled": enabled}
            )
            if enabled != self.enabled:
                _LOGGER.info(
                    "Debug mode %s",
                    "on: keeping wake word audio" if enabled else "off",
                )
            self.enabled = enabled
        state = self.state()
        self._emit("state", state)
        return state

    async def tag(self, recording_ids: list[str], tag: str | None) -> list[dict[str, Any]]:
        """Tag every one of ``recording_ids``, or none if any is unknown: the
        page tags a wake word heard by several satellites all at once."""
        if (tag is not None) and (tag not in TAGS):
            raise WakeDebugError("invalid_tag", f"tag must be one of {TAGS} or null")
        tagged_at = (
            None
            if tag is None
            else datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
        )
        async with self._writing:
            unknown = [i for i in recording_ids if i not in self._recordings]
            if unknown:
                raise WakeDebugError("not_found", ", ".join(unknown))
            updated = [
                {**self._recordings[i], "tag": tag, "tagged_at": tagged_at}
                for i in dict.fromkeys(recording_ids)
            ]
            await asyncio.to_thread(self._write_tags, updated)
            for recording in updated:
                self._recordings[recording["id"]] = recording
        for recording in updated:
            self._emit("recording", recording)
        return updated

    def _write_tags(self, recordings: list[dict[str, Any]]) -> None:
        for recording in recordings:
            _write_json(self._recordings_dir / f"{recording['id']}.json", recording)

    async def delete(self, recording_ids: list[str]) -> list[str]:
        async with self._writing:
            removed = [i for i in recording_ids if i in self._recordings]
            await self._remove(removed)
        self._emit("state", self.state())
        return removed

    async def clear(self) -> list[str]:
        async with self._writing:
            removed = list(self._recordings)
            await self._remove(removed)
        self._emit("state", self.state())
        return removed

    # ------------------------------------------------------------------
    # What the runs do

    def begin(self, start: RunStart, verifier: Verifier) -> Recording | None:
        """A recording for a run about to be verified; None when debug mode
        is off."""
        if not self.enabled:
            return None
        now = datetime.now(UTC)
        wake_word_id = verifier.wake_word_id(start.wake_word_phrase or "")
        described = verifier.describe()
        if wake_word_id is not None and "sensitivity" in described:
            # The one this wake word is checked at: its own, or the app's.
            described["sensitivity"] = verifier.sensitivity_for(wake_word_id)
        return Recording(
            id=f"{now:%Y%m%d-%H%M%S}-{now.microsecond // 1000:03d}-{secrets.token_hex(2)}",
            time=now,
            start=start,
            verifier=described,
            wake_word_id=wake_word_id,
            app_version=self._app_version,
        )

    def keep(self, recording: Recording, audio: Audio) -> None:
        """Write the recording down once its audio is in. Returns at once:
        the run that calls this may be over, or ending."""
        task = asyncio.ensure_future(self._save(recording, audio))
        self._saving.add(task)
        task.add_done_callback(self._saving.discard)
        task.add_done_callback(_report)

    async def _save(self, recording: Recording, audio: Audio) -> None:
        detection = ms_to_bytes(recording.detection_ms)
        start = max(0, detection - ms_to_bytes(KEEP_BEFORE_MS))
        end = detection + ms_to_bytes(KEEP_AFTER_MS)
        try:
            async with asyncio.timeout(TAIL_WAIT_SECONDS):
                await audio.wait_for(end)
        except TimeoutError:
            pass
        pcm = audio.data(start, end)
        if not pcm:
            _LOGGER.debug("Not kept %s: the run sent no audio", recording.id)
            return

        heard_by = await self._ask_heard_by(recording)
        data = await asyncio.to_thread(recording.to_json, start, pcm, heard_by)
        async with self._writing:
            await asyncio.to_thread(self._write_recording, data, pcm)
            self._recordings[recording.id] = data
            self._emit("recording", data)
            await self._trim()
        _LOGGER.debug(
            "Kept %s: %s %s (%s)",
            recording.id,
            data["wake_word"],
            data["outcome"],
            data["reason"],
        )
        self._emit("state", self.state())

    async def _ask_heard_by(self, recording: Recording) -> dict[str, Any]:
        """What Home Assistant says heard it; nulls when it says nothing in
        time, or the app cannot ask."""
        if self._heard_by is None:
            return NOT_ASKED
        try:
            async with asyncio.timeout(HEARD_BY_WAIT_SECONDS):
                return await self._heard_by(recording.start.satellite_id)
        except Exception as err:  # pylint: disable=broad-except
            _LOGGER.debug("Not asked what heard %s: %r", recording.id, err)
            return NOT_ASKED

    def _write_recording(self, data: dict[str, Any], pcm: bytes) -> None:
        self._recordings_dir.mkdir(parents=True, exist_ok=True)
        wav_path = self._recordings_dir / f"{data['id']}.wav"
        partial = wav_path.with_suffix(".wav.partial")
        with wave.open(str(partial), "wb") as wav_file:
            wav_file.setnchannels(SAMPLE_CHANNELS)
            wav_file.setsampwidth(SAMPLE_WIDTH)
            wav_file.setframerate(SAMPLE_RATE)
            wav_file.writeframes(pcm)
        os.replace(partial, wav_path)
        _write_json(self._recordings_dir / f"{data['id']}.json", data)

    async def _trim(self) -> None:
        """Make room: the oldest untagged first, then the oldest tagged."""
        excess = len(self._recordings) - self.limit
        if excess <= 0:
            return
        oldest = sorted(
            self._recordings.values(), key=lambda r: (r["tag"] is not None, r["id"])
        )
        await self._remove([r["id"] for r in oldest[:excess]])

    async def _remove(self, recording_ids: list[str]) -> None:
        """Called holding ``_writing``. The caller says what the state is
        now."""
        if not recording_ids:
            return
        for recording_id in recording_ids:
            self._recordings.pop(recording_id, None)
        await asyncio.to_thread(self._unlink, recording_ids)
        self._emit("removed", recording_ids)

    def _unlink(self, recording_ids: list[str]) -> None:
        for recording_id in recording_ids:
            for suffix in (".json", ".wav"):
                (self._recordings_dir / f"{recording_id}{suffix}").unlink(missing_ok=True)

    def _emit(self, event: str, data: Any) -> None:
        for listener in list(self._listeners):
            try:
                listener(event, data)
            except Exception:  # pylint: disable=broad-except
                _LOGGER.exception("Debug mode listener failed")

    # ------------------------------------------------------------------
    # The archive

    def archive_name(self) -> str:
        return f"voice-support-wake-words-{datetime.now(UTC):%Y%m%d-%H%M%S}"

    def write_archive(
        self, sink: IO[bytes], recordings: list[dict[str, Any]], name: str
    ) -> int:
        """A zip of ``recordings`` -- their audio, what the app made of each
        and how they were tagged -- with the app's verifier settings beside
        them, into ``sink``, which need not be seekable. Blocking: run it in
        a thread. Returns how many recordings went in; one deleted while it
        was being written is left out."""
        written: list[dict[str, Any]] = []
        with zipfile.ZipFile(sink, "w") as archive:
            for recording in sorted(recordings, key=lambda r: r["id"]):
                path = self._recordings_dir / f"{recording['id']}.wav"
                arcname = f"audio/{recording['id']}.wav"
                try:
                    # Stored: deflate saves next to nothing on audio.
                    archive.write(path, f"{name}/{arcname}")
                except FileNotFoundError:
                    continue
                written.append(
                    {**recording, "audio": {**recording["audio"], "file": arcname}}
                )

            for config in self._config_files:
                if config.is_file():
                    archive.write(
                        config, f"{name}/{config.name}", compress_type=zipfile.ZIP_DEFLATED
                    )
            metadata = {
                "format": FORMAT,
                "exported": datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
                "app": _finite(self._about()),
                "recordings": written,
            }
            archive.writestr(
                f"{name}/metadata.json",
                json.dumps(metadata, indent=2, default=str),
                compress_type=zipfile.ZIP_DEFLATED,
            )
            archive.writestr(
                f"{name}/README.md",
                ARCHIVE_README,
                compress_type=zipfile.ZIP_DEFLATED,
            )
        return len(written)


ARCHIVE_README = """\
# Wake words kept by Voice Support

Every wake word a satellite asked Voice Support to verify while its debug
mode was on: the audio, what the app made of it, and whether the person who
listened to it says the wake word was really there.

- `audio/<id>.wav` -- 16 kHz, 16-bit, mono. From up to 5 s before the
  satellite's detector fired to 1 s after it.
- `metadata.json` -- `app` is the app's version and verifier settings when
  this was exported; `recordings` has one entry per WAV.
- `wake.yaml`, when there -- the verifier's configuration, and
  `wake_words.json`, when there -- the changes made to its wake words on
  the Settings page: confusables, pronunciations, and the second opinion's
  spellings and rivals.

Each recording:

- `time` -- when it was heard (UTC); `satellite_id`, `wake_word`.
- `detection_ms` -- where the satellite's detector fired, in ms from the
  start of the run. The WAV starts `audio.start_ms` into the run, so the
  detection is `detection_ms - audio.start_ms` into the WAV. Every other
  time below is from the start of the run too.
- `outcome` -- what Home Assistant was told: `accepted`, `rejected`, or
  `unanswered` when the run ended before the app said anything.
- `reason` -- why it was rejected: the verifier's `prefix`, `last` or
  `confusable`, or `answered_elsewhere` / `refused_elsewhere` when another
  satellite heard the same wake word better. For an accepted one, set when
  it was accepted for a reason of its own, such as `overturned_last` (the
  second opinion overturned a refusal), `timeout`, or `unknown_wake_word`
  (the app has no verifier for it, so it was let through unchecked).
- `boundary_ms` -- where Home Assistant was told the wake word ends.
- `answer_ms` -- how long the app took to answer.
- `verdict` -- the verifier's own verdict, or null when it never decoded
  this run. `detail` has its scores: `lr_prefix`, `lr_last`,
  `confusable_margin` and `confusable_words` from Kaldi, `split_ms` where
  Kaldi aligned the end of the wake word, `placed_ms` where Parakeet placed
  it, and `second_opinion` when Parakeet was asked.
- `audio.level_db` and `audio.background_db` -- how loud the WAV's loudest
  stretch and its quietest are, in dB of full scale (the 90th and 10th
  percentiles of its 20 ms frames). The page plays each recording at about
  one loudness from `level_db`; the WAVs are as the satellite sent them.
- `clarity_db` -- how far the wake word stood above the background;
  `satellites` -- every satellite that heard the same wake word, and what
  became of each. `utterance` is the same for every recording of one wake
  word heard by several satellites, null when it was never compared.
- `app_version` -- this app's version when it heard it.
- `home_assistant_version`, and `server`: the machine the app and Home
  Assistant run on -- `machine` (the board or image, such as `green`,
  `raspberrypi5-64` or `generic-x86-64`), `arch` and `operating_system`.
- `satellite_device` -- the satellite as Home Assistant's device registry
  has it: `manufacturer`, `model`, `model_id`, `sw_version` (its firmware)
  and `hw_version`, each null when the registry has none.
- Those three are null when the app could not ask Home Assistant: outside
  an app the Supervisor installed, or kept by an older version, which had no
  `app_version` either.
- `tag` -- `wake_word` or `not_wake_word` as tagged by a person, or null.
"""


SUGGEST_MIN_EACH = 5
"""Tagged wake words, and tagged recordings that were not, that a
sensitivity is suggested from at the least: a household that tagged only
its misses would otherwise be sent to fewer misses whatever it costs."""

SUGGEST_MIN_GAIN = 2
"""How many more of the tagged recordings a sensitivity must get right than
the one in use before it is suggested. One is a coin toss."""


def suggest_sensitivity(
    recordings: list[dict[str, Any]], verifier: Verifier
) -> list[dict[str, Any]]:
    """For every wake word the tagged recordings are of: what the verifier
    would have made of them at each sensitivity, judged again from the
    scores kept with each verdict (``Verifier.judged_at``), and the
    sensitivity to use, if another gets clearly more of them right.

    A wake word several satellites heard counts once, as Home Assistant
    heard it: accepted when any of them would have been. A recording whose
    verdict kept too little to judge again -- one from an older version, or
    never decoded because another satellite answered -- is left out and
    counted in ``skipped``."""
    names = {info.id: info.phrase or info.id for info in verifier.wake_words}
    heard: dict[str, dict[str, dict[str, Any]]] = {}
    for recording in recordings:
        wake_id = recording.get("wake_word_id")
        tag = recording.get("tag")
        if tag not in TAGS or wake_id not in names:
            continue
        key = recording.get("utterance") or recording["id"]
        found = heard.setdefault(wake_id, {}).setdefault(
            key, {"tag": tag, "judged": None}
        )
        verdict = recording.get("verdict") or {}
        detail = verdict.get("detail")
        if not isinstance(detail, dict):
            continue
        judged = {s: verifier.judged_at(wake_id, detail, s) for s in SENSITIVITIES}
        if any(accepted is None for accepted in judged.values()):
            continue
        if found["judged"] is None:
            found["judged"] = judged
        else:
            found["judged"] = {s: found["judged"][s] or judged[s] for s in SENSITIVITIES}

    report = []
    for wake_id, utterances in sorted(heard.items()):
        checked = [u for u in utterances.values() if u["judged"] is not None]
        steps = {}
        for sensitivity in SENSITIVITIES:
            false_wakes = sum(
                1 for u in checked if u["tag"] == "not_wake_word" and u["judged"][sensitivity]
            )
            missed = sum(
                1 for u in checked if u["tag"] == "wake_word" and not u["judged"][sensitivity]
            )
            steps[sensitivity] = {
                "right": len(checked) - false_wakes - missed,
                "false_wakes": false_wakes,
                "missed": missed,
            }
        wake_words = sum(1 for u in checked if u["tag"] == "wake_word")
        current = verifier.sensitivity_for(wake_id)
        report.append(
            {
                "wake_word_id": wake_id,
                "phrase": names[wake_id],
                "tagged": len(utterances),
                "checked": len(checked),
                "skipped": len(utterances) - len(checked),
                "wake_words": wake_words,
                "not_wake_words": len(checked) - wake_words,
                "current": current,
                "steps": steps,
                "suggested": _suggested(steps, current, wake_words, len(checked) - wake_words),
                "min_each": SUGGEST_MIN_EACH,
            }
        )
    return report


def _suggested(
    steps: dict[str, dict[str, int]], current: str, wake_words: int, not_wake_words: int
) -> str | None:
    """The sensitivity that gets the most right, if that is clearly more
    than the one in use; between two that tie, the nearer the one in use,
    then the one with fewer false wakes."""
    if min(wake_words, not_wake_words) < SUGGEST_MIN_EACH:
        return None
    order = list(SENSITIVITIES)
    best = min(
        order,
        key=lambda s: (
            -steps[s]["right"],
            abs(order.index(s) - order.index(current)),
            steps[s]["false_wakes"],
        ),
    )
    if steps[best]["right"] - steps[current]["right"] < SUGGEST_MIN_GAIN:
        return None
    return best


def _report(task: asyncio.Task[None]) -> None:
    if not task.cancelled() and (error := task.exception()) is not None:
        _LOGGER.error("Could not keep a debug recording", exc_info=error)


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _write_json(path: Path, data: dict[str, Any]) -> None:
    """Whole or not at all: a crash halfway leaves the old file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(path.suffix + ".partial")
    partial.write_text(json.dumps(data, default=str), encoding="utf-8")
    os.replace(partial, path)


def _finite(value: Any) -> Any:
    """``value`` with NaN and infinities as None: JSON has neither, and a
    browser will not parse Python's spelling of them."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {key: _finite(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_finite(item) for item in value]
    return value

