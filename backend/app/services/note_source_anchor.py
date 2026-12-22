"""The reading location a note was excerpted from, and whether it still reads.

A note's body is the learner's text. This module owns the *other* fact an excerpt
carries: the frozen location in one learning unit it was taken from
(``documentId`` / ``learningUnitId`` / ``contentRevisionId`` / ``blockId`` plus
the character range and the quote), stored in ``note_source_anchors`` (m1186) and
owned here because it belongs to the note, not to the material.

Three things are deliberately not duplicated:

* **which selections may be stored.** The descriptor is verified by
  :func:`app.services.agent.selection_context.resolve_selection`, the existing
  owner of "these bytes really are that block of that retained revision". A
  descriptor without a revision, an out-of-range quote, a block that is not in
  the unit or a revision the material no longer retains is refused there, with
  the code and the readable reason it already declares. Nothing here re-checks
  the text.
* **whether the location still reads.** ``documents.current_content_revision_id``
  and ``learning_units.content_revision_id`` are the one fact for that
  (:func:`app.services.source_traceability.revision_is_readable`), and
  ``document_reading.read_learning_unit`` is the one reader. The stored pointer
  is never rewritten and never silently re-pointed at the current revision.
* **the note write.** Creation goes through ``note_service.create_note_in_tx`` so
  the revision trail, the link index and the idempotency decision stay with their
  owner.

The anchor row is written in the same transaction as note revision 1: an excerpt
that lost its location, or a location without its note, is not a state this
command may leave behind.

One stored location reads as exactly one of:

* ``READY`` - the unit still retains the revision and the quote still sits at
  the stored offsets;
* ``STALE_REVISION`` - the material (document or unit) no longer reads that
  revision (``document_revision_changed`` / ``learning_unit_revision_changed``);
* ``MISSING`` - the document or its learning unit is gone
  (``document_not_found`` / ``learning_unit_not_found``);
* ``UNLOCATABLE`` - the revision is named but its material does not resolve
  (``material_unreadable``), the reading owner's own fail-closed answer;
* ``BLOCK_MISSING`` - the revision reads, but the stored block is not part of
  the unit any more (``block_not_in_learning_unit``);
* ``QUOTE_MISMATCH`` - the block reads, but those offsets hold other text
  (``quote_mismatch``).

Every one of them keeps the frozen location and the frozen labels, so a broken
citation still says where it came from and why it cannot be shown.
"""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from app.services import document_reading, note_service, source_traceability
from app.services.agent import selection_context
from app.services.agent.material_context import MATERIAL_STATUSES
from app.services.note_service_errors import (
    readable_connection,
    writable_connection,
)
from app.storage.note_source_anchor_repository import (
    get_note_source_anchor,
    insert_note_source_anchor,
)
from app.storage.repositories import get_document, get_learning_unit

READY = "ready"
STALE_REVISION = "stale-revision"
MISSING = "missing"
UNLOCATABLE = "unlocatable"
BLOCK_MISSING = "block-missing"
QUOTE_MISMATCH = "quote-mismatch"

REASON_DOCUMENT_NOT_FOUND = "document_not_found"
REASON_UNIT_NOT_FOUND = "learning_unit_not_found"
REASON_DOCUMENT_REVISION_CHANGED = "document_revision_changed"
REASON_UNIT_REVISION_CHANGED = "learning_unit_revision_changed"
REASON_MATERIAL_UNREADABLE = "material_unreadable"
REASON_BLOCK_NOT_IN_UNIT = "block_not_in_learning_unit"
REASON_QUOTE_MISMATCH = "quote_mismatch"


def _excerpt_title(verified: selection_context.VerifiedSelection) -> str:
    """The note's label: the first line of the quote, else the unit it came from.

    A title is required by the note owner and is never edited from the note view,
    so the backend derives it once instead of trusting a second client-side copy
    of the same rule.
    """
    first = verified.quote.strip().splitlines()[0].strip()
    candidate = first or verified.unit_title.strip() or "资料摘录"
    return candidate[: note_service.MAX_TITLE_LENGTH]


def _anchor_payload(verified: selection_context.VerifiedSelection) -> dict[str, Any]:
    """The exact columns ``note_source_anchors`` stores for one verified selection."""
    return {
        "documentId": verified.document_id,
        "learningUnitId": verified.learning_unit_id,
        "contentRevisionId": verified.content_revision_id,
        "blockId": verified.block_id,
        "charStart": verified.char_start,
        "charEnd": verified.char_end,
        "quote": verified.quote,
        "chunkIds": list(verified.chunk_ids),
        "pageNumber": verified.page_number,
        "section": verified.section,
        "documentTitle": verified.document_title,
        "unitTitle": verified.unit_title,
    }


def _chunk_ids(raw: object) -> list[str]:
    try:
        parsed = json.loads(str(raw or "[]"))
    except ValueError:
        return []
    return [str(value) for value in parsed] if isinstance(parsed, list) else []


def _wire(row: sqlite3.Row, *, status: str, reason: str | None) -> dict[str, Any]:
    """The stored location plus its derived state (never a second stored state)."""
    return {
        "documentId": row["document_id"],
        "learningUnitId": row["learning_unit_id"],
        "contentRevisionId": row["content_revision_id"],
        "blockId": row["block_id"],
        "charStart": int(row["char_start"]),
        "charEnd": int(row["char_end"]),
        "quote": row["quote"],
        "chunkIds": _chunk_ids(row["chunk_ids_json"]),
        "pageNumber": row["page_number"],
        "section": row["section"],
        "documentTitle": row["document_title"],
        "unitTitle": row["unit_title"],
        "createdAt": row["created_at"],
        "status": status,
        "reason": reason,
    }


def _evaluate(
    conn: sqlite3.Connection,
    row: sqlite3.Row,
    *,
    db_path: Path | str,
) -> tuple[str, str | None]:
    """Derive the state of one stored location from its owners' live readers."""
    document_id = str(row["document_id"])
    unit_id = str(row["learning_unit_id"])
    if get_document(conn, document_id) is None:
        return MISSING, REASON_DOCUMENT_NOT_FOUND
    unit = get_learning_unit(conn, unit_id)
    if unit is None or unit["document_id"] != document_id:
        return MISSING, REASON_UNIT_NOT_FOUND
    revision = str(row["content_revision_id"])
    if not source_traceability.revision_is_readable(conn, document_id, revision):
        return STALE_REVISION, REASON_DOCUMENT_REVISION_CHANGED
    retained = unit["content_revision_id"]
    if retained is None or str(retained) != revision:
        return STALE_REVISION, REASON_UNIT_REVISION_CHANGED
    reading = document_reading.read_learning_unit(document_id, unit_id, db_path=db_path)
    if str(reading.get("status")) not in MATERIAL_STATUSES:
        return UNLOCATABLE, REASON_MATERIAL_UNREADABLE
    block = next(
        (
            candidate
            for candidate in reading.get("blocks") or []
            if isinstance(candidate, Mapping)
            and str(candidate.get("id") or "") == str(row["block_id"])
        ),
        None,
    )
    if block is None:
        return BLOCK_MISSING, REASON_BLOCK_NOT_IN_UNIT
    text = block.get("text")
    body = text if isinstance(text, str) else ""
    if body[int(row["char_start"]): int(row["char_end"])] != row["quote"]:
        return QUOTE_MISMATCH, REASON_QUOTE_MISMATCH
    return READY, None


def read_source_anchor(note_id: str, *, db_path: Path | str) -> dict[str, Any] | None:
    """The note's stored location with its derived state, or ``None``."""
    with readable_connection(db_path) as conn:
        row = get_note_source_anchor(conn, note_id)
        if row is None:
            return None
        status, reason = _evaluate(conn, row, db_path=db_path)
    return _wire(row, status=status, reason=reason)


def get_note_with_source_anchor(
    note_id: str, *, db_path: Path | str, include_deleted: bool = False
) -> dict[str, Any]:
    """A note read plus its location, so the source bar has one shape to render."""
    note = note_service.get_note(
        note_id, db_path=db_path, include_deleted=include_deleted
    )
    note["sourceAnchor"] = (
        None
        if note.get("deletedAt") is not None
        else read_source_anchor(note_id, db_path=db_path)
    )
    return note


def create_note_excerpt(
    *,
    db_path: Path | str,
    selection: Mapping[str, object],
    idempotency_key: str,
    body_markdown: str | None = None,
) -> dict[str, Any]:
    """Create note revision 1 and its frozen reading location in one transaction.

    The selection is verified before the transaction opens, so a refused
    descriptor writes nothing. A replay (same key, same payload) returns the note
    that was created, with the location it already has.
    """
    verified = selection_context.resolve_selection(selection, db_path=db_path)
    anchor = _anchor_payload(verified)
    body = verified.quote if body_markdown is None else body_markdown
    key = note_service.require_idempotency_key(idempotency_key)
    title = _excerpt_title(verified)
    payload = {
        "op": "create_note_excerpt",
        "title": title,
        "bodyMarkdown": body,
        "selection": anchor,
    }
    fingerprint = note_service.write_fingerprint(payload)

    with writable_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        replayed = note_service.replay_note_write(conn, key, fingerprint)
        if replayed is not None:
            conn.commit()
            result = replayed
        else:
            result = note_service.create_note_in_tx(
                conn,
                title=title,
                body_markdown=body,
                idempotency_key=key,
                request_fingerprint=fingerprint,
            )
            insert_note_source_anchor(
                conn,
                note_id=result["note"]["id"],
                anchor=anchor,
                created_at=result["note"]["createdAt"],
            )
            conn.commit()
    result["note"]["sourceAnchor"] = read_source_anchor(
        result["note"]["id"], db_path=db_path
    )
    return result


__all__ = [
    "BLOCK_MISSING",
    "MISSING",
    "QUOTE_MISMATCH",
    "READY",
    "STALE_REVISION",
    "UNLOCATABLE",
    "create_note_excerpt",
    "get_note_with_source_anchor",
    "read_source_anchor",
]
