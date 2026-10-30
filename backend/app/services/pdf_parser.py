from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from multiprocessing import get_context
from pathlib import Path
from threading import Lock

from .document_parsers import (
    ParseError,
    ParsedDocument,
    ParsedPage,
)

# Backward-compatible aliases
PdfParserError = ParseError
ParsedPdfPage = ParsedPage
ParsedPdfDocument = ParsedDocument

# PyMuPDF requires single-threaded use. A spawned process owns all PDF work;
# request workers wait here without blocking the ASGI event loop. Spawn avoids
# inheriting MuPDF's native state from this multithreaded server. The executor
# starts lazily, bounds PDF concurrency, and shuts down at interpreter exit.
_pdf_executor: ProcessPoolExecutor | None = None
_pdf_executor_lock = Lock()


def _get_pdf_executor() -> ProcessPoolExecutor:
    global _pdf_executor
    with _pdf_executor_lock:
        if _pdf_executor is None:
            _pdf_executor = ProcessPoolExecutor(max_workers=1, mp_context=get_context("spawn"))
        return _pdf_executor


def parse_pdf(file_path: Path) -> ParsedDocument:
    target_path = Path(file_path)

    if not target_path.exists():
        raise ParseError(f"PDF 文件不存在: {target_path}")

    if target_path.suffix.lower() != ".pdf":
        raise ParseError(f"文件不是 PDF: {target_path.name}")

    executor = _get_pdf_executor()
    try:
        return executor.submit(_parse_pdf_in_process, target_path).result()
    except BrokenProcessPool as exc:
        # Fail this request without retrying a potentially crashing document.
        # The next request gets a fresh worker; concurrent failures must not
        # discard a replacement pool another request has already created.
        global _pdf_executor
        with _pdf_executor_lock:
            if _pdf_executor is executor:
                _pdf_executor = None
                executor.shutdown(wait=False, cancel_futures=True)
        raise ParseError(f"PDF 解析进程异常退出，请重试: {target_path.name}") from exc
    except ParseError:
        raise
    except Exception as exc:
        raise ParseError(f"PDF 解析失败: {target_path.name}") from exc


def _parse_pdf_in_process(target_path: Path) -> ParsedDocument:
    import fitz

    with fitz.open(target_path) as document:
        metadata = document.metadata or {}
        pages = [
            ParsedPage(pageNumber=index, text=page.get_text().strip())
            for index, page in enumerate(document, start=1)
        ]
        if not any(page.text for page in pages):
            raise ParseError("该 PDF 没有可提取文本，当前不支持扫描版 PDF。")

        title = (metadata.get("title") or "").strip() or target_path.name
        return ParsedDocument(
            title=title,
            fileName=target_path.name,
            pageCount=document.page_count,
            pages=pages,
        )
