"""A person's edits to the wake words: how they are kept, how they change the
config, Parakeet's spellings and rivals, and -- with the Kaldi tools staged
-- the verifier rebuilding a wake word while it runs."""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from voice import ctc_wake, wake_edits  # noqa: E402
from voice.kaldi import ConfigError, ListEdit, WakeWordEdit, load_config  # noqa: E402
from voice.wake_edits import WakeEdit  # noqa: E402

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
    edit = WakeEdit.from_dict(
        {
            "confusables": {"added": ["hey  jaws "], "removed": ["hey jars"]},
            "pronunciations": {"Jarvis": {"added": ["d͡ʒ ˈɑ ɹ v ɪ s"]}, "nabu": {}},
            "spellings": {"added": ["hey jarvy"]},
            "rivals": {"removed": ["hey travis"]},
        },
        "hey_jarvis",
    )
    # Spacing is tidied, the word lowercased, and an empty change dropped.
    assert edit.kaldi.confusables.added == ("hey jaws",)
    assert set(edit.kaldi.pronunciations) == {"jarvis"}
    assert edit.spellings.added == ("hey jarvy",)
    assert edit.rivals.removed == ("hey travis",)

    path = tmp_path / wake_edits.FILE
    wake_edits.write(path, {"hey_jarvis": edit, "okay_nabu": WakeEdit()})
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert set(saved) == {"hey_jarvis"}
    assert set(saved["hey_jarvis"]) == {"confusables", "pronunciations", "spellings", "rivals"}
    assert wake_edits.read(path) == {"hey_jarvis": edit}


def test_only_kaldis_part_of_an_edit_reaches_its_config():
    words = WakeEdit(rivals=ListEdit(added=("okay nobby",)))
    both = WakeEdit(kaldi=WakeWordEdit(confusables=ListEdit(added=("okay nobby",))))
    assert not words.empty
    assert wake_edits.kaldi_edits({"okay_nabu": words, "hey_jarvis": both}) == {
        "hey_jarvis": both.kaldi
    }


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


class Applying:
    """What ``WakeEditor.set`` needs of the verifier, remembering edits."""

    def __init__(self, config_path):
        self.base_config = load_config(config_path)
        self.applied = []

    def subscribe_edits(self, listener):
        return lambda: None

    async def apply_edit(self, wake_id, edit):
        self.applied.append((wake_id, edit))


async def test_the_page_checks_parakeets_words_before_saving(config_path, monkeypatch):
    from voice.wake_editor import WakeEditor

    verifier = Applying(config_path)
    editor = WakeEditor(verifier)
    monkeypatch.setattr(editor, "state", lambda: {})
    try:
        await editor.set(
            "okay_nabu",
            {"spellings": {"added": ["okay nabbu"]}, "rivals": {"added": ["okay nobody's"]}},
        )
        (_, edit), = verifier.applied
        assert edit.spellings.added == ("okay nabbu",)

        # What Parakeet cannot write, refused before anything is built.
        for words in ("okay /n ˈæ b i/", "okay 2", "okay naбу"):
            with pytest.raises(ValueError, match="not written in letters a to z"):
                await editor.set("okay_nabu", {"rivals": {"added": [words]}})
        with pytest.raises(ValueError, match="'okay nabu' is the spelling the second opinion"):
            await editor.set("okay_nabu", {"spellings": {"removed": ["Okay Nabu"]}})
        # A wake word with no second opinion has no words to edit.
        monkeypatch.delitem(ctc_wake.WAKE_WORDS, "okay_nabu")
        with pytest.raises(ValueError, match="no second opinion"):
            await editor.set("okay_nabu", {"rivals": {"added": ["okay nobby"]}})
        assert len(verifier.applied) == 1
    finally:
        editor.close()


def test_the_page_shows_parakeets_words_as_shipped_and_as_edited(config_path):
    from voice.wake_editor import WakeEditor

    verifier = SimpleNamespace(
        base_config=load_config(config_path),
        config=None,
        editable=True,
        wake_words=[SimpleNamespace(id="okay_nabu")],
        edits={
            "okay_nabu": WakeEdit(
                spellings=ListEdit(added=("okay nabbu",), removed=("ok nabu",)),
                rivals=ListEdit(added=("okay nobby",), removed=("okay naruto",)),
            )
        },
        edit_errors={},
        building=lambda wake_id: False,
        subscribe_edits=lambda listener: None,
    )
    editor = WakeEditor(verifier)
    try:
        (wake,) = editor.state()["wake_words"]
    finally:
        editor.close()
    shipped = ctc_wake.WAKE_WORDS["okay_nabu"]
    spellings = wake["second_opinion"]["spellings"]
    assert [s["text"] for s in spellings] == [*shipped.spellings, "okay nabbu"]
    assert [s["text"] for s in spellings if s["removed"]] == ["ok nabu"]
    rivals = wake["second_opinion"]["rivals"]
    assert rivals[-1] == {"text": "okay nobby", "shipped": False, "removed": False}
    assert [r["text"] for r in rivals if r["removed"]] == ["okay naruto"]
    assert wake["edit"]["rivals"] == {"added": ["okay nobby"], "removed": ["okay naruto"]}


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


# -- Parakeet's spellings and rivals ------------------------------------------------


class Ratio:
    def __init__(self, phrase, threshold=None, rivals=()):
        self.phrase, self.threshold, self.rivals = phrase, threshold, tuple(rivals)
        self.trained = False

    def train(self, model):
        self.trained = True


class Placer:
    def __init__(self, config, vocab, language):
        self.spellings = config


def _ctc(monkeypatch):
    monkeypatch.setattr(ctc_wake, "WakeRatio", Ratio)
    monkeypatch.setattr(ctc_wake, "WakeVerifier", Placer)
    monkeypatch.setattr(ctc_wake, "WakeConfig", lambda spellings, scoring: spellings)
    shipped = ctc_wake.WAKE_WORDS["okay_nabu"]
    return ctc_wake.CtcWake(SimpleNamespace(vocab=None), {"okay_nabu": shipped}), shipped


def test_parakeets_words_follow_the_edit(monkeypatch):
    wake, shipped = _ctc(monkeypatch)
    assert wake._ratios["okay_nabu"].phrase == "okay nabu"
    assert wake._ratios["okay_nabu"].rivals == shipped.rivals

    spellings = ListEdit(added=("Okay  Nabbu",), removed=("ok nabu",))
    rivals = ListEdit(added=("okay jabber", "okay nabbu"), removed=("okay naruto",))
    wake.edit("okay_nabu", spellings, rivals)
    ratio = wake._ratios["okay_nabu"]
    assert ratio.trained
    # Every spelling places the end of the wake word.
    assert wake.spellings("okay_nabu") == (
        "okay nabu",
        "okay naboo",
        "ok naboo",
        "okay now",
        "okay nabbu",
    )
    assert wake._placers["okay_nabu"].spellings == wake.spellings("okay_nabu")
    # A spelling of the wake word is never its own rival.
    assert "okay naruto" not in ratio.rivals
    assert ratio.rivals[-1] == "okay jabber"
    assert "okay nabbu" not in ratio.rivals

    # The same words again build nothing.
    wake.edit("okay_nabu", spellings, rivals)
    assert wake._ratios["okay_nabu"] is ratio

    wake.edit("okay_nabu")
    assert wake._ratios["okay_nabu"].phrase == "okay nabu"
    assert wake._ratios["okay_nabu"].rivals == shipped.rivals


def test_placement_ends_the_phrase_no_earlier_than_kaldi(monkeypatch):
    """Why no spelling is marked as only the start of the wake word: "okay
    now" found ending inside "okay na|bu" still places the command after
    Kaldi's end of the phrase."""
    from voice.ctc_wake import KALDI_LEAD, CtcWake, Encoded

    class Placing:
        def verify_log_probs(self, log_probs, frame_seconds, max_end):
            return SimpleNamespace(phrase="okay now", end=9)

    placed, spelled = CtcWake._place(
        Placing(), Encoded(log_probs=None, frame_seconds=0.04), 0.0, 0.8
    )
    assert (placed, spelled) == (pytest.approx(0.8 + KALDI_LEAD), "okay now")


def test_the_scored_spelling_stays(monkeypatch):
    """Its thresholds were set for it, and with the rest taken out the next
    would be "okay now", which the score must never be read as."""
    wake, shipped = _ctc(monkeypatch)
    wake.edit("okay_nabu", ListEdit(removed=shipped.spellings))
    assert wake.spellings("okay_nabu") == ("okay nabu",)
    assert wake._ratios["okay_nabu"].phrase == "okay nabu"


def test_parakeets_vocabulary_spells_every_letter():
    """``check_spelling`` lets through letters and the apostrophe: each one
    must be a piece of Parakeet's vocabulary, or a word could pass the page
    and be left out of the graphs."""
    tokens = ROOT / "var" / "models" / "parakeet-tdt_ctc-110m-en-int8" / "tokens.txt"
    if not tokens.is_file():
        pytest.skip("needs Parakeet's model in var/models")
    pieces = {line.split()[0] for line in tokens.read_text(encoding="utf-8").splitlines() if line}
    assert all(letter in pieces for letter in "abcdefghijklmnopqrstuvwxyz'")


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
        edit = WakeEdit(kaldi=WakeWordEdit(confusables=ListEdit(removed=("hey jars",))))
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
                "hey_jarvis",
                WakeEdit(kaldi=WakeWordEdit(confusables=ListEdit(added=("hey qwzx",)))),
            )
        assert verifier.edits == {"hey_jarvis": edit}

        # Parakeet's words alone: Kaldi's graphs and decoders stay as they
        # are, and Parakeet is given the words.
        given = []
        verifier.ctc = SimpleNamespace(edit=lambda *args: given.append(args))
        decodes, pools = verifier._decodes["hey_jarvis"], list(verifier._shared)
        words = WakeEdit(kaldi=edit.kaldi, rivals=ListEdit(added=("hey jarvy",)))
        await verifier.apply_edit("hey_jarvis", words)
        assert verifier._decodes["hey_jarvis"] is decodes
        assert verifier._shared == pools
        assert verifier.edits == {"hey_jarvis": words}
        assert ("hey_jarvis", ListEdit(), words.rivals) in given
        assert wake_edits.read(data / wake_edits.FILE) == {"hey_jarvis": words}
        verifier.ctc = None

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
            WakeEdit.from_dict(edit, wake_id)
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


# -- Prepared profiles use the same editor as built-in wake words -------------


@pytest.fixture
def prepared(config_path, tmp_path):
    import hashlib

    from voice.kaldi import build_signature
    from voice.kaldi.train import CTM_TAGS, GRAPH_TAGS, graph_dir_for
    from voice.prepared_catalog import _read_bundle

    root = tmp_path.resolve()
    key = "okay_now_v1"
    bundle = root / key
    bundle.mkdir()
    recipe = bundle / "wake.yaml"
    recipe.write_text(
        config_path.read_text().split("wake_words:")[0]
        + """
wake_words:
  okay_now_v1:
    model: m
    names: [okay now]
    phrases: [okay now]
    confusables: [okay nabby]
"""
    )
    graph = graph_dir_for(bundle / "graphs", "m", key)
    signature = build_signature(load_config(recipe).wake_words[key])
    for tag in GRAPH_TAGS:
        directory = graph / f"graph_{tag}"
        directory.mkdir(parents=True)
        (directory / "HCLG.fst").write_bytes(b"graph")
        if tag in CTM_TAGS:
            (directory / "words.txt").write_bytes(b"words")
            phones = graph / "data" / f"lang_{tag}" / "phones"
            phones.mkdir(parents=True)
            (phones / "word_boundary.int").write_bytes(b"boundary")
    (graph / "manifest.json").write_text(json.dumps({"signature": signature}))
    files = {
        str(p.relative_to(bundle)): {
            "size": p.stat().st_size,
            "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
        }
        for p in bundle.rglob("*")
        if p.is_file()
    }

    def read(digest=None):
        record = json.dumps({"version": 1, "id": key, "files": files}).encode()
        (bundle / "bundle.json").write_bytes(record)
        return _read_bundle(
            root, key, digest or hashlib.sha256(record).hexdigest(), load_config(config_path)
        )

    return read, bundle, files


def test_prepared_inventory(prepared):
    read, bundle, files = prepared
    assert read().wake.id == "okay_now_v1"
    with pytest.raises(ValueError, match="digest"):
        read("0" * 64)
    name = next(path for path in files if path.endswith("HCLG.fst"))
    (bundle / name).write_bytes(b"damaged")
    with pytest.raises(ValueError, match="verification"):
        read()
    del files[name]
    with pytest.raises(ValueError, match="Missing graph file"):
        read()


async def test_prepared_editor(config_path, prepared, monkeypatch, tmp_path):
    from voice import wake_kaldi
    from voice.wake_editor import WakeEditor

    read, _, _ = prepared
    profile = read()
    key = profile.wake.id
    paths = {}
    fail = False

    async def train(wake, model, root, tools):
        return root / wake.id

    async def decoders(config, graphs, tools):
        paths.update(graphs)
        return {k: object() for k in graphs if not (fail and k == key)}, [], []

    monkeypatch.setattr(wake_kaldi, "train_wake_word", train)

    def start():
        verifier = wake_kaldi.KaldiVerifier(config_path, edits_dir=tmp_path / "edits")
        verifier._models = {"m": object()}
        verifier._tools = SimpleNamespace(can_build_graphs=lambda: True)
        verifier._decodes = {"okay_nabu": object()}
        monkeypatch.setattr(verifier, "_decoders", decoders)
        return verifier, WakeEditor(verifier)

    verifier, editor = start()
    fail = True
    with pytest.raises(ValueError, match="decoder"):
        await verifier.add_prepared(profile)
    assert key not in verifier.base_config.wake_words
    fail = False
    await verifier.add_prepared(profile)
    assert verifier.knows("okay now")
    assert paths[key] == profile.graph_dir
    with pytest.raises(ValueError, match="overlaps"):
        await verifier.add_prepared(profile)
    await editor.set(key, {"confusables": {"added": ["okay okay"]}})
    assert paths[key] != profile.graph_dir
    fail = True
    with pytest.raises(RuntimeError, match="decoder"):
        await editor.set("okay_nabu", {"confusables": {"removed": ["okay now"]}})
    assert verifier.knows("okay now") and "okay_nabu" not in verifier.edits
    fail = False
    await editor.set("okay_nabu", {"confusables": {"removed": ["okay now"]}})
    assert verifier.knows("okay now")
    verifier, editor = start()
    await verifier.add_prepared(read())
    assert "okay okay" in [c.text for c in verifier.config.wake_words[key].confusables]
    await editor.reset(key)
    assert paths[key] == profile.graph_dir
    assert {w["id"] for w in editor.state()["wake_words"] if w["edited"]} == {"okay_nabu"}


async def test_catalog_retries_on_reload_and_reports_only_ready_profiles(
    prepared, tmp_path, monkeypatch
):
    import asyncio
    import hashlib

    from voice.prepared_catalog import PreparedCatalog

    read, bundle, _ = prepared
    profile = read()
    key = profile.wake.id
    digest = hashlib.sha256((bundle / "bundle.json").read_bytes()).hexdigest()
    active = tmp_path / "active.json"
    active.write_text(json.dumps({"invalid-id": "bad", key: digest}))
    loop = asyncio.get_running_loop()
    signals = {}
    monkeypatch.setattr(loop, "add_signal_handler", signals.__setitem__)
    monkeypatch.setattr(loop, "remove_signal_handler", signals.pop)
    started = asyncio.Event()
    ready = asyncio.Event()
    attempts = []

    async def activate(candidate):
        attempts.append(candidate.wake.id)
        started.set()
        if len(attempts) == 1:
            raise RuntimeError("decoder failed")
        await ready.wait()

    verifier = SimpleNamespace(base_config=load_config(bundle / "wake.yaml"), add_prepared=activate)
    catalog = PreparedCatalog(verifier, tmp_path)
    try:
        await asyncio.wait_for(started.wait(), 5)
        assert catalog.loaded_digests() == {}
        started.clear()
        next(iter(signals.values()))()
        await asyncio.wait_for(started.wait(), 5)
        assert catalog.loaded_digests() == {}
        ready.set()
    finally:
        ready.set()
        await catalog.stop()
    assert attempts == [key, key]
    assert catalog.loaded_digests() == {key: digest}
    assert not signals
