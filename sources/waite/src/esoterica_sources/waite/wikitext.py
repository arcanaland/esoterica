"""Wikisource page wikitext as plain text: page furniture, templates, links and markup"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from esoterica_corpus.pipeline import BuildError

FRAME = re.compile(r"\A%%% page (\d+) rev (\d+) sha1 ([0-9a-f]{40})\Z")
FURNITURE = re.compile(r"<noinclude>.*?</noinclude>", re.DOTALL)
TEMPLATE = re.compile(r"\{\{([^{}]*)\}\}")
LINK = re.compile(r"\[\[([^\[\]|]*)(?:\|([^\[\]]*))?\]\]")
NAMED = re.compile(r"\A\s*([A-Za-z_][\w-]*)\s*=(.*)\Z", re.DOTALL)
FOOTNOTE = re.compile(r"<ref>(.*?)</ref>", re.DOTALL)
EMPHASIS = re.compile(r"'''|''")
SOFT_HYPHEN = "\u00ad"
RESIDUE = re.compile(r"\{\{|\}\}|\[\[|\]\]|<[^>]*>")

ACTIONS = ("unwrap", "drop", "literal", "plate", "smallcaps", "sic", "hws", "hwe")


# ---------------------------------------------------------------------------
# Page furniture
# ---------------------------------------------------------------------------


def unfurnish(lines: Iterable[str]) -> list[str]:
    """Every line with `<noinclude>…</noinclude>` removed, frame by frame.

    Furniture crosses lines, so each frame's body is stripped as one string, and
    each removed span leaves behind the newlines it held. The result has one
    string per input line, so line numbers survive. Frame lines are kept as is.
    """
    lines = list(lines)
    out: list[str] = []
    body: list[str] = []

    def flush() -> None:
        stripped = FURNITURE.sub(lambda m: "\n" * m.group(0).count("\n"), "\n".join(body))
        if "noinclude>" in stripped:
            first = len(out) + 1
            raise BuildError(f"lines {first}-{first + len(body) - 1}: unbalanced <noinclude>")
        if body:
            out.extend(stripped.split("\n"))
        body.clear()

    for line in lines:
        if FRAME.match(line):
            flush()
            out.append(line)
        else:
            body.append(line)
    flush()
    assert len(out) == len(lines)
    return out


# ---------------------------------------------------------------------------
# Templates
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Call:
    name: str
    positional: tuple[str, ...]
    named: dict[str, str]


def call(inner: str) -> Call:
    name, *args = inner.split("|")
    positional: list[str] = []
    named: dict[str, str] = {}
    for arg in args:
        match = NAMED.match(arg)
        if match:
            named[match.group(1)] = match.group(2)
        else:
            positional.append(arg)
    return Call(name.strip(), tuple(positional), named)


def calls(text: str) -> list[Call]:
    """The templates in a string, innermost first, without rendering any of them."""
    found = []
    while True:
        match = TEMPLATE.search(text)
        if not match:
            return found
        found.append(call(match.group(1)))
        text = text[: match.start()] + text[match.end() :]


class Templates:
    """mapping.toml's [templates]: the closed table of what each template becomes."""

    def __init__(self, table: dict[str, dict[str, Any]]) -> None:
        for name, row in table.items():
            if row.get("action") not in ACTIONS:
                raise BuildError(
                    f"[templates].{name!r} has action {row.get('action')!r}, "
                    f"which is none of {ACTIONS}"
                )
        self.table = table
        self.handlers: dict[str, Callable[[Call, dict[str, Any]], str]] = {
            "unwrap": unwrap,
            "drop": lambda c, row: "",
            "literal": literal,
            "smallcaps": smallcaps,
            "sic": sic,
            "hws": hws,
            "hwe": hwe,
        }

    def action(self, name: str) -> str | None:
        row = self.table.get(name)
        return row["action"] if row else None

    def render(self, text: str, where: str) -> str:
        text = links(text, where)
        while True:
            match = TEMPLATE.search(text)
            if not match:
                break
            found = call(match.group(1))
            row = self.table.get(found.name)
            if row is None:
                raise BuildError(
                    f"{where}: template {{{{{found.name}}}}} is not in mapping.toml's "
                    f"[templates], so nothing says what it becomes"
                )
            if row["action"] == "plate":
                raise BuildError(f"{where}: {{{{{found.name}}}}} is a plate inside a text line")
            try:
                rendered = self.handlers[row["action"]](found, row)
            except BuildError as exc:
                raise BuildError(f"{where}: {{{{{found.name}}}}}: {exc}") from None
            text = text[: match.start()] + rendered + text[match.end() :]
        return text


def unwrap(found: Call, row: dict[str, Any]) -> str:
    """Keep one argument, which must be the last positional one."""
    keep = row.get("arg", 1)
    if found.named or len(found.positional) != keep:
        raise BuildError(f"takes {keep} positional argument(s) and nothing else")
    return found.positional[keep - 1]


def literal(found: Call, row: dict[str, Any]) -> str:
    want = row.get("args")
    if want is not None and list(found.positional) != want:
        raise BuildError(f"arguments {list(found.positional)} are not {want}")
    if want is None and (found.positional or found.named):
        raise BuildError("takes no arguments")
    return row["value"]


def smallcaps(found: Call, row: dict[str, Any]) -> str:
    """Small capitals keep the case they were printed in: {{sc|The}} is `The`."""
    return unwrap(found, {"arg": 1})


def sic(found: Call, row: dict[str, Any]) -> str:
    """{{SIC|printed|correction}} carries the printed form."""
    if found.named or len(found.positional) not in (1, 2):
        raise BuildError("takes the printed form and optionally a correction")
    return found.positional[0]


def hws(found: Call, row: dict[str, Any]) -> str:
    """The first half of a word hyphenated over a page break.

    {{hws|first|whole}} renders the whole word, and the next page's {{hwe}}
    renders nothing. {{hws|s=first|e=rest}} renders the first part, and the next
    page carries the rest as text. paragraphs() joins either with no space.
    """
    if found.positional and not found.named and len(found.positional) == 2:
        return found.positional[1]
    if not found.positional and set(found.named) == {"s", "e"}:
        return found.named["s"]
    raise BuildError("is neither {{hws|first|whole}} nor {{hws|s=first|e=rest}}")


def hwe(found: Call, row: dict[str, Any]) -> str:
    if found.named or len(found.positional) != 2:
        raise BuildError("is not {{hwe|rest|whole}}")
    return ""


def links(text: str, where: str) -> str:
    def label(match: re.Match[str]) -> str:
        target, shown = match.group(1), match.group(2)
        if target.startswith("File:"):
            raise BuildError(f"{where}: an image inside a text line")
        return shown if shown is not None else target

    return LINK.sub(label, text)


# ---------------------------------------------------------------------------
# Markup
# ---------------------------------------------------------------------------


def collapse(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def footnotes(text: str) -> tuple[str, list[str]]:
    """A paragraph less its <ref> footnotes, and the footnotes."""
    notes = [collapse(n) for n in FOOTNOTE.findall(text)]
    return collapse(FOOTNOTE.sub("", text)), notes


def plain(text: str, where: str) -> str:
    """Rendered wikitext with its emphasis removed, refusing any markup left over.

    Soft hyphens go too. Wikisource keeps the printing's line-end hyphens as
    U+00AD, which no reader sees, and which would stop "abundance" matching.
    """
    text = collapse(EMPHASIS.sub("", text).replace(SOFT_HYPHEN, ""))
    residue = RESIDUE.search(text)
    if residue:
        raise BuildError(f"{where}: {residue.group(0)!r} is left in {text[:60]!r}")
    if not text:
        raise BuildError(f"{where}: nothing is left once markup is removed")
    return text


def ink(text: str) -> str:
    """The characters of a string other than whitespace, for conservation."""
    return re.sub(r"\s+", "", text)
