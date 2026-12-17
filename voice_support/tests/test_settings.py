"""The sensitivity, the app's and each wake word's: kept across restarts,
applied to the verifier, and set from the page."""

import json
import sys
from pathlib import Path

import pytest
from aiohttp import ClientSession
from aiohttp.test_utils import TestServer

sys.path.insert(0, str(Path(__file__).parent.parent))

from voice.protocol import WakeWordInfo  # noqa: E402
from voice.settings import Settings  # noqa: E402
from voice.ui.server import build_ui_app  # noqa: E402
from voice.verify import (  # noqa: E402
    BALANCED,
    FEWER_FALSE_WAKES,
    FEWER_MISSES,
    NoVerifier,
    Verdict,
    Verifier,
)
from voice.wake_debug import WakeDebug  # noqa: E402


class FakeVerifier(Verifier):
    @property
    def wake_words(self):
        return [
            WakeWordInfo(id="okay_nabu", phrase="okay nabu"),
            WakeWordInfo(id="hey_jarvis", phrase="hey jarvis"),
        ]

    async def verify(self, request, pcm_data, final):
        return Verdict(accepted=True)


def test_balanced_until_something_else_is_chosen(tmp_path):
    verifier = FakeVerifier()
    settings = Settings(tmp_path / "settings.json", verifier)
    settings.load()
    assert verifier.sensitivity == BALANCED
    assert settings.state() == {
        "sensitivity": BALANCED,
        "sensitivities": [FEWER_FALSE_WAKES, BALANCED, FEWER_MISSES],
        "adjustable": True,
        "wake_words": [
            {"id": "okay_nabu", "phrase": "okay nabu", "sensitivity": None},
            {"id": "hey_jarvis", "phrase": "hey jarvis", "sensitivity": None},
        ],
    }


async def test_a_chosen_sensitivity_is_applied_and_survives_a_restart(tmp_path):
    verifier = FakeVerifier()
    settings = Settings(tmp_path / "settings.json", verifier)
    changes = []
    settings.subscribe(lambda event, data: changes.append((event, data["sensitivity"])))

    state = await settings.set_sensitivity(FEWER_MISSES)

    assert state["sensitivity"] == FEWER_MISSES
    assert verifier.sensitivity == FEWER_MISSES
    assert changes == [("state", FEWER_MISSES)]

    restarted = FakeVerifier()
    Settings(tmp_path / "settings.json", restarted).load()
    assert restarted.sensitivity == FEWER_MISSES


async def test_an_unknown_sensitivity_is_refused_and_changes_nothing(tmp_path):
    verifier = FakeVerifier()
    settings = Settings(tmp_path / "settings.json", verifier)
    with pytest.raises(ValueError):
        await settings.set_sensitivity("paranoid")
    assert verifier.sensitivity == BALANCED
    assert not (tmp_path / "settings.json").exists()


async def test_a_wake_word_can_have_its_own_sensitivity(tmp_path):
    verifier = FakeVerifier()
    settings = Settings(tmp_path / "settings.json", verifier)

    await settings.set_sensitivity(FEWER_MISSES, "hey_jarvis")
    state = await settings.set_sensitivity(FEWER_FALSE_WAKES)

    # The app's moves every wake word but the one with its own.
    assert verifier.sensitivity_for("okay_nabu") == FEWER_FALSE_WAKES
    assert verifier.sensitivity_for("hey_jarvis") == FEWER_MISSES
    assert [w["sensitivity"] for w in state["wake_words"]] == [None, FEWER_MISSES]

    restarted = FakeVerifier()
    Settings(tmp_path / "settings.json", restarted).load()
    assert restarted.sensitivity_for("hey_jarvis") == FEWER_MISSES
    assert restarted.sensitivity_for("okay_nabu") == FEWER_FALSE_WAKES

    # None: the app's again.
    await settings.set_sensitivity(None, "hey_jarvis")
    assert verifier.sensitivity_for("hey_jarvis") == FEWER_FALSE_WAKES
    assert json.loads((tmp_path / "settings.json").read_text()) == {
        "sensitivity": FEWER_FALSE_WAKES
    }


async def test_a_wake_word_sensitivity_must_be_one_the_app_has(tmp_path):
    verifier = FakeVerifier()
    settings = Settings(tmp_path / "settings.json", verifier)
    with pytest.raises(ValueError):
        await settings.set_sensitivity("loud", "okay_nabu")
    with pytest.raises(ValueError):
        await settings.set_sensitivity(FEWER_MISSES, "hey_mycroft")
    with pytest.raises(ValueError):
        await settings.set_sensitivity(None)
    assert verifier.wake_word_sensitivity == {}
    assert not (tmp_path / "settings.json").exists()


async def test_a_wake_word_not_verified_now_keeps_its_sensitivity(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps(
            {
                "sensitivity": BALANCED,
                "wake_words": {"hey_mycroft": FEWER_MISSES, "okay_nabu": "loud"},
            }
        )
    )
    verifier = FakeVerifier()
    settings = Settings(path, verifier)
    settings.load()
    # An unknown value leaves the wake word at the app's.
    assert verifier.wake_word_sensitivity == {}

    await settings.set_sensitivity(FEWER_FALSE_WAKES, "hey_jarvis")
    assert json.loads(path.read_text())["wake_words"] == {
        "hey_jarvis": FEWER_FALSE_WAKES,
        "hey_mycroft": FEWER_MISSES,
    }


def test_an_unknown_saved_sensitivity_falls_back_to_balanced(tmp_path):
    (tmp_path / "settings.json").write_text(json.dumps({"sensitivity": "paranoid"}))
    verifier = FakeVerifier()
    Settings(tmp_path / "settings.json", verifier).load()
    assert verifier.sensitivity == BALANCED


def test_an_app_that_verifies_nothing_has_nothing_to_adjust(tmp_path):
    assert not Settings(tmp_path / "settings.json", NoVerifier()).state()["adjustable"]


async def test_the_page_is_told_the_sensitivity_and_can_change_it(tmp_path):
    verifier = FakeVerifier()
    settings = Settings(tmp_path / "settings.json", verifier)
    wake_debug = WakeDebug(tmp_path / "wake_debug")
    app = build_ui_app(wake_debug, None, "1.0", settings=settings)
    async with TestServer(app) as server:
        async with ClientSession() as session:
            async with session.ws_connect(server.make_url("/ws")) as websocket:
                await websocket.receive_json()
                await websocket.send_json({"command": "subscribe", "message_id": "1"})
                subscribed = [await websocket.receive_json() for _ in range(4)]
                assert subscribed[-1] == {
                    "message_id": "1",
                    "event": "settings/state",
                    "data": settings.state(),
                }

                await websocket.send_json(
                    {
                        "command": "settings/sensitivity",
                        "message_id": "2",
                        "args": {"sensitivity": FEWER_FALSE_WAKES},
                    }
                )
                messages = [await websocket.receive_json() for _ in range(2)]
                assert {
                    "message_id": "1",
                    "event": "settings/state",
                    "data": settings.state(),
                } in messages
                assert any(
                    m.get("message_id") == "2" and m["result"]["sensitivity"] == FEWER_FALSE_WAKES
                    for m in messages
                )
                assert verifier.sensitivity == FEWER_FALSE_WAKES

                await websocket.send_json(
                    {
                        "command": "settings/sensitivity",
                        "message_id": "3",
                        "args": {"sensitivity": "loud"},
                    }
                )
                assert (await websocket.receive_json())["error_code"] == "invalid_args"

                for message_id, args in (
                    ("4", {"wake_word": "hey_jarvis", "sensitivity": FEWER_MISSES}),
                    ("5", {"wake_word": "hey_jarvis", "sensitivity": None}),
                ):
                    await websocket.send_json(
                        {"command": "settings/sensitivity", "message_id": message_id, "args": args}
                    )
                    while True:
                        message = await websocket.receive_json()
                        if message.get("message_id") == message_id:
                            break
                    assert message["result"]["wake_words"][1]["sensitivity"] == args["sensitivity"]
                assert verifier.sensitivity_for("hey_jarvis") == FEWER_FALSE_WAKES
