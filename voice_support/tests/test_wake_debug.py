"""Debug mode: what it keeps of a run, how it is tagged and trimmed, and the
page's server that plays, tags and archives it."""

import asyncio
import io
import itertools
import json
import sys
import wave
import zipfile
from pathlib import Path

import pytest
from aiohttp import ClientSession
from aiohttp.test_utils import TestServer

sys.path.insert(0, str(Path(__file__).parent.parent))

from voice.arbitration import Arbiter  # noqa: E402
from voice.protocol import RunStart, WakeWordInfo, WakeWordRejected, ms_to_bytes  # noqa: E402
from voice.server import build_app  # noqa: E402
from voice.ui.server import BASE_PLACEHOLDER, build_ui_app  # noqa: E402
from voice.verify import (  # noqa: E402
    BALANCED,
    FEWER_FALSE_WAKES,
    FEWER_MISSES,
    SENSITIVITIES,
    Verdict,
    Verifier,
)
from voice.wake_debug import (  # noqa: E402
    KEEP_AFTER_MS,
    Recording,
    WakeDebug,
    WakeDebugError,
    suggest_sensitivity,
)

WAKE_MS = 1500


def pcm(ms: int, value: int = 0) -> bytes:
    return value.to_bytes(2, "little", signed=True) * (ms_to_bytes(ms) // 2)


class FakeVerifier(Verifier):
    def __init__(self, answer=None):
        self.answer = answer

    @property
    def wake_words(self):
        return [WakeWordInfo(id="okay_nabu", phrase="okay nabu")]

    async def verify(self, request, pcm_data, final):
        if self.answer is None:
            await asyncio.Event().wait()
        return self.answer


async def wake_debug_on(tmp_path, **kwargs) -> WakeDebug:
    wake_debug = WakeDebug(tmp_path / "wake_debug", **kwargs)
    await wake_debug.set_enabled(True)
    return wake_debug


async def run_once(
    wake_debug,
    verifier,
    satellite="kitchen",
    tail_ms=KEEP_AFTER_MS + 500,
    phrase="okay nabu",
):
    """A run whose wake word audio and the tail behind it arrive in one
    frame, so all of it is in by the time the verdict is."""
    start = RunStart(
        satellite_id=satellite, wake_word_phrase=phrase, wake_word_audio_ms=WAKE_MS
    )
    async with TestServer(build_app(verifier, "Voice", "0.1.0", wake_debug=wake_debug)) as server:
        async with ClientSession() as session:
            async with session.ws_connect(server.make_url("/run")) as websocket:
                await websocket.send_json(start.to_json())
                await websocket.send_bytes(pcm(WAKE_MS, 100) + pcm(tail_ms, 200))
                events = [
                    json.loads(message.data)
                    async for message in websocket
                    if message.type.name == "TEXT"
                ]
    await wake_debug.stop()
    return events


# ----------------------------------------------------------------------
# What a run leaves behind


async def test_an_accepted_wake_word_is_kept_with_what_the_app_made_of_it(tmp_path):
    wake_debug = await wake_debug_on(tmp_path)
    verdict = Verdict(
        accepted=True,
        reason="overturned_last",
        wake_word_audio_ms=1420,
        detail={"lr_last": -0.4, "lr": float("nan"), "split_ms": 1400},
    )
    events = await run_once(wake_debug, FakeVerifier(verdict))
    assert events[0]["type"] == "wake-word-end"

    [recording] = wake_debug.recordings()
    assert recording["satellite_id"] == "kitchen"
    assert recording["wake_word"] == "okay nabu"
    assert recording["wake_word_id"] == "okay_nabu"
    assert recording["detection_ms"] == WAKE_MS
    assert recording["outcome"] == "accepted"
    assert recording["reason"] == "overturned_last"
    assert recording["boundary_ms"] == 1420
    assert recording["verdict"]["detail"]["lr_last"] == -0.4
    # JSON has no NaN, and a browser will not parse Python's
    assert recording["verdict"]["detail"]["lr"] is None
    assert recording["verifier"] == {"name": "FakeVerifier"}
    [heard] = recording["satellites"]
    assert heard["satellite"] == "kitchen"
    assert heard["state"] == "accepted"
    assert heard["answered"] is True
    assert heard["clarity_db"] == recording["clarity_db"]
    assert recording["answer_ms"] is not None
    assert recording["tag"] is None

    # The wake word audio, and a second past the detection: not the command
    audio = recording["audio"]
    assert audio["start_ms"] == 0
    assert audio["duration_ms"] == WAKE_MS + KEEP_AFTER_MS
    # 1.5 s at 100 and 1 s at 200: the loudest stretch, and the quietest
    assert audio["level_db"] == -44.3
    assert audio["background_db"] == -50.3
    path = wake_debug.audio_file(recording["id"])
    with wave.open(str(path)) as wav:
        assert wav.getframerate() == 16000
        assert wav.getnframes() == ms_to_bytes(WAKE_MS + KEEP_AFTER_MS) // 2


async def test_a_recording_says_what_heard_it(tmp_path):
    asked = []
    device = {
        "manufacturer": "Nabu Casa",
        "model": "Home Assistant Voice PE",
        "model_id": None,
        "sw_version": "25.12.1 (ESPHome 2025.12.0)",
        "hw_version": None,
    }

    async def heard_by(satellite_id):
        asked.append(satellite_id)
        return {
            "home_assistant_version": "2026.12.3",
            "server": {"machine": "green", "arch": "aarch64", "operating_system": None},
            "satellite_device": device,
        }

    wake_debug = await wake_debug_on(tmp_path, app_version="0.4.1", heard_by=heard_by)
    await run_once(wake_debug, FakeVerifier(Verdict(accepted=True, wake_word_audio_ms=1420)))

    [recording] = wake_debug.recordings()
    assert asked == ["kitchen"]
    assert recording["app_version"] == "0.4.1"
    assert recording["home_assistant_version"] == "2026.12.3"
    assert recording["server"]["machine"] == "green"
    assert recording["satellite_device"] == device


async def test_a_recording_is_kept_without_what_heard_it_when_nobody_says(
    tmp_path, monkeypatch
):
    """Home Assistant failing to answer, or taking too long, costs the
    recording nothing but those fields."""

    async def broken(satellite_id):
        raise RuntimeError("no")

    async def stuck(satellite_id):
        await asyncio.Event().wait()

    monkeypatch.setattr("voice.wake_debug.HEARD_BY_WAIT_SECONDS", 0.05)
    for heard_by in (broken, stuck):
        folder = tmp_path / heard_by.__name__
        wake_debug = await wake_debug_on(folder, app_version="0.4.1", heard_by=heard_by)
        await run_once(wake_debug, FakeVerifier(Verdict(accepted=True, wake_word_audio_ms=1420)))
        [recording] = wake_debug.recordings()
        assert recording["app_version"] == "0.4.1"
        assert recording["home_assistant_version"] is None
        assert recording["server"] is None
        assert recording["satellite_device"] is None


async def test_without_home_assistant_those_fields_are_null(tmp_path):
    wake_debug = await wake_debug_on(tmp_path)
    await run_once(wake_debug, FakeVerifier(Verdict(accepted=True, wake_word_audio_ms=1420)))
    [recording] = wake_debug.recordings()
    for field in ("app_version", "home_assistant_version", "server", "satellite_device"):
        assert recording[field] is None


async def test_a_wake_word_named_with_more_text_is_kept_under_its_id(tmp_path):
    wake_debug = await wake_debug_on(tmp_path)
    verdict = Verdict(accepted=True, wake_word_audio_ms=1420)
    await run_once(wake_debug, FakeVerifier(verdict), phrase="Internal - MWW - Okay Nabu")

    [recording] = wake_debug.recordings()
    assert recording["wake_word"] == "Internal - MWW - Okay Nabu"
    assert recording["wake_word_id"] == "okay_nabu"


async def test_a_refused_wake_word_is_kept_with_its_reason(tmp_path):
    wake_debug = await wake_debug_on(tmp_path)
    verdict = Verdict(accepted=False, reason="confusable", confusable="naruto")
    events = await run_once(wake_debug, FakeVerifier(verdict), tail_ms=300)
    assert events[0]["type"] == "wake-word-rejected"

    [recording] = wake_debug.recordings()
    assert recording["outcome"] == "rejected"
    assert recording["reason"] == "confusable"
    assert recording["verdict"]["confusable"] == "naruto"
    assert recording["boundary_ms"] is None
    # Whatever of the tail came before the run ended
    assert recording["audio"]["duration_ms"] == WAKE_MS + 300


async def test_a_wake_word_it_cannot_check_is_kept_as_let_through(tmp_path):
    """No verifier for it, so it was accepted unchecked: the page says so
    rather than showing an ordinary acceptance."""
    wake_debug = await wake_debug_on(tmp_path)
    events = await run_once(wake_debug, FakeVerifier(), phrase="hey jarvis")
    assert events[0]["type"] == "wake-word-end"

    [recording] = wake_debug.recordings()
    assert recording["wake_word"] == "hey jarvis"
    assert recording["outcome"] == "accepted"
    assert recording["reason"] == "unknown_wake_word"
    assert recording["verdict"] is None
    assert recording["boundary_ms"] == WAKE_MS


async def test_a_run_that_ends_before_its_verdict_is_kept_unanswered(tmp_path):
    wake_debug = await wake_debug_on(tmp_path)
    verifying = asyncio.Event()

    class Hangs(FakeVerifier):
        async def verify(self, request, pcm_data, final):
            verifying.set()
            await asyncio.Event().wait()

    start = RunStart(
        satellite_id="hall", wake_word_phrase="okay nabu", wake_word_audio_ms=WAKE_MS
    )
    async with TestServer(build_app(Hangs(), "Voice", "0.1.0", wake_debug=wake_debug)) as server:
        async with ClientSession() as session:
            async with session.ws_connect(server.make_url("/run")) as websocket:
                await websocket.send_json(start.to_json())
                await websocket.send_bytes(pcm(WAKE_MS))
                await asyncio.wait_for(verifying.wait(), 2)
        await asyncio.sleep(0.1)
    await wake_debug.stop()

    [recording] = wake_debug.recordings()
    assert recording["outcome"] == "unanswered"
    assert recording["verdict"] is None
    assert recording["satellites"][0]["state"] == "gone"


async def test_nothing_is_kept_with_debug_mode_off(tmp_path):
    wake_debug = WakeDebug(tmp_path / "wake_debug")
    await run_once(wake_debug, FakeVerifier(Verdict(accepted=True)))
    assert wake_debug.recordings() == []
    assert not (tmp_path / "wake_debug" / "recordings").exists()


async def test_a_recording_says_the_sensitivity_its_wake_word_was_checked_at(tmp_path):
    class Sensitive(FakeVerifier):
        def describe(self):
            return {"name": "fake", "sensitivity": self.sensitivity}

    wake_debug = await wake_debug_on(tmp_path)
    verifier = Sensitive()
    verifier.set_wake_word_sensitivity("okay_nabu", "fewer_misses")
    start = RunStart(satellite_id="far", wake_word_phrase="Okay Nabu", wake_word_audio_ms=100)
    assert wake_debug.begin(start, verifier).verifier["sensitivity"] == "fewer_misses"
    other = RunStart(satellite_id="far", wake_word_phrase="hey jarvis", wake_word_audio_ms=100)
    assert wake_debug.begin(other, verifier).verifier["sensitivity"] == "balanced"


async def test_a_satellite_told_another_answered_is_kept_without_a_verdict(tmp_path):
    wake_debug = await wake_debug_on(tmp_path)
    start = RunStart(satellite_id="far", wake_word_phrase="okay nabu", wake_word_audio_ms=100)
    recording = wake_debug.begin(start, FakeVerifier())
    assert isinstance(recording, Recording)

    arbiter = Arbiter()
    utterance = arbiter.heard("far", "okay nabu", 3.0)
    arbiter.heard("near", "okay nabu", 12.0)
    utterance.winner = "near"
    recording.heard(3.0, utterance)
    recording.answered(WakeWordRejected("okay nabu", "answered_elsewhere"))

    class Done:
        async def wait_for(self, num_bytes):
            return False

        def data(self, start=0, end=None):
            return pcm(100)[start:end]

    wake_debug.keep(recording, Done())
    await wake_debug.stop()
    [kept] = wake_debug.recordings()
    assert kept["outcome"] == "rejected"
    assert kept["reason"] == "answered_elsewhere"
    assert kept["verdict"] is None
    assert kept["clarity_db"] == 3.0
    assert [s["satellite"] for s in kept["satellites"]] == ["far", "near"]
    assert [s["answered"] for s in kept["satellites"]] == [False, True]
    # What the near satellite's recording would share
    assert kept["utterance"] == utterance.id


# ----------------------------------------------------------------------
# Tags, room, and coming back after a restart


async def test_tags_and_settings_survive_a_restart(tmp_path):
    wake_debug = await wake_debug_on(tmp_path)
    await run_once(wake_debug, FakeVerifier(Verdict(accepted=True)))
    [recording] = wake_debug.recordings()
    [tagged] = await wake_debug.tag([recording["id"]], "not_wake_word")
    assert tagged["tag"] == "not_wake_word"
    assert tagged["tagged_at"] is not None

    again = WakeDebug(tmp_path / "wake_debug")
    again.load()
    assert again.enabled
    [loaded] = again.recordings()
    assert loaded == tagged

    [untagged] = await again.tag([recording["id"]], None)
    assert untagged["tag"] is None
    assert untagged["tagged_at"] is None


async def test_tagging_is_checked(tmp_path):
    wake_debug = await wake_debug_on(tmp_path)
    await run_once(wake_debug, FakeVerifier(Verdict(accepted=True)))
    [recording] = wake_debug.recordings()
    with pytest.raises(WakeDebugError) as err:
        await wake_debug.tag([recording["id"]], "maybe")
    assert err.value.code == "invalid_tag"
    # All or nothing: the one it knows is not tagged either
    with pytest.raises(WakeDebugError) as err:
        await wake_debug.tag([recording["id"], "20260101-000000-000-abcd"], "wake_word")
    assert err.value.code == "not_found"
    assert wake_debug.recordings()[0]["tag"] is None


async def test_one_wake_word_heard_twice_is_tagged_at_once(tmp_path):
    wake_debug = await wake_debug_on(tmp_path)
    await run_once(wake_debug, FakeVerifier(Verdict(accepted=True)), satellite="near")
    await run_once(wake_debug, FakeVerifier(Verdict(accepted=False, reason="last")), satellite="far")
    ids = [r["id"] for r in wake_debug.recordings()]
    events = []
    wake_debug.subscribe(lambda event, data: events.append((event, data)))
    tagged = await wake_debug.tag(ids, "wake_word")
    assert {r["id"] for r in tagged} == set(ids)
    assert all(r["tag"] == "wake_word" for r in wake_debug.recordings())
    assert sorted(data["id"] for event, data in events if event == "recording") == sorted(ids)


async def test_a_full_store_drops_the_oldest_untagged_first(tmp_path):
    wake_debug = await wake_debug_on(tmp_path, limit=3)
    ids = []
    for _ in range(3):
        await run_once(wake_debug, FakeVerifier(Verdict(accepted=True)), tail_ms=0)
        ids.append(wake_debug.recordings()[0]["id"])
        await asyncio.sleep(0.01)
    oldest, middle, _newest = sorted(ids)
    await wake_debug.tag([oldest], "wake_word")

    await run_once(wake_debug, FakeVerifier(Verdict(accepted=True)), tail_ms=0)
    kept = {r["id"] for r in wake_debug.recordings()}
    assert len(kept) == 3
    assert oldest in kept
    assert middle not in kept
    assert not (tmp_path / "wake_debug" / "recordings" / f"{middle}.wav").exists()


async def test_unreadable_recordings_are_skipped(tmp_path):
    wake_debug = await wake_debug_on(tmp_path)
    await run_once(wake_debug, FakeVerifier(Verdict(accepted=True)))
    folder = tmp_path / "wake_debug" / "recordings"
    (folder / "20200101-000000-000-0000.json").write_text("{not json")
    (folder / "20200101-000000-000-1111.json").write_text('{"id": "20200101-000000-000-1111"}')

    again = WakeDebug(tmp_path / "wake_debug")
    again.load()
    assert [r["id"] for r in again.recordings()] == [r["id"] for r in wake_debug.recordings()]


async def test_deleting_and_clearing(tmp_path):
    wake_debug = await wake_debug_on(tmp_path)
    events = []
    wake_debug.subscribe(lambda event, data: events.append((event, data)))
    for _ in range(3):
        await run_once(wake_debug, FakeVerifier(Verdict(accepted=True)), tail_ms=0)
    first, *rest = [r["id"] for r in wake_debug.recordings()]

    assert await wake_debug.delete([first, "nonsense"]) == [first]
    assert wake_debug.audio_file(first) is None
    assert ("removed", [first]) in events
    assert sorted(await wake_debug.clear()) == sorted(rest)
    assert wake_debug.state()["count"] == 0
    assert list((tmp_path / "wake_debug" / "recordings").iterdir()) == []


async def test_audio_files_are_only_recordings(tmp_path):
    wake_debug = await wake_debug_on(tmp_path)
    assert wake_debug.audio_file("../settings") is None
    assert wake_debug.audio_file("20260101-000000-000-abcd") is None


# ----------------------------------------------------------------------
# The page's server


INDEX = f'<html><head><base href="{BASE_PLACEHOLDER}" /></head><body></body></html>'


@pytest.fixture
def frontend(tmp_path):
    folder = tmp_path / "frontend"
    (folder / "assets").mkdir(parents=True)
    (folder / "index.html").write_text(INDEX)
    (folder / "app.0123abcd.js").write_text("console.log('app')")
    (tmp_path / "secret.txt").write_text("not for you")
    return folder


async def test_the_page_is_based_where_ingress_mounted_it(tmp_path, frontend):
    wake_debug = WakeDebug(tmp_path / "wake_debug")
    async with TestServer(build_ui_app(wake_debug, frontend, "1.0")) as server:
        async with ClientSession() as session:
            async with session.get(
                server.make_url("/"),
                headers={"X-Ingress-Path": "/api/hassio_ingress/tok3n"},
            ) as response:
                assert '<base href="/api/hassio_ingress/tok3n/" />' in await response.text()
            async with session.get(server.make_url("/app.0123abcd.js")) as response:
                assert "immutable" in response.headers["Cache-Control"]
            async with session.get(server.make_url("/%2E%2E/secret.txt")) as response:
                assert response.status == 404


async def test_an_unbuilt_page_says_so(tmp_path):
    async with TestServer(build_ui_app(WakeDebug(tmp_path), None, "1.0")) as server:
        async with ClientSession() as session:
            async with session.get(server.make_url("/")) as response:
                assert response.status == 503


@pytest.mark.parametrize(("trusted", "status"), [("172.30.32.2", 403), ("127.0.0.1", 200)])
async def test_only_ingress_is_let_in(tmp_path, frontend, trusted, status):
    app = build_ui_app(WakeDebug(tmp_path), frontend, "1.0", trusted)
    async with TestServer(app) as server:
        async with ClientSession() as session:
            for path in ("/", "/api/wake_debug/archive.zip"):
                async with session.get(server.make_url(path)) as response:
                    assert response.status == status


async def test_recordings_are_played_from_their_files(tmp_path, frontend):
    wake_debug = await wake_debug_on(tmp_path)
    await run_once(wake_debug, FakeVerifier(Verdict(accepted=True)))
    [recording] = wake_debug.recordings()
    async with TestServer(build_ui_app(wake_debug, frontend, "1.0")) as server:
        async with ClientSession() as session:
            url = f"/api/wake_debug/recordings/{recording['id']}.wav"
            async with session.get(server.make_url(url)) as response:
                assert response.status == 200
                assert response.headers["Content-Type"] == "audio/wav"
                assert (await response.read())[:4] == b"RIFF"
            # What an <audio> element seeks with
            async with session.get(
                server.make_url(url), headers={"Range": "bytes=0-99"}
            ) as response:
                assert response.status == 206
                assert len(await response.read()) == 100
            for missing in ("20260101-000000-000-abcd", "..%2Fsettings"):
                async with session.get(
                    server.make_url(f"/api/wake_debug/recordings/{missing}.wav")
                ) as response:
                    assert response.status == 404


async def test_the_archive_holds_the_audio_the_tags_and_the_settings(tmp_path, frontend):
    config = tmp_path / "wake.yaml"
    config.write_text("max_window_seconds: 1.4\n")
    wake_debug = WakeDebug(
        tmp_path / "wake_debug",
        about=lambda: {"name": "Voice", "version": "9.9", "score": float("inf")},
        config_files=[config, tmp_path / "missing.yaml"],
    )
    await wake_debug.set_enabled(True)
    await run_once(wake_debug, FakeVerifier(Verdict(accepted=True)))
    await run_once(wake_debug, FakeVerifier(Verdict(accepted=False, reason="last")))
    rejected = next(r for r in wake_debug.recordings() if r["outcome"] == "rejected")
    await wake_debug.tag([rejected["id"]], "wake_word")

    async with TestServer(build_ui_app(wake_debug, frontend, "1.0")) as server:
        async with ClientSession() as session:
            async with session.get(server.make_url("/api/wake_debug/archive.zip")) as response:
                assert response.status == 200
                assert response.headers["Content-Type"] == "application/zip"
                disposition = response.headers["Content-Disposition"]
                assert disposition.startswith('attachment; filename="voice-support-wake-words-')
                everything = zipfile.ZipFile(io.BytesIO(await response.read()))
            async with session.get(
                server.make_url("/api/wake_debug/archive.zip?tagged=1")
            ) as response:
                tagged = zipfile.ZipFile(io.BytesIO(await response.read()))

    assert everything.testzip() is None
    [top] = {name.split("/")[0] for name in everything.namelist()}
    names = {name.split("/", 1)[1] for name in everything.namelist()}
    assert {"metadata.json", "README.md", "wake.yaml"} <= names
    assert len([n for n in names if n.startswith("audio/")]) == 2

    metadata = json.loads(everything.read(f"{top}/metadata.json"))
    assert metadata["format"] == 1
    assert metadata["app"] == {"name": "Voice", "version": "9.9", "score": None}
    for recording in metadata["recordings"]:
        with wave.open(io.BytesIO(everything.read(f"{top}/{recording['audio']['file']}"))) as wav:
            assert wav.getnframes() * 2 + 44 == recording["audio"]["bytes"]
    assert {(r["outcome"], r["tag"]) for r in metadata["recordings"]} == {
        ("accepted", None),
        ("rejected", "wake_word"),
    }

    [top] = {name.split("/")[0] for name in tagged.namelist()}
    only = json.loads(tagged.read(f"{top}/metadata.json"))["recordings"]
    assert [r["id"] for r in only] == [rejected["id"]]


async def test_the_websocket_turns_it_on_and_pushes_what_changes(tmp_path, frontend):
    wake_debug = WakeDebug(tmp_path / "wake_debug")
    async with TestServer(build_ui_app(wake_debug, frontend, "1.0")) as server:
        async with ClientSession() as session:
            async with session.ws_connect(
                server.make_url("/ws"), headers={"X-Remote-User-Id": "u-admin"}
            ) as websocket:
                info = await websocket.receive_json()
                assert info["server_version"] == "1.0"
                assert info["user_id"] == "u-admin"

                await websocket.send_json({"command": "subscribe", "message_id": "1"})
                assert await websocket.receive_json() == {
                    "message_id": "1",
                    "result": {"subscribed": True},
                }
                state = await websocket.receive_json()
                assert state["event"] == "wake_debug/state"
                assert state["data"]["enabled"] is False
                recordings = await websocket.receive_json()
                assert recordings["event"] == "wake_debug/recordings"
                assert recordings["data"] == []

                await websocket.send_json(
                    {"command": "wake_debug/enable", "message_id": "2", "args": {"enabled": True}}
                )
                messages = [await websocket.receive_json() for _ in range(2)]
                assert {"message_id": "1", "event": "wake_debug/state", "data": wake_debug.state()} in messages
                assert any(m.get("message_id") == "2" and m["result"]["enabled"] for m in messages)

                await run_once(wake_debug, FakeVerifier(Verdict(accepted=True)))
                added = await websocket.receive_json()
                assert added["event"] == "wake_debug/recording"
                recording_id = added["data"]["id"]
                assert (await websocket.receive_json())["event"] == "wake_debug/state"

                await websocket.send_json(
                    {
                        "command": "wake_debug/tag",
                        "message_id": "3",
                        "args": {"ids": [recording_id], "tag": "wake_word"},
                    }
                )
                messages = [await websocket.receive_json() for _ in range(2)]
                assert any(m.get("event") == "wake_debug/recording" for m in messages)
                assert any(m.get("message_id") == "3" for m in messages)

                await websocket.send_json(
                    {"command": "wake_debug/tag", "message_id": "4", "args": {"ids": [recording_id], "tag": 7}}
                )
                assert (await websocket.receive_json())["error_code"] == "invalid_args"
                await websocket.send_json(
                    {"command": "wake_debug/enable", "message_id": "5", "args": {"enabled": "yes"}}
                )
                assert (await websocket.receive_json())["error_code"] == "invalid_args"
                await websocket.send_json({"command": "nope", "message_id": "6"})
                assert (await websocket.receive_json())["error_code"] == "unknown_command"

                await websocket.send_json(
                    {"command": "wake_debug/delete", "message_id": "7", "args": {"ids": [recording_id]}}
                )
                messages = [await websocket.receive_json() for _ in range(3)]
                assert {"message_id": "1", "event": "wake_debug/removed", "data": [recording_id]} in messages
                assert {"message_id": "7", "result": [recording_id]} in messages


class ScriptedVerifier(FakeVerifier):
    """Judges a kept verdict again by what its detail says it would have
    been at each sensitivity: ``{"at": "ABM"}`` for accepted at fewer false
    wakes, balanced and fewer misses alike, ``"-AA"`` for refused only at
    fewer false wakes; no ``at``: cannot tell."""

    def judged_at(self, wake_id, detail, sensitivity):
        at = detail.get("at")
        if at is None:
            return None
        return at[SENSITIVITIES.index(sensitivity)] != "-"


_SERIAL = itertools.count(1)


def tagged(tag, at, utterance=None):
    return {
        "id": f"20261214-120000-{next(_SERIAL):03d}-abcd",
        "wake_word_id": "okay_nabu",
        "utterance": utterance,
        "tag": tag,
        "verdict": None if at is False else {"detail": {} if at is None else {"at": at}},
    }


def household(false_wakes_ffw_refuses=3):
    """Six real wake words every sensitivity accepts; six false wakes, of
    which ``false_wakes_ffw_refuses`` only fewer false wakes refuses."""
    return [tagged("wake_word", "AAA") for _ in range(6)] + [
        tagged("not_wake_word", "-AA" if n < false_wakes_ffw_refuses else "AAA")
        for n in range(6)
    ]


def test_a_sensitivity_that_gets_clearly_more_right_is_suggested():
    (report,) = suggest_sensitivity(household(), ScriptedVerifier())
    assert report["suggested"] == FEWER_FALSE_WAKES
    assert report["current"] == BALANCED
    assert report["steps"][FEWER_FALSE_WAKES] == {"right": 9, "false_wakes": 3, "missed": 0}
    assert report["steps"][BALANCED] == {"right": 6, "false_wakes": 6, "missed": 0}
    assert (report["tagged"], report["checked"], report["skipped"]) == (12, 12, 0)
    assert (report["wake_words"], report["not_wake_words"]) == (6, 6)
    assert report["phrase"] == "okay nabu"


def test_one_more_right_or_too_few_of_a_kind_suggests_nothing():
    assert suggest_sensitivity(household(1), ScriptedVerifier())[0]["suggested"] is None
    # Only misses tagged: fewer misses would look free
    misses = [tagged("wake_word", "--A") for _ in range(10)] + [
        tagged("not_wake_word", "AAA") for _ in range(4)
    ]
    assert suggest_sensitivity(misses, ScriptedVerifier())[0]["suggested"] is None


def test_the_sensitivity_in_use_wins_a_tie_then_the_nearer_one():
    verifier = ScriptedVerifier()
    verifier.set_wake_word_sensitivity("okay_nabu", FEWER_MISSES)
    # Fewer false wakes and balanced both refuse the three false wakes
    recordings = [tagged("wake_word", "AAA") for _ in range(6)] + [
        tagged("not_wake_word", "--A" if n < 3 else "AAA") for n in range(6)
    ]
    (report,) = suggest_sensitivity(recordings, verifier)
    assert report["current"] == FEWER_MISSES
    assert report["suggested"] == BALANCED


def test_a_wake_word_two_satellites_heard_counts_once_and_unjudged_ones_are_skipped():
    recordings = household() + [
        # Refused by the far satellite, accepted by the near one: accepted
        tagged("wake_word", "---", utterance="u1"),
        tagged("wake_word", "AAA", utterance="u1"),
        # Never decoded, from an older version, untagged, another wake word
        tagged("wake_word", False),
        tagged("not_wake_word", None),
        {**tagged(None, "AAA")},
        {**tagged("wake_word", "AAA"), "wake_word_id": "hey_jarvis"},
    ]
    (report,) = suggest_sensitivity(recordings, ScriptedVerifier())
    assert (report["tagged"], report["checked"], report["skipped"]) == (15, 13, 2)
    assert report["steps"][BALANCED]["missed"] == 0


async def test_the_page_asks_for_the_suggestion(tmp_path):
    from voice.settings import Settings

    wake_debug = await wake_debug_on(tmp_path)
    verifier = ScriptedVerifier()
    app = build_ui_app(
        wake_debug, None, "1.0", settings=Settings(tmp_path / "settings.json", verifier)
    )
    async with TestServer(app) as server:
        async with ClientSession() as session:
            async with session.ws_connect(server.make_url("/ws")) as websocket:
                await websocket.receive_json()
                await websocket.send_json({"command": "wake_debug/suggest", "message_id": "1"})
                assert await websocket.receive_json() == {"message_id": "1", "result": []}

    async with TestServer(build_ui_app(wake_debug, None, "1.0")) as server:
        async with ClientSession() as session:
            async with session.ws_connect(server.make_url("/ws")) as websocket:
                await websocket.receive_json()
                await websocket.send_json({"command": "wake_debug/suggest", "message_id": "1"})
                assert (await websocket.receive_json())["error_code"] == "invalid_args"
