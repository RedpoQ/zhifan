from __future__ import annotations

from dataclasses import dataclass, field

from .document_parsers import ParsedPage, SourceBlock


@dataclass(slots=True)
class TextChunk:
    id: str
    pageStart: int
    pageEnd: int
    section: str | None
    content: str
    tokenCount: int
    sourceSegments: list[dict] = field(default_factory=list)


def _chunk_source_blocks(blocks: list[SourceBlock], budget: int, overlap: int) -> list[TextChunk]:
    """Section-first atomic chunking, selectively adapted from frozen N1–N3.

    An oversized paragraph/table/code block stays intact; budget is not a model
    context guarantee. No strip, guessed character alignment or cross-section
    overlap. Display separators are derived, not attributed to the source.

    A section that is nothing but its own heading (a table-of-contents entry, a
    placeholder) produces no chunk: it would become a chapter whose whole text is
    its title. Dropping is chosen over merging into the next section because a
    merge would relabel the next section's text with a heading it does not sit
    under, and the dropped heading still appears in the parent path of whatever
    follows it.
    """
    groups: list[list[SourceBlock]] = []
    for block in blocks:
        if not groups or groups[-1][-1].section != block.section:
            groups.append([])
        groups[-1].append(block)
    chunks = []
    for group in groups:
        if not any(b.text.strip() and b.heading is None for b in group):
            continue
        first = 0
        while first < len(group):
            last = first + 1
            size = len(group[first].text)
            while last < len(group) and size + 1 + len(group[last].text) <= budget:
                size += 1 + len(group[last].text)
                last += 1
            chosen = group[first:last]
            content = "\n".join(b.text for b in chosen)
            segments = []
            cursor = 0
            for block in chosen:
                for source in block.sources:
                    start, end = source["blockCharRange"]
                    segments.append({**source, "blockId": block.id,
                                     "chunkCharRange": [cursor + start, cursor + end]})
                cursor += len(block.text) + 1
            if content.strip():
                chunks.append(TextChunk(f"chunk-{len(chunks) + 1:04d}", 1, 1,
                                        chosen[0].section, content, len(content), segments))
            if last == len(group):
                break
            next_first = last
            tail_size = 0
            while next_first > first + 1:
                candidate = len(group[next_first - 1].text) + (1 if tail_size else 0)
                if tail_size + candidate > overlap or tail_size + candidate + 1 + len(group[last].text) > budget:
                    break
                tail_size += candidate
                next_first -= 1
            first = next_first
    return chunks


def _normalize_page_text(text: str) -> str:
    lines = [line.strip() for line in text.splitlines()]
    non_empty_lines = [line for line in lines if line]
    return "\n".join(non_empty_lines).strip()


def _build_text_stream(
    pages: list[ParsedPage],
    headings: list[tuple[int, str]] | None = None,
) -> tuple[str, list[tuple[int, int, int]], list[tuple[int, str]]]:
    """Build a combined text stream from pages.

    *headings* is ``[(char_offset, heading_text), ...]`` from the DOCX parser.
    When provided, heading offsets are remapped to the final combined text
    positions (accounting for page separators).

    Returns (combined_text, page_ranges, heading_positions).
    """
    page_offsets: list[int] = []  # starting char offset of each page in combined text
    combined_parts: list[str] = []
    page_ranges: list[tuple[int, int, int]] = []
    cursor = 0

    for page in pages:
        normalized = _normalize_page_text(page.text)
        if not normalized:
            continue

        page_offsets.append(cursor)

        if combined_parts:
            separator = "\n\n"
            combined_parts.append(separator)
            cursor += len(separator)

        start = cursor
        combined_parts.append(normalized)
        cursor += len(normalized)
        page_ranges.append((start, cursor, page.pageNumber))

    combined_text = "".join(combined_parts)

    # Remap heading offsets from page-local to combined-text positions.
    resolved: list[tuple[int, str]] = []
    if headings and page_offsets:
        # DOCX is a single-page format (page 0).
        page_base = page_offsets[0] if page_offsets else 0
        for local_pos, text in headings:
            resolved.append((page_base + local_pos, text))
        resolved.sort(key=lambda x: x[0])

    return combined_text, page_ranges, resolved


def _resolve_page_number(
    page_ranges: list[tuple[int, int, int]],
    position: int,
) -> int:
    for start, end, page_number in page_ranges:
        if start <= position < end:
            return page_number

    return page_ranges[-1][2]


def _resolve_section(
    heading_positions: list[tuple[int, str]],
    chunk_start: int,
) -> str:
    """Return the heading text for the section containing *chunk_start*."""
    section = ""
    for pos, text in heading_positions:
        if pos <= chunk_start:
            section = text
        else:
            break
    return section


def chunk_pages(
    pages: list[ParsedPage],
    chunk_size: int = 1000,
    chunk_overlap: int = 150,
    headings: list[tuple[int, str]] | None = None,
    *,
    blocks: list[SourceBlock] | None = None,
) -> list[TextChunk]:
    if chunk_size <= 0:
        raise ValueError("chunk_size 必须大于 0")

    if chunk_overlap < 0:
        raise ValueError("chunk_overlap 不能小于 0")

    if chunk_overlap >= chunk_size:
        raise ValueError("chunk_overlap 必须小于 chunk_size")

    if blocks is not None:
        return _chunk_source_blocks(blocks, chunk_size, chunk_overlap)

    # Legacy page-only callers (including PDF/PPTX) retain their behavior.
    combined_text, page_ranges, heading_positions = _build_text_stream(pages, headings)
    if not combined_text or not page_ranges:
        return []

    chunks: list[TextChunk] = []
    start = 0
    chunk_index = 1
    step = chunk_size - chunk_overlap
    text_length = len(combined_text)

    while start < text_length:
        end = min(start + chunk_size, text_length)
        content = combined_text[start:end].strip()
        if content:
            page_start = _resolve_page_number(page_ranges, start)
            page_end = _resolve_page_number(page_ranges, max(start, end - 1))
            section = _resolve_section(heading_positions, start)

            chunks.append(
                TextChunk(
                    id=f"chunk-{chunk_index:04d}",
                    pageStart=page_start,
                    pageEnd=page_end,
                    section=section,
                    content=content,
                    tokenCount=len(content),
                )
            )
            chunk_index += 1

        if end >= text_length:
            break
        start += step

    return chunks
