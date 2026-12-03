"""5.1's `reversed.` prefix, and 11.4's two rules that read it"""

from __future__ import annotations

import pytest
from esoterica_spec import registry


@pytest.mark.parametrize(
    ("entry_key", "registered", "divinatory"),
    [
        ("reversed.advice.fortune_telling", True, True),
        ("reversed.advice.timing", True, True),
        ("reversed.text", True, False),
        ("reversed.x_anything", True, False),
        ("reversed.nonsense", False, False),
        ("reversed.reversed.text", False, False),
        ("advice.fortune_telling", True, True),
        ("text", True, False),
    ],
)
def test_a_reversed_key_takes_its_key_s_row(entry_key, registered, divinatory):
    assert registry.is_registered("passages", entry_key) is registered
    assert registry.is_divinatory(entry_key) is divinatory


def test_a_correspondence_has_no_reversed_form():
    assert registry.is_registered("correspondences", "element")
    assert not registry.is_registered("correspondences", "reversed.element")


@pytest.mark.parametrize(
    "body",
    [
        '[card."major_arcana.01".passages.reversed.advice]\nfortune_telling = "Delay."',
        '[card."major_arcana.01".passages.reversed]\ntext = "The card, reversed."',
        '[card."major_arcana.01".passages.reversed]\nx_anything = "The author\'s."',
    ],
)
def test_a_reversed_passage_is_clean(validate, body):
    assert validate(body).findings == []


def test_a_reversed_passage_on_a_group_is_clean(validate):
    body = '[group.ranks.ace.passages.reversed]\nx_recurrence = "Obstacles."'
    assert validate(body).findings == []


@pytest.mark.parametrize(
    ("body", "where"),
    [
        (
            '[card."major_arcana.01".passages.reversed]\nnonsense = "x"',
            'card."major_arcana.01".passages.reversed.nonsense',
        ),
        (
            '[card."major_arcana.01".passages]\nreversed = "x"',
            'card."major_arcana.01".passages.reversed',
        ),
        (
            '[card."major_arcana.01".passages.reversed.reversed]\ntext = "x"',
            'card."major_arcana.01".passages.reversed.reversed.text',
        ),
        (
            '[card."major_arcana.01".correspondences.reversed]\nelement = "fire"',
            'card."major_arcana.01".correspondences.reversed.element',
        ),
    ],
)
def test_a_misused_prefix_warns_once(validate, body, where):
    report = validate(body)
    assert [(f.level, f.spec, f.where) for f in report.findings] == [("W", "11.4", where)]


@pytest.mark.parametrize(
    ("body", "fragment"),
    [
        ('[card."major_arcana.01".passages]\nreversed = "x"', "named `reversed`"),
        ('[card."major_arcana.01".passages.reversed.reversed]\ntext = "x"', "named `reversed`"),
        ('[card."major_arcana.01".passages.reversed]\nnonsense = "x"', "outside the passages"),
    ],
)
def test_the_two_warnings_say_which_rule(validate, body, fragment):
    (finding,) = validate(body).findings
    assert fragment in finding.message
