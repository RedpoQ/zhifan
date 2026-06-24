"""Unified document parser interface.

Provides a common data model and parser dispatch for all supported file types.
Each format-specific parser converts its input into ParsedDocument, which the
downstream text_chunker and ingestion pipeline consume.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
import zipfile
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
    headings: list[tuple[int, str]] | None = None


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
# DOCX parser
# ---------------------------------------------------------------------------

_UNSUPPORTED_DOCX_MSG = "暂不支持 .doc，请转换为 .docx 后上传。"
_DOCX_NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main", "dc": "http://purl.org/dc/elements/1.1/"}

_DOCX_HEADING_STYLE_RE = re.compile(r"heading\s*(\d+)", re.IGNORECASE)
_DOCX_TOC_STYLE_RE = re.compile(r"^toc\s*\d*$", re.IGNORECASE)

# Section marker format embedded in text for downstream chunker consumption.
_SECTION_MARKER_RE = re.compile(r"^\[(H[12]):\s*(.+?)\]\s*$")

# Page-number / header / footer patterns.
_PAGE_NUM_RE = re.compile(
    r"^(第\s*)?\d+\s*(页|/\s*共\s*\d+\s*页|页\s*/\s*共\s*\d+\s*页?)?$"
    r"|^page\s*\d+\s*(of\s*\d+)?$"
    r"|^\d+\s*/\s*\d+$"
    r"|^-\s*\d+\s*-$",
    re.IGNORECASE,
)


def _docx_paragraph_style(paragraph: ET.Element) -> str:
    """Extract the w:pStyle val attribute from a paragraph, or '' if absent."""
    ppr = paragraph.find('w:pPr', _DOCX_NS)
    if ppr is not None:
        style = ppr.find('w:pStyle', _DOCX_NS)
        if style is not None:
            return style.get('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}val', '')
    return ''


def _docx_heading_level(style_name: str) -> int | None:
    """Return heading level (1 or 2) if the style name looks like a heading.

    Only Heading 1 and Heading 2 are treated as section boundaries.
    Returns None for Heading 3+ or non-heading styles.
    """
    m = _DOCX_HEADING_STYLE_RE.search(style_name)
    if m:
        level = int(m.group(1))
        if level in (1, 2):
            return level
    return None


def _is_toc_style(style_name: str) -> bool:
    return bool(_DOCX_TOC_STYLE_RE.match(style_name))


def _read_docx_style_map(styles_xml: bytes) -> dict[str, str]:
    """Read word/styles.xml and return {styleId: styleName} mapping.

    The style name comes from the ``w:name`` element and is the canonical
    human-readable name (e.g. "heading 1", "toc 1") regardless of locale.
    """
    try:
        root = ET.fromstring(styles_xml)
    except ET.ParseError:
        return {}

    mapping: dict[str, str] = {}
    for style_el in root.findall('.//w:style', _DOCX_NS):
        style_id = style_el.get('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}styleId', '')
        name_el = style_el.find('w:name', _DOCX_NS)
        name = name_el.get('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}val', '') if name_el is not None else ''
        if style_id and name:
            mapping[style_id] = name
    return mapping


def _resolve_docx_style_name(style_id: str, style_map: dict[str, str]) -> str:
    """Look up the canonical style name for a style ID.

    If the ID is not in *style_map*, return the ID itself as a fallback
    (handles documents that use human-readable IDs like "Heading1").
    """
    return style_map.get(style_id, style_id)


def _is_page_number_line(text: str) -> bool:
    return bool(_PAGE_NUM_RE.match(text.strip()))


def _clean_docx_line(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _docx_paragraph_text(paragraph: ET.Element) -> str:
    texts = [node.text or "" for node in paragraph.findall('.//w:t', _DOCX_NS)]
    return _clean_docx_line("".join(texts))


def _docx_table_text(table: ET.Element) -> str:
    rows: list[str] = []
    for row in table.findall('./w:tr', _DOCX_NS):
        cells: list[str] = []
        for cell in row.findall('./w:tc', _DOCX_NS):
            parts = [_docx_paragraph_text(paragraph) for paragraph in cell.findall('./w:p', _DOCX_NS)]
            cell_text = _clean_docx_line(" ".join(part for part in parts if part))
            if cell_text:
                cells.append(cell_text)
        if cells:
            rows.append(" | ".join(cells))
    return "\n".join(rows)


def _parse_docx_xml(
    document_xml: bytes,
    style_map: dict[str, str] | None = None,
) -> tuple[str, list[tuple[int, str]]]:
    """Parse DOCX body XML, returning (text, heading_positions).

    *heading_positions* is ``[(char_offset, heading_text), ...]`` giving the
    character offset in *text* where each Heading 1 / Heading 2 paragraph
    starts.  The downstream text chunker uses these offsets to assign sections.

    *style_map* is the ``{styleId: styleName}`` mapping from
    ``word/styles.xml``.  When provided, paragraph style IDs are resolved to
    their canonical names before heading / TOC detection, which correctly
    handles documents whose style IDs are opaque numbers (e.g. "1" → "heading 1").

    TOC-style paragraphs and page-number-only lines are filtered out.
    """
    root = ET.fromstring(document_xml)
    body = root.find('w:body', _DOCX_NS)
    if body is None:
        return "", []

    blocks: list[str] = []
    headings: list[tuple[int, str]] = []
    sm = style_map or {}
    char_pos = 0
    first_block = True

    for child in body:
        tag = child.tag.rsplit('}', 1)[-1]
        if tag == 'p':
            style_id = _docx_paragraph_style(child)
            style_name = _resolve_docx_style_name(style_id, sm)
            text = _docx_paragraph_text(child)
            if not text:
                continue

            # Skip TOC entries.
            if _is_toc_style(style_name):
                continue

            # Skip page-number-only lines.
            if _is_page_number_line(text):
                continue

            if not first_block:
                char_pos += 2  # "\n\n" separator
            first_block = False

            level = _docx_heading_level(style_name)
            if level is not None:
                headings.append((char_pos, text))

            char_pos += len(text)
            blocks.append(text)

        elif tag == 'tbl':
            table_text = _docx_table_text(child)
            if table_text:
                if not first_block:
                    char_pos += 2
                first_block = False
                char_pos += len(table_text)
                blocks.append(table_text)

    return "\n\n".join(blocks).strip(), headings


def _parse_docx_title(core_xml: bytes | None, fallback: str) -> str:
    if not core_xml:
        return fallback
    try:
        root = ET.fromstring(core_xml)
    except ET.ParseError:
        return fallback

    title_node = root.find('.//dc:title', _DOCX_NS)
    title = (title_node.text or '').strip() if title_node is not None else ''
    return title or fallback


def parse_docx(file_path: Path) -> ParsedDocument:
    """Parse a Word (.docx) file, extracting headings, paragraphs, and tables."""
    target_path = Path(file_path)

    if not target_path.exists():
        raise ParseError(f"DOCX 文件不存在: {target_path}")

    suffix = target_path.suffix.lower()
    if suffix == '.doc':
        raise ParseError(_UNSUPPORTED_DOCX_MSG)
    if suffix != '.docx':
        raise ParseError(f"文件不是 DOCX: {target_path.name}")

    try:
        with zipfile.ZipFile(target_path) as archive:
            document_xml = archive.read('word/document.xml')
            core_xml = archive.read('docProps/core.xml') if 'docProps/core.xml' in archive.namelist() else None
            styles_xml = archive.read('word/styles.xml') if 'word/styles.xml' in archive.namelist() else None
    except KeyError as exc:
        raise ParseError(f"DOCX 缺少必要内容: {target_path.name}") from exc
    except zipfile.BadZipFile as exc:
        raise ParseError(f"DOCX 解析失败: {target_path.name}") from exc
    except Exception as exc:
        raise ParseError(f"DOCX 解析失败: {target_path.name}") from exc

    style_map = _read_docx_style_map(styles_xml) if styles_xml else {}
    content, headings = _parse_docx_xml(document_xml, style_map)
    if not content:
        raise ParseError('该 DOCX 没有可提取文本。')

    return ParsedDocument(
        title=_parse_docx_title(core_xml, target_path.stem),
        fileName=target_path.name,
        pageCount=1,
        pages=[ParsedPage(pageNumber=1, text=content)],
        headings=headings,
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
    ".docx": parse_docx,
}

# PDF parser is registered lazily to avoid hard dependency on fitz at import time.
_PDF_SUFFIXES = (".pdf",)

# Explicitly unsupported formats with clear messaging
_UNSUPPORTED_FORMATS: dict[str, str] = {
    ".ppt": _UNSUPPORTED_PPTX_MSG,
    ".doc": _UNSUPPORTED_DOCX_MSG,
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
