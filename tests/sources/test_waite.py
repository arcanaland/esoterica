"""Waite through the esoterica-corpus pipeline, its normalizer, and its parser's gates"""

from __future__ import annotations

import copy
import tomllib
from pathlib import Path
from typing import Any

import pytest
from esoterica_corpus import document, pipeline
from esoterica_corpus.coverage import cover
from esoterica_corpus.expected import ExpectedError
from esoterica_corpus.input import InputText, load
from esoterica_corpus.ledger import Ledger
from esoterica_corpus.manifest import Drops, Mapping, load_drops, load_mapping
from esoterica_corpus.pipeline import BuildError
from esoterica_corpus.records import Consumed, Entry
from esoterica_corpus.tomlwrite import dumps
from esoterica_sources.waite import WaiteParser
from esoterica_sources.waite.parser import Book, Paragraph, conserve
from esoterica_sources.waite.wikitext import Templates, plain, unfurnish

WAITE = Path(__file__).resolve().parents[2] / "sources/waite"
FOOL = 'card."major_arcana.00"'
STRENGTH = 'card."major_arcana.08"'


# ---------------------------------------------------------------------------
# The real source, built in process. `just check` gates it through the CLI too.
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def text() -> InputText:
    source = pipeline.Source.open(WAITE)
    verdict = load(WAITE, source.manifest)
    assert verdict.loaded is not None, verdict.detail
    return verdict.loaded.text


@pytest.fixture(scope="module")
def parsed() -> pipeline.Parsed:
    source = pipeline.Source.open(WAITE)
    verdict = load(WAITE, source.manifest)
    assert verdict.loaded is not None, verdict.detail
    return pipeline.parse(source, verdict.loaded)


@pytest.fixture(scope="module")
def built(parsed) -> pipeline.Built:
    return pipeline.build(parsed)


@pytest.fixture(scope="module")
def raw() -> dict[str, Any]:
    return load_mapping(WAITE / "mapping.toml").raw


def mapping_of(data: dict[str, Any]) -> Mapping:
    mapping = Mapping.model_validate(data)
    mapping._raw = data
    return mapping


def entries(records) -> dict[tuple[str, str], Entry]:
    return {(r.target, r.key): r for r in records if isinstance(r, Entry)}


def passages(built, card_id: str) -> dict[str, Any]:
    return built.document["card"][card_id]["passages"]


def test_the_committed_dist_is_what_the_pipeline_builds(built):
    assert pipeline.dist_problems(built) == []


def test_the_committed_provenance_is_what_the_pipeline_writes(built):
    committed = (WAITE / "dist/PROVENANCE.toml").read_text(encoding="utf-8")
    assert dumps(built.provenance) == committed


def test_every_input_line_is_mapped_or_dropped(parsed):
    assert pipeline.coverage(parsed).problems == []


def test_meta_is_the_built_file_s_meta(parsed):
    built = (WAITE / "dist" / parsed.mapping.output.filename).read_text(encoding="utf-8")
    meta = document.meta(parsed.source.manifest, parsed.mapping)
    assert meta == tomllib.loads(built)["meta"]


def test_the_received_trumps_are_bound_to_a_keyed_about_row(built):
    related = built.document["meta"]["related"]
    keyed = [r for r in related if r.get("key") == "received"]
    assert keyed == [
        {
            "rel": "about",
            "target": "land.arcana/pattern/tarot-de-marseille",
            "key": "received",
            "title": "The Trumps as Received",
        }
    ]
    # The subject is the pattern, never a deck, so no application scopes by it
    assert {"rel": "about", "target": "land.arcana/pattern/rider-waite-smith"} in related
    assert not any(r["target"].split("/")[1] == "deck" for r in related)


# ---------------------------------------------------------------------------
# Three numberings, one set of cards
# ---------------------------------------------------------------------------


def test_three_numberings_name_the_same_22_cards(parsed):
    found = entries(parsed.records)
    by_section = {
        "I §2": {t for t, k in found if k == "artwork.received"},
        "II §2": {t for t, k in found if k == "passages.text" and "major" in t},
        "III §3": {
            t
            for (t, k), e in found.items()
            if k == "passages" and "major" in t and "advice" in e.value
        },
    }
    majors = {f'card."major_arcana.{n:02d}"' for n in range(22)}
    assert by_section == dict.fromkeys(by_section, majors)


def test_the_fool_and_strength_are_seated_by_name_in_all_three(built):
    fool, strength = passages(built, "major_arcana.00"), passages(built, "major_arcana.08")
    # I §2 prints the Fool as 21 and Strength as 8. Fortitude
    received = {
        n: built.document["card"][f"major_arcana.{n}"]["artwork"]["received"]
        for n in ("00", "08", "21")
    }
    assert received["00"]["label"] == "The Fool, Mate, or Unwise Man"
    assert set(received["08"]) == {"label", "text"}
    assert received["08"]["label"] == "Fortitude"
    assert received["08"]["text"].startswith("This is one of the cardinal virtues")
    # II §2 prints the Fool as ZERO, between XX and XXI
    assert fool["text"].startswith("With light step")
    assert strength["text"].startswith("A woman, over whose head")
    # III §3 prints "Zero. The Fool", between 20 and 21
    assert fool["advice"]["fortune_telling"].startswith("Folly, mania")
    assert strength["advice"]["fortune_telling"].startswith("Power, energy")
    assert received["21"]["label"] == "The World, the Universe, or Time"
    assert "major_arcana.22" not in built.document["card"]


def test_a_received_entry_loses_its_number_and_run_in_title(built):
    """The title is the label, less the punctuation that only separates it (5.4)."""
    magus = built.document["card"]["major_arcana.01"]["artwork"]["received"]
    assert magus["label"] == "The Magus, Magician, or Juggler"
    assert magus["text"].startswith("the caster of the dice and mountebank")
    lovers = built.document["card"]["major_arcana.06"]["artwork"]["received"]
    assert lovers["text"].startswith("This symbol has undergone")
    numbered = [
        card_id
        for card_id, card in built.document["card"].items()
        if "artwork" in card and card["artwork"]["received"]["text"][0].isdigit()
    ]
    assert numbered == []


def test_the_fool_s_number_comes_out_with_its_clause(built):
    """ "21—which, however, … number nothing—" is the Fool's printed number."""
    fool = built.document["card"]["major_arcana.00"]["artwork"]["received"]
    assert fool["text"].startswith("Court de Gebelin places it at the head")


def test_numbers_must_name_exactly_the_cards_printed_with_a_clause(text, raw):
    doctored = copy.deepcopy(raw)
    i2 = next(s for s in doctored["section"] if s["name"] == "I §2")
    fool = i2["numbers"].pop("major_arcana.00")
    with pytest.raises(BuildError, match="number is not in mapping.toml's numbers"):
        list(WaiteParser().parse(text, mapping_of(doctored)))
    i2["numbers"] = {"major_arcana.00": fool, "major_arcana.01": "1. "}
    with pytest.raises(BuildError, match="major_arcana.01's number is not the one"):
        list(WaiteParser().parse(text, mapping_of(doctored)))


# ---------------------------------------------------------------------------
# Carried as printed
# ---------------------------------------------------------------------------


def test_the_two_of_cups_carries_no_reversal(built):
    two = passages(built, "minor_arcana.cups.two")
    assert "fortune_telling" in two["advice"]
    assert "advice" not in two.get("reversed", {})
    # Its III §4 row does print one
    assert two["reversed"] == {"x_additional_meaning": "Passion."}


def test_strength_carries_hierophant_as_printed(built):
    text = passages(built, "major_arcana.08")["text"]
    assert "which we have seen in the card of the Hierophant, is closing" in text
    assert "Magician" not in text.split(".")[0]


def test_a_paragraph_over_a_plate_is_one_passage(parsed, built):
    # The Last Judgment's second paragraph ends on line 662, page 149, and goes
    # on at line 668, after the plate page and a blank page.
    entry = entries(parsed.records)['card."major_arcana.20"', "passages.text"]
    assert {662, 668} <= set(entry.units)
    assert all(n not in entry.units for n in range(663, 668))
    text = passages(built, "major_arcana.20")["text"]
    assert "cannot well be carried further in the present place. What is that" in text


def test_mid_sentence_labels_keep_the_words_before_them(built):
    assert passages(built, "minor_arcana.wands.five")["text"].endswith(
        "It is mimic warfare, and hereto correspond the"
    )
    assert passages(built, "minor_arcana.cups.ace")["text"].endswith(
        "lie behind the Lesser Arcana"
    )


def test_the_semicolon_label_is_a_reversal(built):
    four = passages(built, "minor_arcana.pentacles.four")
    assert four["reversed"]["advice"]["fortune_telling"] == "Suspense, delay, opposition."


def test_a_word_split_over_a_page_is_rejoined(built):
    fool = passages(built, "major_arcana.00")["advice"]["fortune_telling"]
    assert fool.endswith("frenzy, bewrayment.")
    assert passages(built, "major_arcana.10")["advice"]["fortune_telling"].startswith(
        "Destiny, fortune,"
    )


def test_the_general_essays_and_the_closing_notes_are_not_carried(parsed, built):
    """I §1, I §4, II §1, and the closes of III §2 and III §4 go to drops.toml."""
    assert "all" not in built.document["group"]
    minor = built.document["group"]["arcana"]["minor"]["passages"]
    assert set(minor) == {"x_the_four_suits", "x_distinction"}
    claimed = {n for r in parsed.records for n in r.units}
    for n in (*range(107, 150), *range(254, 342), *range(347, 392), 1187, 1374, 1376, 1378):
        assert n not in claimed


def test_a_closing_must_be_routed_or_dropped(text, raw):
    """Without `closing`, text after III §4's last row fails the build."""
    doctored = copy.deepcopy(raw)
    iii4 = next(s for s in doctored["section"] if s["name"] == "III §4")
    del iii4["closing"]
    with pytest.raises(BuildError, match="line 1374: text after the last entry"):
        list(WaiteParser().parse(text, mapping_of(doctored)))


def test_the_iii_2_preamble_is_read_as_its_heading(parsed):
    claims = {r.units: r.claim for r in parsed.records if isinstance(r, Consumed)}
    assert claims[(742,)] == "III §2 heading, continued"


def test_recurrence_rows_go_to_their_rank(built):
    ace = built.document["group"]["ranks"]["ace"]["passages"]
    assert ace["x_recurrence"].startswith("4 Aces = favourable chance;")
    assert ace["reversed"]["x_recurrence"].startswith("4 Aces = dishonour;")


# ---------------------------------------------------------------------------
# The normalizer, on real lines
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def templates(raw) -> Templates:
    return Templates(raw["templates"])


def test_furniture_is_removed_within_a_line_and_across_lines(text):
    lines = unfurnish(text.lines)
    # Line 662 ends in furniture, and 668 opens with it
    assert lines[661].endswith("carried further in the")
    assert lines[667].startswith("present place. What is that")
    # Page 12's contents close in furniture that spans two lines
    assert text.line(78).endswith("Greater Keys.}}<noinclude>{{TOC end}}")
    assert text.line(79) == "{{center|xi}}</noinclude>"
    assert lines[77].endswith("Greater Keys.}}")
    assert lines[78] == ""
    assert len(lines) == len(text)


def test_small_capitals_keep_their_printed_case(templates):
    assert (
        templates.render("{{sc|The}} pathology of the poet", "t") == "The pathology of the poet"
    )


def test_hws_and_hwe_render_one_whole_word(templates):
    first = templates.render("frenzy, {{hws|bewray|bewrayment}}", "t")
    second = templates.render("{{hwe|ment|bewrayment}}. ''Reversed:''", "t")
    assert first + second == "frenzy, bewrayment. ''Reversed:''"


def test_the_magician_s_sideways_eight_is_the_printed_sign(templates):
    line = "the figure 8 in a horizontal position {{Rotate|-90|'''8'''}}. About"
    assert templates.render(line, "t").endswith("position ∞. About")
    with pytest.raises(BuildError, match="arguments"):
        templates.render("{{Rotate|90|'''8'''}}", "t")


def test_an_unknown_template_fails_naming_the_line(templates):
    with pytest.raises(BuildError, match=r"line 7: template \{\{ts\}\} is not in"):
        templates.render("{{ts|ac|x}}", "line 7")


def test_plain_drops_emphasis_and_soft_hyphens_and_refuses_residue():
    assert plain("''Divinatory Meanings:'' abun­dance", "t") == "Divinatory Meanings: abundance"
    with pytest.raises(BuildError, match="left in"):
        plain("a <br> b", "t")


# ---------------------------------------------------------------------------
# The gates can fail
# ---------------------------------------------------------------------------


def test_conservation_refuses_a_split_that_loses_text():
    with pytest.raises(BuildError, match="does not conserve"):
        conserve(
            ["Text. ", "''Divinatory Meanings:''", " Up."],
            "Text. ''Divinatory Meanings:'' Up. ''Reversed:'' Down.",
            "line 1",
        )


def test_a_split_that_loses_the_reversed_half_fails(text, raw):
    """What option 1 risks: the line is claimed, so only conservation sees the loss."""
    book = Book(text, raw)
    config = next(s for s in raw["section"] if s["name"] == "III §2")
    paragraph = Paragraph((1,), "A cup. ''Divinatory Meanings:'' Joy. ''Reversed:'' Grief.")
    with pytest.raises(BuildError, match="does not conserve"):
        book.fields(config, "minor_arcana.cups.three", paragraph, "", paragraph.text[:-24])


def doctor(text: InputText, number: int, label: str) -> InputText:
    """A copy of the input with one label deleted from one line. The vendored file is
    hash-gated and never edited."""
    line = text.line(number)
    assert line.count(label) == 1
    return InputText([*text.lines[: number - 1], line.replace(label, ""), *text.lines[number:]])


def rebuild(parsed: pipeline.Parsed, text: InputText) -> pipeline.Built:
    records = tuple(WaiteParser().parse(text, parsed.mapping))
    loaded = type(parsed.loaded)(text, parsed.loaded.record)
    return pipeline.build(
        pipeline.Parsed(parsed.source, loaded, parsed.mapping, records, Ledger.of(records))
    )


def test_a_minor_paragraph_missing_its_reversed_label_fails(text, parsed):
    # Line 1166 is the Three of Pentacles, which prints a reversal
    with pytest.raises(BuildError, match=r"pentacles.three\): lacks \['reversed"):
        rebuild(parsed, doctor(text, 1166, "''Reversed:''"))


def test_an_additional_row_missing_its_reversed_label_fails_expected(text, parsed):
    # Line 1255 is III §4's King of Wands. A row's reversal is optional, so only
    # [expected] can see one go missing.
    with pytest.raises(
        ExpectedError, match=r"reversed.x_additional_meaning: expected 50, built 49"
    ):
        rebuild(parsed, doctor(text, 1255, "''Reversed:''"))


def test_a_template_missing_from_the_table_fails_naming_a_line(text, raw):
    data = copy.deepcopy(raw)
    del data["templates"]["sc"]
    with pytest.raises(BuildError, match=r"line \d+: template \{\{sc\}\} is not in"):
        list(WaiteParser().parse(text, mapping_of(data)))


def test_a_region_missing_from_drops_fails_coverage(text, parsed):
    drops = load_drops(WAITE / "drops.toml")
    fewer = Drops(schema=1, drop=[d for d in drops.drop if d.lines != "1448-1806"])
    result = cover(text, parsed.ledger, fewer)
    assert any("line 1448" in p and "unclaimed" in p for p in result.problems)


def test_a_card_name_outside_the_table_fails(text, raw):
    data = copy.deepcopy(raw)
    section = next(s for s in data["section"] if s["name"] == "II §2")
    del section["names"]["The Fool"]
    with pytest.raises(BuildError, match="'The Fool' is not a card name"):
        list(WaiteParser().parse(text, mapping_of(data)))


@pytest.mark.parametrize(
    ("table", "change", "message"),
    [
        (
            "label_only",
            lambda s: s["label_only"].update({"''Reversed;''": []}),
            "not expected here",
        ),
        ("missing", lambda s: s["missing"].clear(), "lacks"),
        (
            "mid_sentence",
            lambda s: s["mid_sentence"].remove("minor_arcana.cups.ace"),
            "sentence",
        ),
        (
            "mid_sentence",
            lambda s: s["mid_sentence"].append("minor_arcana.cups.king"),
            "sentence",
        ),
    ],
)
def test_iii_2_s_exception_tables_are_exact(text, raw, table, change, message):
    data = copy.deepcopy(raw)
    change(next(s for s in data["section"] if s["name"] == "III §2"))
    with pytest.raises(BuildError, match=message):
        list(WaiteParser().parse(text, mapping_of(data)))


def test_an_unused_page_hyphen_fails(text, raw):
    data = copy.deepcopy(raw)
    data["page_hyphens"]["Tar-ot"] = "Tarot"
    with pytest.raises(BuildError, match="no page break holds"):
        list(WaiteParser().parse(text, mapping_of(data)))
