"""Chunking: legacy page windows, and chapter-first atomic blocks (#414).

The property tests at the end generate their inputs from one fixed seed instead
of adding Hypothesis: the suite already runs plain pytest, and a seeded loop is
reproducible. There is no shrinking, so every failure message carries the seed
and the whole case.
"""

from __future__ import annotations

import random

from app.services import ParsedPdfPage, chunk_pages
from app.services.document_parsers import SourceBlock
from app.services.text_chunker import MAX_CHUNK_CHARS, MIN_CHUNK_CHARS


def test_chunk_pages_returns_single_chunk_for_short_single_page_text() -> None:
    pages = [ParsedPdfPage(pageNumber=1, text="这是一个很短的单页文本。")]

    chunks = chunk_pages(pages, chunk_size=100, chunk_overlap=10)

    assert len(chunks) == 1
    assert chunks[0].pageStart == 1
    assert chunks[0].pageEnd == 1
    assert chunks[0].content == "这是一个很短的单页文本。"


def test_chunk_pages_splits_long_text_into_multiple_chunks() -> None:
    pages = [ParsedPdfPage(pageNumber=1, text="甲" * 120)]

    chunks = chunk_pages(pages, chunk_size=50, chunk_overlap=10)

    assert len(chunks) >= 3
    assert all(chunk.content for chunk in chunks)


def test_chunk_pages_preserves_page_start_and_end_across_pages() -> None:
    pages = [
        ParsedPdfPage(pageNumber=1, text="甲" * 40),
        ParsedPdfPage(pageNumber=2, text="乙" * 40),
    ]

    chunks = chunk_pages(pages, chunk_size=60, chunk_overlap=10)

    assert len(chunks) >= 2
    assert chunks[0].pageStart == 1
    assert chunks[0].pageEnd in {1, 2}
    assert any(chunk.pageStart == 1 and chunk.pageEnd == 2 for chunk in chunks)


def test_chunk_pages_skips_blank_pages() -> None:
    pages = [
        ParsedPdfPage(pageNumber=1, text="   \n"),
        ParsedPdfPage(pageNumber=2, text=""),
    ]

    chunks = chunk_pages(pages)

    assert chunks == []


def test_chunk_pages_sets_token_count() -> None:
    pages = [ParsedPdfPage(pageNumber=3, text="甲乙丙丁")]

    chunks = chunk_pages(pages, chunk_size=10, chunk_overlap=2)

    assert chunks[0].tokenCount == len(chunks[0].content)



PROPERTY_SEED = 20261211

PAGE_SEED = PROPERTY_SEED + 1

BOUNDARY_TARGETS = (0, 1, 7, 40)


def _fail(property_name: str, case: object, *, seed: int = PROPERTY_SEED) -> None:
    """Raise with the seed that reproduces *case*, not the module default."""

    raise AssertionError(
        f"property {property_name} violated · seed={seed} · case={case!r}"
    )


def _chapter_label(section: str | None) -> str | None:
    """Test-owned reference for "which chapter is this section under".

    Deliberately restated here instead of imported: the property under test is
    that a chunk never crosses a chapter, and checking it with the module's own
    helper would only prove the helper agrees with itself.
    """

    if not section:
        return None
    return section.split(" / ", 1)[0].strip() or None


def _heading_block(block_id: str, text: str, section: str | None) -> SourceBlock:
    """A block that *is* its section's heading (``SourceBlock.heading`` reads it)."""

    return SourceBlock(
        id=block_id,
        text=text,
        section=section,
        sources=[
            {
                "headingPath": [{"text": text, "level": 1, "sourcePosition": block_id}],
                "blockCharRange": [0, len(text)],
            }
        ],
    )


def _body_block(
    block_id: str, text: str, section: str | None, heading_id: str | None, heading: str
) -> SourceBlock:
    """A body block: its heading path points at a *different* block, so it is no heading."""

    path = (
        [{"text": heading, "level": 1, "sourcePosition": heading_id}]
        if heading_id is not None
        else []
    )
    return SourceBlock(
        id=block_id,
        text=text,
        section=section,
        sources=[{"headingPath": path, "blockCharRange": [0, len(text)]}],
    )


FILL_POOL = tuple(chr(0x4E00 + index) for index in range(256))


def _body_text(serial: int, length: int) -> str:
    """Unique, whitespace-free body text of exactly ``length`` characters."""

    assert 0 <= serial < len(FILL_POOL), "generator ran out of unique fills"
    return FILL_POOL[serial] * length


def _block_case(rng: random.Random, case_index: int, chunk_size: int) -> dict:
    """One document: 1-4 chapters of heading-only, short, boundary or multi-block bodies."""

    blocks: list[SourceBlock] = []
    serial = 0
    for chapter_index in range(1, rng.randint(1, 4) + 1):
        chapter = f"H1-{case_index}.{chapter_index}"
        shape = rng.choice(
            ("heading-only", "short", "exact-min", "exact-budget", "over-budget", "random")
        )
        if shape == "heading-only":
            chapter_chars = 0
        elif shape == "exact-min":
            chapter_chars = MIN_CHUNK_CHARS
        elif shape == "exact-budget":
            chapter_chars = chunk_size
        elif shape == "over-budget":
            chapter_chars = chunk_size + 1
        elif shape == "short":
            chapter_chars = rng.choice(BOUNDARY_TARGETS[1:])
        else:
            chapter_chars = rng.choice(
                (BOUNDARY_TARGETS[2], MIN_CHUNK_CHARS - 1, MIN_CHUNK_CHARS + 1,
                 chunk_size - 1, chunk_size * 2, chunk_size * 3 + 17)
            )
        sections = rng.randint(1, 3)
        slices = [chapter_chars] + [0] * (sections - 1)
        rng.shuffle(slices)
        for section_index, chars in enumerate(slices, start=1):
            serial += 1
            section = chapter if section_index == 1 else f"{chapter} / s{section_index}"
            heading_text = (
                f"{chapter} 标题{section_index}"
                if section_index == 1
                else f"{chapter} 小节{section_index}"
            )
            heading = _heading_block(f"blk-{case_index}-{serial}", heading_text, section)
            blocks.append(heading)
            if chars == 0:
                continue
            parts = rng.randint(1, 3) if chars >= 3 else 1
            remaining = chars
            for part_index in range(parts, 0, -1):
                size = remaining if part_index == 1 else max(2, remaining // part_index)
                remaining -= size
                serial += 1
                blocks.append(
                    _body_block(
                        f"blk-{case_index}-{serial}",
                        _body_text(serial, size),
                        section,
                        heading.id,
                        heading_text,
                    )
                )
    if rng.random() < 0.3:
        serial += 1
        blocks.append(
            _body_block(
                f"blk-{case_index}-{serial}",
                _body_text(serial, rng.choice((5, 41, MIN_CHUNK_CHARS))),
                None,
                None,
                "",
            )
        )
    return {"blocks": blocks, "chunk_size": chunk_size, "caseIndex": case_index}


def _block_cases(count: int = 32) -> list[dict]:
    rng = random.Random(PROPERTY_SEED)
    cases = []
    for case_index in range(1, count + 1):
        chunk_size = rng.choice((MIN_CHUNK_CHARS, MAX_CHUNK_CHARS))
        cases.append(_block_case(rng, case_index, chunk_size))
    return cases


def _block_index_map(blocks: list[SourceBlock]) -> dict[str, int]:
    """Block text -> its position. Generated texts are unique and newline-free."""

    return {block.text: index for index, block in enumerate(blocks)}


def test_block_chunks_cover_every_body_block_and_never_cross_a_chapter() -> None:
    """#414 property: coverage, disjointness, and the chapter boundary.

    Every body block lands in exactly one chunk, in input order, and each chunk's
    blocks share one chapter. Heading-only sections contribute nothing, so they
    are excluded from the coverage side (a title is not a chapter's text).
    """

    for case in _block_cases():
        blocks = case["blocks"]
        index_of = _block_index_map(blocks)
        if len(index_of) != len(blocks):
            _fail("generated block texts are unique", case)

        chunks = chunk_pages([], chunk_size=case["chunk_size"], blocks=blocks)

        collected: list[int] = []
        for position, chunk in enumerate(chunks, start=1):
            pieces = chunk.content.split("\n")
            indices = []
            for piece in pieces:
                if piece not in index_of:
                    _fail("chunk text is input text", {**case, "chunk": chunk})
                indices.append(index_of[piece])
            if indices != list(range(indices[0], indices[0] + len(indices))):
                _fail("chunk quotes a contiguous block run", {**case, "chunk": chunk})
            chapters = {_chapter_label(blocks[index].section) for index in indices}
            if len(chapters) != 1:
                _fail("chunk stays inside one chapter", {**case, "chunk": chunk})
            if chunk.section != _chapter_label(blocks[indices[0]].section):
                _fail("chunk is labelled with its chapter", {**case, "chunk": chunk})
            if chunk.id != f"chunk-{position:04d}":
                _fail("chunk ids are sequential", {**case, "chunk": chunk})
            if chunk.tokenCount != len(chunk.content):
                _fail("tokenCount is the content length", {**case, "chunk": chunk})
            collected.extend(indices)

        if collected != sorted(set(collected)):
            _fail("chunks are ordered and pairwise disjoint", {**case, "collected": collected})

        body = [
            index
            for index, block in enumerate(blocks)
            if block.heading is None and block.text.strip()
        ]
        if sorted(index for index in collected if blocks[index].heading is None) != body:
            _fail(
                "every body block appears exactly once",
                {**case, "collected": sorted(collected), "body": body},
            )


def test_block_chunks_are_disjoint_even_when_overlap_is_requested() -> None:
    """``chunk_overlap`` is a page-stream idea and must not reach block chunks."""

    for case in _block_cases(count=12):
        blocks = case["blocks"]
        index_of = _block_index_map(blocks)
        chunks = chunk_pages(
            [], chunk_size=case["chunk_size"], chunk_overlap=case["chunk_size"] // 4,
            blocks=blocks,
        )
        seen: list[int] = []
        for chunk in chunks:
            for piece in chunk.content.split("\n"):
                seen.append(index_of[piece])
        if seen != sorted(set(seen)):
            _fail("block chunks ignore chunk_overlap", {**case, "seen": seen})


def _page_case(rng: random.Random, case_index: int) -> dict:
    """Unique whitespace-free pages, some blank, plus a chunk size/overlap pair.

    Each page fills with its own character and carries no marker, so *every*
    substring of the page stream names exactly one page - not just the long ones.
    That is what lets the page-bounds property locate a chunk in the stream
    without re-running the chunker's own window loop; a shared marker prefix
    (``P19.p``) would be found on the wrong page.
    """

    pages = []
    for page_index in range(1, rng.randint(1, 4) + 1):
        if rng.random() < 0.2:
            pages.append(ParsedPdfPage(pageNumber=page_index, text=rng.choice(("", "  \n\t"))))
            continue
        fill = chr(0x4E00 + (case_index * 4 + page_index))
        pages.append(
            ParsedPdfPage(
                pageNumber=page_index,
                text=fill * rng.choice((0, 1, 9, 60, 300, 1300)),
            )
        )
    chunk_size = rng.choice((7, 40, 100, 260))
    overlap = rng.choice((0, 1, chunk_size // 3, chunk_size - 1))
    return {"pages": pages, "chunk_size": chunk_size, "overlap": overlap,
            "caseIndex": case_index}


def _page_cases(count: int = 40) -> list[dict]:
    rng = random.Random(PAGE_SEED)
    return [_page_case(rng, index) for index in range(1, count + 1)]


def _expected_page_text(pages: list[ParsedPdfPage]) -> str:
    """The pages' own characters, with no separator and no whitespace.

    A blank page contributes no text at all: the stream skips it, so it is not
    part of what a chunk has to cover.
    """

    return "".join(page.text for page in pages if page.text.strip())


def test_page_chunks_cover_the_page_stream_in_order() -> None:
    """Legacy page windows tile the stream: covered, ordered, page numbers sane.

    With no overlap the windows must tile the text exactly (the ``\\n\\n`` page
    separator is whitespace, so it is the only thing a chunk boundary may drop).
    With overlap they may repeat text, but nothing may go missing or change order.
    """

    for case in _page_cases():
        pages = case["pages"]
        expected = _expected_page_text(pages)
        chunks = chunk_pages(
            pages, chunk_size=case["chunk_size"], chunk_overlap=case["overlap"]
        )
        joined = "".join(chunk.content for chunk in chunks)

        if not expected.strip():
            if chunks:
                _fail(
                    "no chunk for an empty page stream",
                    {**case, "chunks": chunks},
                    seed=PAGE_SEED,
                )
            continue

        compact = "".join(joined.split())
        if case["overlap"] == 0 and compact != expected:
            _fail(
                "zero-overlap chunks tile the text",
                {**case, "joined": joined},
                seed=PAGE_SEED,
            )

        cursor = 0
        for char in expected:
            found = compact.find(char, cursor)
            if found < 0:
                _fail(
                    "every character survives chunking, in order",
                    {**case, "joined": joined},
                    seed=PAGE_SEED,
                )
            cursor = found + 1

        page_numbers = sorted({page.pageNumber for page in pages})
        for position, chunk in enumerate(chunks, start=1):
            if not chunk.content:
                _fail("chunks are non-empty", {**case, "chunk": chunk}, seed=PAGE_SEED)
            if chunk.pageStart not in page_numbers or chunk.pageEnd not in page_numbers:
                _fail("page bounds name real pages", {**case, "chunk": chunk}, seed=PAGE_SEED)
            if chunk.id != f"chunk-{position:04d}":
                _fail("chunk ids are sequential", {**case, "chunk": chunk}, seed=PAGE_SEED)


def _page_stream(pages: list[ParsedPdfPage]) -> tuple[str, list[tuple[int, int, int]]]:
    """Test-owned rebuild of the stream the windows cut, as char ranges per page.

    Deliberately restated instead of imported: the property under test is that a
    chunk reports the pages its own text sits on, and asking the module's own
    helper would only prove the helper agrees with itself. Blank pages contribute
    no text, and exactly one ``\\n\\n`` sits between two pages.
    """

    text = ""
    ranges: list[tuple[int, int, int]] = []
    for page in pages:
        normalized = "\n".join(
            line.strip() for line in page.text.splitlines() if line.strip()
        )
        if not normalized:
            continue
        if ranges:
            text += "\n\n"
        start = len(text)
        text += normalized
        ranges.append((start, len(text), page.pageNumber))
    return text, ranges


def _page_at(ranges: list[tuple[int, int, int]], position: int) -> int | None:
    """Which page holds *position*; unlike the module helper there is no fallback.

    A fallback is exactly what a separator position needs to silently become some
    other page, so the reference answer here is "no page" instead.
    """

    for start, end, page_number in ranges:
        if start <= position < end:
            return page_number
    return None


def test_page_chunk_bounds_are_the_pages_its_text_sits_on() -> None:
    """A chunk's ``pageStart``/``pageEnd`` are the pages its text occupies.

    A window edge can land on the ``\\n\\n`` separator between two pages, which
    belongs to neither. Resolving such an edge through the last-page fallback made
    a window that began on a separator report ``pageStart`` after ``pageEnd``
    (``pageStart > pageEnd``), and made a window that ended on one claim to reach
    the document's last page.
    """

    for case in _page_cases():
        pages = case["pages"]
        text, ranges = _page_stream(pages)
        if not text:
            continue
        chunks = chunk_pages(
            pages, chunk_size=case["chunk_size"], chunk_overlap=case["overlap"]
        )
        for chunk in chunks:
            position = text.find(chunk.content)
            if position < 0:
                _fail(
                    "a chunk quotes the page stream",
                    {**case, "chunk": chunk},
                    seed=PAGE_SEED,
                )
            first = _page_at(ranges, position)
            last = _page_at(ranges, position + len(chunk.content) - 1)
            if first is None or last is None:
                _fail(
                    "the located chunk sits on a page",
                    {**case, "chunk": chunk},
                    seed=PAGE_SEED,
                )
            if (chunk.pageStart, chunk.pageEnd) != (first, last):
                _fail(
                    "page bounds are the pages the chunk's text sits on",
                    {**case, "chunk": chunk, "expected": (first, last)},
                    seed=PAGE_SEED,
                )
