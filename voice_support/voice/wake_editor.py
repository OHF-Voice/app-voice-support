"""The wake words as the page edits them (``ui/server.py``): each one's
confusables and the pronunciations of its words, what wake.yaml ships, and
the words of Parakeet's second opinion, what ``ctc_wake.WAKE_WORDS`` ships;
what a person changed of them (``wake_edits``); and the commands that
change them.

A change is applied by the verifier (``KaldiVerifier.apply_edit``): the
wake word's graphs are rebuilt and a decoder started on them while the old
one goes on verifying. That takes about 2 s on a desktop PC; it has not
been timed on a Home Assistant Green. A change to Parakeet's words alone
rebuilds only Parakeet's graphs.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from .ctc_wake import WAKE_WORDS as CTC_WAKE_WORDS
from .ctc_wake import check_spelling
from .kaldi import ConfigError, ListEdit, normalize_text
from .kaldi.config import tokenize_phrase
from .kaldi.lexicon import ModelLexicon
from .wake_edits import WakeEdit
from .wake_kaldi import KaldiVerifier

_LOGGER = logging.getLogger(__name__)

Listener = Callable[[str, Any], None]

EXAMPLE_WORDS: dict[str, dict[str, str]] = {
    "en_US-rhasspy": {
        # Vowels, as the line of nonsilence_phones.txt starts.
        "ɑ": "hot",
        "æ": "cat",
        "ɛ": "bed",
        "i": "see",
        "ɪ": "sit",
        "ɔ": "law",
        "ʊ": "book",
        "ʌ": "cup",
        "u": "food",
        "ə": "about",
        "ɚ": "her",
        "eɪ": "day",
        "aɪ": "my",
        "oʊ": "go",
        "ɔɪ": "boy",
        "aʊ": "how",
        # Consonants.
        "p": "pen",
        "b": "big",
        "t": "top",
        "d": "dog",
        "k": "key",
        "ɡ": "go",
        "t͡ʃ": "chair",
        "d͡ʒ": "jump",
        "f": "fish",
        "v": "very",
        "θ": "thin",
        "ð": "this",
        "s": "sun",
        "z": "zoo",
        "ʃ": "she",
        "ʒ": "measure",
        "h": "hat",
        "l": "let",
        "m": "man",
        "n": "no",
        "ŋ": "sing",
        "ɹ": "red",
        "w": "we",
        "j": "yes",
    },
}
"""A common word for each of a model's phonemes, by the first symbol on its
line of ``nonsilence_phones.txt``, for the page to show how it sounds; its
pronunciation comes from the model's lexicon. Chosen by hand: the model's
own ``phoneme_examples.txt`` gives words like "real" for ɑ and "euro" for
oʊ. ``tests/test_wake_edits.py`` checks each word has its phoneme.
"""


def _listed(shipped: list[str], edit: ListEdit) -> list[dict[str, Any]]:
    """A list as shipped, each entry marked if a person took it out, then
    the entries they added."""
    removed = {normalize_text(t) for t in edit.removed}
    known = {normalize_text(t) for t in shipped}
    return [
        {"text": text, "shipped": True, "removed": normalize_text(text) in removed}
        for text in shipped
    ] + [
        {"text": text, "shipped": False, "removed": False}
        for text in edit.added
        if normalize_text(text) not in known
    ]


class WakeEditor:
    def __init__(self, verifier: KaldiVerifier) -> None:
        self.verifier = verifier
        self._listeners: list[Listener] = []
        self._lexicons: dict[str, ModelLexicon] = {}
        self._phoneme_list: list[dict[str, Any]] | None = None
        verifier.subscribe_edits(self._changed)

    # -- What the page shows ----------------------------------------------

    def state(self) -> dict[str, Any]:
        verifier = self.verifier
        return {
            "editable": verifier.editable,
            "phonemes": self._phonemes(),
            "wake_words": [
                self._wake_word(wake_id)
                for wake_id in verifier.base_config.wake_words
                if wake_id in {w.id for w in verifier.wake_words}
            ],
        }

    def _wake_word(self, wake_id: str) -> dict[str, Any]:
        verifier = self.verifier
        base = verifier.base_config.wake_words[wake_id]
        whole = verifier.edits.get(wake_id) or WakeEdit()
        edit = whole.kaldi
        confusables = _listed([c.text for c in base.confusables], edit.confusables)

        # The wake phrase's words, then any other word given a pronunciation
        # (one an added confusable needed).
        words = [
            word
            for phrase in base.phrases
            for word in phrase.words
            if not word.startswith("_ipa_")
        ]
        words += [w for w in edit.pronunciations if w not in words]
        ctc = CTC_WAKE_WORDS.get(wake_id)
        second_opinion = None
        if ctc is not None:
            partial = set(ctc.partial)
            second_opinion = {
                "spellings": [
                    {**entry, "partial": entry["text"] in partial}
                    for entry in _listed(list(ctc.spellings), whole.spellings)
                ],
                "rivals": _listed(list(ctc.rivals), whole.rivals),
            }
        return {
            "id": wake_id,
            "phrase": base.phrase_text,
            "edited": wake_id in verifier.edits,
            "building": verifier.building(wake_id),
            "error": verifier.edit_errors.get(wake_id),
            "confusables": confusables,
            # None: no second opinion for this wake word.
            "second_opinion": second_opinion,
            "words": [
                {
                    "word": word,
                    "in_phrase": any(word in p.words for p in base.phrases),
                    "pronunciations": self._pronunciations(
                        base.model,
                        base.lexicon.get(word),
                        word,
                        edit.pronunciations.get(word) or ListEdit(),
                    ),
                }
                for word in dict.fromkeys(words)
            ],
            "edit": whole.to_dict(),
        }

    def _pronunciations(
        self, model_id: str, base: tuple[str, ...] | None, word: str, edit: ListEdit
    ) -> list[dict[str, Any]]:
        if base is None:
            base = tuple(self._lexicon(model_id).pronunciations(word))
        removed = {normalize_text(p) for p in edit.removed}
        known = {normalize_text(p) for p in base}
        return [
            {"phonemes": p, "shipped": True, "removed": normalize_text(p) in removed}
            for p in base
        ] + [
            {"phonemes": p, "shipped": False, "removed": False}
            for p in edit.added
            if normalize_text(p) not in known
        ]

    def _phonemes(self) -> list[dict[str, Any]]:
        """The phonemes a pronunciation may use, in the model's order: each
        line of ``nonsilence_phones.txt`` (a sound and its stressed forms)
        with an example word and how the lexicon says it, when there is one."""
        if self._phoneme_list is None:
            models = self.verifier.base_config.models
            if not models:
                return []
            lexicon = self._lexicon(next(iter(models)))
            examples = EXAMPLE_WORDS.get(lexicon.model_data_dir.name, {})
            lines = (lexicon.phones_dir / "nonsilence_phones.txt").read_text(encoding="utf-8")
            phonemes = []
            for line in lines.splitlines():
                symbols = line.split()
                if not symbols:
                    continue
                word = examples.get(symbols[0])
                # The pronunciation that has the sound, of the word's.
                pronunciation = next(
                    (
                        p
                        for p in (lexicon.pronunciations(word) if word else [])
                        if set(p.split()) & set(symbols)
                    ),
                    None,
                )
                phonemes.append(
                    {
                        "symbols": symbols,
                        "example": word if pronunciation else None,
                        "pronunciation": pronunciation,
                    }
                )
            self._phoneme_list = phonemes
        return self._phoneme_list

    def _lexicon(self, model_id: str) -> ModelLexicon:
        lexicon = self._lexicons.get(model_id)
        if lexicon is None:
            lexicon = ModelLexicon(self.verifier.base_config.models[model_id].directory)
            self._lexicons[model_id] = lexicon
        return lexicon

    # -- Commands ------------------------------------------------------------

    def lookup(self, wake_id: str, phrase: str) -> list[dict[str, Any]]:
        """Each word of ``phrase`` and how the wake word would say it: its
        pronunciations as edited, or the lexicon's; none for a word that
        needs one given."""
        base = self.verifier.base_config.wake_words.get(wake_id)
        if base is None:
            raise KeyError(wake_id)
        config = self.verifier.config.wake_words.get(wake_id, base)
        out = []
        for word, inline in tokenize_phrase(phrase):
            if inline is not None:
                out.append({"word": f"/{inline}/", "pronunciations": [inline]})
                continue
            prons = config.lexicon.get(word) or tuple(
                self._lexicon(base.model).pronunciations(word)
            )
            out.append({"word": word, "pronunciations": list(prons)})
        return out

    def check_phonemes(self, wake_id: str, phonemes: str) -> str:
        """``phonemes`` as a pronunciation, or ValueError naming the ones the
        model does not have."""
        base = self.verifier.base_config.wake_words.get(wake_id)
        if base is None:
            raise KeyError(wake_id)
        # Said for the page: the lexicon's own message names a path inside
        # the image.
        split = phonemes.split()
        if not split:
            raise ValueError("no phonemes given")
        known = self._lexicon(base.model).nonsilence_phones
        unknown = list(dict.fromkeys(p for p in split if p not in known))
        if unknown:
            verb = "is not a phoneme" if len(unknown) == 1 else "are not phonemes"
            raise ValueError(f"{' '.join(unknown)} {verb} of this wake word's model")
        return " ".join(split)

    async def set(self, wake_id: str, raw_edit: Any) -> dict[str, Any]:
        """Edit ``wake_id``: the whole edit, as ``state()``'s ``edit``."""
        try:
            edit = WakeEdit.from_dict(raw_edit or {}, wake_id)
        except ConfigError as err:
            raise ValueError(str(err)) from err
        ctc = CTC_WAKE_WORDS.get(wake_id)
        if ctc is None and not (edit.spellings.empty and edit.rivals.empty):
            raise ValueError("this wake word has no second opinion to edit")
        if ctc is not None:
            # Parakeet's words as it writes them: an added one that is not is
            # refused, rather than left out of its graphs without a word.
            for added in (*edit.spellings.added, *edit.rivals.added):
                check_spelling(added)
            if not edit.spellings.apply(list(ctc.spellings)):
                raise ValueError("the wake word needs at least one spelling")
        try:
            await self.verifier.apply_edit(wake_id, edit)
        except ConfigError as err:
            raise ValueError(str(err)) from err
        return self.state()

    async def reset(self, wake_id: str) -> dict[str, Any]:
        await self.verifier.apply_edit(wake_id, None)
        return self.state()

    # -- Listeners -----------------------------------------------------------

    def subscribe(self, listener: Listener) -> Callable[[], None]:
        """Call ``listener("state", state)`` on every change."""
        self._listeners.append(listener)

        def unsubscribe() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return unsubscribe

    def _changed(self) -> None:
        if not self._listeners:
            return
        state = self.state()
        for listener in list(self._listeners):
            listener("state", state)

    def close(self) -> None:
        for lexicon in self._lexicons.values():
            lexicon.close()
        self._lexicons.clear()

