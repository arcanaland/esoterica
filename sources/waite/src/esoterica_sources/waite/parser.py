"""The structure walk over Waite's book, from Wikisource's page wikitext"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any

from esoterica_corpus.input import InputText
from esoterica_corpus.manifest import Mapping
from esoterica_corpus.pipeline import BuildError
from esoterica_corpus.records import Consumed, Entry, Record, Value
from esoterica_sources.waite.wikitext import (
    EMPHASIS,
    FRAME,
    LINK,
    TEMPLATE,
    Templates,
    call,
    calls,
    collapse,
    footnotes,
    ink,
    plain,
    unfurnish,
)

# I §2: an entry opens on its printed number, "1." or "21—"
RECEIVED_ENTRY = re.compile(r"\A\d+[.—]")
# I §2: the number, the run-in italic title, and the punctuation that only
# separates it from the text: "1. ''The Magus'', ''Magician'', ''or Juggler'', the…"
RECEIVED_NUMBER = re.compile(r"\A\d+\. ")
RECEIVED_TITLE = re.compile(r"(?P<title>''[^']+''(?:, ''[^']+'')*)[.,;] ")
# III §3: "1. The Magician.—", "Zero. The Fool.—"
DIVINATORY_PREFIX = re.compile(r"\A(?:\d+\. )?(?P<name>[^—]+?)\.—")
# III §4: "Wands. ''King''.—" opens a suit, and "''Queen''.—" continues it
ADDITIONAL_PREFIX = re.compile(r"\A(?:(?P<suit>[A-Z][a-z]+)\. )?''(?P<rank>[A-Z][a-z]+)''\.—")
# III §5: "4 Kings = …; 3 Kings = …; 2 Kings = …."
RECURRENCE_TERM = re.compile(r"(?:\A|; )([234]) ([A-Z][a-z]+) = ")
# A sentence that ends before a label, as most do
SENTENCE_END = re.compile(r"[.!?][\"”’)]?\Z")
HWS_AT_END = re.compile(r"\{\{hws\|([^{}]*)\}\}\s*\Z")
HWE_AT_START = re.compile(r"\A\s*\{\{hwe\|([^{}]*)\}\}")
PAGE_HYPHEN = re.compile(r"(\S*[^\W\d_]-)\Z")
LEADING_WORD = re.compile(r"\A[^\W\d_]+")


def card_target(card_id: str) -> str:
    return f'card."{card_id}"'


def nested(values: dict[str, Value]) -> dict[str, Any]:
    """Dotted keys under one target as a table, which document.put merges."""
    table: dict[str, Any] = {}
    for dotted, value in values.items():
        inner = table
        *path, last = dotted.split(".")
        for part in path:
            inner = inner.setdefault(part, {})
        if last in inner:
            raise BuildError(f"{dotted} is set twice by one paragraph")
        inner[last] = value
    return table


def conserve(pieces: list[str], paragraph: str, where: str) -> None:
    """The pieces a paragraph was split into hold every character it holds, in order.

    Whitespace aside, nothing may be lost or added: a label the split didn't
    recognise, or a value it cut short, would otherwise pass coverage, because
    the line is claimed either way.
    """
    if ink("".join(pieces)) != ink(paragraph):
        raise BuildError(
            f"{where}: the split does not conserve the paragraph: "
            f"{len(ink(''.join(pieces)))} characters out, {len(ink(paragraph))} in"
        )


# ---------------------------------------------------------------------------
# What a section is made of
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Heading:
    lines: tuple[int, ...]
    parts: tuple[str, ...]  # split on <br> and newlines, plain

    @property
    def last(self) -> str:
        return self.parts[-1]


@dataclass(frozen=True, slots=True)
class Paragraph:
    lines: tuple[int, ...]
    text: str  # rendered, whitespace collapsed, emphasis kept
    notes: tuple[str, ...] = ()

    @property
    def where(self) -> str:
        return f"line {self.lines[0]}"

    def plain(self) -> str:
        if self.notes:
            raise BuildError(f"{self.where}: a footnote where this section takes none")
        return plain(self.text, self.where)

    def blocks(self) -> list[str]:
        """The paragraph, then each footnote as a paragraph of its own."""
        return [plain(t, self.where) for t in (self.text, *self.notes)]


type Item = Heading | Paragraph


@dataclass
class Fragment:
    line: int
    source: str  # furniture removed, not rendered
    text: str  # rendered
    after_page_break: bool


@dataclass
class Section:
    config: dict[str, Any]
    first: int
    last: int
    records: list[Record] = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.config["name"]


# ---------------------------------------------------------------------------
# The parser
# ---------------------------------------------------------------------------


class WaiteParser:
    def parse(self, text: InputText, mapping: Mapping) -> Iterator[Record]:
        yield from Book(text, mapping.raw).records()


class Book:
    """One parse's reading of the snapshot."""

    def __init__(self, text: InputText, mapping: dict[str, Any]) -> None:
        self.raw = text.lines
        self.lines = unfurnish(text.lines)
        self.mapping = mapping
        self.templates = Templates(mapping["templates"])
        structure = mapping["structure"]
        self.heading_starts = tuple("{{" + t + "|" for t in structure["heading_templates"])
        self.hyphens: dict[str, str] = mapping.get("page_hyphens", {})
        self.used_hyphens: set[str] = set()
        self.handlers: dict[str, Callable[[Section, list[Item]], Iterator[Record]]] = {
            "drop": lambda s, items: iter(()),
            "title": self.title,
            "essay": self.essay,
            "paragraphs": self.paragraphs,
            "received": self.received,
            "inner": self.inner,
            "minors": self.minors,
            "divinatory": self.divinatory,
            "additional": self.additional,
            "recurrence": self.recurrence,
        }

    def line(self, number: int) -> str:
        return self.lines[number - 1]

    # -- sections -----------------------------------------------------------

    def sections(self) -> list[Section]:
        configs = self.mapping["section"]
        starts = []
        after = 1
        for index, config in enumerate(configs):
            marker = config.get("marker")
            if marker is None:
                if index:
                    raise BuildError(f"section {config['name']!r} has no marker")
                starts.append(1)
                continue
            found = next(
                (
                    n
                    for n in range(after, len(self.lines) + 1)
                    if self.line(n).strip() == marker
                ),
                None,
            )
            if found is None:
                raise BuildError(
                    f"section {config['name']!r}: no line after {after} is {marker!r}"
                )
            starts.append(self.page_top(found))
            after = found + 1
        ends = [s - 1 for s in starts[1:]] + [len(self.lines)]
        return [Section(c, s, e) for c, s, e in zip(configs, starts, ends, strict=True)]

    def page_top(self, marker: int) -> int:
        """The marker's page's frame line, if nothing but furniture comes between."""
        n = marker - 1
        while n >= 1 and not FRAME.match(self.raw[n - 1]):
            if self.line(n).strip():
                return marker
            n -= 1
        return n if n >= 1 else marker

    def records(self) -> Iterator[Record]:
        for section in self.sections():
            handler = section.config["handler"]
            if handler not in self.handlers:
                raise BuildError(f"section {section.name!r} names no handler {handler!r}")
            if handler == "drop":
                continue
            items = list(self.items(section))
            yield from section.records
            yield from self.handlers[handler](section, items)
        unused = set(self.hyphens) - self.used_hyphens
        if unused:
            raise BuildError(
                f"[page_hyphens] names {sorted(unused)}, which no page break holds"
            )

    # -- lines into headings and paragraphs -----------------------------------

    def items(self, section: Section) -> Iterator[Item]:
        """Read one section's lines. Structure goes to section.records as it's met."""
        consumed = section.records
        fragments: list[Fragment] = []
        page_break = False
        n = section.first
        while n <= section.last:
            raw, text = self.raw[n - 1], self.line(n)
            stripped = text.strip()
            frame = FRAME.match(raw)
            if frame:
                consumed.append(Consumed((n,), f"page {frame.group(1)}"))
                page_break = True
            elif not raw.strip():
                if fragments:
                    yield self.paragraph(fragments)
                    fragments = []
            elif not stripped:
                consumed.append(Consumed((n,), "furniture"))
            elif self.is_plate(stripped):
                consumed.append(Consumed((n,), "plate"))
            elif self.is_spacer(stripped):
                consumed.append(Consumed((n,), "spacer"))
                if fragments:
                    yield self.paragraph(fragments)
                    fragments = []
            elif stripped.startswith(self.heading_starts):
                if fragments:
                    yield self.paragraph(fragments)
                    fragments = []
                heading, n = self.heading(n, section)
                consumed.append(
                    Consumed(heading.lines, f"heading: {' / '.join(heading.parts)}")
                )
                yield heading
            else:
                where = f"line {n}"
                fragments.append(
                    Fragment(n, text, self.templates.render(text, where), page_break)
                )
                page_break = False
            n += 1
        if fragments:
            yield self.paragraph(fragments)

    def is_plate(self, stripped: str) -> bool:
        link = LINK.fullmatch(stripped)
        if link:
            return link.group(1).startswith("File:")
        template = TEMPLATE.fullmatch(stripped)
        return bool(template) and self.templates.action(call(template.group(1)).name) == "plate"

    def is_spacer(self, stripped: str) -> bool:
        if TEMPLATE.sub("", stripped).strip():
            return False
        return all(self.templates.action(c.name) == "drop" for c in calls(stripped))

    def heading(self, first: int, section: Section) -> tuple[Heading, int]:
        """A heading block, which runs until its braces balance, and its last line."""
        lines, texts, depth, n = [], [], 0, first
        while True:
            if n > section.last or FRAME.match(self.raw[n - 1]):
                raise BuildError(f"line {first}: a heading that never closes")
            text = self.line(n)
            if self.raw[n - 1].strip():
                lines.append(n)
                texts.append(text)
            depth += text.count("{{") - text.count("}}")
            if depth <= 0:
                break
            n += 1
        rendered = self.templates.render("\n".join(texts), f"line {first}")
        parts = tuple(
            plain(part, f"line {first}")
            for part in re.split(r"<br>|\n", rendered)
            if collapse(EMPHASIS.sub("", part))
        )
        if not parts:
            raise BuildError(f"line {first}: a heading with no text")
        return Heading(tuple(lines), parts), n

    def paragraph(self, fragments: list[Fragment]) -> Paragraph:
        text = fragments[0].text
        for prev, frag in pairwise(fragments):
            text = self.join(text, prev, frag)
        if HWE_AT_START.match(fragments[0].source):
            raise BuildError(
                f"line {fragments[0].line}: {{{{hwe}}}} with no {{{{hws}}}} before it"
            )
        body, notes = footnotes(text)
        return Paragraph(tuple(f.line for f in fragments), body, tuple(notes))

    def join(self, text: str, prev: Fragment, frag: Fragment) -> str:
        """Two lines of one paragraph, as Wikisource's transclusion joins them."""
        hws = HWS_AT_END.search(prev.source)
        if hws:
            first = call(hws.group(0).strip()[2:-2])
            if first.positional:
                if not HWE_AT_START.match(frag.source):
                    raise BuildError(
                        f"line {frag.line}: {{{{hws}}}} with no {{{{hwe}}}} after it"
                    )
            elif not frag.text.startswith(first.named["e"]):
                raise BuildError(
                    f"line {frag.line}: does not begin with the rest of the word, "
                    f"{first.named['e']!r}"
                )
            return text + frag.text
        if HWE_AT_START.match(frag.source):
            raise BuildError(f"line {frag.line}: {{{{hwe}}}} with no {{{{hws}}}} before it")

        hyphen = PAGE_HYPHEN.search(text)
        if hyphen:
            word = LEADING_WORD.match(frag.text)
            if not frag.after_page_break or not word:
                raise BuildError(f"line {prev.line}: ends on a hyphen that is not a page break")
            key = hyphen.group(1) + word.group(0)
            if key not in self.hyphens:
                raise BuildError(
                    f"line {prev.line}: the page break splits {key!r}, which "
                    f"mapping.toml's [page_hyphens] does not resolve"
                )
            self.used_hyphens.add(key)
            return text[: hyphen.start()] + self.hyphens[key] + frag.text[word.end() :]
        return text + " " + frag.text

    # -- handlers -----------------------------------------------------------

    def split_items(self, section: Section, items: list[Item]) -> list[Paragraph]:
        """The paragraphs of a section whose only heading is its own."""
        if not items or not isinstance(items[0], Heading):
            raise BuildError(f"section {section.name!r} does not open on its heading")
        for item in items[1:]:
            if isinstance(item, Heading):
                raise BuildError(
                    f"line {item.lines[0]}: section {section.name!r} takes no heading "
                    f"but its own, and found {' / '.join(item.parts)!r}"
                )
        return [i for i in items[1:] if isinstance(i, Paragraph)]

    def title(self, section: Section, items: list[Item]) -> Iterator[Record]:
        for item in items:
            if isinstance(item, Paragraph):
                raise BuildError(f"{item.where}: text on a title page")
        return iter(())

    def essay(self, section: Section, items: list[Item]) -> Iterator[Record]:
        found = self.split_items(section, items)
        if not found:
            raise BuildError(f"section {section.name!r} holds no paragraph")
        yield route(section.config, found)

    def paragraphs(self, section: Section, items: list[Item]) -> Iterator[Record]:
        found = self.split_items(section, items)
        routes = section.config["routes"]
        if len(found) != len(routes):
            raise BuildError(
                f"section {section.name!r} has {len(found)} paragraphs and {len(routes)} routes"
            )
        for paragraph, where in zip(found, routes, strict=True):
            yield route(where, [paragraph])

    def received(self, section: Section, items: list[Item]) -> Iterator[Record]:
        """I §2. An artwork entry per card, by its italic title, never by its number."""
        cards: dict[str, tuple[str, list[str], list[int]]] = {}
        current = None
        for paragraph in self.split_items(section, items):
            if RECEIVED_ENTRY.match(paragraph.text):
                current, label, text = self.received_head(section.config, paragraph)
                if current in cards:
                    raise BuildError(f"{paragraph.where}: {current} appears twice")
                cards[current] = (label, [text], list(paragraph.lines))
                continue
            if current is None:
                raise BuildError(f"{paragraph.where}: text before the first entry")
            cards[current][1].extend(paragraph.blocks())
            cards[current][2].extend(paragraph.lines)
        for card_id, (label, blocks, lines) in cards.items():
            yield Entry(
                card_target(card_id),
                section.config["key"],
                {"label": label, "text": "\n\n".join(blocks)},
                tuple(lines),
            )

    def received_head(
        self, config: dict[str, Any], paragraph: Paragraph
    ) -> tuple[str, str, str]:
        """An entry's card, its label, and its text.

        The number, the run-in title and the punctuation after the title come
        out (ESOTERICA.md 5.4). A number is "N. ", or the exact words
        mapping.toml's `numbers` gives for a card whose number is printed with
        a clause of its own, as the Fool's is.
        """
        where = paragraph.where
        if paragraph.notes:
            raise BuildError(f"{where}: a footnote in an entry's opening paragraph")
        numbers: dict[str, str] = config.get("numbers", {})
        number = RECEIVED_NUMBER.match(paragraph.text)
        printed = None
        if not number:
            printed = next(
                (c for c, n in numbers.items() if paragraph.text.startswith(n)), None
            )
        if number:
            start = number.end()
        elif printed:
            start = len(numbers[printed])
        else:
            raise BuildError(f"{where}: an entry whose number is not in mapping.toml's numbers")
        head = RECEIVED_TITLE.match(paragraph.text, start)
        if not head:
            raise BuildError(f"{where}: no italic title follows the entry's number")
        label = plain(head.group("title"), where)
        if label not in config["names"]:
            raise BuildError(f"{where}: the entry's title {label!r} is not in its names table")
        card_id = config["names"][label]
        if card_id in numbers and printed != card_id:
            raise BuildError(
                f"{where}: {card_id}'s number is not the one mapping.toml's numbers gives it"
            )
        if printed is not None and printed != card_id:
            raise BuildError(
                f"{where}: mapping.toml's numbers gives {card_id}'s number to {printed}"
            )
        return card_id, label, plain(paragraph.text[head.end() :], where)

    def inner(self, section: Section, items: list[Item]) -> Iterator[Record]:
        """II §2. Each heading's last part names a card, and its paragraphs follow."""
        names = section.config["names"]
        cards: dict[str, list[Paragraph]] = {}
        current = None
        for item in items:
            if isinstance(item, Heading):
                if item.last not in names:
                    raise BuildError(f"line {item.lines[0]}: {item.last!r} is not a card name")
                current = names[item.last]
                if current in cards:
                    raise BuildError(f"line {item.lines[0]}: {current} appears twice")
                cards[current] = []
                continue
            if current is None:
                raise BuildError(f"{item.where}: text before the first card")
            cards[current].append(item)
        for card_id, found in cards.items():
            if not found:
                raise BuildError(f"{card_id}: a heading with no text")
            yield route({"target": card_target(card_id), "key": section.config["key"]}, found)

    def minors(self, section: Section, items: list[Item]) -> Iterator[Record]:
        """III §2. A heading per card, then one paragraph holding every field."""
        config = section.config
        if not items or not isinstance(items[0], Heading):
            raise BuildError(f"section {section.name!r} does not open on its heading")
        cards: list[tuple[str, list[Paragraph]]] = []
        preamble: list[Paragraph] = []
        for item in items[1:]:
            if isinstance(item, Heading):
                if len(item.parts) != 2:
                    raise BuildError(f"line {item.lines[0]}: not a SUIT / Rank heading")
                suit, rank = item.parts
                if suit not in config["suits"] or rank not in config["ranks"]:
                    raise BuildError(f"line {item.lines[0]}: no card is {suit!r} {rank!r}")
                card_id = f"minor_arcana.{config['suits'][suit]}.{config['ranks'][rank]}"
                if any(card_id == c for c, _ in cards):
                    raise BuildError(f"line {item.lines[0]}: {card_id} appears twice")
                cards.append((card_id, []))
            elif cards:
                cards[-1][1].append(item)
            else:
                preamble.append(item)

        if preamble:
            if config.get("preamble") != "consume":
                raise BuildError(f"{preamble[0].where}: text before the first card")
            for paragraph in preamble:
                paragraph.plain()
                yield Consumed(paragraph.lines, f"{section.name} heading, continued")

        last = len(cards) - 1
        for index, (card_id, found) in enumerate(cards):
            if not found or (index != last and len(found) != 1):
                raise BuildError(f"{card_id}: {len(found)} paragraphs, where one is printed")
            values = self.fields(config, card_id, found[0], "", found[0].text)
            yield Entry(card_target(card_id), "passages", nested(values), found[0].lines)
            if index == last and len(found) > 1:
                yield from close(config, found[1:])

    def divinatory(self, section: Section, items: list[Item]) -> Iterator[Record]:
        """III §3. "N. Name.—meanings. Reversed: meanings." by name."""
        names = section.config["names"]
        seen: set[str] = set()

        def entry(paragraph: Paragraph) -> tuple[str, str, str] | None:
            match = DIVINATORY_PREFIX.match(paragraph.text)
            if not match or match.group("name") not in names:
                return None
            return names[match.group("name")], match.group(0), paragraph.text[match.end() :]

        yield from self.listing(section, items, entry, seen)

    def additional(self, section: Section, items: list[Item]) -> Iterator[Record]:
        """III §4. One row per minor, its suit printed on the suit's first row."""
        config = section.config
        suit = None
        seen: set[str] = set()

        def entry(paragraph: Paragraph) -> tuple[str, str, str] | None:
            nonlocal suit
            match = ADDITIONAL_PREFIX.match(paragraph.text)
            if not match:
                return None
            if match.group("suit"):
                if match.group("suit") not in config["suits"]:
                    raise BuildError(f"{paragraph.where}: no suit is {match.group('suit')!r}")
                suit = config["suits"][match.group("suit")]
            if suit is None or match.group("rank") not in config["ranks"]:
                raise BuildError(f"{paragraph.where}: a row with no suit or no rank")
            card_id = f"minor_arcana.{suit}.{config['ranks'][match.group('rank')]}"
            return card_id, match.group(0), paragraph.text[match.end() :]

        yield from self.listing(section, items, entry, seen)

    def listing(
        self,
        section: Section,
        items: list[Item],
        entry: Callable[[Paragraph], tuple[str, str, str] | None],
        seen: set[str],
    ) -> Iterator[Record]:
        """A run of one-paragraph entries, then any closing paragraphs."""
        closing: list[Paragraph] = []
        for paragraph in self.split_items(section, items):
            found = None if closing else entry(paragraph)
            if found is None:
                if not seen:
                    raise BuildError(f"{paragraph.where}: text before the first entry")
                closing.append(paragraph)
                continue
            card_id, prefix, rest = found
            if card_id in seen:
                raise BuildError(f"{paragraph.where}: {card_id} appears twice")
            seen.add(card_id)
            values = self.fields(section.config, card_id, paragraph, prefix, rest)
            yield Entry(card_target(card_id), "passages", nested(values), paragraph.lines)
        if closing:
            if "closing" not in section.config:
                raise BuildError(f"{closing[0].where}: text after the last entry")
            yield from close(section.config, closing)

    def fields(
        self, config: dict[str, Any], card_id: str, paragraph: Paragraph, prefix: str, rest: str
    ) -> dict[str, Value]:
        """One paragraph's fields, cut at mapping.toml's labels and conserved."""
        if paragraph.notes:
            raise BuildError(f"{paragraph.where}: a footnote inside a card's entry")
        where = f"{paragraph.where} ({card_id})"
        labels: dict[str, str] = config["labels"]
        only: dict[str, list[str]] = config.get("label_only", {})
        pattern = "|".join(re.escape(label) for label in sorted(labels, key=len, reverse=True))
        pieces = re.split(f"({pattern})", rest)

        order = [config["lead"], *dict.fromkeys(labels.values())]
        values: dict[str, str] = {config["lead"]: pieces[0]}
        for label, segment in zip(pieces[1::2], pieces[2::2], strict=True):
            key = labels[label]
            if label in only and card_id not in only[label]:
                raise BuildError(f"{where}: the label {label!r} is not expected here")
            if key in values:
                raise BuildError(f"{where}: {key} is labelled twice")
            if order.index(key) < order.index(list(values)[-1]):
                raise BuildError(f"{where}: {label!r} is out of order")
            values[key] = segment
        conserve([prefix, *pieces], paragraph.text, where)

        missing = [k for k in config["required"] if k not in values]
        allowed = config.get("missing", {}).get(card_id, [])
        if missing != allowed:
            raise BuildError(
                f"{where}: lacks {missing}, where mapping.toml expects it to lack {allowed}"
            )

        mid_sentence = config.get("mid_sentence")
        if mid_sentence is not None:
            ends = bool(SENTENCE_END.search(values[config["lead"]].strip()))
            if ends == (card_id in mid_sentence):
                raise BuildError(
                    f"{where}: the text before the first label "
                    f"{'ends' if ends else 'does not end'} a sentence, and mapping.toml's "
                    f"mid_sentence {'lists' if ends else 'does not list'} the card"
                )
        return {key: plain(value, where) for key, value in values.items()}

    def recurrence(self, section: Section, items: list[Item]) -> Iterator[Record]:
        """III §5. Rows per rank, under a heading for each position."""
        config = section.config
        key = None
        seen: set[tuple[str, str]] = set()
        for item in items:
            if isinstance(item, Heading):
                if item.last not in config["modes"]:
                    raise BuildError(f"line {item.lines[0]}: {item.last!r} names no position")
                key = config["modes"][item.last]
                continue
            text = item.plain()
            terms = RECURRENCE_TERM.findall(text)
            plurals = {plural for _, plural in terms}
            if [n for n, _ in terms] != ["4", "3", "2"] or len(plurals) != 1:
                raise BuildError(f"{item.where}: not a 4, 3, 2 row of one rank")
            plural = plurals.pop()
            if key is None or plural not in config["ranks"]:
                raise BuildError(f"{item.where}: no rank is {plural!r}")
            rank = config["ranks"][plural]
            if (rank, key) in seen:
                raise BuildError(f"{item.where}: {rank} {key} appears twice")
            seen.add((rank, key))
            yield Entry(f"group.ranks.{rank}", key, text, item.lines)


def close(config: dict[str, Any], found: list[Paragraph]) -> Iterator[Record]:
    """A section's closing paragraphs, routed, or with `closing = "drop"` left to drops.toml."""
    if config["closing"] != "drop":
        yield route(config["closing"], found)


def route(where: dict[str, Any], found: list[Paragraph]) -> Entry:
    """Paragraphs as one passage, joined by blank lines, footnotes after their paragraph."""
    blocks = [block for paragraph in found for block in paragraph.blocks()]
    units = tuple(n for paragraph in found for n in paragraph.lines)
    return Entry(where["target"], where["key"], "\n\n".join(blocks), units)
