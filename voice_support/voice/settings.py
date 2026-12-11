"""What a person chooses about how the app verifies, on its page
(``ui/server.py``): today only the sensitivity (``verify.SENSITIVITIES``),
the app's and any wake word's own.

Kept in ``<data>/settings.json``, applied to the verifier as soon as it is
chosen and again when the app starts. A value the file has that this version
does not know is ignored, and the default stands: balanced for the app, the
app's for a wake word.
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
        self._elsewhere: dict[str, Any] = {}
        """Wake words the file gives a sensitivity that are not verified
        here, say while their decoder fails to start: kept in the file, so
        the choice is there when they are back."""

    def load(self) -> None:
        saved = _read_json(self.path) or {}
        if not isinstance(saved, dict):
            saved = {}
        sensitivity = saved.get("sensitivity", BALANCED)
        if sensitivity not in SENSITIVITIES:
            _LOGGER.warning("Unknown sensitivity %r in %s: using %s", sensitivity, self.path, BALANCED)
            sensitivity = BALANCED
        self.verifier.set_sensitivity(sensitivity)
        if sensitivity != BALANCED:
            _LOGGER.info("Sensitivity: %s", sensitivity)

        own = saved.get("wake_words") or {}
        known = {w.id for w in self.verifier.wake_words}
        for wake_id, wake_sensitivity in own.items() if isinstance(own, dict) else ():
            if wake_id not in known:
                self._elsewhere[wake_id] = wake_sensitivity
                _LOGGER.debug("Sensitivity of %s, which is not verified here: kept", wake_id)
            elif wake_sensitivity not in SENSITIVITIES:
                _LOGGER.warning(
                    "Unknown sensitivity %r for %s in %s: using the app's",
                    wake_sensitivity,
                    wake_id,
                    self.path,
                )
            else:
                self.verifier.set_wake_word_sensitivity(wake_id, wake_sensitivity)
                _LOGGER.info("Sensitivity of %s: %s", wake_id, wake_sensitivity)

    def state(self) -> dict[str, Any]:
        own = self.verifier.wake_word_sensitivity
        return {
            "sensitivity": self.verifier.sensitivity,
            "sensitivities": list(SENSITIVITIES),
            # Nothing to tune in an app that verifies nothing.
            "adjustable": bool(self.verifier.wake_words),
            # None: the app's.
            "wake_words": [
                {"id": w.id, "phrase": w.phrase, "sensitivity": own.get(w.id)}
                for w in self.verifier.wake_words
            ],
        }

    def subscribe(self, listener: Listener) -> Callable[[], None]:
        """Call ``listener("state", state)`` on every change."""
        self._listeners.append(listener)

        def unsubscribe() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return unsubscribe

    async def set_sensitivity(
        self, sensitivity: str | None, wake_id: str | None = None
    ) -> dict[str, Any]:
        """The app's sensitivity, or with ``wake_id`` that wake word's own
        (None: the app's again)."""
        if wake_id is None and sensitivity is None:
            raise ValueError("the app's sensitivity cannot be none")
        if sensitivity is not None and sensitivity not in SENSITIVITIES:
            raise ValueError(f"sensitivity must be one of {', '.join(SENSITIVITIES)}")
        if wake_id is not None and wake_id not in {w.id for w in self.verifier.wake_words}:
            raise ValueError(f"no wake word {wake_id!r} is verified here")
        async with self._writing:
            app = self.verifier.sensitivity if wake_id is not None else sensitivity
            own = self.verifier.wake_word_sensitivity
            if wake_id is not None:
                own.pop(wake_id, None)
                if sensitivity is not None:
                    own[wake_id] = sensitivity
            saved: dict[str, Any] = {"sensitivity": app}
            if own or self._elsewhere:
                saved["wake_words"] = dict(sorted({**self._elsewhere, **own}.items()))
            await asyncio.to_thread(_write_json, self.path, saved)
            if wake_id is None:
                assert sensitivity is not None
                if sensitivity != self.verifier.sensitivity:
                    _LOGGER.info("Sensitivity: %s", sensitivity)
                self.verifier.set_sensitivity(sensitivity)
            else:
                _LOGGER.info("Sensitivity of %s: %s", wake_id, sensitivity or "the app's")
                self.verifier.set_wake_word_sensitivity(wake_id, sensitivity)
        state = self.state()
        for listener in list(self._listeners):
            listener("state", state)
        return state
