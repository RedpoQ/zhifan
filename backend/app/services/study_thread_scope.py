"""Resolve and freeze the source pointers owned by a study thread."""
from __future__ import annotations

import json
import sqlite3
from typing import Any, Mapping

from app.services.study_thread_common import (
    MAX_ID_LENGTH,
    StudyThreadError,
    load_json,
    require_text,
)
from app.storage.repositories import get_learning_unit


SOURCE_FIELDS: tuple[str, ...] = (
    "documentId",
    "learningUnitId",
    "chunkId",
    "contentRevisionId",
)


def require_source(value: object) -> dict[str, Any] | None:
    """Validate a source identity; ``None`` is the explicit "no source"."""
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise StudyThreadError("INVALID_SOURCE_REF", "资料定位必须是一个对象。")
    unknown = sorted(set(value) - set(SOURCE_FIELDS))
    if unknown:
        raise StudyThreadError(
            "INVALID_SOURCE_REF", f"资料定位包含未知字段：{', '.join(unknown)}。"
        )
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


def _revision_detail(
    document: sqlite3.Row, unit: sqlite3.Row, frozen_revision: object
) -> str | None:
    document_revision = document["current_content_revision_id"]
    unit_revision = unit["content_revision_id"]
    if frozen_revision is not None:
        if str(frozen_revision) != str(document_revision):
            return "document_revision_changed"
        if unit_revision is not None and str(frozen_revision) != str(unit_revision):
            return "learning_unit_revision_changed"
    elif unit_revision is not None and str(unit_revision) != str(document_revision):
        # A legacy pointer cannot establish its intended revision after reprocessing.
        return "document_revision_changed"
    return None


def source_status(
    conn: sqlite3.Connection, source: Mapping[str, Any] | None
) -> tuple[str, str | None]:
    """Resolve a stored pointer for display, including legacy unversioned pointers."""
    if source is None:
        return "none", None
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
    detail = _revision_detail(document, unit, source.get("contentRevisionId"))
    return ("ready", None) if detail is None else ("unlocatable", detail)


def freeze_source(
    conn: sqlite3.Connection, source: Mapping[str, Any] | None
) -> dict[str, Any] | None:
    """Validate a *new* binding and freeze its content revision.

    A chunk must be named by the selected learning unit's own ``source_refs``;
    "same document" is not enough, because a chunk from another section would
    silently point the thread at the wrong place. When the caller omits the
    revision, the server records the one it actually resolved instead of leaving
    an unversioned pointer that a later reprocess could reinterpret.
    """
    if source is None:
        return None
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
    else:
        detail = _revision_detail(document, unit, normalized["contentRevisionId"])
    if detail is not None:
        raise StudyThreadError(
            "INVALID_SOURCE_REF",
            "资料定位已失效，请重新选择原文位置。",
            422,
            details={"status": "unlocatable", "detail": detail},
        )
    return normalized
