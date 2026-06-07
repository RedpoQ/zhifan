from app.services import ParsedPdfPage, chunk_pages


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
