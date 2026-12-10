"""What a person chooses about how the app verifies, on its page
(``ui/server.py``): today only the sensitivity (``verify.SENSITIVITIES``).

Kept in ``<data>/settings.json``, applied to the verifier as soon as it is
chosen and again when the app starts. A value the file has that this version
does not know is ignored, and the default stands.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .verify import BALANCED, SENSITIVITIES, Verifier
from .wake_debug import _read_json, _write_json

_LOGGER = logging.getLogger(__name__)

FILE = "settings.json"
"""Under the data directory."""

Listener = Callable[[str, Any], None]


class Settings:
    def __init__(self, path: Path, verifier: Verifier) -> None:
        self.path = Path(path)
        self.verifier = verifier
        self._listeners: list[Listener] = []
        self._writing = asyncio.Lock()

    def load(self) -> None:
        saved = _read_json(self.path) or {}
        sensitivity = saved.get("sensitivity", BALANCED)
        if sensitivity not in SENSITIVITIES:
            _LOGGER.warning("Unknown sensitivity %r in %s: using %s", sensitivity, self.path, BALANCED)
            sensitivity = BALANCED
        self.verifier.set_sensitivity(sensitivity)
        if sensitivity != BALANCED:
            _LOGGER.info("Sensitivity: %s", sensitivity)

    def state(self) -> dict[str, Any]:
        return {
            "sensitivity": self.verifier.sensitivity,
            "sensitivities": list(SENSITIVITIES),
            # Nothing to tune in an app that verifies nothing.
            "adjustable": bool(self.verifier.wake_words),
        }

    def subscribe(self, listener: Listener) -> Callable[[], None]:
        """Call ``listener("state", state)`` on every change."""
        self._listeners.append(listener)

        def unsubscribe() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return unsubscribe

    async def set_sensitivity(self, sensitivity: str) -> dict[str, Any]:
        if sensitivity not in SENSITIVITIES:
            raise ValueError(f"sensitivity must be one of {', '.join(SENSITIVITIES)}")
        async with self._writing:
            await asyncio.to_thread(_write_json, self.path, {"sensitivity": sensitivity})
            if sensitivity != self.verifier.sensitivity:
                _LOGGER.info("Sensitivity: %s", sensitivity)
            self.verifier.set_sensitivity(sensitivity)
        state = self.state()
        for listener in list(self._listeners):
            listener("state", state)
        return state
