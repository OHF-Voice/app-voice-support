"""A person's edits to the wake words, from the app's page: for Kaldi,
confusables added or taken out and pronunciations added to or taken from a
word (``kaldi.config.WakeWordEdit``); for Parakeet's second opinion, how it
spells the wake word and its rivals (``ctc_wake.WakeWordCtc``).

Kept in ``<data>/wake_words.json`` as changes to what wake.yaml and
``ctc_wake.WAKE_WORDS`` have, not as whole lists, so that an update's own
changes to a wake word still arrive under them. Graphs built for them go
under ``<data>/wake-train``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .kaldi import ConfigError, ListEdit, WakeWordEdit
from .wake_debug import _read_json, _write_json

_LOGGER = logging.getLogger(__name__)

FILE = "wake_words.json"
TRAIN_FOLDER = "wake-train"

KALDI_KEYS = frozenset({"confusables", "pronunciations"})
CTC_KEYS = frozenset({"spellings", "rivals"})


@dataclass(frozen=True)
class WakeEdit:
    """Everything a person changed of one wake word."""

    kaldi: WakeWordEdit = field(default_factory=WakeWordEdit)
    """Its confusables and pronunciations: what its graphs are built from."""

    spellings: ListEdit = field(default_factory=ListEdit)
    """How Parakeet spells it (``ctc_wake.WakeWordCtc.spellings``)."""

    rivals: ListEdit = field(default_factory=ListEdit)
    """Parakeet's rivals for it (``ctc_wake.WakeWordCtc.rivals``)."""

    @staticmethod
    def from_dict(data: Any, wake_id: str) -> "WakeEdit":
        if not isinstance(data, dict) or set(data) - KALDI_KEYS - CTC_KEYS:
            raise ConfigError(
                f"Edit of {wake_id!r}: expected {{confusables, pronunciations, spellings, rivals}}"
            )
        return WakeEdit(
            kaldi=WakeWordEdit.from_dict(
                {key: value for key, value in data.items() if key in KALDI_KEYS}, wake_id
            ),
            spellings=ListEdit.from_dict(
                data.get("spellings") or {}, f"Edit of {wake_id!r}, spellings"
            ),
            rivals=ListEdit.from_dict(data.get("rivals") or {}, f"Edit of {wake_id!r}, rivals"),
        )

    def to_dict(self) -> dict[str, Any]:
        out = self.kaldi.to_dict()
        if not self.spellings.empty:
            out["spellings"] = self.spellings.to_dict()
        if not self.rivals.empty:
            out["rivals"] = self.rivals.to_dict()
        return out

    @property
    def empty(self) -> bool:
        return self.kaldi.empty and self.spellings.empty and self.rivals.empty


def kaldi_edits(edits: dict[str, WakeEdit]) -> dict[str, WakeWordEdit]:
    """What of ``edits`` the wake words' graphs are built from."""
    return {wake_id: edit.kaldi for wake_id, edit in edits.items() if not edit.kaldi.empty}


def read(path: Path) -> dict[str, WakeEdit]:
    """The edits in ``path``; one this version cannot read is left out."""
    raw: Any = _read_json(Path(path)) or {}
    if not isinstance(raw, dict):
        _LOGGER.warning("Ignoring %s: not a mapping", path)
        return {}
    edits: dict[str, WakeEdit] = {}
    for wake_id, data in raw.items():
        try:
            edit = WakeEdit.from_dict(data, str(wake_id))
        except ConfigError as err:
            _LOGGER.warning("Ignoring the edit of %s in %s: %s", wake_id, path, err)
            continue
        if not edit.empty:
            edits[str(wake_id)] = edit
    return edits


def write(path: Path, edits: dict[str, WakeEdit]) -> None:
    _write_json(
        Path(path),
        {wake_id: edit.to_dict() for wake_id, edit in sorted(edits.items()) if not edit.empty},
    )
