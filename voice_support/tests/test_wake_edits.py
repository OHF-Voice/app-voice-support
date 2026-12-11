"""A person's edits to the wake words: how they are kept, how they change the
config, Parakeet's rivals, and -- with the Kaldi tools staged -- the
verifier rebuilding a wake word while it runs."""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from voice import ctc_wake, wake_edits  # noqa: E402
from voice.kaldi import ConfigError, ListEdit, WakeWordEdit, load_config  # noqa: E402

ROOT = Path(__file__).parent.parent


# -- The edits themselves ---------------------------------------------------


def test_a_list_edit_removes_by_text_and_adds_once():
    edit = ListEdit(added=("Okay  Jaws", "okay nemo"), removed=("OKAY Jars",))
    assert edit.apply(["okay jars", "okay nemo", "okay java"]) == [
        "okay nemo",
        "okay java",
        "Okay  Jaws",
    ]


def test_an_edit_survives_being_saved(tmp_path):
    edit = WakeWordEdit.from_dict(
        {
            "confusables": {"added": ["hey  jaws "], "removed": ["hey jars"]},
            "pronunciations": {"Jarvis": {"added": ["d͡ʒ ˈɑ ɹ v ɪ s"]}, "nabu": {}},
        },
        "hey_jarvis",
    )
    # Spacing is tidied, the word lowercased, and an empty change dropped.
    assert edit.confusables.added == ("hey jaws",)
    assert set(edit.pronunciations) == {"jarvis"}

    path = tmp_path / wake_edits.FILE
    wake_edits.write(path, {"hey_jarvis": edit, "okay_nabu": WakeWordEdit()})
    assert set(json.loads(path.read_text(encoding="utf-8"))) == {"hey_jarvis"}
    assert wake_edits.read(path) == {"hey_jarvis": edit}


def test_an_edit_this_version_cannot_read_is_left_out(tmp_path):
    path = tmp_path / wake_edits.FILE
    path.write_text(
        json.dumps(
            {
                "hey_jarvis": {"confusables": {"added": ["hey jaws"]}},
                "okay_nabu": {"something_new": True},
                "hey_mycroft": {"confusables": {"added": "not a list"}},
            }
        ),
        encoding="utf-8",
    )
    assert set(wake_edits.read(path)) == {"hey_jarvis"}
    assert wake_edits.read(tmp_path / "missing.json") == {}


# -- What an edit does to the config ------------------------------------------

PHONES = ("ˈoʊ", "k", "ˈeɪ", "n", "ˈæ", "b", "u", "i", "ˈaʊ", "ɑ", "ˈɑ")
LEXICON = {
    "okay": ["ˈoʊ k ˈeɪ"],
    "nabu": ["n ˈæ b u"],
    "now": ["n ˈaʊ"],
    "nabby": ["n ˈæ b i"],
}


@pytest.fixture
def config_path(tmp_path):
    """A wake.yaml and a model with just enough lexicon to load it."""
    model = tmp_path / "model"
    phones = model / "model" / "phones"
    phones.mkdir(parents=True)
    (phones / "silence_phones.txt").write_text("SIL\nSPN\n", encoding="utf-8")
    (phones / "nonsilence_phones.txt").write_text(
        "".join(f"{p}\n" for p in PHONES), encoding="utf-8"
    )
    with sqlite3.connect(model / "lexicon.db") as db:
        db.execute("CREATE TABLE word_phonemes (word TEXT, phonemes TEXT, pron_order INT)")
        db.executemany(
            "INSERT INTO word_phonemes VALUES (?, ?, ?)",
            [(w, p, i) for w, prons in LEXICON.items() for i, p in enumerate(prons)],
        )
    path = tmp_path / "wake.yaml"
    path.write_text(
        f"""
models:
  m:
    directory: {model}
wake_words:
  okay_nabu:
    model: m
    phrases: [okay nabu]
    confusables: [okay now, okay nabby]
    pronunciations:
      nabu: [n ˈæ b u, n ˈɑ b u]
""",
        encoding="utf-8",
    )
    return path


def _edit(**data):
    return {"okay_nabu": WakeWordEdit.from_dict(data, "okay_nabu")}


def test_confusables_are_taken_out_and_added(config_path):
    config = load_config(
        config_path,
        _edit(confusables={"removed": ["okay now"], "added": ["okay okay"]}),
    )
    texts = [c.text for c in config.wake_words["okay_nabu"].confusables]
    assert texts == ["okay nabby", "okay okay"]


def test_a_new_word_needs_its_pronunciation(config_path):
    with pytest.raises(ConfigError, match="'gnu', which is not in the m lexicon"):
        load_config(config_path, _edit(confusables={"added": ["okay gnu"]}))

    config = load_config(
        config_path,
        _edit(
            confusables={"added": ["okay gnu"]},
            pronunciations={"gnu": {"added": ["n u"]}},
        ),
    )
    wake = config.wake_words["okay_nabu"]
    assert wake.lexicon["gnu"] == ("n u",)


def test_pronunciations_are_added_to_and_taken_from_what_the_file_gives(config_path):
    config = load_config(
        config_path,
        _edit(pronunciations={"nabu": {"added": ["n ɑ b u"], "removed": ["n ˈɑ b u"]}}),
    )
    assert config.wake_words["okay_nabu"].lexicon["nabu"] == ("n ˈæ b u", "n ɑ b u")

    # A word the file says nothing about starts from the lexicon.
    config = load_config(config_path, _edit(pronunciations={"okay": {"added": ["k ˈeɪ"]}}))
    assert config.wake_words["okay_nabu"].lexicon["okay"] == ("ˈoʊ k ˈeɪ", "k ˈeɪ")


def test_a_word_cannot_lose_every_pronunciation(config_path):
    with pytest.raises(ConfigError, match="needs at least one pronunciation"):
        load_config(
            config_path,
            _edit(pronunciations={"okay": {"removed": ["ˈoʊ k ˈeɪ"]}}),
        )


def test_a_phoneme_the_model_does_not_have_is_refused(config_path):
    with pytest.raises(ConfigError, match="not in the model inventory: ʒ"):
        load_config(config_path, _edit(pronunciations={"nabu": {"added": ["n ʒ u"]}}))


def test_the_wake_phrase_cannot_be_its_own_confusable(config_path):
    with pytest.raises(ConfigError, match="both an accepted phrase and a confusable"):
        load_config(config_path, _edit(confusables={"added": ["okay nabu"]}))


def test_a_saved_edit_that_no_longer_loads_leaves_the_wake_word_as_shipped(config_path):
    errors: dict[str, str] = {}
    config = load_config(
        config_path, _edit(confusables={"added": ["okay gnu"]}), errors
    )
    assert "gnu" in errors["okay_nabu"]
    texts = [c.text for c in config.wake_words["okay_nabu"].confusables]
    assert texts == ["okay now", "okay nabby"]


def test_the_page_checks_phonemes_without_naming_paths(config_path):
    from types import SimpleNamespace

    from voice.wake_editor import WakeEditor

    verifier = SimpleNamespace(
        base_config=load_config(config_path), subscribe_edits=lambda listener: None
    )
    editor = WakeEditor(verifier)
    try:
        assert editor.check_phonemes("okay_nabu", "  n ˈæ  b i ") == "n ˈæ b i"
        with pytest.raises(ValueError, match="^ʒ is not a phoneme of this wake word's model$"):
            editor.check_phonemes("okay_nabu", "n ʒ u ʒ")
        # Silence is not something a word is said with.
        with pytest.raises(ValueError, match="^SIL x are not phonemes"):
            editor.check_phonemes("okay_nabu", "n SIL x")
        with pytest.raises(ValueError, match="no phonemes"):
            editor.check_phonemes("okay_nabu", " ")
    finally:
        editor.close()


def _editor_for(models):
    from types import SimpleNamespace

    from voice.wake_editor import WakeEditor

    config = SimpleNamespace(
        models={name: SimpleNamespace(directory=path) for name, path in models.items()},
        wake_words={},
    )
    verifier = SimpleNamespace(
        base_config=config,
        editable=True,
        wake_words=[],
        subscribe_edits=lambda listener: None,
    )
    return WakeEditor(verifier)


def test_the_page_lists_phonemes_with_an_example_word(config_path, monkeypatch):
    from voice import wake_editor

    # The fixture's model has a phoneme to a line; "gnu" is not in its lexicon.
    monkeypatch.setitem(wake_editor.EXAMPLE_WORDS, "model", {"n": "now", "b": "gnu"})
    editor = _editor_for({"m": config_path.parent / "model"})
    try:
        phonemes = {p["symbols"][0]: p for p in editor.state()["phonemes"]}
    finally:
        editor.close()
    assert list(phonemes) == list(PHONES)
    assert phonemes["n"] == {"symbols": ["n"], "example": "now", "pronunciation": "n ˈaʊ"}
    assert phonemes["b"]["example"] is None
    assert phonemes["k"]["example"] is None


MODEL = ROOT / "local" / "wake-kaldi-models" / "en_US-rhasspy"


@pytest.mark.skipif(not MODEL.is_dir(), reason="needs the staged model")
def test_every_phoneme_of_the_shipped_model_has_an_example_word():
    editor = _editor_for({"en_US-rhasspy": MODEL})
    try:
        phonemes = editor.state()["phonemes"]
    finally:
        editor.close()
    assert len(phonemes) == 40
    missing = [p["symbols"][0] for p in phonemes if not p["pronunciation"]]
    assert not missing, f"no example word in the lexicon with {missing}"
    hot = next(p for p in phonemes if p["symbols"][0] == "ɑ")
    assert (hot["example"], hot["pronunciation"]) == ("hot", "h ˈɑ t")


# -- Parakeet's rivals ------------------------------------------------------------


class Ratio:
    def __init__(self, phrase, threshold=None, rivals=()):
        self.phrase, self.threshold, self.rivals = phrase, threshold, tuple(rivals)
        self.trained = False

    def train(self, model):
        self.trained = True


def test_rivals_follow_the_confusables_people_change(monkeypatch):
    monkeypatch.setattr(ctc_wake, "WakeRatio", Ratio)
    wake = ctc_wake.CtcWake(model=None, wake_words={})
    shipped = ctc_wake.WAKE_WORDS["okay_nabu"]
    wake.wake_words = {"okay_nabu": shipped}
    wake._ratios = {"okay_nabu": Ratio("okay nabu", 1.1, shipped.rivals)}

    wake.edit_rivals(
        "okay_nabu",
        # A spelling of the wake word and a phrase in phonemes never become
        # rivals.
        added=("Okay Jabber", "okay now", "okay /n ˈæ b i/"),
        removed=("okay naruto",),
    )
    rivals = wake._ratios["okay_nabu"].rivals
    assert "okay naruto" not in rivals
    assert rivals[-1] == "okay jabber"
    assert len(rivals) == len(shipped.rivals)
    assert wake._ratios["okay_nabu"].trained

    wake.edit_rivals("okay_nabu")
    assert wake._ratios["okay_nabu"].rivals == shipped.rivals


# -- The verifier, with the Kaldi tools ----------------------------------------------


def _staged() -> bool:
    from voice.kaldi import SpeechTools

    tools = SpeechTools.from_dir(ROOT / "local" / "wake-kaldi-tools")
    return tools.can_build_graphs() and (ROOT / "local" / "wake-kaldi-models").is_dir()


@pytest.mark.skipif(not _staged(), reason="needs the staged Kaldi tools")
async def test_an_edit_is_built_applied_kept_and_undone(tmp_path):
    from voice.verify import SPLIT_KALDI
    from voice.wake_kaldi import KaldiVerifier

    data = tmp_path / "data"
    verifier = KaldiVerifier(
        ROOT / "wake.yaml", train_dir=tmp_path / "train", split=SPLIT_KALDI, edits_dir=data
    )
    await verifier.start()
    try:
        assert verifier.editable
        before = verifier._decodes["hey_jarvis"]
        edit = WakeWordEdit(confusables=ListEdit(removed=("hey jars",)))
        await verifier.apply_edit("hey_jarvis", edit)

        assert verifier.edits == {"hey_jarvis": edit}
        assert wake_edits.read(data / wake_edits.FILE) == {"hey_jarvis": edit}
        texts = [c.text for c in verifier.config.wake_words["hey_jarvis"].confusables]
        assert "hey jars" not in texts
        assert verifier._decodes["hey_jarvis"] is not before
        (build,) = (data / wake_edits.TRAIN_FOLDER).iterdir()

        # A wake word that cannot be is refused, and nothing changes.
        with pytest.raises(ConfigError):
            await verifier.apply_edit(
                "hey_jarvis", WakeWordEdit(confusables=ListEdit(added=("hey qwzx",)))
            )
        assert verifier.edits == {"hey_jarvis": edit}

        await verifier.apply_edit("hey_jarvis", None)
        assert verifier.edits == {}
        assert wake_edits.read(data / wake_edits.FILE) == {}
        assert not build.exists()
    finally:
        await verifier.stop()


# -- The page ----------------------------------------------------------------------


class FakeEditor:
    """What the page server needs of a ``WakeEditor``."""

    def __init__(self):
        self.listeners = []
        self.edits = {}

    def state(self):
        return {"editable": True, "phonemes": [], "wake_words": [], "edits": self.edits}

    def subscribe(self, listener):
        self.listeners.append(listener)
        return lambda: self.listeners.remove(listener)

    def lookup(self, wake_id, phrase):
        return [{"word": w, "pronunciations": []} for w in phrase.split()]

    def check_phonemes(self, wake_id, phonemes):
        if "ʒ" in phonemes:
            raise ValueError("not in the inventory: ʒ")
        return phonemes

    async def set(self, wake_id, edit):
        try:
            WakeWordEdit.from_dict(edit, wake_id)
        except ConfigError as err:
            # As WakeEditor does.
            raise ValueError(str(err)) from err
        self.edits[wake_id] = edit
        for listener in self.listeners:
            listener("state", self.state())
        return self.state()

    async def reset(self, wake_id):
        return await self.set(wake_id, {})


async def test_the_page_is_told_the_wake_words_and_can_edit_them(tmp_path):
    from aiohttp import ClientSession
    from aiohttp.test_utils import TestServer

    from voice.ui.server import build_ui_app
    from voice.wake_debug import WakeDebug

    editor = FakeEditor()
    app = build_ui_app(WakeDebug(tmp_path / "wake_debug"), None, "1.0", wake_editor=editor)
    async with TestServer(app) as server, ClientSession() as session:
        async with session.ws_connect(server.make_url("/ws")) as websocket:
            await websocket.receive_json()

            async def ask(message_id, command, **args):
                await websocket.send_json(
                    {"command": command, "message_id": message_id, "args": args}
                )
                while True:
                    message = await websocket.receive_json()
                    if message.get("message_id") == message_id and "event" not in message:
                        return message

            await websocket.send_json({"command": "subscribe", "message_id": "1"})
            events = []
            while not any(e.get("event") == "wake_words/state" for e in events):
                events.append(await websocket.receive_json())
            assert events[-1]["data"]["editable"] is True

            looked_up = await ask("2", "wake_words/lookup", wake_word="okay_nabu", phrase="okay gnu")
            assert [w["word"] for w in looked_up["result"]] == ["okay", "gnu"]

            bad = await ask("3", "wake_words/check_phonemes", wake_word="okay_nabu", phonemes="n ʒ u")
            assert bad["error_code"] == "invalid_args"

            edit = {"confusables": {"added": ["okay gnu"], "removed": []}}
            done = await ask("4", "wake_words/set", wake_word="okay_nabu", edit=edit)
            assert done["result"]["edits"] == {"okay_nabu": edit}

            broken = await ask("5", "wake_words/set", wake_word="okay_nabu", edit={"what": 1})
            assert broken["error_code"] == "invalid_args"

            reset = await ask("6", "wake_words/reset", wake_word="okay_nabu")
            assert reset["result"]["edits"] == {"okay_nabu": {}}
