"""Bounded material context shared by the Agent context and tool policy.

``MAX_MATERIAL_CHARS`` is the product's stated character bound for one material
segment, not a provider token window. ``MATERIAL_STATUSES`` names the reading
statuses whose text may be sent; ``PAGE_SCOPE`` is page/slide level.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass

MAX_MATERIAL_CHARS = 1_200
MATERIAL_STATUSES = frozenset({"RESOLVED", "PAGE_SCOPE"})
MATERIAL_TRUNCATION_MARK = "…（节选到此为止）"


def fingerprint(text: str) -> str:
    """Stable digest of exactly the bytes a preview showed."""

    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class MaterialOutlineSegment:
    """One segment declaration in a material outline."""

    index: int
    section: str | None
    sections: tuple[str, ...]
    char_count: int
    char_start: int
    char_end: int

    def to_wire(self) -> dict[str, object]:
        return {
            "index": self.index,
            "section": self.section,
            "sections": list(self.sections),
            "charCount": self.char_count,
            "charStart": self.char_start,
            "charEnd": self.char_end,
        }

    @classmethod
    def from_wire(cls, value: Mapping[str, object]) -> MaterialOutlineSegment:
        raw_sections = value.get("sections")
        sections = (
            tuple(str(item) for item in raw_sections if isinstance(item, str))
            if isinstance(raw_sections, (list, tuple))
            else ()
        )
        section = value.get("section")
        return cls(
            index=int(value["index"]),
            section=section if isinstance(section, str) else None,
            sections=sections,
            char_count=int(value["charCount"]),
            char_start=int(value["charStart"]),
            char_end=int(value["charEnd"]),
        )


@dataclass(frozen=True, slots=True)
class MaterialContext:
    """One explicitly selected learning unit, frozen at its content revision."""

    document_id: str
    learning_unit_id: str
    content_revision_id: str | None
    document_title: str
    unit_title: str
    excerpt: str
    char_count: int
    truncated: bool
    unit_status: str
    fingerprint: str = ""
    limitations: tuple[str, ...] = ()
    segment_index: int = 1
    segment_count: int = 1
    segment_char_start: int = 0
    segment_char_end: int = 0
    total_chars: int = 0
    next_segment: int | None = None
    outline: tuple[MaterialOutlineSegment, ...] = ()

    def to_wire(self) -> dict[str, object]:
        return {
            "documentId": self.document_id,
            "learningUnitId": self.learning_unit_id,
            "contentRevisionId": self.content_revision_id,
            "documentTitle": self.document_title,
            "unitTitle": self.unit_title,
            "excerpt": self.excerpt,
            "charCount": self.char_count,
            "truncated": self.truncated,
            "unitStatus": self.unit_status,
            "fingerprint": self.fingerprint,
            "limitChars": MAX_MATERIAL_CHARS,
            "limitations": list(self.limitations),
            "segmentIndex": self.segment_index,
            "segmentCount": self.segment_count,
            "segmentCharStart": self.segment_char_start,
            "segmentCharEnd": self.segment_char_end,
            "totalChars": self.total_chars,
            "nextSegment": self.next_segment,
            "outline": [entry.to_wire() for entry in self.outline],
        }

    def reading_fingerprint(self) -> str:
        return fingerprint(
            json.dumps(
                self.to_wire(),
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
        )
