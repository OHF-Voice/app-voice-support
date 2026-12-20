"""lang.py against the Kaldi script it replaces.

The comparison runs Kaldi's own ``utils/prepare_lang.sh`` and needs the
staged tool tree (script/stage_build) and Perl; without them it is skipped,
and the rest still runs.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from voice.kaldi.kaldi import SpeechTools
from voice.kaldi.lang import Dictionary, _add_disambig, _positioned, prepare_lang, read_phone_lines

ROOT = Path(__file__).parent.parent
TOOLS = ROOT / "local" / "wake-kaldi-tools"
MODEL = ROOT / "local" / "wake-kaldi-models" / "en_US-rhasspy"
PHONES = MODEL / "model" / "phones"


def test_positions():
    assert _positioned(("a",)) == ("a_S",)
    assert _positioned(("a", "b")) == ("a_B", "b_E")
    assert _positioned(("a", "b", "c")) == ("a_B", "b_I", "c_E")


def test_disambiguation_marks_shared_and_prefix_pronunciations():
    lexicon = [
        ("ab", ("a_B", "b_E")),
        ("ab2", ("a_B", "b_E")),
        ("abc", ("a_B", "b_I", "c_E")),
        ("a", ("a_B",)),
        ("x", ("x_S",)),
    ]
    out, max_disambig = _add_disambig(lexicon)
    # Two words said the same get #1 and #2; one that starts another's gets
    # #1; one that is neither gets nothing.
    assert out == [
        ("ab", "a_B b_E #1"),
        ("ab2", "a_B b_E #2"),
        ("abc", "a_B b_I c_E"),
        ("a", "a_B #1"),
        ("x", "x_S"),
    ]
    assert max_disambig == 2


def _staged() -> bool:
    return (
        (TOOLS / "kaldi" / "utils" / "prepare_lang.sh").is_file()
        and PHONES.is_dir()
        and shutil.which("perl") is not None
    )


@pytest.mark.skipif(not _staged(), reason="needs the staged Kaldi tools and Perl")
def test_same_output_as_prepare_lang_sh(tmp_path):
    tools = SpeechTools.from_dir(TOOLS)
    entries = [
        ("okay", ("ˈoʊ", "k", "ˈeɪ")),
        ("nabu", ("n", "ˈæ", "b", "u")),
        ("nabu", ("n", "ˈɑ", "b", "u")),
        ("now", ("n", "ˈaʊ")),
        ("knobby", ("n", "ˈɑ", "b", "i")),
        ("no", ("n", "ˈoʊ")),
        ("know", ("n", "ˈoʊ")),
        ("f_ɑ", ("ɑ",)),
        ("f_ɑ", ("ˈɑ",)),
        ("<unk>", ("SPN",)),
        ("<sil>", ("SIL",)),
    ]
    dict_dir = tmp_path / "dict"
    dict_dir.mkdir()
    for name in ("silence_phones.txt", "nonsilence_phones.txt", "optional_silence.txt", "extra_questions.txt"):
        shutil.copy(PHONES / name, dict_dir / name)
    (dict_dir / "lexicon.txt").write_text(
        "".join(f"{w} {' '.join(p)}\n" for w, p in entries), encoding="utf-8"
    )

    work = tmp_path / "work"
    work.mkdir()
    (work / "path.sh").write_text("", encoding="utf-8")
    (work / "utils").symlink_to(tools.egs_utils_dir, target_is_directory=True)
    env = dict(tools.extended_env, LC_ALL="C")
    subprocess.run(
        ["bash", str(tools.egs_utils_dir / "prepare_lang.sh"), str(dict_dir), "<unk>",
         str(tmp_path / "kaldi_tmp"), str(tmp_path / "kaldi")],
        cwd=work, env=env, check=True, capture_output=True,
    )

    prepare_lang(
        Dictionary(
            lexicon=tuple(entries),
            silence_phones=read_phone_lines(PHONES / "silence_phones.txt"),
            nonsilence_phones=read_phone_lines(PHONES / "nonsilence_phones.txt"),
            optional_silence=(PHONES / "optional_silence.txt").read_text(encoding="utf-8").strip(),
        ),
        tmp_path / "python",
        tmp_path / "python_tmp",
        tools,
    )

    for name in (
        "phones.txt",
        "words.txt",
        "L_disambig.fst",
        *(
            f"phones/{base}.{ext}"
            for base in ("silence", "disambig", "optional_silence")
            for ext in ("txt", "int", "csl")
        ),
        "phones/word_boundary.txt",
        "phones/word_boundary.int",
        "phones/wdisambig_phones.int",
        "phones/wdisambig_words.int",
    ):
        expected = (tmp_path / "kaldi" / name).read_bytes()
        assert (tmp_path / "python" / name).read_bytes() == expected, name
    assert os.path.getsize(tmp_path / "python" / "L_disambig.fst") > 0
