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
from collections.abc import Mapping, Sequence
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


_SEGMENT_JOIN = "\n\n"


def read_unit(
    document_id: str,
    unit_id: str,
    *,
    db_path: Path | str,
    char_budget: int,
    segment: int = 1,
) -> dict:
    """Read one learning unit as an outline plus one bounded segment (#745).

    The unit's readable body stays owned by :func:`read_learning_unit`; this
    function only decides **how much** of it one answer carries. ``char_budget``
    is the caller's, not a number invented here: the agent states one character
    bound for reading material, and the reader must not create a second one.

    The answer keeps the unit's identity and limitations, drops the whole-body
    ``blocks`` list, and adds ``outline`` (every segment's index, section and
    size), ``segment`` (one segment's text and where it starts) and
    ``nextSegment``, so a model can read the unit in bounded steps instead of
    receiving it whole. ``segment`` is 1-based; asking for a segment the unit
    does not have raises ``LookupError`` rather than silently repeating the first.
    """

    reading = read_learning_unit(document_id, unit_id, db_path=db_path)
    return _project_unit_segment(reading, segment=segment, char_budget=char_budget)


def _project_unit_segment(
    reading: Mapping[str, object], *, char_budget: int, segment: int = 1
) -> dict:
    """Present one reading unit as an outline plus one segment at or under budget.

    Segmentation is over the reader's own blocks, in reading order: blocks join
    while the budget allows and a block longer than the budget is carried in
    consecutive budget-sized pieces, so no text is dropped and no segment is
    over the bound. Segment boundaries are contiguous character offsets
    (``charStart``/``charEnd``), which is what makes a second call answer the
    next text rather than repeat the first. A unit with no locatable text keeps
    its ``status`` and ``limitations``, states ``segmentCount == 0`` with a null
    ``segment``, and never reports a segment it does not have.
    """

    if char_budget <= 0:
        raise ValueError("char_budget must be positive")
    segments = _unit_segments(reading.get("blocks"), char_budget)
    offset = 0
    for item in segments:
        item["charStart"] = offset
        offset += int(item["charCount"])
        item["charEnd"] = offset
    outline = [
        {
            "index": item["index"],
            "section": item["section"],
            "charCount": item["charCount"],
            "charStart": item["charStart"],
            "charEnd": item["charEnd"],
            "blockIds": item["blockIds"],
            "numbers": item["numbers"],
        }
        for item in segments
    ]
    projected = {key: value for key, value in reading.items() if key != "blocks"}
    if not segments:
        projected.update(
            {"segmentCount": 0, "outline": [], "segment": None, "nextSegment": None}
        )
        return projected
    if not 1 <= segment <= len(segments):
        raise LookupError("该单元没有这一段。")
    chosen = segments[segment - 1]
    projected.update(
        {
            "segmentCount": len(segments),
            "outline": outline,
            "segment": {
                "index": chosen["index"],
                "section": chosen["section"],
                "charCount": chosen["charCount"],
                "charStart": chosen["charStart"],
                "charEnd": chosen["charEnd"],
                "blockIds": chosen["blockIds"],
                "chunkIds": chosen["chunkIds"],
                "numbers": chosen["numbers"],
                "text": chosen["text"],
            },
            "nextSegment": segment + 1 if segment < len(segments) else None,
        }
    )
    return projected


def _unit_segments(
    blocks: Sequence[object] | None, char_budget: int
) -> list[dict[str, object]]:
    """Slice a unit's blocks into consecutive segments at or under ``char_budget``.

    ``numbers`` carries the page/slide ordinals of the blocks a segment covers, so
    a page-scoped unit (PDF/PPTX) still says which page the segment is.
    """

    segments: list[dict[str, object]] = []
    texts: list[str] = []
    block_ids: list[str] = []
    chunk_ids: list[str] = []
    numbers: list[int] = []
    section: str | None = None
    used = 0

    def flush() -> None:
        nonlocal texts, block_ids, chunk_ids, numbers, section, used
        if not texts:
            return
        text = _SEGMENT_JOIN.join(texts)
        segments.append(
            {
                "index": len(segments) + 1,
                "section": section,
                "charCount": len(text),
                "blockIds": block_ids,
                "chunkIds": chunk_ids,
                "numbers": numbers,
                "text": text,
            }
        )
        texts, block_ids, chunk_ids, numbers, section, used = [], [], [], [], None, 0

    def take(text: str, block: Mapping[str, object]) -> None:
        nonlocal section, used
        if texts:
            used += len(_SEGMENT_JOIN)
        texts.append(text)
        used += len(text)
        if section is None and isinstance(block.get("section"), str):
            section = str(block["section"])
        identifier = block.get("id")
        if isinstance(identifier, str) and identifier not in block_ids:
            block_ids.append(identifier)
        for chunk_id in block.get("chunkIds") or ():
            if isinstance(chunk_id, str) and chunk_id not in chunk_ids:
                chunk_ids.append(chunk_id)
        number = block.get("number")
        if isinstance(number, int) and number not in numbers:
            numbers.append(number)

    for block in blocks or ():
        if not isinstance(block, Mapping):
            continue
        remaining = str(block.get("text") or "")
        while remaining:
            room = char_budget - used - (len(_SEGMENT_JOIN) if texts else 0)
            if room <= 0:
                flush()
                continue
            if len(remaining) <= room:
                take(remaining, block)
                remaining = ""
            elif not texts:
                take(remaining[:char_budget], block)
                remaining = remaining[char_budget:]
                flush()
            else:
                flush()
    flush()
    return segments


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
