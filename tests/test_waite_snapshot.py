"""The Waite snapshot is checkable page by page, without the network"""

from __future__ import annotations

import hashlib
import re
import tomllib
from pathlib import Path

SOURCE = Path(__file__).resolve().parent.parent / "sources" / "waite"
FRAME = re.compile(rb"^%%% page (\d+) rev (\d+) sha1 ([0-9a-f]{40})$", re.MULTILINE)


def manifest() -> dict:
    return tomllib.loads((SOURCE / "SOURCE.toml").read_text(encoding="utf-8"))


def frames() -> list[tuple[int, int, str, bytes]]:
    data = (SOURCE / manifest()["input"]["path"]).read_bytes()
    found = list(FRAME.finditer(data))
    ends = [m.start() for m in found[1:]] + [len(data)]
    return [
        (int(m[1]), int(m[2]), m[3].decode(), data[m.end() + 1 : end - 1])
        for m, end in zip(found, ends, strict=True)
    ]


def test_every_page_is_framed_once_and_in_order():
    assert [number for number, *_ in frames()] == list(range(1, 354))


def test_frames_carry_the_pinned_revisions():
    assert [revid for _, revid, *_ in frames()] == manifest()["snapshot"]["revisions"]


def test_each_frame_matches_upstreams_sha1():
    for number, _, sha1, content in frames():
        assert hashlib.sha1(content).hexdigest() == sha1, f"page {number}"


def test_nothing_precedes_the_first_frame():
    data = (SOURCE / manifest()["input"]["path"]).read_bytes()
    assert FRAME.match(data)
