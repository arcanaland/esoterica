"""McElroy's keywords: the first is lowercased and nothing else changes (TASK-071)"""

from __future__ import annotations

import tomllib
from pathlib import Path

from esoterica_corpus import pipeline
from esoterica_corpus.input import load
from esoterica_corpus.records import Entry
from esoterica_sources.mcelroy.parser import undent

SOURCE = Path(__file__).resolve().parents[2] / "sources" / "mcelroy"


def printed_keywords() -> dict[str, list[str]]:
    """Each card's Keywords line, split but otherwise as the input prints it."""
    source = pipeline.Source.open(SOURCE)
    verdict = load(SOURCE, source.manifest)
    assert verdict.loaded is not None, verdict.detail
    parsed = pipeline.parse(source, verdict.loaded)
    separator = parsed.mapping.raw["sections"]["keywords_separator"]
    lines = verdict.loaded.text.lines
    printed = {}
    for record in parsed.records:
        if isinstance(record, Entry) and record.key == "passages.keywords":
            card_id = record.target.split('"')[1]
            (line_no,) = record.units
            printed[card_id] = [w for w in undent(lines[line_no - 1]).split(separator) if w]
    return printed


def built_keywords() -> dict[str, list[str]]:
    (path,) = (SOURCE / "dist").glob("mcelroy-*.toml")
    cards = tomllib.loads(path.read_text(encoding="utf-8"))["card"]
    return {card_id: card["passages"]["keywords"] for card_id, card in cards.items()}


def test_first_keyword_is_lowercase_and_no_other_changes():
    printed, built = printed_keywords(), built_keywords()
    assert len(built) == 78
    assert printed.keys() == built.keys()
    for card_id, words in built.items():
        first, *rest = printed[card_id]
        assert words[0][:1].islower(), card_id
        assert words == [first[:1].lower() + first[1:], *rest], card_id
