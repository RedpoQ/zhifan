"""Resolve and freeze the source pointers owned by a study thread.

``sourceRef`` is a discriminated union over the three ways a thread may start,
and this module is its only owner. The discriminator is **field presence**, not
a new tag field, so rows written before the union keep their exact bytes:

* document range — ``{documentId, learningUnitId, chunkId?, contentRevisionId?}``;
* conversation context — ``{conversationId}``, a pointer at that id in the Agent
owner's ``conversations`` table (the id is frozen here, the messages stay with
their owner);
* no source — ``null``: a bare goal with neither material nor context.

``sourceState`` in the bundle describes the **material** binding only, so a
conversation context projects to ``status: "none"`` with
``detail: "conversation_context"``: there is no original text to read from it.
Whether that conversation still exists is the Agent owner's read, not a
material state.

Whether a material pointer is still locatable is decided in one place:
``study_thread_locatable_revisions`` (m0580), read through
``study_thread_repository.revision_is_locatable``. That view states the one rule
both entry points here share — opening a new pointer (``freeze_source``) and
displaying a stored one (``source_status``) — so a thread cannot be openable by
one and unlocatable by the other. This module adds only the paragraph check,
which is a fact about a chunk row and the unit's ``source_refs``, and names
*why* a pointer was refused.
"""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from typing import Any

from app.services.source_traceability import revision_is_readable
from app.services.study_thread_common import (
    MAX_ID_LENGTH,
    StudyThreadError,
    load_json,
    require_text,
)
from app.storage.agent_repository import get_conversation
from app.storage.repositories import get_learning_unit
from app.storage.study_thread_repository import revision_is_locatable

DOCUMENT_SOURCE_FIELDS: tuple[str, ...] = (
    "documentId",
    "learningUnitId",
    "chunkId",
    "contentRevisionId",
)
CONVERSATION_SOURCE_FIELDS: tuple[str, ...] = ("conversationId",)
#: Every field a stored pointer may carry: presence of a field picks the branch.
SOURCE_FIELDS: tuple[str, ...] = DOCUMENT_SOURCE_FIELDS + CONVERSATION_SOURCE_FIELDS

SOURCE_KIND_DOCUMENT = "document"
SOURCE_KIND_CONVERSATION = "conversation"
SOURCE_KIND_NONE = "none"

CONVERSATION_CONTEXT_DETAIL = "conversation_context"


def source_kind(source: object) -> str:
    """Which branch of the union a stored or incoming pointer is on.

    Reading never raises on an old or unexpected value: anything that is not a
    mapping, and any object naming neither branch, is "no source".
    """
    if not isinstance(source, Mapping):
        return SOURCE_KIND_NONE
    if "conversationId" in source:
        return SOURCE_KIND_CONVERSATION
    if "documentId" in source or "learningUnitId" in source:
        return SOURCE_KIND_DOCUMENT
    return SOURCE_KIND_NONE


def require_source(value: object) -> dict[str, Any] | None:
    """Validate a source identity at the boundary; ``None`` is "no source"."""
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise StudyThreadError("INVALID_SOURCE_REF", "资料定位必须是一个对象。")
    unknown = sorted(set(value) - set(SOURCE_FIELDS))
    if unknown:
        raise StudyThreadError(
            "INVALID_SOURCE_REF", f"资料定位包含未知字段：{', '.join(unknown)}。"
        )
    if "conversationId" in value:
        material = sorted(
            key
            for key in DOCUMENT_SOURCE_FIELDS
            if key in value and value[key] is not None
        )
        if material:
            raise StudyThreadError(
                "INVALID_SOURCE_REF",
                "学习线程只能有一种起点，会话上下文不能再带资料字段："
                f"{', '.join(material)}。",
            )
        return {
            "conversationId": require_text(
                value.get("conversationId"),
                code="INVALID_SOURCE_REF",
                message="会话定位字段 conversationId 不能为空。",
                max_length=MAX_ID_LENGTH,
            )
        }
    normalized: dict[str, Any] = {}
    for key in ("documentId", "learningUnitId"):
        normalized[key] = require_text(
            value.get(key),
            code="INVALID_SOURCE_REF",
            message=f"资料定位缺少必填字段：{key}。",
            max_length=MAX_ID_LENGTH,
        )
    for key in ("chunkId", "contentRevisionId"):
        if key in value and value[key] is not None:
            normalized[key] = require_text(
                value[key],
                code="INVALID_SOURCE_REF",
                message=f"资料定位字段 {key} 不能为空。",
                max_length=MAX_ID_LENGTH,
            )
    return normalized


def source_json(source: Mapping[str, Any] | None) -> str | None:
    if source is None:
        return None
    return json.dumps(dict(source), ensure_ascii=False, sort_keys=True)


def _unit_chunk_ids(unit: sqlite3.Row) -> set[str]:
    refs = load_json(unit["source_refs_json"], [])
    if not isinstance(refs, list):
        return set()
    return {
        str(item["chunkId"])
        for item in refs
        if isinstance(item, Mapping) and item.get("chunkId") is not None
    }


def _source_rows(
    conn: sqlite3.Connection, document_id: str, unit_id: str
) -> tuple[sqlite3.Row | None, sqlite3.Row | None]:
    document = conn.execute(
        "SELECT current_content_revision_id FROM documents WHERE id = ?",
        (document_id,),
    ).fetchone()
    if document is None:
        return None, None
    unit = get_learning_unit(conn, unit_id)
    if unit is None or unit["document_id"] != document_id:
        return document, None
    return document, unit


def _chunk_in_document(
    conn: sqlite3.Connection, document_id: str, chunk_id: str
) -> bool:
    return conn.execute(
        "SELECT 1 FROM chunks WHERE id = ? AND document_id = ?;",
        (chunk_id, document_id),
    ).fetchone() is not None


def _unready_revision_detail(
    conn: sqlite3.Connection,
    document_id: str,
    unit: sqlite3.Row,
    frozen_revision: object,
) -> str:
    """Name why the readiness view refused a pointer this module already read.

    The decision belongs to ``study_thread_locatable_revisions``; this only picks
    the sentence a reader gets, so it never reports ``ready`` and never adds a new
    failure shape. A pointer whose revision the document can still read, but its
    unit no longer uses, moved with its chapter (``learning_unit_revision_changed``);
    one whose revision is gone from the document moved with the document.
    """
    if frozen_revision is None:
        # A legacy pointer cannot establish its intended revision after reprocessing.
        return "document_revision_changed"
    frozen = str(frozen_revision)
    if not revision_is_readable(conn, document_id, frozen):
        return "document_revision_changed"
    if unit["content_revision_id"] is not None and frozen != str(unit["content_revision_id"]):
        return "learning_unit_revision_changed"
    return "document_revision_changed"


def source_status(
    conn: sqlite3.Connection, source: Mapping[str, Any] | None
) -> tuple[str, str | None]:
    """Resolve a stored pointer for display, including legacy unversioned pointers.

    Only the document branch has a material state. A conversation context has no
    original text, so it reads as ``none`` with its own detail rather than a fake
    ``ready`` (which would send a reader after a document it does not have) or a
    failure state (nothing about it is broken).
    """
    kind = source_kind(source)
    if kind == SOURCE_KIND_NONE:
        return "none", None
    if kind == SOURCE_KIND_CONVERSATION:
        return "none", CONVERSATION_CONTEXT_DETAIL
    document_id = str(source.get("documentId") or "")
    document, unit = _source_rows(
        conn, document_id, str(source.get("learningUnitId") or "")
    )
    if document is None:
        return "missing", "document_not_found"
    if unit is None:
        return "unlocatable", "learning_unit_not_in_document"
    if (chunk_id := source.get("chunkId")) is not None:
        if not _chunk_in_document(conn, document_id, str(chunk_id)):
            return "unlocatable", "chunk_not_in_document"
        if str(chunk_id) not in _unit_chunk_ids(unit):
            return "unlocatable", "chunk_not_in_learning_unit"
    revision = source.get("contentRevisionId")
    if revision_is_locatable(
        conn,
        document_id=document_id,
        learning_unit_id=str(unit["id"]),
        content_revision_id=None if revision is None else str(revision),
    ):
        return "ready", None
    return "unlocatable", _unready_revision_detail(conn, document_id, unit, revision)


def freeze_source(
    conn: sqlite3.Connection, source: Mapping[str, Any] | None
) -> dict[str, Any] | None:
    """Validate a *new* binding and freeze its content revision.

    A chunk must be named by the selected learning unit's own ``source_refs``;
    "same document" is not enough, because a chunk from another section would
    silently point the thread at the wrong place. When the caller omits the
    revision, the server records the one it actually resolved instead of leaving
    an unversioned pointer that a later reprocess could reinterpret.

    A conversation context has no revision to freeze and no current-version
    rule; it is current exactly while the Agent owner still holds the row, so a
    vanished conversation is a 404 here instead of a thread carrying a dead
    pointer.
    """
    kind = source_kind(source)
    if kind == SOURCE_KIND_NONE:
        return None
    if kind == SOURCE_KIND_CONVERSATION:
        conversation_id = str(dict(source)["conversationId"])
        if get_conversation(conn, conversation_id) is None:
            raise StudyThreadError(
                "RESOURCE_NOT_FOUND",
                "教练对话不存在或已删除，请换一段对话再开始。",
                404,
            )
        return {"conversationId": conversation_id}
    normalized = dict(source)
    document_id = str(normalized["documentId"])
    document, unit = _source_rows(conn, document_id, str(normalized["learningUnitId"]))
    if document is None:
        raise StudyThreadError("RESOURCE_NOT_FOUND", "资料不存在。", 404)
    if unit is None:
        raise StudyThreadError(
            "RESOURCE_NOT_FOUND", "学习单元不属于该资料。", 404
        )
    chunk_id = normalized.get("chunkId")
    if chunk_id is not None and str(chunk_id) not in _unit_chunk_ids(unit):
        raise StudyThreadError(
            "INVALID_SOURCE_REF",
            "所选段落不属于该学习单元，请重新选择原文位置。",
            422,
            details={"detail": "chunk_not_in_learning_unit"},
        )
    if normalized.get("contentRevisionId") is None:
        inferred = unit["content_revision_id"] or document["current_content_revision_id"]
        if inferred is None:
            raise StudyThreadError(
                "INVALID_SOURCE_REF", "该资料还没有可冻结的内容版本。", 422
            )
        normalized["contentRevisionId"] = str(inferred)
    if chunk_id is not None and not _chunk_in_document(conn, document_id, str(chunk_id)):
        detail = "chunk_not_in_document"
    elif revision_is_locatable(
        conn,
        document_id=document_id,
        learning_unit_id=str(unit["id"]),
        content_revision_id=str(normalized["contentRevisionId"]),
    ):
        detail = None
    else:
        detail = _unready_revision_detail(
            conn, document_id, unit, normalized["contentRevisionId"]
        )
    if detail is not None:
        raise StudyThreadError(
            "INVALID_SOURCE_REF",
            "资料定位已失效，请重新选择原文位置。",
            422,
            details={"status": "unlocatable", "detail": detail},
        )
    return normalized
