"""What heard a wake word, asked of a stand-in for the Supervisor: Home
Assistant's version and the machine from ``/info``, the satellite's device
from a rendered template, each remembered, and nulls whenever the answer is
not there."""

import json
import logging
import sys
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

sys.path.insert(0, str(Path(__file__).parent.parent))

from voice import home_assistant  # noqa: E402
from voice.home_assistant import DEVICE_FIELDS, DEVICE_TEMPLATE, HomeAssistantInfo  # noqa: E402

TOKEN = "supervisor-token"

VOICE_PE = {
    "manufacturer": "Nabu Casa",
    "model": "Home Assistant Voice PE",
    "model_id": None,
    "sw_version": "25.12.1 (ESPHome 2025.12.0)",
    "hw_version": None,
}

INFO = {
    "result": "ok",
    "data": {
        "homeassistant": "2026.12.3",
        "supervisor": "2026.12.1",
        "machine": "green",
        "arch": "aarch64",
        "operating_system": "Home Assistant OS 17.0",
        "hostname": "homeassistant",
        "timezone": "Europe/Amsterdam",
    },
}


class Supervisor:
    """Answers as the Supervisor does, counting what it was asked."""

    def __init__(self, info_status=200, template_status=200):
        self.info_status = info_status
        self.template_status = template_status
        self.asked: list[str] = []
        self.devices = {"assist_satellite.kitchen": VOICE_PE}

    def app(self) -> web.Application:
        app = web.Application()
        app.router.add_get("/info", self.info)
        app.router.add_post("/core/api/template", self.template)
        return app

    def _check(self, request: web.Request) -> None:
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"

    async def info(self, request: web.Request) -> web.Response:
        self._check(request)
        self.asked.append("info")
        if self.info_status != 200:
            return web.Response(status=self.info_status)
        return web.json_response(INFO)

    async def template(self, request: web.Request) -> web.Response:
        self._check(request)
        body = await request.json()
        assert body["template"] == DEVICE_TEMPLATE
        satellite = body["variables"]["satellite"]
        self.asked.append(satellite)
        if self.template_status != 200:
            return web.Response(status=self.template_status)
        # As device_attr renders it: every field null without a device
        device = self.devices.get(satellite) or dict.fromkeys(DEVICE_FIELDS)
        return web.Response(text=json.dumps(device), content_type="text/plain")


async def asked(supervisor: Supervisor, *satellites):
    async with TestServer(supervisor.app()) as server:
        info = HomeAssistantInfo(TOKEN, str(server.make_url("")))
        try:
            return [await info.heard_by(s) for s in satellites]
        finally:
            await info.close()


async def test_it_says_what_heard_a_wake_word_and_keeps_nothing_else():
    [found] = await asked(Supervisor(), "assist_satellite.kitchen")
    assert found == {
        "home_assistant_version": "2026.12.3",
        "server": {
            "machine": "green",
            "arch": "aarch64",
            "operating_system": "Home Assistant OS 17.0",
        },
        "satellite_device": VOICE_PE,
    }


async def test_answers_are_remembered():
    supervisor = Supervisor()
    await asked(
        supervisor,
        "assist_satellite.kitchen",
        "assist_satellite.kitchen",
        "assist_satellite.office",
    )
    assert supervisor.asked.count("info") == 1
    assert supervisor.asked.count("assist_satellite.kitchen") == 1
    assert supervisor.asked.count("assist_satellite.office") == 1


async def test_a_satellite_without_a_device_or_an_id_has_none():
    supervisor = Supervisor()
    unknown, none = await asked(supervisor, "assist_satellite.gone", None)
    assert unknown["satellite_device"] is None
    assert unknown["home_assistant_version"] == "2026.12.3"
    assert none["satellite_device"] is None
    assert None not in supervisor.asked


async def test_a_refusal_is_said_once_and_answered_with_nulls(caplog):
    supervisor = Supervisor(info_status=403, template_status=401)
    with caplog.at_level(logging.WARNING):
        first, _ = await asked(
            supervisor, "assist_satellite.kitchen", "assist_satellite.office"
        )
    assert first == {
        "home_assistant_version": None,
        "server": None,
        "satellite_device": None,
    }
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 2  # once for /info, once for the template


async def test_a_failure_is_asked_again_after_a_while(monkeypatch):
    supervisor = Supervisor(info_status=500, template_status=500)
    async with TestServer(supervisor.app()) as server:
        info = HomeAssistantInfo(TOKEN, str(server.make_url("")))
        try:
            assert (await info.heard_by("assist_satellite.kitchen"))["server"] is None
            assert (await info.heard_by("assist_satellite.kitchen"))["server"] is None
            assert supervisor.asked == ["info", "assist_satellite.kitchen"]

            supervisor.info_status = supervisor.template_status = 200
            monkeypatch.setattr(home_assistant, "RETRY_SECONDS", 0.0)
            info._system = (0.0, None)
            info._devices["assist_satellite.kitchen"] = (0.0, None)
            found = await info.heard_by("assist_satellite.kitchen")
            assert found["satellite_device"] == VOICE_PE
            assert found["server"]["machine"] == "green"
        finally:
            await info.close()


async def test_nothing_there_is_answered_with_nulls():
    # A port nothing listens on
    info = HomeAssistantInfo(TOKEN, "http://127.0.0.1:9")
    try:
        found = await info.heard_by("assist_satellite.kitchen")
    finally:
        await info.close()
    assert found == {
        "home_assistant_version": None,
        "server": None,
        "satellite_device": None,
    }


def test_only_an_app_the_supervisor_installed_asks(monkeypatch):
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)
    assert HomeAssistantInfo.from_environment() is None
    monkeypatch.setenv("SUPERVISOR_TOKEN", TOKEN)
    assert isinstance(HomeAssistantInfo.from_environment(), HomeAssistantInfo)


def test_the_template_renders_every_field_as_json():
    jinja2 = pytest.importorskip("jinja2")
    devices = {"assist_satellite.kitchen": VOICE_PE}
    env = jinja2.Environment()
    env.globals["device_attr"] = lambda entity, name: (devices.get(entity) or {}).get(name)
    kitchen = env.from_string(DEVICE_TEMPLATE).render(satellite="assist_satellite.kitchen")
    assert json.loads(kitchen) == VOICE_PE
    gone = env.from_string(DEVICE_TEMPLATE).render(satellite="assist_satellite.gone")
    assert json.loads(gone) == dict.fromkeys(DEVICE_FIELDS)
