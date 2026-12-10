"""The sensitivity: kept across restarts, applied to the verifier, and set
from the page."""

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
        return [WakeWordInfo(id="okay_nabu", phrase="okay nabu")]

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
