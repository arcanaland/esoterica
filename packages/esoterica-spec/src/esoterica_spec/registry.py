"""ESOTERICA.md's registries, as data: 4.1, 4.1.1, 4.1.4, 4.1.5, 4.4, 5.2, 6.2, 8.3,
Appendix B.
"""

from __future__ import annotations

from esoterica_spec.grammar import CANONICAL_RANKS, CANONICAL_SUITS

TOP_LEVEL_TABLES = ("meta", "card", "group", "app")

# 4.1. The value is the spec's own type name, which the diagnostic quotes back.
META_FIELDS = {
    "schema_version": "String",
    "identifier": "String",
    "name": "String",
    "license": "String",
    "type": "String",
    "version": "String",
    "author": "String",
    "relation": "String",
    "related": "Array of Table",
    "citation": "String",
    "description": "String",
    "default_language": "String",
    "translates": "String",
    "copyright": "String",
    "attribution": "String",
    "redistribution": "String",
    "derivation": "String",
    "tags": "Array of String",
}
REQUIRED_META_FIELDS = ("schema_version", "identifier", "name", "license")

# 4.1.4. [meta.work] describes the work, and [meta].relation how the document
# stands to it.
WORK_FIELDS = {
    "name": "String",
    "author": "String",
    "type": "String",
    "publisher": "String",
    "published_date": "String",
    "isbn": "String",
    "url": "String",
    "rights_status": "String",
}
RELATIONS = frozenset({"transcribes", "abridges", "annotates"})
# 4.1.4 and Appendix B: facts about the work, which [meta] carried before 1.0.
WORK_KEYS_UNDER_META = ("publisher", "published_date", "isbn", "url", "rights_status")
# 4.1.4: the relations under which the document is not the work, so must not
# borrow its name.
RENAMING_RELATIONS = ("annotates", "abridges")

# 4.1.5. `pattern` is at most once; `about` names a deck or a pattern.
RELATED_RELS = frozenset({"pattern", "about"})
ABOUT_TARGET_TYPES = ("deck", "pattern")

# 4.1.1
SOURCE_TYPES = frozenset(
    {"book", "chapter", "article", "webpage", "manuscript", "document", "tradition"}
)

# 8.3
SHARING = ("full", "none", "unstated")

# 3.3, 4.4
BUILTIN_FAMILIES = ("all", "arcana", "classes", "suits", "ranks", "custom")
FAMILY_MEMBERS = {
    "arcana": ("major", "minor"),
    "classes": ("pip", "court"),
    "suits": CANONICAL_SUITS,
    "ranks": CANONICAL_RANKS,
}
# arcana and classes are closed; a suit or a rank may be the source's own.
CLOSED_FAMILIES = ("arcana", "classes")

# 4.3
SLOTS = ("passages", "symbols", "artwork", "correspondences", "cards")

# 5.4
SYMBOL_FIELDS = ("text", "label", "artwork")
REQUIRED_SYMBOL_FIELDS = ("text",)

# 5.5
ARTWORK_FIELDS = ("text", "label")
REQUIRED_ARTWORK_FIELDS = ("text",)

# 5.2
PASSAGE_KEYS = frozenset(
    {
        "text",
        "keywords",
        "theme",
        "light",
        "shadow",
        "questions",
        "affirmation",
        "story",
        "personality",
        "approach",
        "advice.relationships",
        "advice.work",
        "advice.spirituality",
        "advice.personal_growth",
        "advice.fortune_telling",
        "advice.timing",
    }
)
# 5.3. A property of the registry entry, not of any passage. No rule reads this;
# it is here so an application filtering by category has one place to read it.
DIVINATORY_KEYS = frozenset({"advice.fortune_telling", "advice.timing"})

# 6.2
CORRESPONDENCE_KEYS = frozenset(
    {
        "element",
        "number",
        "astrology",
        "planet",
        "zodiac",
        "decan",
        "season",
        "direction",
        "color",
        "archetype",
        "hebrew_letter",
        "hebrew_letter_meaning",
        "hebrew_letter_value",
    }
)

# Appendix B: version 0.1 spellings this version does not define.
LEGACY_META_KEYS = ("id",)
LEGACY_TOP_LEVEL_TABLES = ("passages",)
# The first part of a passage entry key that is the draft spelling of a symbol.
LEGACY_PASSAGE_PREFIXES = ("symbols",)


# 5.1. A passage key beginning with this names the reversed form of the rest.
REVERSED_PREFIX = "reversed."


def unreversed(entry_key: str) -> str:
    """A passage key with one leading `reversed.` removed, which 5.1 judges it by.

    Only one: 5.1 applies the prefix once, so `reversed.reversed.text` is
    judged as `reversed.text`, which no registry row names.
    """
    return entry_key.removeprefix(REVERSED_PREFIX)


def is_reserved_reversal(entry_key: str) -> bool:
    """5.1 and Appendix B: a passage named `reversed`, or a doubled prefix."""
    return entry_key == "reversed" or entry_key.startswith(REVERSED_PREFIX * 2)


def is_registered(slot: str, entry_key: str) -> bool:
    """Whether 5.2 or 6.2 claims an entry key, or the author has claimed it.

    The `x_` test reads "any part prefixed x_", so `x_symbols.jester` and
    `x_upright.work` both pass. 11.4 does not say which part must carry the
    prefix for a dotted key; this is the reading STATUS finding 10 records as
    ambiguous, and it is deliberately the permissive one, since the rule is a
    warning about a name a later version might claim.

    A passage key `reversed.<key>` is judged by `<key>` (5.1, 11.4). A
    correspondence has no reversed form, so the prefix means nothing there.
    """
    if slot == "passages":
        entry_key = unreversed(entry_key)
    parts = entry_key.split(".")
    if any(part.startswith("x_") for part in parts):
        return True
    if slot == "passages":
        return entry_key in PASSAGE_KEYS
    return entry_key in CORRESPONDENCE_KEYS


def is_divinatory(entry_key: str) -> bool:
    """Whether a passage key carries 5.3's mark, its reversed form included."""
    return unreversed(entry_key) in DIVINATORY_KEYS
