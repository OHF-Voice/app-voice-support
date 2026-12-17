"""Kaldi's ``utils/prepare_lang.sh``, for the case graph building uses, in
Python.

The script is mostly Perl (``add_lex_disambig.pl``, ``apply_map.pl``,
``sym2int.pl``, the validators), and Perl with the modules it needs is
~50 MB that the image would carry for this alone. What it does here is
small: position-dependent phones, the phone and word tables, disambiguation
symbols, and the lexicon FST, which Kaldi's own ``make_lexicon_fst.py`` still
writes.

Only what ``mkgraph.sh`` and the decoder read is written: ``phones.txt``,
``words.txt``, ``L_disambig.fst`` and, under ``phones/``, the silence,
disambiguation, optional-silence and word-boundary lists. The rest of
``prepare_lang.sh``'s output (``L.fst``, ``topo``, the tree-building sets) is
for training an acoustic model, which nothing here does.

The options are prepare_lang.sh's defaults: position-dependent phones, a
silence probability of 0.5, no pronunciation or silence probabilities in the
lexicon, no unknown-word model, no nonterminals. Graphs built from this
output are byte for byte the ones built from the script's (tests/
test_lang.py, when the Kaldi tools are staged).
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from .kaldi import SpeechTools

SIL_PROB = 0.5
POSITIONS = ("_B", "_E", "_I", "_S")


@dataclass(frozen=True)
class Dictionary:
    """What ``prepare_lang.sh`` reads from its ``<dict-src-dir>``."""

    lexicon: tuple[tuple[str, tuple[str, ...]], ...]
    """``(word, phones)`` in lexicon.txt's order, which the disambiguation
    symbols and the lexicon FST's states follow."""

    silence_phones: tuple[tuple[str, ...], ...]
    """Lines of silence_phones.txt."""

    nonsilence_phones: tuple[tuple[str, ...], ...]
    """Lines of nonsilence_phones.txt (a line holds a phone's stress variants)."""

    optional_silence: str


def read_phone_lines(path: Path) -> tuple[tuple[str, ...], ...]:
    return tuple(
        tuple(line.split())
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.split()
    )


def prepare_lang(
    dictionary: Dictionary, lang_dir: Path, tmp_dir: Path, tools: SpeechTools
) -> None:
    """Write the lang directory ``mkgraph.sh`` builds from; ``tmp_dir`` is
    prepare_lang.sh's ``<tmp-dir>``, outside it."""
    lang_dir = Path(lang_dir)
    phones_dir = lang_dir / "phones"
    tmp_dir = Path(tmp_dir)
    phones_dir.mkdir(parents=True, exist_ok=True)
    tmp_dir.mkdir(parents=True, exist_ok=True)

    # Position-dependent phones: a word's first phone _B, last _E, the ones
    # between _I, and a one-phone word's _S. Silence phones also keep their
    # bare form, since silence between words belongs to none.
    lexicon = [(word, _positioned(phones)) for word, phones in dictionary.lexicon]
    phone_map: dict[str, list[str]] = {}
    for line in dictionary.silence_phones:
        for phone in line:
            phone_map[phone] = [phone, *(phone + p for p in POSITIONS)]
    for line in dictionary.nonsilence_phones:
        for phone in line:
            phone_map[phone] = [phone + p for p in POSITIONS]

    silence = [m for line in dictionary.silence_phones for p in line for m in phone_map[p]]
    nonsilence = [
        m for line in dictionary.nonsilence_phones for p in line for m in phone_map[p]
    ]

    disambiguated, max_disambig = _add_disambig(lexicon)
    # One more for the optional silence in the lexicon FST.
    disambig = [f"#{n}" for n in range(max_disambig + 2)]

    phone_ids = {
        phone: index
        for index, phone in enumerate(["<eps>", *silence, *nonsilence, *disambig])
    }
    # prepare_lang.sh sorts with `sort`, in the C locale the image is built in:
    # byte order, which for UTF-8 is code point order.
    words = sorted({word for word, _ in lexicon})
    for reserved in ("<s>", "</s>"):
        if reserved in words:
            raise ValueError(f"{reserved} is in the vocabulary")
    word_ids = {"<eps>": 0}
    word_ids.update((word, index) for index, word in enumerate(words, start=1))
    for symbol in ("#0", "<s>", "</s>"):
        word_ids[symbol] = len(word_ids)

    _write_table(lang_dir / "phones.txt", phone_ids)
    _write_table(lang_dir / "words.txt", word_ids)

    _write_list(phones_dir / "silence.txt", silence)
    _write_list(phones_dir / "disambig.txt", disambig)
    _write_list(phones_dir / "optional_silence.txt", [dictionary.optional_silence])
    _write_list(phones_dir / "wdisambig.txt", ["#0"])
    for name, phones in (
        ("silence", silence),
        ("disambig", disambig),
        ("optional_silence", [dictionary.optional_silence]),
    ):
        ids = [str(phone_ids[p]) for p in phones]
        _write_list(phones_dir / f"{name}.int", ids)
        (phones_dir / f"{name}.csl").write_text(":".join(ids) + "\n", encoding="utf-8")
    _write_list(phones_dir / "wdisambig_phones.int", [str(phone_ids["#0"])])
    _write_list(phones_dir / "wdisambig_words.int", [str(word_ids["#0"])])

    boundaries = [(p, _boundary(p)) for p in (*silence, *nonsilence)]
    _write_list(phones_dir / "word_boundary.txt", [f"{p} {b}" for p, b in boundaries])
    _write_list(
        phones_dir / "word_boundary.int", [f"{phone_ids[p]} {b}" for p, b in boundaries]
    )

    lexiconp_disambig = tmp_dir / "lexiconp_disambig.txt"
    lexiconp_disambig.write_text(
        "".join(f"{word}\t1.0\t{phones}\n" for word, phones in disambiguated),
        encoding="utf-8",
    )
    tools.run_pipeline(
        [
            sys.executable,
            str(tools.egs_utils_dir / "lang" / "make_lexicon_fst.py"),
            f"--sil-prob={SIL_PROB}",
            f"--sil-phone={dictionary.optional_silence}",
            f"--sil-disambig=#{max_disambig + 1}",
            str(lexiconp_disambig),
        ],
        [
            "fstcompile",
            f"--isymbols={lang_dir / 'phones.txt'}",
            f"--osymbols={lang_dir / 'words.txt'}",
            "--keep_isymbols=false",
            "--keep_osymbols=false",
        ],
        [
            "fstaddselfloops",
            str(phones_dir / "wdisambig_phones.int"),
            str(phones_dir / "wdisambig_words.int"),
        ],
        ["fstarcsort", "--sort_type=olabel", "-", str(lang_dir / "L_disambig.fst")],
    )


def _positioned(phones: tuple[str, ...]) -> tuple[str, ...]:
    if not phones:
        raise ValueError("A pronunciation needs at least one phone")
    if len(phones) == 1:
        return (phones[0] + "_S",)
    return (phones[0] + "_B", *(p + "_I" for p in phones[1:-1]), phones[-1] + "_E")


def _add_disambig(
    lexicon: list[tuple[str, tuple[str, ...]]],
) -> tuple[list[tuple[str, str]], int]:
    """``add_lex_disambig.pl``: a ``#n`` after every pronunciation that is
    another's, or the start of another's, so that the lexicon FST can be
    determinized. Returns the lexicon, phones joined, and the highest ``n``
    (0 when none was needed)."""
    count: dict[tuple[str, ...], int] = {}
    prefixes: set[tuple[str, ...]] = set()
    for _word, phones in lexicon:
        count[phones] = count.get(phones, 0) + 1
        for end in range(len(phones)):
            prefixes.add(phones[:end])

    max_disambig = 0
    last_used: dict[tuple[str, ...], int] = {}
    out: list[tuple[str, str]] = []
    for word, phones in lexicon:
        text = " ".join(phones)
        if phones in prefixes or count[phones] > 1:
            symbol = last_used.get(phones, 0) + 1
            max_disambig = max(max_disambig, symbol)
            last_used[phones] = symbol
            text = f"{text} #{symbol}"
        out.append((word, text))
    return out, max_disambig


def _boundary(phone: str) -> str:
    return {
        "_I": "internal",
        "_B": "begin",
        "_S": "singleton",
        "_E": "end",
    }.get(phone[-2:], "nonword")


def _write_table(path: Path, table: dict[str, int]) -> None:
    path.write_text("".join(f"{k} {v}\n" for k, v in table.items()), encoding="utf-8")


def _write_list(path: Path, lines: list[str]) -> None:
    path.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
