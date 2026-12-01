"""Format parsers. DOCX/Markdown expose source atoms; pages remain compatible.

A DOCX/Markdown page number is a logical container, not a physical page locator.
Source atoms carry actual OOXML positions or UTF-8 ranges, never text-search hits.
"""
from __future__ import annotations

import hashlib
import io
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


class ParseError(Exception):
    """Raised when a document cannot be parsed into reliable copyable text."""


@dataclass(slots=True)
class ParsedPage:
    pageNumber: int
    text: str


@dataclass(slots=True)
class SourceBlock:
    id: str
    text: str
    section: str | None
    sources: list[dict]

    @property
    def heading(self) -> str | None:
        """The heading text when this block *is* the heading it opens, else None.

        One owner for "is this block a heading": ``_document`` builds heading
        offsets from it, and the chunker uses it to tell a title-only section
        from a section that has body text.
        """
        for source in self.sources:
            path = source.get("headingPath") or []
            if path and path[-1].get("sourcePosition") == self.id:
                return str(path[-1].get("text") or "")
        return None


@dataclass(slots=True)
class ParsedDocument:
    title: str
    fileName: str
    pageCount: int
    pages: list[ParsedPage]
    headings: list[tuple[int, str]] | None = None
    blocks: list[SourceBlock] | None = None
    sourceSha256: str | None = None


class _Sections:
    def __init__(self) -> None:
        self.path: list[dict] = []
        # How often each full heading path has already been opened in this file.
        # Two sibling sections with the same text are different sections, so they
        # need a display-level occurrence marker - never the internal locator.
        self._opened: dict[str, int] = {}

    def heading(self, text: str, level: int, position: str) -> None:
        while self.path and self.path[-1]["level"] >= level:
            self.path.pop()
        self.path.append({"text": text, "level": level, "sourcePosition": position})
        key = self._path_text()
        self._opened[key] = self._opened.get(key, 0) + 1

    def _path_text(self) -> str:
        return " / ".join(p["text"] for p in self.path)

    @property
    def label(self) -> str | None:
        if not self.path:
            return None
        # Display text only. The full parent path already distinguishes repeated
        # leaf titles under different parents; a repeated *identical* path is told
        # apart by occurrence. The internal locator stays in
        # `headingPath[].sourcePosition` (source refs) and never reaches a label.
        key = self._path_text()
        opened = self._opened.get(key, 1)
        return key if opened <= 1 else f"{key}（{opened}）"

    def source(self, locator: dict, quote: str, display: str) -> dict:
        return {
            "status": "RESOLVED", "locator": locator, "quote": quote,
            "quoteSha256": hashlib.sha256(quote.encode("utf-8")).hexdigest(),
            "displaySha256": hashlib.sha256(display.encode("utf-8")).hexdigest(),
            "headingPath": [dict(p) for p in self.path],
            "blockCharRange": [0, len(display)],
            "textRelation": "literal" if quote == display else "derived_from_source_span",
        }


def _document(path: Path, data: bytes, blocks: list[SourceBlock], title: str) -> ParsedDocument:
    text = "\n".join(b.text for b in blocks)
    if not text.strip():
        raise ParseError(f"该 {path.suffix[1:].upper()} 文件没有可提取文本。")
    headings = []
    cursor = 0
    for block in blocks:
        heading = block.heading
        if heading is not None:
            headings.append((cursor, heading))
        cursor += len(block.text) + 1
    return ParsedDocument(title, path.name, 1, [ParsedPage(1, text)], headings,
                          blocks, hashlib.sha256(data).hexdigest())


# Markdown: original bytes are evidence; token maps are the structure layer.
def _inline_text(token) -> str:
    """Keep inline textual facts (including alt/targets), without image OCR."""
    parts = []
    links = []
    for child in token.children or []:
        if child.type in ("text", "code_inline", "html_inline"):
            parts.append(child.content)
        elif child.type in ("softbreak", "hardbreak"):
            parts.append("\n")
        elif child.type == "image":
            parts.append(_inline_text(child) if child.children is not None else child.content)
            target = child.attrGet("src")
            if target:
                parts.append(f" ({target})")
        elif child.type == "link_open":
            links.append(child.attrGet("href"))
        elif child.type == "link_close" and links:
            target = links.pop()
            if target:
                parts.append(f" ({target})")
    return "".join(parts)


_FRONTMATTER_OPEN = "---"


def _frontmatter_line_count(lines: list[str]) -> int:
    """Leading lines that form a YAML frontmatter block (0 when there is none).

    Obsidian/Jekyll convention: the file starts with a ``---`` line and the block
    ends at the next line that is exactly ``---``. An opener with no closer is a
    thematic break, not frontmatter, so the whole file stays body text.
    """
    if not lines:
        return 0
    if lines[0].lstrip("\ufeff").rstrip() != _FRONTMATTER_OPEN:
        return 0
    for index in range(1, len(lines)):
        if lines[index].rstrip() == _FRONTMATTER_OPEN:
            return index + 1
    return 0


def parse_markdown(file_path: Path) -> ParsedDocument:
    path = Path(file_path)
    if not path.exists():
        raise ParseError(f"Markdown 文件不存在: {path}")
    if path.suffix.lower() not in (".md", ".markdown"):
        raise ParseError(f"文件不是 Markdown: {path.name}")
    try:
        data = path.read_bytes()
        raw = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ParseError(f"Markdown 文件编码错误: {path.name}") from exc

    from markdown_it import MarkdownIt

    # Unlike read_text(), this retains CRLF/CR in the evidence and code payload.
    lines = re.findall(r"[^\r\n]*(?:\r\n|\r|\n|$)", raw)
    if lines and lines[-1] == "":
        lines.pop()
    offsets = [0]
    byte_offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))
        byte_offsets.append(byte_offsets[-1] + len(line.encode("utf-8")))
    frontmatter_lines = _frontmatter_line_count(lines)
    tokens = MarkdownIt("commonmark").parse(raw)
    sections = _Sections()
    blocks = []
    covered_until = 0
    for index, token in enumerate(tokens):
        # Container maps include all nested text. Retain the raw container once
        # rather than guessing alignment or duplicating overlapping leaf maps.
        if token.level != 0 or not token.map:
            continue
        a, b = token.map
        # Frontmatter is file metadata, not body text: its tokens are dropped while
        # every line index below keeps its real file value, so `markdown:N`, the
        # line range and the char/byte ranges still point into the original bytes.
        # A token starting inside frontmatter is dropped whole (a closer at column 0
        # ends any open block, so body text cannot start inside it).
        if a < covered_until or a < frontmatter_lines:
            continue
        position = f"markdown:{a + 1}"
        if token.type == "heading_open":
            display = _inline_text(tokens[index + 1])
            sections.heading(display, int(token.tag[1:]), position)
        elif token.type == "paragraph_open":
            display = _inline_text(tokens[index + 1])
        elif token.type == "fence":
            a += 1
            # A fence may be unclosed; only remove a closing marker if present.
            closing = r" {0,3}" + re.escape(token.markup[0]) + "{" + str(len(token.markup)) + r",}[ \t]*(?:\r\n|\r|\n)?"
            if b > a and re.fullmatch(closing, lines[b - 1]):
                b -= 1
            display = "".join(lines[a:b])
        elif token.type in ("code_block", "bullet_list_open", "ordered_list_open", "blockquote_open"):
            display = "".join(lines[a:b])
        elif token.type == "html_block":
            raise ParseError("Markdown 包含暂不支持的 HTML 块，无法可靠保真。")
        else:
            continue
        covered_until = token.map[1]
        if not display.strip():
            continue
        quote = raw[offsets[a]:offsets[b]]
        locator = {"format": "markdown", "lines1BasedHalfOpen": [a + 1, b + 1],
                   "charRange": [offsets[a], offsets[b]], "byteRange": [byte_offsets[a], byte_offsets[b]]}
        blocks.append(SourceBlock(position, display, sections.label,
                                  [sections.source(locator, quote, display)]))
    return _document(path, data, blocks, path.stem)


# DOCX: python-docx for package/styles; finite OOXML access for literal text
# and physical body/row/cell/paragraph ordinals (not inferred layout positions).
_UNSUPPORTED_DOCX_MSG = "暂不支持 .doc，请转换为 .docx 后上传。"
_DOCX_HEADING_STYLE_RE = re.compile(r"heading\s*([1-9])$", re.IGNORECASE)
_DOCX_TOC_STYLE_RE = re.compile(r"^toc\s*\d*$", re.IGNORECASE)


@lru_cache(maxsize=1)
def _unsupported_body_tags() -> frozenset[str]:
    from docx.oxml.ns import qn

    return frozenset(qn("w:" + name) for name in (
        "ins", "del", "sdt", "drawing", "pict", "object", "fldChar", "instrText",
        "footnoteReference", "endnoteReference", "sym", "altChunk", "fldSimple", "ptab", "subDoc",
    )) | {
        "{http://schemas.openxmlformats.org/officeDocument/2006/math}oMath",
        "{http://schemas.openxmlformats.org/officeDocument/2006/math}oMathPara",
    }


def _docx_paragraph_text(node) -> str:
    """Literal supported OOXML text stream, including tabs and hard breaks."""
    from docx.oxml.ns import qn

    parts = []
    for child in node.iter():
        if child.tag == qn("w:t"):
            parts.append(child.text or "")
        elif child.tag == qn("w:tab"):
            parts.append("\t")
        elif child.tag in (qn("w:br"), qn("w:cr")):
            parts.append("\n")
        elif child.tag == qn("w:noBreakHyphen"):
            parts.append("\u2011")
        elif child.tag == qn("w:softHyphen"):
            parts.append("\u00ad")
    return "".join(parts)


def _outline_level(node) -> int | None:
    from docx.oxml.ns import qn

    outline = node.find(qn("w:pPr"))
    outline = outline.find(qn("w:outlineLvl")) if outline is not None else None
    if outline is not None:
        value = int(outline.get(qn("w:val")))
        if not 0 <= value <= 9:
            raise ValueError("invalid DOCX outline level")
        return value + 1 if value < 9 else 0  # explicit body text overrides inheritance
    return None


def _heading_level(paragraph, style_name: str) -> int | None:
    direct = _outline_level(paragraph._p)
    if direct is not None:
        return direct or None
    style = paragraph.style
    seen = set()
    while style is not None and style.style_id not in seen:
        seen.add(style.style_id)
        match = _DOCX_HEADING_STYLE_RE.fullmatch(style.name or "")
        level = _outline_level(style.element)
        if level is not None:
            return level or None
        if match:
            return int(match[1])
        style = style.base_style
    match = _DOCX_HEADING_STYLE_RE.fullmatch(style_name)
    return int(match[1]) if match else None


def parse_docx(file_path: Path) -> ParsedDocument:
    path = Path(file_path)
    if not path.exists():
        raise ParseError(f"DOCX 文件不存在: {path}")
    if path.suffix.lower() == ".doc":
        raise ParseError(_UNSUPPORTED_DOCX_MSG)
    if path.suffix.lower() != ".docx":
        raise ParseError(f"文件不是 DOCX: {path.name}")

    from docx import Document
    from docx.oxml.ns import qn
    from docx.text.paragraph import Paragraph

    try:
        data = path.read_bytes()
        doc = Document(io.BytesIO(data))
        # Also resolve declared names when a small OOXML package has no styles
        # relationship. Ordinary packages use python-docx's inherited styles.
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            styles = ET.fromstring(archive.read("word/styles.xml")) if "word/styles.xml" in archive.namelist() else None
        style_names = {}
        if styles is not None:
            for style in styles.findall(qn("w:style")):
                name = style.find(qn("w:name"))
                if name is not None:
                    style_names[style.get(qn("w:styleId"))] = name.get(qn("w:val"), "")
        sections = _Sections()
        blocks = []
        unsupported_tags = _unsupported_body_tags()
        for ordinal, node in enumerate(doc.element.body, 1):
            if node.tag == qn("w:sectPr"):
                continue
            if node.tag not in (qn("w:p"), qn("w:tbl")) or any(n.tag in unsupported_tags for n in node.iter()):
                raise ParseError("DOCX 包含暂不支持的正文结构（如修订、字段或绘图），无法可靠保真。")
            locator = {"format": "docx", "part": "word/document.xml", "bodyChildOrdinal": ordinal}
            position = f"docx:{ordinal}"
            if node.tag == qn("w:p"):
                paragraph = Paragraph(node, doc)
                style_id = paragraph._p.style or ""
                style_name = style_names.get(style_id, style_id)
                if _DOCX_TOC_STYLE_RE.fullmatch(style_name):
                    continue
                text = _docx_paragraph_text(node)
                level = _heading_level(paragraph, style_name)
                if level and text.strip():
                    sections.heading(text, level, position)
                sources = [sections.source(locator, text, text)]
            else:
                if any(n.tag in (qn("w:gridSpan"), qn("w:vMerge")) for n in node.iter()) or len(list(node.iter(qn("w:tbl")))) != 1:
                    raise ParseError("DOCX 合并或嵌套表格暂不支持，无法可靠保真。")
                parts = []
                sources = []
                cursor = 0
                for ri, row in enumerate(node.findall(qn("w:tr")), 1):
                    if ri > 1:
                        parts.append("\n")
                        cursor += 1
                    for ci, cell in enumerate(row.findall(qn("w:tc")), 1):
                        if ci > 1:
                            parts.append(" | ")
                            cursor += 3
                        for pi, pnode in enumerate(cell.findall(qn("w:p")), 1):
                            if pi > 1:
                                parts.append("\n")
                                cursor += 1
                            cell_text = _docx_paragraph_text(pnode)
                            cell_locator = {**locator, "rowOrdinal": ri, "cellOrdinal": ci, "paragraphOrdinal": pi}
                            source = sections.source(cell_locator, cell_text, cell_text)
                            source["blockCharRange"] = [cursor, cursor + len(cell_text)]
                            sources.append(source)
                            parts.append(cell_text)
                            cursor += len(cell_text)
                text = "".join(parts)
            if sources:  # Retain blank paragraphs as well as code whitespace.
                blocks.append(SourceBlock(position, text, sections.label, sources))
        return _document(path, data, blocks, (doc.core_properties.title or "").strip() or path.stem)
    except ParseError:
        raise
    except Exception as exc:
        raise ParseError(f"DOCX 解析失败: {path.name}") from exc


# PPTX textual extraction; geometry and bullet levels are not literal indent.
_UNSUPPORTED_PPTX_MSG = "旧版 .ppt 格式不支持，请转换为 .pptx 后重新上传。"


def parse_pptx(file_path: Path) -> ParsedDocument:
    from pptx import Presentation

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
                # python-pptx represents a soft line break as vertical tab.
                frame_text = "\n".join(p.text.replace("\v", "\n") for p in shape.text_frame.paragraphs)
                if frame_text.strip():
                    texts.append(frame_text)
            if shape.has_table:
                for row in shape.table.rows:
                    texts.append(" | ".join(cell.text.replace("\v", "\n") for cell in row.cells))
        slide_text = "\n".join(texts)
        if slide_text.strip():
            pages.append(ParsedPage(pageNumber=slide_index, text=slide_text))
    if not pages:
        raise ParseError("该 PPTX 没有可提取文本。")
    title = (prs.core_properties.title or "").strip() or target_path.name
    return ParsedDocument(title=title, fileName=target_path.name,
                          pageCount=len(prs.slides), pages=pages)


_PARSER_MAP: dict[str, object] = {
    ".md": parse_markdown, ".markdown": parse_markdown,
    ".pptx": parse_pptx, ".docx": parse_docx,
}
_PDF_SUFFIXES = (".pdf",)
_UNSUPPORTED_FORMATS = {".ppt": _UNSUPPORTED_PPTX_MSG, ".doc": _UNSUPPORTED_DOCX_MSG}


def _get_pdf_parser() -> object:
    from .pdf_parser import parse_pdf
    return parse_pdf


def get_parser(file_path: Path) -> object:
    suffix = Path(file_path).suffix.lower()
    if suffix in _PARSER_MAP:
        return _PARSER_MAP[suffix]
    if suffix in _PDF_SUFFIXES:
        return _get_pdf_parser()
    if suffix in _UNSUPPORTED_FORMATS:
        raise ParseError(_UNSUPPORTED_FORMATS[suffix])
    supported = sorted(set(_PARSER_MAP) | set(_PDF_SUFFIXES))
    raise ParseError(f"不支持的文件格式: {suffix}。当前支持: {', '.join(supported)}")
