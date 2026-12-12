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


#: The reading size one chunk aims for (Issue #414). Adjacent sections of one
#: chapter keep merging while a chunk is shorter than ``MIN_CHUNK_CHARS``, and the
#: next block starts a new chunk once ``MAX_CHUNK_CHARS`` would be passed. Neither
#: bound cuts a single atomic block: an oversized paragraph stays whole.
MIN_CHUNK_CHARS = 800
MAX_CHUNK_CHARS = 1200


def chapter_of(section: str | None) -> str | None:
    """The outermost heading a block sits under.

    A document is organized by its top-level heading: every subsection of one H1
    belongs to that H1's chapter, and a note with no heading at all is one chapter
    (``None``) named after the material. This is also the boundary a chunk may not
    cross, because a chapter is the unit a reader studies (#396, #414).
    """
    if not section:
        return None
    return section.split(" / ", 1)[0].strip() or None


def _chapter_groups(blocks: list[SourceBlock]) -> list[list[SourceBlock]]:
    """Consecutive blocks of one chapter, ready to be cut into chunks.

    A section that is nothing but its own heading (a table-of-contents entry, a
    placeholder) contributes no block: it would become a chapter whose whole text
    is its title. Dropping is chosen over merging it into a neighbour because a
    merge would relabel the neighbour's text with a heading it does not sit under.

    Sections of the same chapter are joined here so that the piece builder can
    merge them; the chapter of every block is still exactly what it was.
    """
    groups: list[list[SourceBlock]] = []
    section_run: list[SourceBlock] = []

    def close_section() -> None:
        if not section_run:
            return
        has_body = any(b.text.strip() and b.heading is None for b in section_run)
        if has_body:
            chapter = chapter_of(section_run[0].section)
            if groups and chapter_of(groups[-1][0].section) == chapter:
                groups[-1].extend(section_run)
            else:
                groups.append(list(section_run))
        section_run.clear()

    for block in blocks:
        if section_run and section_run[-1].section != block.section:
            close_section()
        section_run.append(block)
    close_section()
    return groups


def _piece_end(group: list[SourceBlock], first: int, budget: int) -> int:
    """Index after the last block of a piece that starts at *first*.

    Blocks keep joining until the piece is readable (``MIN_CHUNK_CHARS``) and never
    past *budget*, so two short subsections become one chunk instead of two. A
    single block longer than the budget stays whole: the budget is a reading
    target, not a promise about one paragraph, table or code block.
    """
    last = first + 1
    size = len(group[first].text)
    while last < len(group) and size < MIN_CHUNK_CHARS:
        grown = size + 1 + len(group[last].text)
        if grown > budget:
            break
        size = grown
        last += 1
    return last


def _blocks_chars(group: list[SourceBlock], first: int, last: int) -> int:
    """Characters of ``group[first:last]`` joined by the chunk's own separator."""
    return sum(len(block.text) for block in group[first:last]) + max(0, last - first - 1)


def _chapter_pieces(group: list[SourceBlock], budget: int) -> list[list[int]]:
    """``[first, last)`` block ranges for one chapter, each a readable chunk.

    Greedy pieces are cut at ``MIN_CHUNK_CHARS`` first. A short *tail* is not a
    fragment of its own, so it then joins the piece before it when the joined size
    stays within *budget* (a 1134-character chapter is one chunk, not 908 + 226),
    and otherwise borrows blocks from it until the tail itself is readable.

    Pieces are disjoint. Overlap is a page-stream idea (a window that slides over
    continuous text); here a cut always falls on a section boundary inside one
    chapter, and every chunk carries its own source segments.
    """
    pieces: list[list[int]] = []
    first = 0
    while first < len(group):
        last = _piece_end(group, first, budget)
        pieces.append([first, last])
        first = last
    while len(pieces) >= 2:
        previous, tail = pieces[-2], pieces[-1]
        if _blocks_chars(group, *tail) >= MIN_CHUNK_CHARS:
            break
        if _blocks_chars(group, previous[0], tail[1]) <= budget:
            pieces[-2:] = [[previous[0], tail[1]]]
            continue
        # No room to join: borrow the previous piece's last block, but never make
        # the piece it leaves behind unreadable.
        moved = previous[1] - 1
        if previous[1] - previous[0] < 2 or _blocks_chars(group, previous[0], moved) < MIN_CHUNK_CHARS:
            break
        previous[1] = moved
        tail[0] = moved
    return pieces


def _chunk_source_blocks(blocks: list[SourceBlock], budget: int, overlap: int) -> list[TextChunk]:
    """Chapter-first atomic chunking, selectively adapted from frozen N1–N3.

    One owner for two boundaries: the chapter (the outermost heading, never
    crossed) and the reading size (``MIN_CHUNK_CHARS``..``MAX_CHUNK_CHARS``, a
    target that a single atomic block may exceed). No strip, no guessed character
    alignment, no overlap: pieces are disjoint. Display separators are derived,
    not attributed to the source.
    """
    chunks: list[TextChunk] = []
    for group in _chapter_groups(blocks):
        section = chapter_of(group[0].section)
        for first, last in _chapter_pieces(group, budget):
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
                                        section, content, len(content), segments))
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
    chunk_size: int = MAX_CHUNK_CHARS,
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
        # ``chunk_overlap`` is a page-stream idea and does not apply here: a
        # block-level cut is a section boundary and pieces stay disjoint (#414).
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
        window = combined_text[start:end]
        content = window.strip()
        if content:
            first = start + (len(window) - len(window.lstrip()))
            last = max(first, start + len(window.rstrip()) - 1)
            page_start = _resolve_page_number(page_ranges, first)
            page_end = _resolve_page_number(page_ranges, last)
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
