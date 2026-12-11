"""A person's edits to the wake words, from the app's page: confusables added
or taken out, and pronunciations added to or taken from a word
(``kaldi.config.WakeWordEdit``).

Kept in ``<data>/wake_words.json`` as changes to what wake.yaml has, not as
whole lists, so that an update's own changes to a wake word still arrive
under them. Graphs built for them go under ``<data>/wake-train``.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from .kaldi import ConfigError, WakeWordEdit
from .wake_debug import _read_json, _write_json

_LOGGER = logging.getLogger(__name__)

FILE = "wake_words.json"
TRAIN_FOLDER = "wake-train"


def read(path: Path) -> dict[str, WakeWordEdit]:
    """The edits in ``path``; one this version cannot read is left out."""
    raw: Any = _read_json(Path(path)) or {}
    if not isinstance(raw, dict):
        _LOGGER.warning("Ignoring %s: not a mapping", path)
        return {}
    edits: dict[str, WakeWordEdit] = {}
    for wake_id, data in raw.items():
        try:
            edit = WakeWordEdit.from_dict(data, str(wake_id))
        except ConfigError as err:
            _LOGGER.warning("Ignoring the edit of %s in %s: %s", wake_id, path, err)
            continue
        if not edit.empty:
            edits[str(wake_id)] = edit
    return edits


def write(path: Path, edits: dict[str, WakeWordEdit]) -> None:
    _write_json(
        Path(path),
        {wake_id: edit.to_dict() for wake_id, edit in sorted(edits.items()) if not edit.empty},
    )
