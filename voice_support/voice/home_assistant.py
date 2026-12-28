"""What heard a wake word, as Home Assistant knows it: the satellite's maker,
model and firmware, Home Assistant's own version, and the machine they run
on. Debug mode keeps it with each recording (``wake_debug.py``), so that a
recording someone sends in says what heard it and under which versions,
instead of leaving that to be guessed from which fields a record has.

Only an app the Supervisor installed can ask. It is handed a token,
``SUPERVISOR_TOKEN``, for the Supervisor's API (``hassio_api`` in
config.yaml: the machine and the versions, from ``/info``) and, through it,
for Home Assistant's (``homeassistant_api``: the satellite's device, by
rendering a template with ``device_attr``, because Home Assistant's REST API
has no device registry of its own). Anywhere else -- the standalone image, a
checkout -- nothing is asked, and all of it is null.

Never on a verdict's path: debug mode asks once a run has answered, each
answer is kept for ``CACHE_SECONDS``, and a question that fails or takes
longer than ``TIMEOUT_SECONDS`` is answered with nulls.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from typing import Any

import aiohttp

_LOGGER = logging.getLogger(__name__)

SUPERVISOR_URL = "http://supervisor"

TIMEOUT_SECONDS = 2.0

CACHE_SECONDS = 600.0
"""A firmware update shows up in recordings within ten minutes."""

RETRY_SECONDS = 60.0
"""After a question failed: Home Assistant restarting, say."""

DEVICE_FIELDS = ("manufacturer", "model", "model_id", "sw_version", "hw_version")
"""As Home Assistant's device registry has them. A Voice PE on its stock
firmware is Nabu Casa's "Home Assistant Voice PE", with its firmware as
``sw_version`` ("25.12.1 (ESPHome 2025.12.0)"): ESPHome reports no hardware
version, and the registry has no firmware for a device that has not
connected since Home Assistant started."""

SERVER_FIELDS = ("machine", "arch", "operating_system")
"""From the Supervisor: ``machine`` is the board or image, such as
``green``, ``raspberrypi5-64`` or ``generic-x86-64``."""

DEVICE_TEMPLATE = (
    "{{ {"
    + ", ".join(f'"{name}": device_attr(satellite, "{name}")' for name in DEVICE_FIELDS)
    + "} | tojson }}"
)
"""Rendered with ``satellite`` set to the satellite's entity id, which
``device_attr`` takes in place of a device id. Every field is null for an
entity with no device."""

class HomeAssistantInfo:
    """Asks the Supervisor and Home Assistant, and remembers the answers."""

    def __init__(self, token: str, url: str = SUPERVISOR_URL) -> None:
        self._token = token
        self._url = url.rstrip("/")
        self._session: aiohttp.ClientSession | None = None
        self._system: tuple[float, dict[str, Any] | None] | None = None
        self._devices: dict[str, tuple[float, dict[str, Any] | None]] = {}
        self._refused: set[str] = set()

    @classmethod
    def from_environment(cls) -> HomeAssistantInfo | None:
        """One for an app the Supervisor installed; None anywhere else."""
        token = os.environ.get("SUPERVISOR_TOKEN")
        return cls(token) if token else None

    async def heard_by(self, satellite_id: str | None) -> dict[str, Any]:
        """``home_assistant_version``, ``server`` and ``satellite_device``,
        each null when it could not be found out."""
        system, device = await asyncio.gather(
            self._system_info(), self._device(satellite_id)
        )
        return {
            "home_assistant_version": None if system is None else system.get("homeassistant"),
            "server": None
            if system is None
            else {name: system.get(name) for name in SERVER_FIELDS},
            "satellite_device": device,
        }

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None

    # ------------------------------------------------------------------

    async def _system_info(self) -> dict[str, Any] | None:
        if (cached := _fresh(self._system)) is not None:
            return cached[1]
        found = None
        answer = await self._ask("GET", "/info")
        if isinstance(answer, dict) and isinstance(answer.get("data"), dict):
            data = answer["data"]
            found = {
                name: _text(data.get(name))
                for name in ("homeassistant", *SERVER_FIELDS)
            }
        self._system = (_expiry(found), found)
        return found

    async def _device(self, satellite_id: str | None) -> dict[str, Any] | None:
        if not satellite_id:
            return None
        if (cached := _fresh(self._devices.get(satellite_id))) is not None:
            return cached[1]
        found = None
        rendered = await self._ask(
            "POST",
            "/core/api/template",
            {"template": DEVICE_TEMPLATE, "variables": {"satellite": satellite_id}},
        )
        if isinstance(rendered, str):
            try:
                fields = json.loads(rendered)
            except ValueError:
                fields = None
            if isinstance(fields, dict):
                device = {name: _text(fields.get(name)) for name in DEVICE_FIELDS}
                # An entity with no device, or no entity at all.
                found = device if any(device.values()) else None
                self._devices[satellite_id] = (time.monotonic() + CACHE_SECONDS, found)
                return found
        self._devices[satellite_id] = (time.monotonic() + RETRY_SECONDS, None)
        return None

    async def _ask(
        self, method: str, path: str, body: dict[str, Any] | None = None
    ) -> Any:
        """The answer: JSON from the Supervisor, text from a template. None
        when there is none."""
        if self._session is None:
            self._session = aiohttp.ClientSession(
                headers={"Authorization": f"Bearer {self._token}"},
                timeout=aiohttp.ClientTimeout(total=TIMEOUT_SECONDS),
            )
        try:
            async with self._session.request(method, self._url + path, json=body) as response:
                if response.status in (401, 403):
                    if path not in self._refused:
                        self._refused.add(path)
                        _LOGGER.warning(
                            "Not allowed to ask %s (HTTP %s): kept wake words will"
                            " not say what heard them",
                            path,
                            response.status,
                        )
                    return None
                if response.status != 200:
                    _LOGGER.debug("%s %s: HTTP %s", method, path, response.status)
                    return None
                if path.startswith("/core/api/template"):
                    return await response.text()
                return await response.json()
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            _LOGGER.debug("%s %s failed: %r", method, path, err)
            return None


def _fresh(
    cached: tuple[float, dict[str, Any] | None] | None,
) -> tuple[float, dict[str, Any] | None] | None:
    return cached if cached is not None and cached[0] > time.monotonic() else None


def _expiry(found: dict[str, Any] | None) -> float:
    return time.monotonic() + (CACHE_SECONDS if found is not None else RETRY_SECONDS)


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None
