"""Codec for ``[[label]]`` note links inside Markdown.

This module is a **pure text codec**: no database, no resolution, no policy. It
answers one question - which link labels does this Markdown text declare? - so the
save path (``app/services/note_service.py``) and the 0010 backfill use the exact
same rules instead of two drifting copies.

Rules:

* a link is ``[[label]]``; the label is trimmed and must be 1..200 characters
  with no brackets or newlines (``[[a [[b]]`` is not a nested link);
* ``\\[[label]]`` is an escape: the text is shown literally and is **not** a link,
  so a note can document the syntax without linking;
* fenced code blocks (``` or ~~~, optionally indented and with an info string) are
  skipped: a ``[[...]]`` inside a code sample is documentation, not a relation;
* the same label twice in one body is one link - a link is a relation between two
  notes, not an occurrence list;
* order is first-appearance order, which keeps results stable for display and
  tests.

Deliberately **not** handled here: inline code spans (`` `[[x]]` ``) are still
treated as links. Doing that correctly needs a real Markdown parser, and adding a
dependency is out of scope for this slice; the limitation is documented and
covered by a test so it cannot be mistaken for support.
"""
from __future__ import annotations

import re

MAX_LABEL_LENGTH = 200

#: An unescaped ``[[...]]`` with a trim-able, bracket-free label.
_LINK = re.compile(r"(?<!\\)\[\[([^\[\]\r\n]{1,200})\]\]")
#: Fence openers/closers: up to three spaces of indent, then ``` or ~~~.
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


def parse_note_links(markdown: str) -> list[str]:
    """Labels declared by ``markdown``, de-duplicated, in first-appearance order."""
    if not markdown:
        return []

    labels: list[str] = []
    seen: set[str] = set()
    fence: str | None = None

    for line in markdown.splitlines():
        fence_match = _FENCE.match(line)
        if fence_match:
            marker = fence_match.group(1)
            if fence is None:
                fence = marker[0]
                continue
            if marker[0] == fence:
                fence = None
                continue
        if fence is not None:
            continue

        for match in _LINK.finditer(line):
            label = match.group(1).strip()
            if not label or len(label) > MAX_LABEL_LENGTH:
                continue
            if label in seen:
                continue
            seen.add(label)
            labels.append(label)

    return labels
