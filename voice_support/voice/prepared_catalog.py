"""Load selected, prebuilt wake-word profiles from a local catalog directory."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import hashlib
import json
import logging
from pathlib import Path
import re
import signal
from typing import TYPE_CHECKING

from .kaldi import (
    ConfigError,
    ServiceConfig,
    WakeWordConfig,
    WakeWordEdit,
    build_signature,
    load_config,
)
from .kaldi.train import CTM_TAGS, GRAPH_TAGS, graph_dir_for

if TYPE_CHECKING:
    from .wake_kaldi import KaldiVerifier

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class PreparedProfile:
    """The package remains the baseline for the existing wake word editor."""

    recipe: Path
    recipe_sha256: str
    graph_dir: Path
    wake: WakeWordConfig

    def edited(self, edits: dict[str, WakeWordEdit], errors: dict[str, str]) -> WakeWordConfig:
        if self.wake.id not in edits:
            return self.wake
        if hashlib.sha256(self.recipe.read_bytes()).hexdigest() != self.recipe_sha256:
            raise ConfigError("Prepared recipe changed on disk")
        config = load_config(self.recipe, {self.wake.id: edits[self.wake.id]}, errors)
        return config.wake_words[self.wake.id]


def _read_bundle(root: Path, wake_id: str, digest: str, running: ServiceConfig) -> PreparedProfile:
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
    if not isinstance(metadata, dict) or metadata["version"] != 1 or metadata["id"] != wake_id:
        raise ValueError("Invalid prepared wake-word package metadata")
    files = metadata["files"]
    if not isinstance(files, dict) or "wake.yaml" not in files:
        raise ValueError("Missing verifier configuration")
    for relative, expected in files.items():
        if Path(relative).is_absolute() or ".." in Path(relative).parts:
            raise ValueError("Invalid package path")
        path = bundle / relative
        if (
            relative
            in {
                f"custom_wake_words/{wake_id}.json",
                f"custom_wake_words/{wake_id}.tflite",
            }
            and not path.exists()
        ):
            path = bundle / path.name
        if not path.is_file() or path.resolve() != path.absolute():
            raise ValueError("Prepared file is outside its package directory")
        data = path.read_bytes()
        if expected != {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}:
            raise ValueError(f"Prepared file failed verification: {relative}")
    config = load_config(bundle / "wake.yaml")
    wake = config.wake_words[wake_id]
    if wake.model not in running.models or config.models[wake.model] != running.models[wake.model]:
        raise ValueError("Prepared graphs need the running acoustic model")
    if config.resolve(wake.phrase_text) is not wake:
        raise ValueError("The spoken phrase must route to the new decoder")
    graph_dir = graph_dir_for(bundle / "graphs", wake.model, wake_id)
    required = ["manifest.json"]
    for tag in GRAPH_TAGS:
        required.append(f"graph_{tag}/HCLG.fst")
    for tag in CTM_TAGS:
        required.extend((f"graph_{tag}/words.txt", f"data/lang_{tag}/phones/word_boundary.int"))
    for name in required:
        if str((graph_dir / name).relative_to(bundle.absolute())) not in files:
            raise ValueError(f"Missing graph file in inventory: {name}")
    manifest = json.loads((graph_dir / "manifest.json").read_bytes())
    if not isinstance(manifest, dict) or manifest.get("signature") != build_signature(wake):
        raise ValueError("Prepared graphs do not match the verifier recipe")
    return PreparedProfile(bundle / "wake.yaml", files["wake.yaml"]["sha256"], graph_dir, wake)


class PreparedCatalog:
    """Handle local activation requests without restarting the voice server."""

    def __init__(self, verifier: KaldiVerifier, root: Path) -> None:
        self.verifier = verifier
        self.root = root.resolve()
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
                requests = await asyncio.to_thread((self.root / "active.json").read_text, "utf-8")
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
                    profile = await asyncio.to_thread(
                        _read_bundle, self.root, wake_id, digest, self.verifier.base_config
                    )
                    await self.verifier.add_prepared(profile)
                except Exception:  # Keep a failed package from stopping future reloads.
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
