"""Verified reading selection context for one Agent run (V4 A02-1).

The client may say *which* passage of a learning unit it selected; it cannot
make up the text or the location. This module owns the one check that turns a
selection descriptor (document, unit, revision, block anchor, quote and
optional character range) into a fragment of the server's retained unit reading,
or refuses it:

* empty / blank selection, an over-bound quote, a block outside the unit, or a
  quote that does not match the block text at the claimed offsets is
  ``VALIDATION_FAILED`` (422);
* a revision different from the retained reading is ``STALE_CONTEXT`` (409);
* without offsets a quote that occurs more than once in its block is ambiguous
  and is refused - the server never guesses the first occurrence.

The reading owner is ``document_reading.read_learning_unit``; nothing here reads
storage, writes anything, or keeps a second copy of the text.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from app.services import document_reading
from app.services.agent.material_context import MATERIAL_STATUSES, fingerprint
from app.services.agent.run_errors import AgentError

MAX_SELECTION_CHARS = 600
_SELECTION_ID_LIMIT = 200


class InvalidSelection(AgentError):
    code = "VALIDATION_FAILED"


class SelectionRevisionStale(AgentError):
    code = "STALE_CONTEXT"


class SelectionNotFound(AgentError):
    code = "RESOURCE_NOT_FOUND"


class SelectionScopeMismatch(AgentError):
    code = "REVISION_CONFLICT"


@dataclass(frozen=True, slots=True)
class VerifiedSelection:
    """One fragment of a retained unit reading, verified against its owner."""

    document_id: str
    learning_unit_id: str
    content_revision_id: str | None
    document_title: str
    unit_title: str
    block_id: str
    chunk_ids: tuple[str, ...]
    page_number: int | None
    location_type: str | None
    section: str | None
    char_start: int
    char_end: int
    quote: str

    def wire_payload(self) -> dict[str, object]:
        return {
            "documentId": self.document_id,
            "learningUnitId": self.learning_unit_id,
            "contentRevisionId": self.content_revision_id,
            "documentTitle": self.document_title,
            "unitTitle": self.unit_title,
            "blockId": self.block_id,
            "chunkIds": list(self.chunk_ids),
            "pageNumber": self.page_number,
            "locationType": self.location_type,
            "section": self.section,
            "charStart": self.char_start,
            "charEnd": self.char_end,
            "quote": self.quote,
        }

    def fingerprint(self) -> str:
        return fingerprint(
            json.dumps(
                self.wire_payload(),
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
        )

    def to_wire(self) -> dict[str, object]:
        return {**self.wire_payload(), "fingerprint": self.fingerprint()}


def stamp_fields(selection: VerifiedSelection | None) -> dict[str, object]:
    """The selection's share of the preview/send stamp (all fields always present)."""

    if selection is None:
        return {
            "selectionFingerprint": None,
            "selectionDocumentId": None,
            "selectionLearningUnitId": None,
            "selectionRevisionId": None,
            "selectionBlockId": None,
        }
    return {
        "selectionFingerprint": selection.fingerprint(),
        "selectionDocumentId": selection.document_id,
        "selectionLearningUnitId": selection.learning_unit_id,
        "selectionRevisionId": selection.content_revision_id,
        "selectionBlockId": selection.block_id,
    }


def _identifier(raw: Mapping[str, object], key: str) -> str:
    value = raw.get(key)
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > _SELECTION_ID_LIMIT
    ):
        raise InvalidSelection(f"选段字段 {key} 必须是非空标识。")
    return value.strip()


def _request_revision(raw: Mapping[str, object]) -> str:
    value = raw.get("contentRevisionId")
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > _SELECTION_ID_LIMIT
    ):
        raise InvalidSelection("选段缺少可核对的资料修订号。")
    return value.strip()


def _quote(raw: Mapping[str, object]) -> str:
    value = raw.get("quote")
    if not isinstance(value, str):
        raise InvalidSelection("选段正文必须是文本。")
    if not value.strip():
        raise InvalidSelection("选区为空，无法作为选段发送。")
    if len(value) > MAX_SELECTION_CHARS:
        raise InvalidSelection(
            f"选段超过 {MAX_SELECTION_CHARS} 字上限，请缩小选区后再发送。",
            detail={"limit": MAX_SELECTION_CHARS, "length": len(value)},
        )
    if "\x00" in value:
        raise InvalidSelection("选段包含无效字符。")
    if value != value.strip():
        raise InvalidSelection("选段不能带首尾空白，请重新选择。")
    return value


def _offsets(raw: Mapping[str, object]) -> tuple[int, int] | None:
    start = raw.get("charStart")
    end = raw.get("charEnd")
    if start is None and end is None:
        return None
    if not (
        isinstance(start, int)
        and not isinstance(start, bool)
        and isinstance(end, int)
        and not isinstance(end, bool)
    ):
        raise InvalidSelection("选段起止位置必须是整数。")
    if start < 0 or end <= start:
        raise InvalidSelection("选段起止位置越界。")
    return start, end


def resolve_selection(
    raw: Mapping[str, object], *, db_path: Path | str
) -> VerifiedSelection:
    """Verify one selection descriptor against the reading owner's retained text."""

    document_id = _identifier(raw, "documentId")
    learning_unit_id = _identifier(raw, "learningUnitId")
    revision = _request_revision(raw)
    block_id = _identifier(raw, "blockId")
    quote = _quote(raw)
    offsets = _offsets(raw)

    try:
        reading = document_reading.read_learning_unit(
            document_id, learning_unit_id, db_path=db_path
        )
    except LookupError as exc:
        raise SelectionNotFound("选段所属的资料或学习单元不存在。") from exc

    status = str(reading.get("status") or "UNLOCATABLE")
    if status not in MATERIAL_STATUSES:
        raise InvalidSelection("该学习单元正文无法定位，不能确认选段。")
    current_revision = reading.get("contentRevisionId")
    if current_revision != revision:
        raise SelectionRevisionStale(
            "选段所属的资料修订已经变化，本次请求没有发送。请重新选择后再发送。",
            detail={
                "expectedRevision": current_revision,
                "selectedRevision": revision,
            },
        )

    blocks = [
        block
        for block in (reading.get("blocks") or [])
        if isinstance(block, Mapping)
    ]
    matched = [block for block in blocks if str(block.get("id") or "") == block_id]
    if not matched:
        raise InvalidSelection("选段不在该学习单元的原文段落中。")
    if len(matched) > 1:
        raise InvalidSelection("所选段落对应多个原文候选，无法唯一确定选段位置。")
    block = matched[0]
    block_text = block.get("text")
    if not isinstance(block_text, str) or not block_text:
        raise InvalidSelection("所选段落没有可核对的原文。")

    if offsets is None:
        first = block_text.find(quote)
        if first < 0:
            raise InvalidSelection("选段与原文不一致，本次请求没有发送。")
        if block_text.find(quote, first + 1) >= 0:
            raise InvalidSelection(
                "选段在该段落中出现多次，无法唯一确定位置；请缩小选区或重新选择。",
                detail={"reason": "ambiguous_selection"},
            )
        char_start, char_end = first, first + len(quote)
    else:
        char_start, char_end = offsets
        if char_end > len(block_text):
            raise InvalidSelection("选段位置超出该段落原文范围，本次请求没有发送。")
        if block_text[char_start:char_end] != quote:
            raise InvalidSelection("选段与原文在该位置不一致，本次请求没有发送。")

    raw_page = block.get("number")
    location_type = block.get("locationType")
    page_number = (
        raw_page
        if location_type in ("page", "slide")
        and isinstance(raw_page, int)
        and not isinstance(raw_page, bool)
        else None
    )
    raw_section = block.get("section")
    section = (
        raw_section if isinstance(raw_section, str) and raw_section.strip() else None
    )
    raw_chunks = block.get("chunkIds")
    chunk_ids = (
        tuple(str(chunk) for chunk in raw_chunks if isinstance(chunk, str) and chunk)
        if isinstance(raw_chunks, (list, tuple))
        else ()
    )
    return VerifiedSelection(
        document_id=document_id,
        learning_unit_id=learning_unit_id,
        content_revision_id=(
            current_revision if isinstance(current_revision, str) else None
        ),
        document_title=str(reading.get("documentTitle") or ""),
        unit_title=str(reading.get("unitTitle") or ""),
        block_id=block_id,
        chunk_ids=chunk_ids,
        page_number=page_number,
        location_type=location_type if isinstance(location_type, str) else None,
        section=section,
        char_start=char_start,
        char_end=char_end,
        quote=quote,
    )


def check_selection_scope(
    selection: VerifiedSelection,
    *,
    thread: object = None,
    material: object = None,
) -> None:
    """Refuse a selection that belongs to another material or thread binding."""

    mismatched: list[str] = []

    def mismatch(field: str) -> None:
        if field not in mismatched:
            mismatched.append(field)

    thread_source = getattr(thread, "source", None)
    if isinstance(thread_source, Mapping):
        bound_document = thread_source.get("documentId")
        bound_unit = thread_source.get("learningUnitId")
        if isinstance(bound_document, str) and selection.document_id != bound_document:
            mismatch("selection.documentId")
        if isinstance(bound_unit, str) and selection.learning_unit_id != bound_unit:
            mismatch("selection.learningUnitId")
    material_document = getattr(material, "document_id", None)
    material_unit = getattr(material, "learning_unit_id", None)
    if (
        isinstance(material_document, str)
        and selection.document_id != material_document
    ):
        mismatch("selection.documentId")
    if isinstance(material_unit, str) and selection.learning_unit_id != material_unit:
        mismatch("selection.learningUnitId")
    if mismatched:
        raise SelectionScopeMismatch(
            "选择的选段不属于当前资料或学习线程，本次请求没有发送。",
            detail={"mismatchedFields": mismatched},
        )


__all__ = [
    "MAX_SELECTION_CHARS",
    "InvalidSelection",
    "SelectionNotFound",
    "SelectionRevisionStale",
    "SelectionScopeMismatch",
    "VerifiedSelection",
    "check_selection_scope",
    "resolve_selection",
    "stamp_fields",
]
