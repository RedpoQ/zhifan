"""Read-only document queries for non-HTTP callers (agent tools).

Why this module exists: the document list read currently lives in
``app/api/documents.py`` as a registered storage exception (architecture
contract §4.1). Agent tools may not call the API layer (G2 forbids
``services -> api``), and they must not copy the SQL into a second place, so the
read is lifted into one Application function that both callers can use.

This module only reads:

* it opens ``get_readonly_connection`` (never creates or migrates storage);
* it never issues a write statement;
* it delegates reading-unit assembly, source traceability and search to the
  services that already own those rules instead of re-deriving them.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path

from app.services.document_reading import read_learning_unit
from app.services.local_retrieval import search_chunks
from app.services.source_traceability import get_chunk_sources
from app.storage.database import get_readonly_connection

UNNAMED_DOCUMENT_FALLBACK = "未命名资料"

_HEX_TITLE = re.compile(r"[0-9a-fA-F]{32}")


def display_title(title: str | None, file_name: str | None = None) -> str:
    """Human-readable title; legacy hex-hash titles fall back to the file stem.

    Same rule as the HTTP list endpoint. It is repeated here rather than
    imported because ``services`` may not import ``api`` (G2); if the rule
    changes, both call sites change together and the document list test covers
    the pair.
    """

    stripped = (title or "").strip()
    if stripped and _HEX_TITLE.fullmatch(stripped):
        stem = Path(file_name).stem if file_name else ""
        if stem and not _HEX_TITLE.fullmatch(stem):
            return stem
        return UNNAMED_DOCUMENT_FALLBACK
    return stripped or UNNAMED_DOCUMENT_FALLBACK


def list_documents(*, db_path: Path | str) -> list[dict[str, object]]:
    """List documents newest-first with their chunk count.

    A missing database raises instead of returning an empty library: an empty
    list must never hide a storage failure (plan §10.2).
    """

    with closing(get_readonly_connection(db_path)) as connection:
        connection.execute("BEGIN;")
        rows = connection.execute(
            """
            SELECT d.id, d.title, d.file_name, d.page_count, d.status,
                   d.created_at, d.current_content_revision_id,
                   COALESCE(c.cnt, 0) AS chunk_count
            FROM documents d
            LEFT JOIN (
                SELECT document_id, COUNT(*) AS cnt FROM chunks GROUP BY document_id
            ) c ON c.document_id = d.id
            ORDER BY d.created_at DESC;
            """
        ).fetchall()

    return [
        {
            "documentId": row["id"],
            "title": display_title(row["title"], row["file_name"]),
            "fileName": row["file_name"],
            "pageCount": row["page_count"],
            "chunkCount": row["chunk_count"],
            "status": row["status"],
            "createdAt": row["created_at"],
            "contentRevisionId": row["current_content_revision_id"],
        }
        for row in rows
    ]


def read_unit(document_id: str, unit_id: str, *, db_path: Path | str) -> dict:
    """Assemble one learning unit's readable body via the owning service."""

    return read_learning_unit(document_id, unit_id, db_path=db_path)


def chunk_sources(
    document_id: str,
    content_revision_id: str,
    chunk_id: str,
    *,
    db_path: Path | str,
) -> dict:
    """Return verifiable source locations for one chunk."""

    return get_chunk_sources(
        document_id, content_revision_id, chunk_id, db_path=db_path
    )


def search(
    query: str,
    *,
    db_path: Path | str,
    document_id: str | None = None,
    top_k: int = 5,
) -> list[dict[str, object]]:
    """Full-text search over chunks, delegated to the local FTS5 service."""

    results: Sequence = search_chunks(
        query, db_path=db_path, document_id=document_id, top_k=top_k
    )
    return [
        {
            "chunkId": item.chunk_id,
            "documentId": item.document_id,
            "pageStart": item.page_start,
            "pageEnd": item.page_end,
            "section": item.section,
            "content": item.content,
            "score": item.score,
        }
        for item in results
    ]


__all__ = [
    "UNNAMED_DOCUMENT_FALLBACK",
    "chunk_sources",
    "display_title",
    "list_documents",
    "read_unit",
    "search",
]
