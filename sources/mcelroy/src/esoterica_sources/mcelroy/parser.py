"""The structure walk over McElroy's book, and one handler per card section"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

from esoterica_corpus.input import InputText, parse_range
from esoterica_corpus.manifest import Mapping
from esoterica_corpus.pipeline import BuildError
from esoterica_corpus.records import Consumed, Entry, Record, Value
from esoterica_spec.grammar import is_custom_name

# The lookahead keeps "Vau/Nail or Spike/6" whose "or" is inside the meaning
HEBREW_ALT_RE = re.compile(r",?\s+or,?\s+(?:in some decks,\s+)?(?=[^/]+/[^/]+/\s*\d+\s*\Z)")

# Handle both "Mars/Aries" and "Leo or Libra"
PLANETARY_SPLIT_RE = re.compile(r"\s*/\s*|\s+or\s+")


# "Enigmas never age, have you noticed that?"
# https://en.wikipedia.org/wiki/Jeffrey_Epstein%27s_birthday_book
TRUMP_REGEX = re.compile(r"\ATrump ([0-9]+): (.+)\Z")

type Body = list[tuple[int, str]]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def slugify(label: str) -> str:
    """A symbol label to a custom name."""
    text = label.rstrip(".?!").lower()
    text = text.replace("'", "").replace("’", "")
    text = re.sub(r"[^a-z0-9]+", "_", text).strip("_")
    return text


def apply_transform(value: str, transform: str) -> str:
    if transform == "verbatim":
        return value
    if transform == "lowercase":
        return value.lower()
    if transform == "lowercase_no_period":
        return value.lower().rstrip(".")
    if transform == "unquote":
        for opening, closing in (('"', '"'), ("“", "”")):
            if value.startswith(opening) and value.endswith(closing) and len(value) > 1:
                return value[1:-1]
        return value
    raise BuildError(f"mapping.toml names a transform the parser does not have: {transform!r}")


def triple(printed: str, label: str, line_no: int) -> list[str]:
    """A Hebrew row's `Letter/Meaning/Value` split and stripped."""
    parts = [part.strip() for part in printed.split("/")]
    if len(parts) != 3 or not parts[2].isdigit():
        raise BuildError(f"line {line_no}: {label} is not Letter/Meaning/Value: {printed!r}")
    return parts


def split_hebrew_alt(printed: str) -> tuple[str, str]:
    """A Hebrew row into its primary attribution and its alternate, if any."""
    parts = HEBREW_ALT_RE.split(printed, maxsplit=1)
    return parts[0], parts[1] if len(parts) > 1 else ""


def blocks(texts: list[str]) -> str:
    """Join source lines into one passage.

    Each line of the book is its own paragraph, so lines are separated by a
    blank line. A run of "* " bullets stays one block.
    """
    out: list[str] = []
    run: list[str] = []
    for text in texts:
        if text.startswith("* "):
            run.append(text)
            continue
        if run:
            out.append("\n".join(run))
            run = []
        out.append(text)
    if run:
        out.append("\n".join(run))
    return "\n\n".join(out)


def undent(line: str) -> str:
    return line.removeprefix("  ")


def nest(values: dict[str, Value]) -> tuple[str, Value]:
    """Several dotted keys one line sets, as one key and a table value."""
    if len(values) == 1:
        return next(iter(values.items()))
    paths = [dotted.split(".") for dotted in values]
    common: list[str] = []
    for parts in zip(*(path[:-1] for path in paths), strict=False):
        if len(set(parts)) != 1:
            break
        common.append(parts[0])
    if not common:
        raise BuildError(f"{sorted(values)} share no table, so one line can't set them all")
    table: dict[str, Any] = {}
    for path, value in zip(paths, values.values(), strict=True):
        inner = table
        rest = path[len(common) :]
        for part in rest[:-1]:
            inner = inner.setdefault(part, {})
        if rest[-1] in inner:
            raise BuildError(f"{'.'.join(path)} is set twice by one line")
        inner[rest[-1]] = value
    return ".".join(common), table


def card_target(card_id: str) -> str:
    return f'card."{card_id}"'


# ---------------------------------------------------------------------------
# The parser
# ---------------------------------------------------------------------------


class McElroyParser:
    def parse(self, text: InputText, mapping: Mapping) -> Iterator[Record]:
        walk = Walk(text, mapping.raw)
        yield from walk.cards()
        yield from walk.front_matter()


class Walk:
    """One parse's reading of the book."""

    def __init__(self, text: InputText, mapping: dict[str, Any]) -> None:
        self.text = text
        self.mapping = mapping

        structure = mapping["structure"]
        self.card_sections = set(structure["card_sections"])
        self.dividers = set(structure["chapter_dividers"])
        self.suits = structure["suits"]
        self.ranks = structure["ranks"]
        self.minor_re = re.compile(
            r"\A(" + "|".join(self.ranks) + r") of (" + "|".join(self.suits) + r")\Z"
        )

    # -- cards --------------------------------------------------------------

    def headings(self) -> list[tuple[int, str]]:
        return [
            (n, line)
            for n, line in zip(self.text.units(), self.text.lines, strict=True)
            if line and not line.startswith(" ") and not line.startswith("* ")
        ]

    def cards(self) -> Iterator[Record]:
        heads = self.headings()
        seen: set[str] = set()
        card_id = None
        for index, (line_no, heading) in enumerate(heads):
            end = heads[index + 1][0] if index + 1 < len(heads) else len(self.text) + 1
            body = [
                (n, self.text.line(n))
                for n in range(line_no + 1, end)
                if self.text.line(n).strip()
            ]

            new_id = self.card_id(heading)
            if new_id is not None:
                if new_id in seen:
                    raise BuildError(f"{new_id} appears twice, at line {line_no}")
                seen.add(new_id)
                card_id = new_id
                yield Consumed((line_no,), card_target(card_id))
                continue

            if heading in self.dividers:
                card_id = None
                continue

            if card_id is not None and heading in self.card_sections:
                target = card_target(card_id)
                yield Consumed((line_no,), f"{target} / {heading}")
                yield from self.section(target, heading, body)
                continue

            # Any other column-0 heading ends the card and belongs to the front
            # matter, which front_matter and drops.toml account for.
            card_id = None

    def card_id(self, heading: str) -> str | None:
        major = TRUMP_REGEX.match(heading)
        if major:
            return f"major_arcana.{int(major.group(1)):02d}"
        minor = self.minor_re.match(heading)
        if minor:
            return f"minor_arcana.{self.suits[minor.group(2)]}.{self.ranks[minor.group(1)]}"
        return None

    def section(self, target: str, name: str, body: Body) -> Iterator[Record]:
        handler = {
            "Keywords": self.keywords,
            "Range of Meaning": self.range_of_meaning,
            "Correspondences": self.correspondences,
            "Advice": self.advice,
            "Symbols and Insights": self.symbols,
            "Questions to Ask": self.questions,
            "Note": self.note,
        }[name]
        return handler(target, body)

    # -- one section at a time ---------------------------------------------

    def keywords(self, target: str, body: Body) -> Iterator[Record]:
        if len(body) != 1:
            raise BuildError(f"{target}: Keywords is {len(body)} lines, expected 1")
        line_no, line = body[0]
        sections = self.mapping["sections"]
        words = [w for w in undent(line).split(sections["keywords_separator"]) if w]
        if len(words) < 3:
            raise BuildError(f"{target}: {len(words)} keywords at line {line_no}")
        if sections.get("keywords_lowercase_first"):
            words[0] = words[0][:1].lower() + words[0][1:]
        yield Entry(target, sections["keywords_target"], words, (line_no,))

    def range_of_meaning(self, target: str, body: Body) -> Iterator[Record]:
        table = self.mapping["range_of_meaning"]
        for line_no, line in body:
            label, _, value = undent(line).partition(": ")
            if label not in table:
                raise BuildError(f"line {line_no}: unknown Range of Meaning label {label!r}")
            yield Entry(target, table[label], value, (line_no,))

    def advice(self, target: str, body: Body) -> Iterator[Record]:
        table = self.mapping["advice"]
        for line_no, line in body:
            stripped = undent(line)
            for label, key in table.items():
                marker = label if label.endswith("?") else label + "."
                if stripped.startswith(marker + " "):
                    yield Entry(target, key, stripped[len(marker) + 1 :], (line_no,))
                    break
            else:
                raise BuildError(f"line {line_no}: unknown Advice label in {stripped[:40]!r}")

    def questions(self, target: str, body: Body) -> Iterator[Record]:
        items = []
        for line_no, line in body:
            if not line.startswith("* "):
                raise BuildError(f"line {line_no}: Questions to Ask entry is not a bullet")
            items.append(line[2:])
        key = self.mapping["sections"]["questions_target"]
        yield Entry(target, key, items, tuple(n for n, _ in body))

    def note(self, target: str, body: Body) -> Iterator[Record]:
        key = self.mapping["sections"]["note_target"]
        text = blocks([undent(line) for _, line in body])
        yield Entry(target, key, text, tuple(n for n, _ in body))

    def symbols(self, target: str, body: Body) -> Iterator[Record]:
        config = self.mapping["symbols"]
        prefix = config["target_prefix"]
        routed = config.get("passages", {})
        seen: dict[str, int] = {}
        for line_no, line in body:
            label, rest = split_symbol(undent(line), config)
            if not rest:
                raise BuildError(f"line {line_no}: symbol entry has a label and no body")
            if label in routed:
                yield Entry(target, routed[label]["target"], rest, (line_no,))
                continue
            key = slugify(label)
            if not is_custom_name(key):
                raise BuildError(f"line {line_no}: {key!r} is not a custom name")
            if key in seen:
                raise BuildError(
                    f"{target}: symbol key {key!r} at lines {seen[key]} and {line_no} collide"
                )
            seen[key] = line_no
            # The label is the heading as printed, before slugify discards it,
            # less the punctuation that only separates it from the text.
            if label[-1:] in config["label_separators"]:
                label = label[:-1]
            yield Entry(target, f"{prefix}.{key}", {"label": label, "text": rest}, (line_no,))

    # -- correspondences ----------------------------------------------------

    def correspondences(self, target: str, body: Body) -> Iterator[Record]:
        labels = self.mapping["correspondences"]["labels"]
        handlers = {
            "number": self.corr_number,
            "hebrew": self.corr_hebrew,
            "planetary": self.corr_planetary,
        }
        for line_no, line in body:
            label, sep, value = undent(line).partition(": ")
            if not sep or label not in labels:
                raise BuildError(f"line {line_no}: unknown Correspondences label {label!r}")
            rule = labels[label]
            if "handler" in rule:
                values = handlers[rule["handler"]](label, value, line_no)
            else:
                values = {
                    rule["target"]: apply_transform(value, rule.get("transform", "verbatim"))
                }
            key, table = nest(values)
            yield Entry(target, key, table, (line_no,))

    def corr_number(self, label: str, value: str, line_no: int) -> dict[str, Value]:
        config = self.mapping["correspondences"]["number"]
        leading = re.match(r"\A([0-9]+)\b", value)
        if not leading:
            raise BuildError(f"line {line_no}: {label} has no leading integer: {value!r}")
        return {config["target"]: int(leading.group(1)), config["gloss_target"]: value}

    def corr_hebrew(self, label: str, value: str, line_no: int) -> dict[str, Value]:
        config = self.mapping["correspondences"]["hebrew"]
        primary, alt = split_hebrew_alt(value.lower())
        letter, meaning, printed = (part.strip() for part in triple(primary, label, line_no))
        values: dict[str, Value] = {
            config["letter_target"]: letter,
            config["meaning_target"]: meaning,
            config["value_target"]: int(printed),
        }
        if alt:
            values[config["alt_target"]] = "/".join(triple(alt, label, line_no))
        return values

    def corr_planetary(self, label: str, value: str, line_no: int) -> dict[str, Value]:
        config = self.mapping["correspondences"]["planetary"]
        vocabulary = config["terms"]

        terms = [term.strip().lower() for term in PLANETARY_SPLIT_RE.split(value)]
        kinds = []
        for term in terms:
            if term not in vocabulary:
                raise BuildError(
                    f"line {line_no}: {label} names {term!r}, which mapping.toml's "
                    f"planetary vocabulary does not classify"
                )
            kinds.append(vocabulary[term])

        if len(set(kinds)) == 1:
            # An alternation, or a compound of one kind.
            routed = [(kinds[0], value.lower())]
        elif len(set(kinds)) != len(kinds):
            raise BuildError(
                f"line {line_no}: {label} compounds two terms of one kind, so "
                f"neither can hold the key: {value!r}"
            )
        else:
            routed = list(zip(kinds, terms, strict=True))
        return {config["kind_targets"][kind]: term for kind, term in routed}

    # -- front matter -------------------------------------------------------

    def front_matter(self) -> Iterator[Record]:
        for entry in self.mapping.get("front_matter", []):
            texts = []
            claimed = []
            prefix = entry.get("strip_prefix")
            for n in parse_range(entry["lines"]):
                line = self.text.line(n)
                if not line.strip():
                    continue  # a blank line inside a range is drops.toml's
                line = undent(line)
                if prefix:
                    if not line.startswith(prefix):
                        raise BuildError(f"line {n} does not start with {prefix!r}")
                    line = line[len(prefix) :]
                texts.append(line)
                claimed.append(n)
            if not texts:
                raise BuildError(f"front matter entry {entry['lines']} claimed nothing")
            yield Entry(entry["target"], entry["key"], blocks(texts), tuple(claimed))

        for entry in self.mapping.get("group_correspondences", []):
            yield Entry(
                entry["target"],
                "correspondences",
                dict(entry["values"]),
                tuple(parse_range(entry["lines"])),
            )


def split_symbol(text: str, config: dict[str, Any]) -> tuple[str, str]:
    abbreviations = {a.lower() for a in config["abbreviations"]}
    best = None
    for terminator in config["terminators"]:
        start = 0
        while True:
            at = text.find(terminator, start)
            if at < 0:
                break
            word = re.search(r"([A-Za-z]+)\Z", text[:at])
            if word and word.group(1).lower() in abbreviations:
                start = at + 1
                continue
            if best is None or at < best[0]:
                best = (at, len(terminator))
            break
    if best is None:
        raise BuildError(f"symbol entry has no label terminator: {text[:60]!r}")
    at, width = best
    return text[: at + 1], text[at + width :]
