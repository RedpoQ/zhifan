from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import fitz


class PdfParserError(Exception):
    """Raised when a PDF cannot be parsed into copyable text."""


@dataclass(slots=True)
class ParsedPdfPage:
    pageNumber: int
    text: str


@dataclass(slots=True)
class ParsedPdfDocument:
    title: str
    fileName: str
    pageCount: int
    pages: list[ParsedPdfPage]


def parse_pdf(file_path: Path) -> ParsedPdfDocument:
    target_path = Path(file_path)

    if not target_path.exists():
        raise PdfParserError(f"PDF 文件不存在: {target_path}")

    if target_path.suffix.lower() != ".pdf":
        raise PdfParserError(f"文件不是 PDF: {target_path.name}")

    try:
        with fitz.open(target_path) as document:
            metadata = document.metadata or {}
            pages = [
                ParsedPdfPage(pageNumber=index, text=page.get_text().strip())
                for index, page in enumerate(document, start=1)
            ]
            has_text = any(page.text for page in pages)
            if not has_text:
                raise PdfParserError("该 PDF 没有可提取文本，当前不支持扫描版 PDF。")

            title = (metadata.get("title") or "").strip() or target_path.name
            return ParsedPdfDocument(
                title=title,
                fileName=target_path.name,
                pageCount=document.page_count,
                pages=pages,
            )
    except PdfParserError:
        raise
    except Exception as exc:
        raise PdfParserError(f"PDF 解析失败: {target_path.name}") from exc
