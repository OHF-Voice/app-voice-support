"""Load selected, prebuilt wake-word profiles from a local catalog directory."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from pathlib import Path
import re
import signal

from .kaldi.config import ConfigError, ServiceConfig, load_config
from .wake_kaldi import KaldiVerifier

_LOGGER = logging.getLogger(__name__)


def _read_bundle(root: Path, wake_id: str, digest: str) -> ServiceConfig:
    if not re.fullmatch(r"[a-z0-9_]{1,63}", wake_id):
        raise ValueError("Invalid prepared wake-word ID")
    bundle = root / wake_id
    record_path = bundle / "bundle.json"
    if bundle.is_symlink() or record_path.is_symlink():
        raise ValueError("Expected a local wake-word package directory")
    record = record_path.read_bytes()
    if hashlib.sha256(record).hexdigest() != digest:
        raise ValueError("Prepared metadata does not match the requested digest")
    metadata = json.loads(record)
    if metadata["version"] != 1 or metadata["id"] != wake_id:
        raise ValueError("Invalid prepared wake-word package metadata")
    files = metadata["files"]
    if "wake.yaml" not in files:
        raise ValueError("Missing verifier configuration")
    for relative, expected in files.items():
        path = bundle / relative
        if (
            relative in {
                f"custom_wake_words/{wake_id}.json",
                f"custom_wake_words/{wake_id}.tflite",
            }
            and not path.exists()
        ):
            path = bundle / path.name
        if path.is_symlink() or not path.resolve().is_relative_to(bundle.resolve()):
            raise ValueError("Prepared file is outside its package directory")
        data = path.read_bytes()
        if expected != {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}:
            raise ValueError(f"Prepared file failed verification: {relative}")
    config = load_config(bundle / "wake.yaml")
    config.train_dir = bundle / "graphs"
    return config


class PreparedCatalog:
    """Handle local activation requests without restarting the voice server."""

    def __init__(self, verifier: KaldiVerifier, root: Path) -> None:
        self.verifier = verifier
        self.root = root
        self._loaded: dict[str, str] = {}
        self._refresh = asyncio.Event()
        self._refresh.set()
        self._closing = False
        self._loop = asyncio.get_running_loop()
        self._loop.add_signal_handler(signal.SIGHUP, self._refresh.set)
        self._task = asyncio.create_task(self._run(), name="voice-prepared-catalog")

    def loaded_digests(self) -> dict[str, str]:
        """Return package identities after their verifiers started."""
        return self._loaded.copy()

    async def _run(self) -> None:
        while not self._closing:
            await self._refresh.wait()
            self._refresh.clear()
            if self._closing:
                break
            try:
                requests = await asyncio.to_thread(
                    (self.root / "active.json").read_text, "utf-8"
                )
                selected = json.loads(requests)
                if not isinstance(selected, dict):
                    raise ValueError("Expected a mapping of wake-word IDs to digests")
            except FileNotFoundError:
                continue
            except (OSError, ValueError):
                _LOGGER.exception("Could not read requested prepared wake words")
                continue
            for wake_id, digest in selected.items():
                if self._closing:
                    break
                if self._loaded.get(wake_id) == digest:
                    continue
                try:
                    config = await asyncio.to_thread(
                        _read_bundle, self.root, wake_id, digest
                    )
                    await self.verifier.add_prepared(config, wake_id)
                except (ConfigError, OSError, KeyError, TypeError, ValueError):
                    _LOGGER.exception("Could not load prepared wake word %s", wake_id)
                    continue
                self._loaded[wake_id] = digest
                _LOGGER.info("Prepared wake verifier ready: %s", wake_id)

    async def stop(self) -> None:
        """Finish any decoder startup before shutting down the verifier."""
        self._loop.remove_signal_handler(signal.SIGHUP)
        self._closing = True
        self._refresh.set()
        await self._task
