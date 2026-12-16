"""Read-only history and new-version choices for a thread's material pointer.

An old paragraph thread keeps its frozen pointer after a document revision
changes; this module answers two separate questions without writing anything:

* what the old reference actually pointed at (kept in the retained revision
  sidecar, or an explicit statement that it cannot be read);
* which current-revision paragraphs the learner may explicitly choose next.

It never rebinds a thread by title or position. Choosing one of the candidates
is the existing thread update command, which validates and freezes the revision
it really resolved.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal

from app.services import document_reading
from app.services.source_traceability import revision_is_readable
from app.services.study_thread_common import (
    load_json,
    readable_thread_connection,
    require_id,
    require_thread,
)
from app.services.study_thread_scope import (
    SOURCE_KIND_CONVERSATION,
    SOURCE_KIND_DOCUMENT,
    SOURCE_KIND_NONE,
    source_kind,
    source_status,
)
from app.storage.history import list_current_learning_units
from app.storage.repositories import get_document, get_learning_unit, list_chunks

OLD_READABLE = "readable"
OLD_UNAVAILABLE = "unavailable"
OLD_NOT_APPLICABLE = "not_applicable"

CURRENT_READY = "ready"
CURRENT_UNORGANIZED = "unorganized"
CURRENT_MISSING = "missing"

OLD_EXCERPT_LIMIT = 800
CANDIDATE_EXCERPT_LIMIT = 240


def _bounded_excerpt(text: str, limit: int) -> str:
    stripped = text.strip()
    if len(stripped) <= limit:
        return stripped
    return stripped[:limit].rstrip() + "…"


def _unit_chunk_ids(unit: sqlite3.Row | None) -> list[str]:
    if unit is None:
        return []
    refs = load_json(unit["source_refs_json"], [])
    if not isinstance(refs, list):
        return []
    ordered: list[str] = []
    for ref in refs:
        if isinstance(ref, Mapping) and ref.get("chunkId") is not None:
            chunk_id = str(ref["chunkId"])
            if chunk_id and chunk_id not in ordered:
                ordered.append(chunk_id)
    return ordered


def _old_reference(
    conn: sqlite3.Connection,
    source: Mapping[str, Any] | None,
    *,
    db_path: Path | str,
) -> dict[str, Any]:
    kind = source_kind(source)
    if kind == SOURCE_KIND_NONE:
        return {
            "status": OLD_NOT_APPLICABLE,
            "reason": "no_material_source",
            "documentId": None,
            "learningUnitId": None,
            "chunkId": None,
            "contentRevisionId": None,
            "documentTitle": None,
            "unitTitle": None,
            "section": None,
            "excerpt": None,
            "canOpenOriginal": False,
        }
    if kind == SOURCE_KIND_CONVERSATION:
        return {
            "status": OLD_NOT_APPLICABLE,
            "reason": "conversation_context",
            "documentId": None,
            "learningUnitId": None,
            "chunkId": None,
            "contentRevisionId": None,
            "documentTitle": None,
            "unitTitle": None,
            "section": None,
            "excerpt": None,
            "canOpenOriginal": False,
        }
    document_id = str(source.get("documentId") or "")
    unit_id = str(source.get("learningUnitId") or "")
    chunk_id = (
        None if source.get("chunkId") is None else str(source.get("chunkId"))
    )
    document = get_document(conn, document_id) if document_id else None
    unit = get_learning_unit(conn, unit_id) if unit_id else None
    base = {
        "documentId": document_id,
        "learningUnitId": unit_id,
        "chunkId": chunk_id,
        "contentRevisionId": (
            None
            if source.get("contentRevisionId") is None
            else str(source.get("contentRevisionId"))
        ),
        "documentTitle": None,
        "unitTitle": None if unit is None else str(unit["title"]),
        "section": None,
        "excerpt": None,
        "canOpenOriginal": False,
    }
    if document is None:
        return {**base, "status": OLD_UNAVAILABLE, "reason": "document_not_found"}
    chunk_ids = [chunk_id] if chunk_id else _unit_chunk_ids(unit)
    if not chunk_ids:
        return {
            **base,
            "status": OLD_UNAVAILABLE,
            "reason": "paragraph_reference_missing",
        }
    frozen = source.get("contentRevisionId")
    if frozen is None:
        status_state, _detail = source_status(conn, source)
        if status_state != "ready":
            return {
                **base,
                "status": OLD_UNAVAILABLE,
                "reason": "source_revision_unrecorded",
            }
        inferred = (
            (None if unit is None else unit["content_revision_id"])
            or document["current_content_revision_id"]
        )
        if not inferred:
            return {
                **base,
                "status": OLD_UNAVAILABLE,
                "reason": "source_revision_unrecorded",
            }
        frozen = inferred
    revision = str(frozen)
    base["contentRevisionId"] = revision
    if not revision_is_readable(conn, document_id, revision):
        return {**base, "status": OLD_UNAVAILABLE, "reason": "revision_not_retained"}
    material = document_reading.read_revision_material(
        document_id,
        revision,
        chunk_ids,
        db_path=db_path,
    )
    if material["status"] != "RESOLVED":
        return {**base, "status": OLD_UNAVAILABLE, "reason": "revision_unreadable"}
    blocks = [
        block
        for block in material["blocks"]
        if str(block.get("text") or "").strip()
    ]
    if not blocks:
        return {**base, "status": OLD_UNAVAILABLE, "reason": "paragraph_unreadable"}
    first = blocks[0]
    return {
        **base,
        "status": OLD_READABLE,
        "reason": None,
        "documentTitle": material["documentTitle"],
        "section": first.get("section") or base["unitTitle"],
        "excerpt": _bounded_excerpt(
            "\n\n".join(str(block["text"]) for block in blocks),
            OLD_EXCERPT_LIMIT,
        ),
        "canOpenOriginal": unit is not None,
    }


def _current_version(
    conn: sqlite3.Connection,
    document_id: str,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    document = get_document(conn, document_id) if document_id else None
    if document is None:
        return (
            {
                "documentId": document_id,
                "contentRevisionId": None,
                "status": CURRENT_MISSING,
                "detail": "document_not_found",
            },
            [],
        )
    current_revision = document["current_content_revision_id"]
    if not current_revision:
        return (
            {
                "documentId": document_id,
                "contentRevisionId": None,
                "status": CURRENT_MISSING,
                "detail": "current_revision_missing",
            },
            [],
        )
    revision = str(current_revision)
    chunks = {str(row["id"]): row for row in list_chunks(conn, document_id)}
    candidates: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for unit in list_current_learning_units(conn, document_id):
        unit_id = str(unit["id"])
        unit_revision = str(unit["content_revision_id"] or revision)
        for ref in load_json(unit["source_refs_json"], []) or []:
            if not isinstance(ref, Mapping):
                continue
            chunk_id = ref.get("chunkId")
            if chunk_id is None:
                continue
            chunk_id = str(chunk_id)
            key = (unit_id, chunk_id)
            if key in seen or chunk_id not in chunks:
                continue
            seen.add(key)
            chunk = chunks[chunk_id]
            candidates.append(
                {
                    "documentId": document_id,
                    "learningUnitId": unit_id,
                    "chunkId": chunk_id,
                    "contentRevisionId": unit_revision,
                    "unitTitle": str(unit["title"]),
                    "section": chunk["section"],
                    "pageStart": int(chunk["page_start"]),
                    "excerpt": _bounded_excerpt(
                        str(chunk["content"] or ""),
                        CANDIDATE_EXCERPT_LIMIT,
                    ),
                }
            )
    status: Literal["ready", "unorganized"] = (
        CURRENT_READY if candidates else CURRENT_UNORGANIZED
    )
    detail = None if candidates else "current_revision_unorganized"
    return (
        {
            "documentId": document_id,
            "contentRevisionId": revision,
            "status": status,
            "detail": detail,
        },
        candidates,
    )


def read_source_recovery(
    thread_id: str, *, db_path: Path | str
) -> dict[str, Any]:
    """Read one thread's old reference and the current version's choices."""
    identifier = require_id(thread_id, what="学习线程标识")
    with readable_thread_connection(db_path) as conn:
        thread = require_thread(conn, identifier)
        source = load_json(thread["source_json"], None)
        if not isinstance(source, Mapping):
            source = None
        old_reference = _old_reference(conn, source, db_path=db_path)
        if source_kind(source) != SOURCE_KIND_DOCUMENT:
            current_version = None
            candidates: list[dict[str, Any]] = []
        else:
            current_version, candidates = _current_version(
                conn, str(source.get("documentId") or "")
            )
    return {
        "threadId": str(thread["id"]),
        "source": None if source is None else dict(source),
        "oldReference": old_reference,
        "currentVersion": current_version,
        "candidates": candidates,
    }
