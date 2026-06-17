"""Unified document parser interface.

Provides a common data model and parser dispatch for all supported file types.
Each format-specific parser converts its input into ParsedDocument, which the
downstream text_chunker and ingestion pipeline consume.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path


class ParseError(Exception):
    """Raised when a document cannot be parsed into copyable text."""


@dataclass(slots=True)
class ParsedPage:
    pageNumber: int
    text: str


@dataclass(slots=True)
class ParsedDocument:
    title: str
    fileName: str
    pageCount: int
    pages: list[ParsedPage]


# ---------------------------------------------------------------------------
# Markdown parser
# ---------------------------------------------------------------------------

_HEADING_RE = re.compile(r"^#{1,6}\s+", re.MULTILINE)
_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
_ITALIC_RE = re.compile(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)")
_CODE_BLOCK_FENCE_OPEN_RE = re.compile(r"^```[^\n]*\n", re.MULTILINE)
_CODE_BLOCK_FENCE_CLOSE_RE = re.compile(r"\n?```\s*$", re.MULTILINE)
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_BLOCKQUOTE_RE = re.compile(r"^>\s?", re.MULTILINE)
_HRULE_RE = re.compile(r"^[-*_]{3,}\s*$", re.MULTILINE)
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _strip_markdown(text: str) -> str:
    """Remove markdown syntax while keeping readable text."""
    result = _CODE_BLOCK_FENCE_OPEN_RE.sub("", text)
    result = _CODE_BLOCK_FENCE_CLOSE_RE.sub("", result)
    result = _IMAGE_RE.sub("", result)
    result = _LINK_RE.sub(r"\1", result)
    result = _HEADING_RE.sub("", result)
    result = _BOLD_RE.sub(r"\1", result)
    result = _ITALIC_RE.sub(r"\1", result)
    result = _INLINE_CODE_RE.sub(r"\1", result)
    result = _BLOCKQUOTE_RE.sub("", result)
    result = _HRULE_RE.sub("", result)
    result = _HTML_TAG_RE.sub("", result)
    result = re.sub(r"\n{3,}", "\n\n", result)
    return result.strip()


def parse_markdown(file_path: Path) -> ParsedDocument:
    """Parse a Markdown file into a single-page ParsedDocument."""
    target_path = Path(file_path)

    if not target_path.exists():
        raise ParseError(f"Markdown 文件不存在: {target_path}")

    suffix = target_path.suffix.lower()
    if suffix not in (".md", ".markdown"):
        raise ParseError(f"文件不是 Markdown: {target_path.name}")

    try:
        raw_text = target_path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ParseError(f"Markdown 文件编码错误: {target_path.name}") from exc

    cleaned = _strip_markdown(raw_text)
    if not cleaned:
        raise ParseError("该 Markdown 文件没有可提取文本。")

    return ParsedDocument(
        title=target_path.stem,
        fileName=target_path.name,
        pageCount=1,
        pages=[ParsedPage(pageNumber=1, text=cleaned)],
    )


# ---------------------------------------------------------------------------
# PPTX parser
# ---------------------------------------------------------------------------

_UNSUPPORTED_PPTX_MSG = "旧版 .ppt 格式不支持，请转换为 .pptx 后重新上传。"


def parse_pptx(file_path: Path) -> ParsedDocument:
    """Parse a PowerPoint (.pptx) file, extracting text from each slide."""
    from pptx import Presentation
    from pptx.util import Pt  # noqa: F811 – shadow OK inside function

    target_path = Path(file_path)

    if not target_path.exists():
        raise ParseError(f"PPTX 文件不存在: {target_path}")

    suffix = target_path.suffix.lower()
    if suffix == ".ppt":
        raise ParseError(_UNSUPPORTED_PPTX_MSG)
    if suffix != ".pptx":
        raise ParseError(f"文件不是 PPTX: {target_path.name}")

    try:
        prs = Presentation(str(target_path))
    except Exception as exc:
        raise ParseError(f"PPTX 解析失败: {target_path.name}") from exc

    pages: list[ParsedPage] = []
    for slide_index, slide in enumerate(prs.slides, start=1):
        texts: list[str] = []
        for shape in slide.shapes:
            if shape.has_text_frame:
                for paragraph in shape.text_frame.paragraphs:
                    line = paragraph.text.strip()
                    if line:
                        texts.append(line)
            if shape.has_table:
                for row in shape.table.rows:
                    for cell in row.cells:
                        cell_text = cell.text.strip()
                        if cell_text:
                            texts.append(cell_text)
        slide_text = "\n".join(texts).strip()
        if slide_text:
            pages.append(ParsedPage(pageNumber=slide_index, text=slide_text))

    if not pages:
        raise ParseError("该 PPTX 没有可提取文本。")

    # Use presentation title if available, otherwise fall back to file name
    core_props = prs.core_properties
    title = (core_props.title or "").strip() or target_path.name

    return ParsedDocument(
        title=title,
        fileName=target_path.name,
        pageCount=len(prs.slides),
        pages=pages,
    )


# ---------------------------------------------------------------------------
# Parser registry
# ---------------------------------------------------------------------------

_PARSER_MAP: dict[str, object] = {
    ".md": parse_markdown,
    ".markdown": parse_markdown,
    ".pptx": parse_pptx,
}

# PDF parser is registered lazily to avoid hard dependency on fitz at import time.
_PDF_SUFFIXES = (".pdf",)

# Explicitly unsupported formats with clear messaging
_UNSUPPORTED_FORMATS: dict[str, str] = {
    ".ppt": _UNSUPPORTED_PPTX_MSG,
}


def _get_pdf_parser() -> object:
    from .pdf_parser import parse_pdf

    return parse_pdf


def get_parser(file_path: Path) -> object:
    """Return the appropriate parser function for the given file.

    Raises ParseError if the file type is not supported.
    """
    suffix = Path(file_path).suffix.lower()

    if suffix in _PARSER_MAP:
        return _PARSER_MAP[suffix]

    if suffix in _PDF_SUFFIXES:
        return _get_pdf_parser()

    if suffix in _UNSUPPORTED_FORMATS:
        raise ParseError(_UNSUPPORTED_FORMATS[suffix])

    supported = sorted(set(_PARSER_MAP.keys()) | set(_PDF_SUFFIXES))
    raise ParseError(
        f"不支持的文件格式: {suffix}。当前支持: {', '.join(supported)}"
    )
