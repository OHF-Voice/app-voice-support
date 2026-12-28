"""One run over the websocket, including the ways it is allowed to go wrong."""

import asyncio
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np
import pytest
from aiohttp import ClientSession
from aiohttp.test_utils import TestServer

sys.path.insert(0, str(Path(__file__).parent.parent))

from voice import priority, timing, vad  # noqa: E402
from voice import server as run_server  # noqa: E402
from voice.kaldi.config import ServiceConfig  # noqa: E402
from voice.kaldi.verify import VerifyResult  # noqa: E402
from voice.protocol import (  # noqa: E402
    API_VERSION,
    RunStart,
    WakeWordInfo,
    ms_to_bytes,
    named_wake_word,
    normalize_wake_word,
    wake_word_matches,
)
from voice.server import build_app  # noqa: E402
from voice.verify import MoreAudio, Verdict, Verifier  # noqa: E402
from voice.wake_kaldi import KaldiVerifier  # noqa: E402

WAKE_MS = 1000
"""How much of every run below the satellite calls the wake word."""


def pcm(ms: int) -> bytes:
    return b"\x00\x00" * (ms_to_bytes(ms) // 2)


class FakeVerifier(Verifier):
    """Answers with whatever the test told it to, and records what it saw."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.seen = []

    @property
    def wake_words(self):
        return [WakeWordInfo(id="okay_nabu", phrase="okay nabu")]

    async def verify(self, request, pcm_data, final):
        self.seen.append((request, len(pcm_data), final))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


class ScriptedDetector(vad.Detector):
    """Hears what the test wrote down: 10 ms a chunk, one probability each,
    the last repeating. Silero on synthetic audio would be an experiment."""

    chunk_bytes = 160 * 2

    def __init__(self, probabilities):
        self._probabilities = list(probabilities) or [0.0]
        self.chunks = 0

    def __call__(self, chunk):
        index = min(self.chunks, len(self._probabilities) - 1)
        self.chunks += 1
        return self._probabilities[index]


def hears(monkeypatch, probabilities):
    """Make the endpointer hear this, whatever the audio actually is."""
    monkeypatch.setattr(
        vad, "make_detector", lambda gain=1.0: ScriptedDetector(probabilities)
    )


def run(coro):
    return asyncio.run(coro)


async def _run(
    verifier,
    start=None,
    command_ms=0,
    chunk_ms=100,
    pause=0.0,
    pause_seconds=None,
    chunk_gap=0.0,
):
    """One whole run, returning every event the app sent. The app closes, not
    the client, which is how a test knows the run is over. ``chunk_gap``
    spaces the command's chunks out, as a satellite streaming live does."""
    if start is None:
        start = RunStart(wake_word_phrase="okay nabu", wake_word_audio_ms=WAKE_MS)

    server = TestServer(
        build_app(verifier, "Voice", "0.1.0", pause_seconds=pause_seconds)
    )
    await server.start_server()
    try:
        async with ClientSession() as session:
            async with session.ws_connect(server.make_url("/run")) as websocket:
                await websocket.send_json(start.to_json())
                await websocket.send_bytes(pcm(start.wake_word_audio_ms))
                if pause:
                    # Let the app get as far as it can on the wake word alone
                    await asyncio.sleep(pause)
                for _ in range(command_ms // chunk_ms):
                    await websocket.send_bytes(pcm(chunk_ms))
                    if chunk_gap:
                        await asyncio.sleep(chunk_gap)
                await websocket.send_json({"type": "audio-end"})

                return [
                    json.loads(message.data)
                    async for message in websocket
                    if message.type.name == "TEXT"
                ]
    finally:
        await server.close()


async def _info(verifier, prepared_catalog=None):
    server = TestServer(
        build_app(verifier, "Voice", "0.1.0", prepared_catalog=prepared_catalog)
    )
    await server.start_server()
    try:
        async with ClientSession() as session:
            async with session.get(server.make_url("/info")) as response:
                return await response.json()
    finally:
        await server.close()


# ----------------------------------------------------------------------
# What the app says it can do


def test_info():
    info = run(_info(FakeVerifier([])))
    assert info["api_version"] == API_VERSION
    assert info["wake_words"] == [{"id": "okay_nabu", "phrase": "okay nabu"}]
    # Home Assistant is told the ceiling rather than discovering it as silence
    assert info["max_run_ms"] > 0


def test_catalog_info_only_confirms_advertised_loaded_packages():
    verifier = FakeVerifier([])
    assert "prepared_bundle_digests" not in run(_info(verifier))
    unprepared = run(_info(verifier, dict))
    assert unprepared["prepared_catalog"] is True
    assert unprepared["prepared_bundle_digests"] == {}
    digests = {"okay_nabu": "a" * 64, "failed_decoder": "b" * 64}
    prepared = run(_info(verifier, digests.copy))
    assert prepared["prepared_bundle_digests"] == {"okay_nabu": "a" * 64}


# ----------------------------------------------------------------------
# The wake word


def test_accepted_carries_the_split():
    verifier = FakeVerifier([Verdict(accepted=True, wake_word_audio_ms=940)])
    events = run(_run(verifier, start=RunStart(wake_word_phrase="okay nabu", wake_word_audio_ms=WAKE_MS)))

    assert events == [
        {
            "type": "wake-word-end",
            "wake_word_output": {
                "wake_word_phrase": "okay nabu",
                "wake_word_audio_ms": 940,
            },
        }
    ]


def test_accepting_without_a_split_keeps_the_satellite_s():
    verifier = FakeVerifier([Verdict(accepted=True)])
    events = run(_run(verifier))

    assert events[0]["wake_word_output"]["wake_word_audio_ms"] == WAKE_MS


def test_rejected_keeps_its_reason_and_ends_the_run():
    verifier = FakeVerifier([Verdict(accepted=False, reason="last")])
    events = run(_run(verifier, command_ms=500))

    assert events == [
        {
            "type": "wake-word-rejected",
            "wake_word_output": {"wake_word_phrase": "okay nabu", "reason": "last"},
        }
    ]


def test_a_confusable_rejection_names_what_was_heard(caplog):
    verifier = FakeVerifier([Verdict(accepted=False, reason="confusable", confusable="naruto")])
    with caplog.at_level("INFO", logger="voice.server"):
        events = run(_run(verifier))

    assert events[0]["wake_word_output"]["reason"] == "confusable"
    assert "okay nabu: rejected (confusable: 'naruto')" in caplog.text


def test_an_acceptance_says_where_the_command_begins(caplog):
    verifier = FakeVerifier([Verdict(accepted=True, wake_word_audio_ms=940)])
    with caplog.at_level("INFO", logger="voice.server"):
        run(_run(verifier))

    assert f"; command from 940 ms (detection {WAKE_MS} ms)" in caplog.text


def test_an_overturned_refusal_says_where_each_end_was(caplog):
    """Where Kaldi and Parakeet put the end of the phrase, beside where
    speech-to-text was told to start: a command that begins with the wake
    word's tail can be told from the log."""
    verifier = FakeVerifier(
        [
            Verdict(
                accepted=True,
                reason="overturned_last",
                wake_word_audio_ms=700,
                detail={"split_ms": 450, "placed_ms": 500, "placed_as": "okay nabu"},
            )
        ]
    )
    with caplog.at_level("INFO", logger="voice.server"):
        run(_run(verifier))

    assert (
        "okay nabu: accepted (overturned_last)" in caplog.text
        and f"; command from 700 ms (detection {WAKE_MS} ms, Kaldi's end 450 ms, "
        "placed 500 ms as 'okay nabu')" in caplog.text
    )


async def test_overlapping_verifications_identify_each_satellite(caplog):
    """Two wake words at once, so neither waits on the other for its turn:
    the decoder is what they wait for."""
    lock = asyncio.Lock()
    first_started = asyncio.Event()
    second_started = asyncio.Event()

    class WaitingVerifier(FakeVerifier):
        @property
        def wake_words(self):
            return [
                WakeWordInfo(id="okay_nabu", phrase="okay nabu"),
                WakeWordInfo(id="hey_jarvis", phrase="hey jarvis"),
            ]

        async def verify(self, request, pcm_data, final):
            if request.satellite_id == "storm":
                second_started.set()
            async with timing.timed_lock(lock, "test decoder"):
                if request.satellite_id == "living_room":
                    first_started.set()
                    await asyncio.Event().wait()
                return Verdict(accepted=True)

    async def start(ws, satellite, phrase):
        request = RunStart(
            satellite_id=satellite, wake_word_phrase=phrase, wake_word_audio_ms=WAKE_MS
        )
        await ws.send_json(request.to_json())
        await ws.send_bytes(pcm(WAKE_MS))

    caplog.set_level("DEBUG", logger="voice")
    app = build_app(WaitingVerifier([]), "Voice", "0.1.0")
    async with TestServer(app) as server, ClientSession() as session:
        async with session.ws_connect(server.make_url("/run")) as first:
            await start(first, "living_room", "okay nabu")
            await asyncio.wait_for(first_started.wait(), 2)
            async with session.ws_connect(server.make_url("/run")) as second:
                await start(second, "storm", "hey jarvis")
                await asyncio.wait_for(second_started.wait(), 2)
                await first.close()
                assert (await second.receive_json(timeout=2))["type"] == "wake-word-end"

    assert "living_room: okay nabu: run ended before verdict" in caplog.text
    assert "storm: hey jarvis: accepted" in caplog.text
    assert "storm: waiting for test decoder" in caplog.text
    assert "storm: test decoder" in caplog.text
    assert "living_room: test decoder interrupted" in caplog.text
    assert "living_room: waiting for wake word audio" in caplog.text


def test_more_audio_is_waited_for_rather_than_asked_for():
    """The verifier hears further into the run without asking for it."""
    verifier = FakeVerifier([MoreAudio(ms=300), Verdict(accepted=True)])
    events = run(_run(verifier, command_ms=500, pause=0.05))

    assert events[0]["type"] == "wake-word-end"
    first, second = verifier.seen
    assert first[1] == ms_to_bytes(WAKE_MS)
    assert second[1] >= first[1] + ms_to_bytes(300)
    # It was never told the run was over: the audio it wanted arrived
    assert [seen[2] for seen in verifier.seen] == [False, False]


def test_asking_for_audio_that_is_not_coming_accepts():
    verifier = FakeVerifier([MoreAudio(ms=300)])
    events = run(_run(verifier))

    assert events[0]["type"] == "wake-word-end"
    assert verifier.seen[-1][2] is True  # it was told there would be no more


def test_a_verifier_that_raises_accepts():
    verifier = FakeVerifier([RuntimeError("the decoder fell over")])
    events = run(_run(verifier))

    assert events[0]["type"] == "wake-word-end"


def test_a_wake_word_it_does_not_know_is_answered_at_once(caplog):
    """Rather than leaving Home Assistant to sit out its deadline, and the
    log says it went unchecked."""
    caplog.set_level("INFO", logger="voice.server")
    verifier = FakeVerifier([])
    events = run(
        _run(
            verifier,
            start=RunStart(wake_word_phrase="hey jarvis", wake_word_audio_ms=WAKE_MS),
        )
    )
    assert "hey jarvis: accepted without a check (unknown_wake_word)" in caplog.text

    assert events[0] == {
        "type": "wake-word-end",
        "wake_word_output": {
            "wake_word_phrase": "hey jarvis",
            "wake_word_audio_ms": WAKE_MS,
        },
    }
    assert not verifier.seen


@pytest.mark.parametrize("phrase", ["Hey Tater", "hey_tater", "hey_tater_v10"])
def test_advertised_kaldi_phrase_reaches_its_versioned_decoder(monkeypatch, tmp_path, phrase):
    wake = SimpleNamespace(id="hey_tater_v10", phrase_text="Hey Tater")
    config = ServiceConfig(
        models={},
        wake_words={wake.id: wake},
        by_name={wake.id: wake, "hey_tater": wake},
    )
    monkeypatch.setattr("voice.wake_kaldi.load_config", lambda path: config)
    verifier = KaldiVerifier(tmp_path / "wake.yaml")
    verifier._decodes = {wake.id: None}
    decode = AsyncMock(
        return_value=VerifyResult(
            wake_word_id=wake.id,
            rejected_by="confusable",
            confusable_words="hey taylor",
        )
    )
    monkeypatch.setattr(verifier, "_decode", decode)

    info = run(_info(verifier))
    assert info["wake_words"] == [{"id": wake.id, "phrase": "Hey Tater"}]
    events = run(_run(verifier, start=RunStart(wake_word_phrase=phrase, wake_word_audio_ms=WAKE_MS)))

    assert events[0]["type"] == "wake-word-rejected"
    assert events[0]["wake_word_output"]["reason"] == "confusable"
    assert {call.args[0] for call in decode.await_args_list} == {wake.id}


def test_a_run_with_no_wake_word_is_not_judged():
    verifier = FakeVerifier([])
    events = run(_run(verifier, start=RunStart()))

    assert events == []
    assert not verifier.seen


# ----------------------------------------------------------------------
# Several satellites, one wake word


def wake(gain: float) -> bytes:
    """A wake word over a quiet room, ``gain`` as loud as from up close: the
    last 0.4 s of the run's wake word audio."""
    rng = np.random.default_rng(1)
    samples = ms_to_bytes(WAKE_MS) // 2
    noise = rng.normal(0, 0.003, samples)
    word = np.zeros(samples)
    word[-6400:] = 0.2 * np.sin(np.arange(6400) * 2 * np.pi * 200 / 16000)
    return (np.clip(noise + gain * word, -1, 1) * 32767).astype("<i2").tobytes()


class SatelliteVerifier(FakeVerifier):
    """Answers each satellite as told, taking ``decode`` seconds to, so that
    others arrive while it does. Records whom it decoded, in order."""

    def __init__(self, answers, decode=0.15):
        super().__init__([])
        self.by_satellite = answers
        self.decode = decode
        self.started = {}

    @property
    def wake_words(self):
        return [
            WakeWordInfo(id="okay_nabu", phrase="okay nabu"),
            WakeWordInfo(id="hey_jarvis", phrase="hey jarvis"),
        ]

    async def verify(self, request, pcm_data, final):
        self.seen.append(request.satellite_id)
        self.started[request.satellite_id] = asyncio.get_running_loop().time()
        await asyncio.sleep(self.decode)
        return self.by_satellite[request.satellite_id]


async def _runs(verifier, satellites, stagger=0.04):
    """Several satellites' runs on one app, each ``stagger`` seconds after the
    one before: (satellite_id, wake word, its wake word audio). Every event
    each was sent, by satellite."""
    server = TestServer(build_app(verifier, "Voice", "0.1.0"))
    await server.start_server()

    async def one(session, index, satellite, phrase, audio):
        await asyncio.sleep(index * stagger)
        async with session.ws_connect(server.make_url("/run")) as websocket:
            start = RunStart(
                satellite_id=satellite,
                wake_word_phrase=phrase,
                wake_word_audio_ms=WAKE_MS,
            )
            await websocket.send_json(start.to_json())
            await websocket.send_bytes(audio)
            await websocket.send_json({"type": "audio-end"})
            return satellite, [
                json.loads(message.data)
                async for message in websocket
                if message.type.name == "TEXT"
            ]

    try:
        async with ClientSession() as session:
            return dict(
                await asyncio.gather(
                    *(one(session, i, *satellite) for i, satellite in enumerate(satellites))
                )
            )
    finally:
        await server.close()


def outcome(events):
    """What the satellite was told: the event type, and a rejection's reason."""
    (event,) = events
    if event["type"] == "wake-word-rejected":
        return event["wake_word_output"]["reason"]
    return event["type"]


def test_the_nearest_is_verified_and_the_others_are_not_decoded(caplog):
    caplog.set_level("INFO", logger="voice")
    verifier = SatelliteVerifier(
        {"kitchen": Verdict(accepted=True), "office": Verdict(accepted=True)}
    )
    events = run(
        _runs(
            verifier,
            [
                ("kitchen", "okay nabu", wake(1.0)),
                ("office", "okay nabu", wake(0.1)),
            ],
        )
    )

    assert outcome(events["kitchen"]) == "wake-word-end"
    assert outcome(events["office"]) == "answered_elsewhere"
    assert verifier.seen == ["kitchen"]
    assert "okay_nabu: kitchen answers, of 2 satellites" in caplog.text
    assert "office: okay nabu: rejected (answered_elsewhere) without a decode" in caplog.text


def test_satellites_naming_one_wake_word_differently_heard_the_same_thing():
    """A Voice PE says "okay nabu", a Linux Voice Assistant
    "Internal - MWW - Okay Nabu": one wake word, so the nearest answers."""
    verifier = SatelliteVerifier(
        {"kitchen": Verdict(accepted=True), "office": Verdict(accepted=True)}
    )
    events = run(
        _runs(
            verifier,
            [
                ("kitchen", "Internal - MWW - Okay Nabu", wake(1.0)),
                ("office", "okay nabu", wake(0.1)),
            ],
        )
    )

    assert outcome(events["kitchen"]) == "wake-word-end"
    assert outcome(events["office"]) == "answered_elsewhere"
    assert verifier.seen == ["kitchen"]


def test_a_nearer_satellite_arriving_later_starts_at_once_and_answers():
    """The far one is verified at once -- nobody else has spoken up yet --
    and the nearer ones, arriving while it is, start their own verification
    without waiting for it. The nearest answers."""
    verifier = SatelliteVerifier(
        {
            "hall": Verdict(accepted=True),
            "office": Verdict(accepted=True),
            "kitchen": Verdict(accepted=True),
        }
    )
    events = run(
        _runs(
            verifier,
            [
                ("hall", "okay nabu", wake(0.1)),
                ("office", "okay nabu", wake(0.3)),
                ("kitchen", "okay nabu", wake(1.0)),
            ],
        )
    )

    assert verifier.seen == ["hall", "office", "kitchen"]
    # Started before the hall's decode was over, not after it
    assert verifier.started["kitchen"] - verifier.started["hall"] < verifier.decode
    assert outcome(events["kitchen"]) == "wake-word-end"
    assert outcome(events["hall"]) == "answered_elsewhere"
    assert outcome(events["office"]) == "answered_elsewhere"


class DecoderVerifier(SatelliteVerifier):
    """Decodes under one lock, as the Kaldi decoder and Parakeet are taken:
    records who got it in what order, and how urgent each was."""

    def __init__(self, answers, decode=0.15):
        super().__init__(answers, decode)
        self.lock = priority.PriorityLock()
        self.decoded = []
        self.urgency = {}

    async def verify(self, request, pcm_data, final):
        self.seen.append(request.satellite_id)
        self.urgency[request.satellite_id] = priority.urgency.get()
        async with self.lock:
            self.decoded.append(request.satellite_id)
            await asyncio.sleep(self.decode)
        return self.by_satellite[request.satellite_id]


def test_the_nearer_of_two_waiting_for_the_decoder_goes_first():
    """Both nearer ones start while the far one is being decoded, and the
    nearest, though it came last, is decoded next."""
    verifier = DecoderVerifier(
        {
            "hall": Verdict(accepted=True),
            "office": Verdict(accepted=True),
            "kitchen": Verdict(accepted=True),
        }
    )
    events = run(
        _runs(
            verifier,
            [
                ("hall", "okay nabu", wake(0.1)),
                ("office", "okay nabu", wake(0.3)),
                ("kitchen", "okay nabu", wake(1.0)),
            ],
        )
    )

    assert verifier.decoded == ["hall", "kitchen", "office"]
    assert verifier.urgency["kitchen"] > verifier.urgency["office"] > verifier.urgency["hall"]
    assert outcome(events["kitchen"]) == "wake-word-end"
    assert outcome(events["office"]) == "answered_elsewhere"
    assert outcome(events["hall"]) == "answered_elsewhere"


class SlowFarVerifier(SatelliteVerifier):
    """Takes as long as told for each satellite, and records whose
    verification was given up."""

    def __init__(self, answers, seconds):
        super().__init__(answers)
        self.seconds = seconds
        self.given_up = []

    async def verify(self, request, pcm_data, final):
        self.seen.append(request.satellite_id)
        try:
            await asyncio.sleep(self.seconds[request.satellite_id])
        except asyncio.CancelledError:
            self.given_up.append(request.satellite_id)
            raise
        return self.by_satellite[request.satellite_id]


def test_one_still_being_verified_is_told_as_soon_as_a_nearer_one_answers(caplog):
    """The hall arrived first and is still being verified -- behind the
    kitchen at the decoder and at Parakeet -- when the kitchen answers. It is
    told then, not when its own verification ends, which on a Green came
    after the satellite's 2 s deadline."""
    caplog.set_level("INFO", logger="voice")
    verifier = SlowFarVerifier(
        {"hall": Verdict(accepted=True), "kitchen": Verdict(accepted=True)},
        {"hall": 5.0, "kitchen": 0.1},
    )
    events = run(
        _runs(
            verifier,
            [
                ("hall", "okay nabu", wake(0.1)),
                ("kitchen", "okay nabu", wake(1.0)),
            ],
        )
    )

    assert outcome(events["kitchen"]) == "wake-word-end"
    assert outcome(events["hall"]) == "answered_elsewhere"
    assert verifier.given_up == ["hall"]
    assert "hall: okay nabu: rejected (answered_elsewhere) while being verified" in caplog.text


def test_one_that_heard_it_worse_than_a_run_already_verifying_is_not_decoded():
    verifier = SatelliteVerifier(
        {
            "hall": Verdict(accepted=True),
            "kitchen": Verdict(accepted=True),
            "office": Verdict(accepted=True),
        }
    )
    events = run(
        _runs(
            verifier,
            [
                ("hall", "okay nabu", wake(0.1)),
                ("kitchen", "okay nabu", wake(1.0)),
                ("office", "okay nabu", wake(0.3)),
            ],
        )
    )

    assert verifier.seen == ["hall", "kitchen"]
    assert outcome(events["kitchen"]) == "wake-word-end"
    assert outcome(events["office"]) == "answered_elsewhere"


def test_the_nearest_refused_the_next_is_verified_and_answers():
    """Refused by a satellite that heard it only a little better (4 dB)."""
    verifier = SatelliteVerifier(
        {
            "kitchen": Verdict(accepted=False, reason="last"),
            "office": Verdict(accepted=True),
        }
    )
    events = run(
        _runs(
            verifier,
            [
                ("kitchen", "okay nabu", wake(1.0)),
                ("office", "okay nabu", wake(0.6)),
            ],
        )
    )

    assert verifier.seen == ["kitchen", "office"]
    assert outcome(events["kitchen"]) == "last"
    assert outcome(events["office"]) == "wake-word-end"


def test_the_refusal_of_a_satellite_that_heard_it_clearly_best_stands():
    verifier = SatelliteVerifier(
        {
            "kitchen": Verdict(accepted=False, reason="confusable"),
            "office": Verdict(accepted=True),
        }
    )
    events = run(
        _runs(
            verifier,
            [
                ("kitchen", "okay nabu", wake(1.0)),
                ("office", "okay nabu", wake(0.1)),
            ],
        )
    )

    assert verifier.seen == ["kitchen"]
    assert outcome(events["kitchen"]) == "confusable"
    assert outcome(events["office"]) == "refused_elsewhere"


def test_another_wake_word_at_the_same_time_is_its_own():
    verifier = SatelliteVerifier(
        {"kitchen": Verdict(accepted=True), "office": Verdict(accepted=True)}
    )
    events = run(
        _runs(
            verifier,
            [
                ("kitchen", "okay nabu", wake(1.0)),
                ("office", "hey jarvis", wake(0.1)),
            ],
        )
    )

    assert sorted(verifier.seen) == ["kitchen", "office"]
    assert outcome(events["kitchen"]) == "wake-word-end"
    assert outcome(events["office"]) == "wake-word-end"


# ----------------------------------------------------------------------
# The end of the command


def test_speech_and_silence_are_reported(monkeypatch):
    # 0.3 s of speech, then silence: speech starts after 0.2 s of it, and
    # 1.0 s of silence (0.7 asked for, plus this app's offset) ends it.
    hears(monkeypatch, [1.0] * 30 + [0.0])
    verifier = FakeVerifier([Verdict(accepted=True)])

    events = run(
        _run(
            verifier,
            start=RunStart(
                wake_word_phrase="okay nabu",
                wake_word_audio_ms=WAKE_MS,
                silence_seconds=0.7,
            ),
            command_ms=2000,
        )
    )

    assert [event["type"] for event in events] == [
        "wake-word-end",
        "stt-vad-start",
        "stt-vad-end",
    ]
    # Timestamps are milliseconds from the first audio byte of the run, so
    # they count the wake word too
    assert events[1]["timestamp"] == WAKE_MS + 200
    assert events[2]["timestamp"] == WAKE_MS + 1300


class SlowDetector(ScriptedDetector):
    """Takes as long over each chunk as Silero and microVAD did on a busy
    Green, and more."""

    def __call__(self, chunk):
        time.sleep(0.005)
        return super().__call__(chunk)


def test_endpointing_leaves_the_app_free_to_answer_others(monkeypatch):
    """The command audio that arrived while the wake word was verified is
    judged in one go. On the event loop that held up every other run: on a
    Green, the satellite that heard the wake word worse was told another
    answered only after its own 2 s were up."""
    monkeypatch.setattr(
        vad, "make_detector", lambda gain=1.0: SlowDetector([1.0] * 30 + [0.0])
    )

    async def endpoint_while_ticking():
        loop = asyncio.get_running_loop()
        gaps, ticking = [], True

        async def ticker():
            last = loop.time()
            while ticking:
                await asyncio.sleep(0.005)
                gaps.append(loop.time() - last)
                last = loop.time()

        tick = asyncio.ensure_future(ticker())
        start = RunStart(
            wake_word_phrase="okay nabu", wake_word_audio_ms=WAKE_MS, silence_seconds=0.7
        )
        # All there at once: 130 chunks, 0.65 s of judging, before it ends
        events = await _run(FakeVerifier([Verdict(accepted=True)]), start=start, command_ms=2000)
        ticking = False
        await tick
        return events, max(gaps)

    events, longest = run(endpoint_while_ticking())
    assert events[-1]["type"] == "stt-vad-end"
    assert longest < 0.15


def test_nothing_said_still_ends_the_command(monkeypatch):
    hears(monkeypatch, [0.0])
    verifier = FakeVerifier([Verdict(accepted=True)])

    events = run(
        _run(
            verifier,
            start=RunStart(
                wake_word_phrase="okay nabu",
                wake_word_audio_ms=WAKE_MS,
                silence_seconds=0.7,
            ),
            command_ms=8500,
            chunk_ms=500,
        )
    )

    assert [event["type"] for event in events] == ["wake-word-end", "stt-vad-end"]
    assert events[1]["timestamp"] == WAKE_MS + 8000


def test_endpointing_can_be_switched_off(monkeypatch):
    hears(monkeypatch, [1.0] * 30 + [0.0])
    verifier = FakeVerifier([Verdict(accepted=True)])

    events = run(
        _run(
            verifier,
            start=RunStart(
                wake_word_phrase="okay nabu",
                wake_word_audio_ms=WAKE_MS,
                silence_seconds=None,
            ),
            command_ms=2000,
        )
    )

    assert [event["type"] for event in events] == ["wake-word-end"]


def test_a_run_that_starts_at_speech_is_still_endpointed(monkeypatch):
    hears(monkeypatch, [1.0] * 30 + [0.0])
    verifier = FakeVerifier([])

    events = run(
        _run(
            verifier,
            start=RunStart(silence_seconds=0.7),
            command_ms=2000,
        )
    )

    assert [event["type"] for event in events] == ["stt-vad-start", "stt-vad-end"]
    assert events[0]["timestamp"] == 200


# ----------------------------------------------------------------------
# Audio that stops coming


async def _left_open(verifier, start, sent_ms, chunks=0, chunk_ms=100, gap=0.1):
    """A run Home Assistant never ends: ``sent_ms`` of audio at once, then
    ``chunks`` more, ``gap`` apart, then nothing, with the connection left
    open. Every event the app sent before it closed the run, which it has
    to do by itself."""
    server = TestServer(build_app(verifier, "Voice", "0.1.0"))
    await server.start_server()
    try:
        async with ClientSession() as session:
            async with session.ws_connect(server.make_url("/run")) as websocket:
                await websocket.send_json(start.to_json())
                await websocket.send_bytes(pcm(sent_ms))

                async def trickle():
                    for _ in range(chunks):
                        await asyncio.sleep(gap)
                        if websocket.closed:
                            return
                        await websocket.send_bytes(pcm(chunk_ms))

                sending = asyncio.ensure_future(trickle())
                try:
                    async with asyncio.timeout(3):
                        return [
                            json.loads(message.data)
                            async for message in websocket
                            if message.type.name == "TEXT"
                        ]
                finally:
                    sending.cancel()
                    await asyncio.gather(sending, return_exceptions=True)
    finally:
        await server.close()


def test_audio_that_stops_ends_the_command_where_it_stopped(monkeypatch, caplog):
    """A satellite that went quiet after its wake word stayed listening for
    hours: Home Assistant counts its own limit in audio, so nothing but the
    app's stt-vad-end ends its stream when none arrives (#13)."""
    monkeypatch.setattr(run_server, "STALL_SECONDS", 0.3)
    hears(monkeypatch, [0.0])
    start = RunStart(
        wake_word_phrase="okay nabu", wake_word_audio_ms=WAKE_MS, silence_seconds=0.7
    )

    events = run(_left_open(FakeVerifier([Verdict(accepted=True)]), start, WAKE_MS + 300))

    assert [event["type"] for event in events] == ["wake-word-end", "stt-vad-end"]
    assert events[1]["timestamp"] == WAKE_MS + 300
    assert "no audio for 0." in caplog.text
    assert "; ending the run at 1300 ms of audio" in caplog.text


def test_audio_that_stops_before_the_verdict_still_ends_the_command(
    monkeypatch, caplog
):
    """The wake word's own audio never all arrived, so there is nothing to
    verify. Home Assistant gave up on the verdict at 2 s and went on as if
    it were accepted; it still waits for the command's end."""
    caplog.set_level("INFO")
    monkeypatch.setattr(run_server, "STALL_SECONDS", 0.3)
    start = RunStart(
        wake_word_phrase="okay nabu", wake_word_audio_ms=WAKE_MS, silence_seconds=0.7
    )
    verifier = FakeVerifier([Verdict(accepted=True)])

    events = run(_left_open(verifier, start, WAKE_MS // 2))

    assert events == [{"type": "stt-vad-end", "timestamp": WAKE_MS // 2}]
    assert verifier.seen == []
    assert "run ended before verdict" in caplog.text


def test_a_run_not_asked_to_endpoint_is_closed_without_an_end(monkeypatch):
    monkeypatch.setattr(run_server, "STALL_SECONDS", 0.3)
    start = RunStart(
        wake_word_phrase="okay nabu", wake_word_audio_ms=WAKE_MS, silence_seconds=None
    )

    events = run(_left_open(FakeVerifier([Verdict(accepted=True)]), start, WAKE_MS // 2))

    assert events == []


def test_audio_that_keeps_coming_is_not_cut_off(monkeypatch):
    """Ten chunks a quarter of the stall apart: the run goes on as long as
    they do, and ends where the speech does."""
    monkeypatch.setattr(run_server, "STALL_SECONDS", 0.2)
    hears(monkeypatch, [1.0] * 30 + [0.0])
    start = RunStart(
        wake_word_phrase="okay nabu", wake_word_audio_ms=WAKE_MS, silence_seconds=0.7
    )

    events = run(
        _run(
            FakeVerifier([Verdict(accepted=True)]),
            start=start,
            command_ms=2000,
            chunk_ms=200,
            chunk_gap=0.05,
        )
    )

    assert [event["type"] for event in events] == [
        "wake-word-end",
        "stt-vad-start",
        "stt-vad-end",
    ]
    assert events[2]["timestamp"] == WAKE_MS + 1300


class SlowVerifier(FakeVerifier):
    async def verify(self, request, pcm_data, final):
        await asyncio.sleep(0.5)
        return await super().verify(request, pcm_data, final)


def test_a_verdict_after_audio_end_is_waited_for(monkeypatch, caplog):
    """Once Home Assistant has ended the audio, its stream is over and
    nothing hangs: a slow verdict is still given, however long the quiet."""
    monkeypatch.setattr(run_server, "STALL_SECONDS", 0.2)
    start = RunStart(
        wake_word_phrase="okay nabu", wake_word_audio_ms=WAKE_MS, silence_seconds=0.7
    )

    events = run(_run(SlowVerifier([Verdict(accepted=True)]), start=start))

    assert [event["type"] for event in events] == ["wake-word-end"]
    assert "ending the run" not in caplog.text


def test_audio_slower_than_real_time_ends_at_the_deadline(monkeypatch, caplog):
    """50 ms of audio every 0.1 s never stalls and would take a minute to
    fill the run, so the deadline after run-start ends it."""
    monkeypatch.setattr(run_server, "RUN_DEADLINE_SECONDS", 0.5)
    hears(monkeypatch, [0.0])
    start = RunStart(
        wake_word_phrase="okay nabu", wake_word_audio_ms=WAKE_MS, silence_seconds=0.7
    )

    events = run(
        _left_open(
            FakeVerifier([Verdict(accepted=True)]), start, WAKE_MS, chunks=20, chunk_ms=50
        )
    )

    assert [event["type"] for event in events] == ["wake-word-end", "stt-vad-end"]
    # About 0.25 s of the command had arrived
    assert WAKE_MS + 100 <= events[1]["timestamp"] <= WAKE_MS + 400
    assert "still going 0.5s after it began; ending the run at" in caplog.text


async def _until_the_command_ends(verifier, start, command_ms=2000):
    """The events up to stt-vad-end, with the satellite still streaming: a
    run that only ends because the audio did would time out here."""
    server = TestServer(build_app(verifier, "Voice", "0.1.0"))
    await server.start_server()
    try:
        async with ClientSession() as session:
            async with session.ws_connect(server.make_url("/run")) as websocket:
                await websocket.send_json(start.to_json())
                await websocket.send_bytes(pcm(command_ms))
                events = []
                async with asyncio.timeout(2):
                    while not events or events[-1]["type"] != "stt-vad-end":
                        events.append(await websocket.receive_json())
                await websocket.send_json({"type": "audio-end"})
                return events
    finally:
        await server.close()


@pytest.mark.parametrize("phrase", ["okay nabu", "hey jarvis"])
def test_a_named_wake_word_without_its_audio_is_not_verified(monkeypatch, phrase):
    """Home Assistant names the satellite's wake word on a follow-up, a
    button press or a satellite that sends no wake word audio. There is no
    wake word to verify: the command is endpointed from the first byte, and
    not only once the satellite stops streaming (issue #11)."""
    hears(monkeypatch, [1.0] * 30 + [0.0])
    verifier = FakeVerifier([])

    events = run(
        _until_the_command_ends(
            verifier,
            RunStart(
                satellite_id="satellite1",
                wake_word_phrase=phrase,
                wake_word_audio_ms=0,
                silence_seconds=0.7,
            ),
        )
    )

    assert [event["type"] for event in events] == ["stt-vad-start", "stt-vad-end"]
    assert events[0]["timestamp"] == 200
    assert events[1]["timestamp"] == 1300
    assert not verifier.seen


def test_a_named_wake_word_without_its_audio_is_not_logged_as_unverified(caplog):
    """Nothing was being verified, so a run that ends early has no verdict
    it was waiting for."""
    caplog.set_level("INFO")
    verifier = FakeVerifier([])

    events = run(
        _run(
            verifier,
            start=RunStart(wake_word_phrase="okay nabu", wake_word_audio_ms=0),
        )
    )

    assert events == []
    assert not verifier.seen
    assert "before verdict" not in caplog.text
    # It says it went unchecked, which a false wake let through this way needs
    assert "okay nabu: not checked (no wake word audio)" in caplog.text


# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "spelling", ["okay nabu", "Okay Nabu", "okay-nabu", "okay_nabu"]
)
def test_one_wake_word_many_spellings(spelling):
    assert normalize_wake_word(spelling) == "okay_nabu"


@pytest.mark.parametrize(
    "phrase, wake_word, matches",
    [
        ("okay nabu", "okay_nabu", True),
        ("Okay Nabu", "okay-nabu", True),
        ("Internal - MWW - Okay Nabu", "okay_nabu", True),
        ("Download - OWW - Okay Nabu", "okay_nabu", True),
        ("Internal - MWW - Hey Jarvis", "hey_jarvis", True),
        ("Internal - MWW - Hey Jarvis", "okay_nabu", False),
        ("okay nabu please", "okay_nabu", True),
        ("so okay nabu", "okay_nabu", True),
        ("Internal - MWW - Hey Jarvis - 2", "hey_jarvis", True),
        ("okay nabu 2", "okay_nabu", True),
        ("Kitchen.Okay-Nabu", "okay_nabu", True),
        ("nabu", "okay_nabu", False),
        # Whole words only
        ("okaynabu", "okay_nabu", False),
        ("nokay nabu", "okay_nabu", False),
        ("okay nabus", "okay_nabu", False),
        ("nabu okay", "okay_nabu", False),
        ("", "okay_nabu", False),
    ],
)
def test_a_phrase_names_a_wake_word_with_any_text_around_it(phrase, wake_word, matches):
    assert wake_word_matches(phrase, wake_word) is matches


def test_a_phrase_naming_several_names_the_one_with_most_words():
    candidates = ["jarvis", "hey_jarvis", "okay_nabu"]
    assert named_wake_word("Internal - MWW - Hey Jarvis", candidates) == "hey_jarvis"
    assert named_wake_word("Jarvis", candidates) == "jarvis"
    assert named_wake_word("Hey Mycroft", candidates) is None


class HeyJarvisVerifier(FakeVerifier):
    @property
    def wake_words(self):
        return [WakeWordInfo(id="hey_jarvis", phrase="hey jarvis")]


def test_a_phrase_with_more_in_front_is_verified_as_the_wake_word():
    verifier = HeyJarvisVerifier([Verdict(accepted=True, wake_word_audio_ms=940)])
    start = RunStart(
        wake_word_phrase="Internal - MWW - Hey Jarvis", wake_word_audio_ms=WAKE_MS
    )
    events = run(_run(verifier, start=start))

    assert [request.wake_word_phrase for request, _, _ in verifier.seen] == [
        "Internal - MWW - Hey Jarvis"
    ]
    assert events == [
        {
            "type": "wake-word-end",
            "wake_word_output": {
                "wake_word_phrase": "Internal - MWW - Hey Jarvis",
                "wake_word_audio_ms": 940,
            },
        }
    ]


def test_knows_only_what_it_has():
    verifier = FakeVerifier([])
    assert verifier.knows("Okay Nabu")
    assert not verifier.knows("hey jarvis")


def test_the_gain_follows_the_command_as_well_as_the_wake_word(monkeypatch):
    """A command quieter than the wake word is still heard.

    One said into the microphone and the other from across the room left
    the command 23 dB down, too quiet to be called speech -- and a command
    that never starts is one that never ends.
    """
    seen: list[bytes] = []

    def _loudness(pcm: bytes) -> float:
        seen.append(pcm)
        # Pretend the wake word is loud and the command is not
        return 1.0 if len(seen) == 1 else 12.0

    monkeypatch.setattr("voice.server.vad_gain", _loudness)
    hears(monkeypatch, [1.0] * 30 + [0.0])

    captured: list[float] = []
    real = vad.Endpointer

    def _remember(*args, **kwargs):
        captured.append(kwargs["gain"])
        return real(*args, **kwargs)

    monkeypatch.setattr("voice.server.Endpointer", _remember)

    run(
        _run(
            FakeVerifier([Verdict(accepted=True)]),
            start=RunStart(
                wake_word_phrase="okay nabu",
                wake_word_audio_ms=WAKE_MS,
                silence_seconds=0.7,
            ),
            command_ms=2000,
        )
    )

    # Both windows are judged, and the louder of the two wins
    assert len(seen) == 2
    assert len(seen[0]) == ms_to_bytes(WAKE_MS)
    assert len(seen[1]) == ms_to_bytes(vad.GAIN_WINDOW_MS)
    assert captured == [12.0]


def test_a_long_preroll_does_not_set_the_level(monkeypatch):
    """Only the wake word is judged, not everything before it.

    ``vad_gain`` takes the loudest 32 ms it is given, so a door slam two
    seconds before anyone spoke would otherwise set the gain.
    """
    seen: list[int] = []
    monkeypatch.setattr(
        "voice.server.vad_gain", lambda pcm: seen.append(len(pcm)) or 1.0
    )
    hears(monkeypatch, [1.0] * 30 + [0.0])

    run(
        _run(
            FakeVerifier([Verdict(accepted=True)]),
            start=RunStart(
                wake_word_phrase="okay nabu",
                wake_word_audio_ms=2500,
                silence_seconds=0.7,
            ),
            command_ms=2000,
        )
    )

    assert seen[0] == ms_to_bytes(vad.WAKE_SECONDS * 1000)


# ----------------------------------------------------------------------
# A pause after the wake word


def _endpointer(probabilities, pause_seconds=0.8):
    return vad.Endpointer(
        vad.for_silence_seconds(0.7, pause_seconds),
        detector=ScriptedDetector(probabilities),
    )


def _feed_until_due(endpointer, limit_ms=3000):
    """Feed 10 ms at a time, asking between chunks as the run does; the
    elapsed seconds when the pause first falls due, or None."""
    for _ in range(limit_ms // 10):
        endpointer.process(pcm(10))
        if endpointer.pause_due():
            return endpointer.elapsed
    return None


def test_a_pause_falls_due_after_the_silence_asked_for():
    assert _feed_until_due(_endpointer([0.0])) == pytest.approx(0.8)


def test_no_pause_without_pause_seconds():
    assert _feed_until_due(_endpointer([0.0], pause_seconds=None)) is None


def test_a_command_already_begun_is_not_paused_over():
    # Speech from the start: the command begins before the pause is due
    assert _feed_until_due(_endpointer([1.0] * 30 + [0.0])) is None


def test_something_that_sounded_like_speech_puts_the_pause_off():
    # 0.1 s that sounded like speech, too short to begin the command, ending
    # at 0.76 s: the pause waits for 0.15 s of quiet after it
    endpointer = _endpointer([0.0] * 66 + [1.0] * 10 + [0.0])
    assert _feed_until_due(endpointer) == pytest.approx(0.76 + 0.15)
    assert endpointer.speech_started_at is None


def test_a_pause_falls_due_once_and_a_reply_after_it_is_heard():
    endpointer = _endpointer([0.0] * 80 + [1.0] * 30 + [0.0])
    assert _feed_until_due(endpointer) == pytest.approx(0.8)
    endpointer.prompted()
    assert not endpointer.pause_due()
    # Someone who speaks straight after it begins the command
    for _ in range(30):
        endpointer.process(pcm(10))
    assert endpointer.speech_started_at == pytest.approx(0.8 + 0.2)
    assert not endpointer.pause_due()


def test_a_pause_tells_home_assistant_once(monkeypatch):
    hears(monkeypatch, [0.0])

    events = run(
        _run(
            FakeVerifier([Verdict(accepted=True)]),
            start=RunStart(
                wake_word_phrase="okay nabu",
                wake_word_audio_ms=WAKE_MS,
                silence_seconds=0.7,
            ),
            command_ms=8500,
            chunk_ms=100,
            pause_seconds=0.8,
            chunk_gap=0.005,
        )
    )

    assert [event["type"] for event in events] == [
        "wake-word-end",
        "stt-vad-waiting",
        "stt-vad-end",
    ]
    # Asked at the newest audio, which arrives 100 ms at a time here
    assert WAKE_MS + 800 <= events[1]["timestamp"] < WAKE_MS + 1100


def test_speaking_straight_away_is_not_paused_over(monkeypatch):
    hears(monkeypatch, [1.0] * 30 + [0.0])

    events = run(
        _run(
            FakeVerifier([Verdict(accepted=True)]),
            start=RunStart(
                wake_word_phrase="okay nabu",
                wake_word_audio_ms=WAKE_MS,
                silence_seconds=0.7,
            ),
            command_ms=2000,
            pause_seconds=0.8,
            chunk_gap=0.005,
        )
    )

    assert [event["type"] for event in events] == [
        "wake-word-end",
        "stt-vad-start",
        "stt-vad-end",
    ]


def test_a_run_without_wake_word_audio_is_not_paused_over(monkeypatch):
    # A button press, a follow-up, or a satellite that played its own sound
    hears(monkeypatch, [0.0])

    events = run(
        _run(
            FakeVerifier([]),
            start=RunStart(wake_word_phrase="okay nabu", silence_seconds=0.7),
            command_ms=8500,
            chunk_ms=500,
            pause_seconds=0.8,
            chunk_gap=0.005,
        )
    )

    assert [event["type"] for event in events] == ["stt-vad-end"]
