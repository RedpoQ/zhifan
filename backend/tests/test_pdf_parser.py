from pathlib import Path

import fitz
import pytest

from app.services import PdfParserError, parse_pdf


def _create_pdf(
    file_path: Path,
    page_texts: list[str],
    *,
    title: str | None = None,
) -> Path:
    document = fitz.open()
    if title is not None:
        document.set_metadata({"title": title})

    for text in page_texts:
        page = document.new_page()
        if text:
            page.insert_text((72, 72), text)

    document.save(file_path)
    document.close()
    return file_path


def test_parse_pdf_returns_metadata_and_page_texts(tmp_path: Path) -> None:
    pdf_path = _create_pdf(
        tmp_path / "sample.pdf",
        ["  First page text  ", "Second page text"],
        title="示例标题",
    )

    parsed = parse_pdf(pdf_path)

    assert parsed.title == "示例标题"
    assert parsed.fileName == "sample.pdf"
    assert parsed.pageCount == 2
    assert [page.pageNumber for page in parsed.pages] == [1, 2]
    assert [page.text for page in parsed.pages] == ["First page text", "Second page text"]


def test_parse_pdf_falls_back_to_file_name_when_metadata_title_is_empty(
    tmp_path: Path,
) -> None:
    pdf_path = _create_pdf(tmp_path / "fallback-title.pdf", ["single page"], title="")

    parsed = parse_pdf(pdf_path)

    assert parsed.title == "fallback-title.pdf"


def test_parse_pdf_raises_for_missing_file(tmp_path: Path) -> None:
    with pytest.raises(PdfParserError, match="不存在"):
        parse_pdf(tmp_path / "missing.pdf")


def test_parse_pdf_raises_for_non_pdf_suffix(tmp_path: Path) -> None:
    text_path = tmp_path / "notes.txt"
    text_path.write_text("not a pdf", encoding="utf-8", newline="\n")

    with pytest.raises(PdfParserError, match="不是 PDF"):
        parse_pdf(text_path)


def test_parse_pdf_raises_for_empty_text_pdf(tmp_path: Path) -> None:
    pdf_path = _create_pdf(tmp_path / "empty.pdf", ["", ""])

    with pytest.raises(PdfParserError, match="没有可提取文本"):
        parse_pdf(pdf_path)


def test_parse_pdf_raises_for_invalid_pdf_content(tmp_path: Path) -> None:
    pdf_path = tmp_path / "broken.pdf"
    pdf_path.write_bytes(b"not a real pdf")

    with pytest.raises(PdfParserError, match="解析失败"):
        parse_pdf(pdf_path)


def test_pdf_parser_recovers_after_worker_crash(tmp_path, monkeypatch):
    import os
    from concurrent.futures import ProcessPoolExecutor
    from multiprocessing import get_context

    from app.services import pdf_parser

    pdf_path = _create_pdf(tmp_path / "after-crash.pdf", ["Recovery evidence"])
    executor = ProcessPoolExecutor(max_workers=1, mp_context=get_context("spawn"))
    monkeypatch.setattr(pdf_parser, "_pdf_executor", executor)
    real_submit = executor.submit

    def crash_instead_of_parse(*args, **kwargs):
        return real_submit(os._exit, 23)

    monkeypatch.setattr(executor, "submit", crash_instead_of_parse)
    try:
        with pytest.raises(PdfParserError, match="解析进程异常退出"):
            parse_pdf(pdf_path)
        assert pdf_parser._pdf_executor is None
        parsed = parse_pdf(pdf_path)
        assert parsed.pages[0].text == "Recovery evidence"
        assert pdf_parser._pdf_executor is not executor
    finally:
        executor.shutdown(wait=True, cancel_futures=True)
        replacement = pdf_parser._pdf_executor
        if replacement is not None and replacement is not executor:
            replacement.shutdown(wait=True, cancel_futures=True)
