"""5.5 and 4.1.5: artwork entries, the about rows binding them, and a symbol's artwork"""

from __future__ import annotations

import pytest

TARGET = '[card."major_arcana.00"'
ABOUT_A = '{ rel = "about", target = "com.example/deck/a", key = "a" }'
KEYED = (
    'related = [{ rel = "about", target = "land.arcana/pattern/tarot-de-marseille", '
    'key = "marseille", title = "The Marseille Image" }]\n'
)


def found(report) -> list[tuple[str, str]]:
    return [(f.level, f.spec) for f in report.findings]


@pytest.mark.parametrize(
    "body",
    [
        'text = "Ten cups, and no people at all."',
        'label = "The Marseille Ten"\ntext = "Ten cups."',
        'text = ["One paragraph.", "Another."]',
    ],
)
def test_artwork_entry_accepted(validate, meta, body):
    report = validate(f"{TARGET}.artwork.marseille]\n{body}\n", meta=meta + KEYED)
    assert report.findings == []


@pytest.mark.parametrize(
    "body, expected",
    [
        ('label = "No text"', [("E", "5.5")]),
        ('text = ""', [("E", "5.5")]),
        ('text = "t"\nlabel = ""', [("E", "5.5")]),
        ('text = "t"\nartwork = "marseille"', [("W", "5.5")]),
        ('text = "t"\nx_note = "n"', [("W", "5.5")]),
    ],
)
def test_artwork_entry_rejected(validate, meta, body, expected):
    report = validate(f"{TARGET}.artwork.marseille]\n{body}\n", meta=meta + KEYED)
    assert found(report) == expected


def test_artwork_entry_is_a_table(validate, meta):
    report = validate(f'{TARGET}.artwork]\nmarseille = "Ten cups."\n', meta=meta + KEYED)
    assert found(report) == [("E", "5.5")]


def test_artwork_key_is_a_custom_name(validate, meta):
    report = validate(f'{TARGET}.artwork.Marseille]\ntext = "t"\n', meta=meta + KEYED)
    assert found(report) == [("E", "5.5")]


def test_unbound_artwork_key_warns(validate):
    """Not an error: the entry is shown without saying whose artwork it is."""
    report = validate(f'{TARGET}.artwork.marseille]\ntext = "t"\n')
    assert found(report) == [("W", "5.5")]


def test_artwork_on_a_group(validate, meta):
    body = '[group.arcana.major.artwork.marseille]\ntext = "Woodcut, coloured by stencil."\n'
    assert validate(body, meta=meta + KEYED).findings == []


def test_symbol_artwork_bound(validate, meta):
    body = f'{TARGET}.symbols.dog]\ntext = "A dog."\nartwork = "marseille"\n'
    assert validate(body, meta=meta + KEYED).findings == []


@pytest.mark.parametrize(
    "line, expected",
    [("artwork = 1", [("E", "5.4")]), ('artwork = "thoth"', [("W", "5.4")])],
)
def test_symbol_artwork_rejected(validate, meta, line, expected):
    body = f'{TARGET}.symbols.dog]\ntext = "A dog."\n{line}\n'
    assert found(validate(body, meta=meta + KEYED)) == expected


@pytest.mark.parametrize(
    "rows, expected",
    [
        (
            '{ rel = "about", target = "com.example/deck/a", key = "Bad" }',
            [("E", "4.1.5")],
        ),
        (
            (f'{ABOUT_A}, {{ rel = "about", target = "com.example/deck/b", key = "a" }}'),
            [("E", "4.1.5")],
        ),
        (
            '{ rel = "pattern", target = "land.arcana/pattern/rider-waite-smith", key = "a" }',
            [("W", "4.1.5")],
        ),
        (
            (f'{ABOUT_A}, {{ rel = "about", target = "com.example/deck/b", key = "b" }}'),
            [],
        ),
    ],
)
def test_related_key(validate, meta, rows, expected):
    report = validate(meta=meta + f"related = [{rows}]\n")
    assert found(report) == expected
