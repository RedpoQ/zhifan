from __future__ import annotations

from dataclasses import dataclass

from .pdf_parser import ParsedPdfPage


@dataclass(slots=True)
class TextChunk:
    id: str
    pageStart: int
    pageEnd: int
    section: str | None
    content: str
    tokenCount: int


def _normalize_page_text(text: str) -> str:
    lines = [line.strip() for line in text.splitlines()]
    non_empty_lines = [line for line in lines if line]
    return "\n".join(non_empty_lines).strip()


def _build_text_stream(pages: list[ParsedPdfPage]) -> tuple[str, list[tuple[int, int, int]]]:
    combined_parts: list[str] = []
    page_ranges: list[tuple[int, int, int]] = []
    cursor = 0

    for page in pages:
        normalized = _normalize_page_text(page.text)
        if not normalized:
            continue

        if combined_parts:
            separator = "\n\n"
            combined_parts.append(separator)
            cursor += len(separator)

        start = cursor
        combined_parts.append(normalized)
        cursor += len(normalized)
        page_ranges.append((start, cursor, page.pageNumber))

    return "".join(combined_parts), page_ranges


def _resolve_page_number(
    page_ranges: list[tuple[int, int, int]],
    position: int,
) -> int:
    for start, end, page_number in page_ranges:
        if start <= position < end:
            return page_number

    return page_ranges[-1][2]


def chunk_pages(
    pages: list[ParsedPdfPage],
    chunk_size: int = 1000,
    chunk_overlap: int = 150,
) -> list[TextChunk]:
    if chunk_size <= 0:
        raise ValueError("chunk_size 必须大于 0")

    if chunk_overlap < 0:
        raise ValueError("chunk_overlap 不能小于 0")

    if chunk_overlap >= chunk_size:
        raise ValueError("chunk_overlap 必须小于 chunk_size")

    combined_text, page_ranges = _build_text_stream(pages)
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
            chunks.append(
                TextChunk(
                    id=f"chunk-{chunk_index:04d}",
                    pageStart=page_start,
                    pageEnd=page_end,
                    section="",
                    content=content,
                    tokenCount=len(content),
                )
            )
            chunk_index += 1

        if end >= text_length:
            break
        start += step

    return chunks
