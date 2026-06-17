from __future__ import annotations

from pathlib import Path

import fitz

from .document_parsers import (
    ParseError,
    ParsedDocument,
    ParsedPage,
)

# Backward-compatible aliases
PdfParserError = ParseError
ParsedPdfPage = ParsedPage
ParsedPdfDocument = ParsedDocument


def parse_pdf(file_path: Path) -> ParsedDocument:
    target_path = Path(file_path)

    if not target_path.exists():
        raise ParseError(f"PDF 文件不存在: {target_path}")

    if target_path.suffix.lower() != ".pdf":
        raise ParseError(f"文件不是 PDF: {target_path.name}")

    try:
        with fitz.open(target_path) as document:
            metadata = document.metadata or {}
            pages = [
                ParsedPage(pageNumber=index, text=page.get_text().strip())
                for index, page in enumerate(document, start=1)
            ]
            has_text = any(page.text for page in pages)
            if not has_text:
                raise ParseError("该 PDF 没有可提取文本，当前不支持扫描版 PDF。")

            title = (metadata.get("title") or "").strip() or target_path.name
            return ParsedDocument(
                title=title,
                fileName=target_path.name,
                pageCount=document.page_count,
                pages=pages,
            )
    except ParseError:
        raise
    except Exception as exc:
        raise ParseError(f"PDF 解析失败: {target_path.name}") from exc
