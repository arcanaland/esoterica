"""McElroy through the esoterica-corpus pipeline, and its parser line by line"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

import pytest
from esoterica_corpus import document, pipeline
from esoterica_corpus.input import InputText, load
from esoterica_corpus.ledger import Ledger, LedgerError
from esoterica_corpus.manifest import Mapping, load_mapping
from esoterica_corpus.pipeline import BuildError
from esoterica_corpus.records import Consumed, Entry
from esoterica_corpus.tomlwrite import dumps
from esoterica_sources.mcelroy import McElroyParser
from esoterica_sources.mcelroy.parser import nest

MCELROY = Path(__file__).resolve().parents[2] / "sources/mcelroy"


# ---------------------------------------------------------------------------
# The real source. Until build.py is retired, this is the gate on the new builder.
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def parsed() -> pipeline.Parsed:
    source = pipeline.Source.open(MCELROY)
    verdict = load(MCELROY, source.manifest)
    assert verdict.loaded is not None, verdict.detail
    return pipeline.parse(source, verdict.loaded)


def test_the_committed_dist_is_what_the_pipeline_builds(parsed):
    assert pipeline.dist_problems(pipeline.build(parsed)) == []


def test_the_committed_provenance_is_what_the_pipeline_writes(parsed):
    built = pipeline.build(parsed)
    committed = (MCELROY / "dist/PROVENANCE.toml").read_text(encoding="utf-8")
    assert dumps(built.provenance) == committed


def test_every_input_line_is_mapped_or_dropped(parsed):
    result = pipeline.coverage(parsed)
    assert result.problems == []


def test_meta_is_the_built_file_s_meta(parsed):
    built = (MCELROY / "dist" / parsed.mapping.output.filename).read_text(encoding="utf-8")
    meta = document.meta(parsed.source.manifest, parsed.mapping)
    assert meta == tomllib.loads(built)["meta"]
    assert list(meta) == list(tomllib.loads(built)["meta"])


# ---------------------------------------------------------------------------
# The parser, a few lines at a time
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def raw() -> dict[str, Any]:
    """The real mapping.toml, less the tables that name lines of the real input."""
    data = dict(load_mapping(MCELROY / "mapping.toml").raw)
    del data["front_matter"], data["group_correspondences"]
    return data


def mapping_of(raw: dict[str, Any], **tables: Any) -> Mapping:
    data = {**raw, **tables}
    mapping = Mapping.model_validate(data)
    mapping._raw = data
    return mapping


def parse(raw: dict[str, Any], *lines: str, **tables: Any) -> list:
    return list(McElroyParser().parse(InputText(lines), mapping_of(raw, **tables)))


def entries(records: list) -> dict[tuple[str, str], tuple]:
    return {(r.target, r.key): (r.value, r.units) for r in records if isinstance(r, Entry)}


FOOL = 'card."major_arcana.00"'


def test_card_and_section_headings_are_structure(raw):
    records = parse(raw, "Trump 0: The Fool", "Keywords", "  Freedom, faith, innocence")
    assert records[:2] == [
        Consumed((1,), FOOL),
        Consumed((2,), f"{FOOL} / Keywords"),
    ]


def test_a_minor_heading_maps_mcelroy_s_suit_name(raw):
    records = parse(raw, "Page of Coins", "Keywords", "  Study, care, attention")
    assert ('card."minor_arcana.pentacles.page"', "passages.keywords") in entries(records)


def test_keywords_lower_only_the_first_term(raw):
    records = parse(raw, "Trump 0: The Fool", "Keywords", "  Freedom, Faith, innocence")
    assert entries(records)[FOOL, "passages.keywords"] == (
        ["freedom", "Faith", "innocence"],
        (3,),
    )


def test_range_of_meaning(raw):
    records = parse(
        raw, "Trump 0: The Fool", "Range of Meaning", "  Light: Up.", "  Shadow: Down."
    )
    found = entries(records)
    assert found[FOOL, "passages.light"] == ("Up.", (3,))
    assert found[FOOL, "passages.shadow"] == ("Down.", (4,))


def test_advice_strips_the_label_and_its_period(raw):
    records = parse(raw, "Trump 0: The Fool", "Advice", "  Work. Do it.", "  When? Soon.")
    found = entries(records)
    assert found[FOOL, "passages.advice.work"] == ("Do it.", (3,))
    assert found[FOOL, "passages.advice.timing"] == ("Soon.", (4,))


def test_questions_are_one_entry_over_every_bullet(raw):
    records = parse(raw, "Trump 0: The Fool", "Questions to Ask", "* Why?", "", "* How?")
    assert entries(records)[FOOL, "passages.questions"] == (["Why?", "How?"], (3, 5))


def test_a_note_joins_its_lines_as_paragraphs(raw):
    records = parse(raw, "Trump 0: The Fool", "Note", "  One.", "  Two.")
    assert entries(records)[FOOL, "passages.x_note"] == ("One.\n\nTwo.", (3, 4))


def test_symbols_are_keyed_by_label_and_the_marseilles_image_is_a_passage(raw):
    records = parse(
        raw,
        "Trump 0: The Fool",
        "Symbols and Insights",
        "  The Dog's Bark. It warns.",
        "  Why Now? Because.",
        "  The Marseilles Image. A whole picture.",
    )
    found = entries(records)
    assert found[FOOL, "symbols.the_dogs_bark"] == (
        {"label": "The Dog's Bark", "text": "It warns."},
        (3,),
    )
    assert found[FOOL, "symbols.why_now"] == ({"label": "Why Now?", "text": "Because."}, (4,))
    assert found[FOOL, "passages.x_marseille_image"] == ("A whole picture.", (5,))


def test_two_symbols_with_one_key_fail(raw):
    with pytest.raises(BuildError, match="collide"):
        parse(raw, "Trump 0: The Fool", "Symbols and Insights", "  Dog. A.", "  Dog! B.")


def test_correspondences_by_target_and_transform(raw):
    records = parse(
        raw,
        "Trump 0: The Fool",
        "Correspondences",
        "  Archetype: The Innocent",
        '  Affirmation: "I leap."',
        "  Elemental: Fire and Air.",
    )
    found = entries(records)
    assert found[FOOL, "correspondences.archetype"] == ("the innocent", (3,))
    assert found[FOOL, "passages.affirmation"] == ("I leap.", (4,))
    assert found[FOOL, "correspondences.x_elemental_dignity"] == ("fire and air", (5,))


def test_a_number_line_is_one_entry_setting_two_keys(raw):
    records = parse(raw, "Trump 0: The Fool", "Correspondences", "  Numbers: 0, the void")
    assert entries(records)[FOOL, "correspondences"] == (
        {"number": 0, "x_numerology": "0, the void"},
        (3,),
    )


def test_a_hebrew_line_carries_its_alternate(raw):
    records = parse(
        raw,
        "Trump 0: The Fool",
        "Correspondences",
        "  Hebrew Alphabet: Aleph/Ox/1, or, in some decks, Shin/Tooth/300",
    )
    assert entries(records)[FOOL, "correspondences"] == (
        {
            "hebrew_letter": "aleph",
            "hebrew_letter_meaning": "ox",
            "hebrew_letter_value": 1,
            "x_hebrew_letter_alt": "shin/tooth/300",
        },
        (3,),
    )


@pytest.mark.parametrize(
    ("printed", "key", "value"),
    [
        ("Mars/Aries", "correspondences", {"planet": "mars", "zodiac": "aries"}),
        ("Leo or Libra", "correspondences.zodiac", "leo or libra"),
        ("Air", "correspondences.element", "air"),
    ],
)
def test_planetary_routes_each_term_by_kind(raw, printed, key, value):
    records = parse(
        raw,
        "Trump 0: The Fool",
        "Correspondences",
        f"  Planetary/Astrological/Elemental: {printed}",
    )
    assert entries(records)[FOOL, key] == (value, (3,))


def test_planetary_refuses_two_terms_of_one_kind_compounded(raw):
    with pytest.raises(BuildError, match="two terms of one kind"):
        parse(
            raw,
            "Trump 0: The Fool",
            "Correspondences",
            "  Planetary/Astrological/Elemental: Mars/Venus/Aries",
        )


def test_an_unknown_correspondence_label_fails(raw):
    with pytest.raises(BuildError, match="unknown Correspondences label"):
        parse(raw, "Trump 0: The Fool", "Correspondences", "  Colour: red")


def test_a_divider_ends_the_card(raw):
    records = parse(raw, "Trump 0: The Fool", "Suit of Wands", "Keywords", "  A, b, c")
    assert entries(records) == {}


def test_a_card_heading_twice_fails(raw):
    with pytest.raises(BuildError, match="appears twice"):
        parse(raw, "Trump 0: The Fool", "Trump 0: The Fool")


def test_front_matter_skips_blanks_and_strips_its_prefix(raw):
    records = parse(
        raw,
        "Dimension of Life: Work",
        "",
        "  Seasons: spring",
        front_matter=[
            {
                "lines": "1-2",
                "target": "group.suits.wands",
                "key": "passages.theme",
                "strip_prefix": "Dimension of Life: ",
            }
        ],
        group_correspondences=[
            {"target": "group.suits.wands", "lines": "3", "values": {"season": "spring"}}
        ],
    )
    found = entries(records)
    assert found["group.suits.wands", "passages.theme"] == ("Work", (1,))
    assert found["group.suits.wands", "correspondences"] == ({"season": "spring"}, (3,))


def test_a_line_claimed_by_a_card_and_the_front_matter_is_a_double_claim(raw):
    records = parse(
        raw,
        "Trump 0: The Fool",
        "Note",
        "  Mine.",
        front_matter=[{"lines": "3", "target": "group.arcana.major", "key": "passages.text"}],
    )
    with pytest.raises(LedgerError, match="claimed twice"):
        Ledger.of(records)


def test_nest_needs_a_shared_table():
    assert nest({"a.b": 1}) == ("a.b", 1)
    assert nest({"a.b": 1, "a.c.d": 2}) == ("a", {"b": 1, "c": {"d": 2}})
    with pytest.raises(BuildError, match="share no table"):
        nest({"a.b": 1, "c.d": 2})
