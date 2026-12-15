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
    ``blocks`` list, and adds ``outline`` (every segment's index, section titles
    and character range), ``segment`` (one segment's text and exact range in the
    unit body) and ``nextSegment``, so a model can read the unit in bounded steps
    instead of receiving it whole. The unit body is the reader's non-empty block
    texts joined by ``\\n\\n`` in reading order; segments partition that body, so
    concatenating their texts reconstructs it without loss or repetition. Character
    offsets use Python string indices, are inclusive at ``charStart`` and
    exclusive at ``charEnd``, and each segment's ``sections`` lists every section
    title its text covers in order. ``segment`` is 1-based; asking for a segment
    the unit does not have raises ``LookupError`` rather than silently repeating
    the first.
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
    over the bound. The complete unit body is partitioned into contiguous slices,
    including the ``\\n\\n`` separators between blocks; ``charStart``/``charEnd``
    are exact Python string offsets into that body. A unit with no locatable text
    keeps its ``status`` and ``limitations``, states ``segmentCount == 0`` with a
    null ``segment``, and never reports a segment it does not have.
    """

    if char_budget <= 0:
        raise ValueError("char_budget must be positive")
    segments = _unit_segments(reading.get("blocks"), char_budget)
    outline = [
        {
            "index": item["index"],
            "section": item["section"],
            "sections": item["sections"],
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
                "sections": chosen["sections"],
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
    """Partition the unit body into consecutive segments at or under ``char_budget``.

    The body is the reader's non-empty block texts joined by ``\\n\\n`` in
    reading order. Every character of that body, including the separators between
    blocks, belongs to exactly one segment, so ``"".join(segment texts)`` is the
    complete body and ``charStart``/``charEnd`` are exact body offsets. ``numbers``
    carries the page/slide ordinals of the blocks a segment covers, and ``sections``
    keeps every section title encountered in the segment in original order from the
    blocks' structured heading paths, falling back to their ``section`` field.
    """

    entries: list[tuple[str, Mapping[str, object]]] = []
    for block in blocks or ():
        if not isinstance(block, Mapping):
            continue
        text = str(block.get("text") or "")
        if text:
            entries.append((text, block))
    if not entries:
        return []

    body_parts: list[str] = []
    spans: list[tuple[int, int, Mapping[str, object]]] = []
    cursor = 0
    for index, (text, block) in enumerate(entries):
        if index:
            body_parts.append(_SEGMENT_JOIN)
            cursor += len(_SEGMENT_JOIN)
        start = cursor
        body_parts.append(text)
        cursor += len(text)
        spans.append((start, cursor, block))
    body = "".join(body_parts)
    total = len(body)

    ranges: list[tuple[int, int]] = []
    position = 0
    while position < total:
        limit = min(position + char_budget, total)
        end = position
        has_text = False
        index = 0
        while index < len(spans) and spans[index][1] <= position:
            index += 1
        while end < limit and index < len(spans):
            span_start, span_end, _block = spans[index]
            if end < span_start:
                if span_start > limit:
                    if has_text:
                        break
                    end = limit
                    break
                block_length = span_end - span_start
                if has_text:
                    end = span_start
                    if block_length <= limit - span_start:
                        continue
                    break
                end = span_start
                continue
            if end < span_end:
                if span_end - end <= limit - end:
                    end = span_end
                    has_text = True
                    index += 1
                    continue
                end = limit
                has_text = True
                break
            index += 1
        if end == position:
            end = min(position + char_budget, total)
        ranges.append((position, end))
        position = end

    segments: list[dict[str, object]] = []
    for start, end in ranges:
        text = body[start:end]
        block_ids: list[str] = []
        chunk_ids: list[str] = []
        numbers: list[int] = []
        sections: list[str] = []
        section: str | None = None
        for span_start, span_end, block in spans:
            if span_end <= start:
                continue
            if span_start >= end:
                break
            block_section = block.get("section")
            if section is None and isinstance(block_section, str):
                section = block_section
            for title in _block_section_titles(block):
                if not sections or sections[-1] != title:
                    sections.append(title)
            identifier = block.get("id")
            if isinstance(identifier, str) and identifier not in block_ids:
                block_ids.append(identifier)
            for chunk_id in block.get("chunkIds") or ():
                if isinstance(chunk_id, str) and chunk_id not in chunk_ids:
                    chunk_ids.append(chunk_id)
            number = block.get("number")
            if isinstance(number, int) and number not in numbers:
                numbers.append(number)
        segments.append(
            {
                "index": len(segments) + 1,
                "section": section,
                "sections": sections,
                "charCount": len(text),
                "charStart": start,
                "charEnd": end,
                "blockIds": block_ids,
                "chunkIds": chunk_ids,
                "numbers": numbers,
                "text": text,
            }
        )
    return segments


def _block_section_titles(block: Mapping[str, object]) -> list[str]:
    """Return the block's structured section titles without reading its body."""

    titles: list[str] = []
    sources = block.get("sources")
    if isinstance(sources, Sequence) and not isinstance(sources, (str, bytes)):
        for source in sources:
            if not isinstance(source, Mapping):
                continue
            heading_path = source.get("headingPath")
            if (
                isinstance(heading_path, Sequence)
                and not isinstance(heading_path, (str, bytes))
                and heading_path
            ):
                leaf = heading_path[-1]
                if isinstance(leaf, Mapping):
                    text = leaf.get("text")
                    if isinstance(text, str) and text:
                        titles.append(text)
    if not titles:
        section = block.get("section")
        if isinstance(section, str) and section:
            titles.append(section)
    return titles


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
