import subprocess
import sys
from pathlib import Path

import pytest

from app.services.document_parsers import (
    ParseError,
    ParsedDocument,
    ParsedPage,
    get_parser,
    parse_docx,
    parse_markdown,
    parse_pptx,
)
from app.services.pdf_parser import parse_pdf


def test_app_import_defers_document_parser_dependencies() -> None:
    script = """
import sys
import app.main

loaded = {'docx', 'markdown_it'} & {name.split('.')[0] for name in sys.modules}
if loaded:
    raise SystemExit(f"Parser dependencies loaded at startup: {', '.join(sorted(loaded))}")
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr


def _xml_escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _build_docx_bytes(
    *,
    headings: list[str] | None = None,
    paragraphs: list[str] | None = None,
    tables: list[list[list[str]]] | None = None,
) -> bytes:
    import io
    import zipfile

    paragraph_xml = []
    for heading in headings or []:
        paragraph_xml.append(
            f'<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>{_xml_escape(heading)}</w:t></w:r></w:p>'
        )
    for paragraph in paragraphs or []:
        paragraph_xml.append(
            f'<w:p><w:r><w:t>{_xml_escape(paragraph)}</w:t></w:r></w:p>'
        )

    table_xml = []
    for table_rows in tables or []:
        rows_xml = []
        for row in table_rows:
            cells_xml = ''.join(
                f'<w:tc><w:p><w:r><w:t>{_xml_escape(cell)}</w:t></w:r></w:p></w:tc>'
                for cell in row
            )
            rows_xml.append(f'<w:tr>{cells_xml}</w:tr>')
        table_xml.append(f'<w:tbl>{"".join(rows_xml)}</w:tbl>')

    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f'<w:body>{"".join(paragraph_xml + table_xml)}<w:sectPr/></w:body>'
        '</w:document>'
    )

    core_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/">'
        '<dc:title></dc:title>'
        '</cp:coreProperties>'
    )

    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
        '</Types>'
    )

    rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
        '</Relationships>'
    )

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('[Content_Types].xml', content_types)
        archive.writestr('_rels/.rels', rels_xml)
        archive.writestr('docProps/core.xml', core_xml)
        archive.writestr('word/document.xml', document_xml)

    return buffer.getvalue()


def _create_docx(
    file_path: Path,
    *,
    headings: list[str] | None = None,
    paragraphs: list[str] | None = None,
    tables: list[list[list[str]]] | None = None,
) -> Path:
    file_path.write_bytes(
        _build_docx_bytes(headings=headings, paragraphs=paragraphs, tables=tables)
    )
    return file_path


class TestParseMarkdown:
    def test_parses_heading_and_body_text(self, tmp_path: Path) -> None:
        md_path = tmp_path / "sample.md"
        md_path.write_text(
            "# 标题\n\n这是正文内容。\n\n## 二级标题\n\n更多内容。",
            encoding="utf-8", newline="\n",
        )

        parsed = parse_markdown(md_path)

        assert parsed.title == "sample"
        assert parsed.fileName == "sample.md"
        assert parsed.pageCount == 1
        assert len(parsed.pages) == 1
        assert parsed.pages[0].pageNumber == 1
        assert "标题" in parsed.pages[0].text
        assert "这是正文内容" in parsed.pages[0].text
        assert "二级标题" in parsed.pages[0].text

    def test_readable_inline_text_retains_alt_and_link_targets(self, tmp_path: Path) -> None:
        md_path = tmp_path / "syntax.md"
        md_path.write_text(
            "**粗体** 和 *斜体*\n"
            "[链接文字](https://example.com)\n"
            "![图片描述](image.png)\n"
            "> 引用内容\n"
            "`行内代码`\n",
            encoding="utf-8", newline="\n",
        )

        parsed = parse_markdown(md_path)
        text = parsed.pages[0].text

        assert "粗体" in text
        assert "斜体" in text
        assert "链接文字" in text
        # Formatting can be derived, but inline facts must not be discarded.
        assert "链接文字 (https://example.com)" in text
        assert "图片描述" in text
        assert "引用内容" in text
        assert "行内代码" in text

    def test_handles_utf8_content(self, tmp_path: Path) -> None:
        md_path = tmp_path / "中文.md"
        md_path.write_text(
            "# 中文标题\n\n这是一段中文内容，包含特殊字符：「引号」、——破折号、……省略号。",
            encoding="utf-8", newline="\n",
        )

        parsed = parse_markdown(md_path)

        assert parsed.title == "中文"
        assert "中文标题" in parsed.pages[0].text
        assert "「引号」" in parsed.pages[0].text

    def test_handles_markdown_extension(self, tmp_path: Path) -> None:
        md_path = tmp_path / "file.markdown"
        md_path.write_text("正文内容。", encoding="utf-8", newline="\n")

        parsed = parse_markdown(md_path)

        assert parsed.fileName == "file.markdown"
        assert parsed.pages[0].text == "正文内容。"

    def test_raises_for_missing_file(self, tmp_path: Path) -> None:
        with pytest.raises(ParseError, match="不存在"):
            parse_markdown(tmp_path / "missing.md")

    def test_raises_for_non_markdown_suffix(self, tmp_path: Path) -> None:
        txt_path = tmp_path / "notes.txt"
        txt_path.write_text("not markdown", encoding="utf-8", newline="\n")

        with pytest.raises(ParseError, match="不是 Markdown"):
            parse_markdown(txt_path)

    def test_raises_for_empty_text(self, tmp_path: Path) -> None:
        md_path = tmp_path / "empty.md"
        # An image target is itself a textual fact; use a truly empty target.
        md_path.write_text("![]()\n\n---\n", encoding="utf-8", newline="\n")

        with pytest.raises(ParseError, match="没有可提取文本"):
            parse_markdown(md_path)

    def test_raises_for_binary_content(self, tmp_path: Path) -> None:
        md_path = tmp_path / "binary.md"
        md_path.write_bytes(b"\x80\x81\x82\x83")

        with pytest.raises(ParseError, match="编码错误"):
            parse_markdown(md_path)

    def test_strips_code_block_fences_preserves_content(self, tmp_path: Path) -> None:
        md_path = tmp_path / "code.md"
        md_path.write_text(
            "前面的文本\n\n```python\nprint('hello')\n```\n\n后面的文本",
            encoding="utf-8", newline="\n",
        )

        parsed = parse_markdown(md_path)
        text = parsed.pages[0].text

        assert "前面的文本" in text
        assert "后面的文本" in text
        # Fences removed but code content preserved
        assert "print('hello')" in text
        assert "```" not in text

    def test_preserves_multiline_code_block_content(self, tmp_path: Path) -> None:
        md_path = tmp_path / "multiline.md"
        md_path.write_text(
            "标题\n\n```python\ndef foo():\n    return 42\n\nx = foo()\n```\n\n结尾",
            encoding="utf-8", newline="\n",
        )

        parsed = parse_markdown(md_path)
        text = parsed.pages[0].text

        assert "def foo():" in text
        assert "return 42" in text
        assert "x = foo()" in text
        assert "```" not in text


class TestGetParser:
    def test_returns_markdown_parser_for_md(self, tmp_path: Path) -> None:
        parser = get_parser(tmp_path / "test.md")
        assert parser is parse_markdown

    def test_returns_markdown_parser_for_markdown(self, tmp_path: Path) -> None:
        parser = get_parser(tmp_path / "test.markdown")
        assert parser is parse_markdown

    def test_returns_pdf_parser_for_pdf(self, tmp_path: Path) -> None:
        parser = get_parser(tmp_path / "test.pdf")
        assert parser is parse_pdf

    def test_raises_for_unsupported_format(self, tmp_path: Path) -> None:
        with pytest.raises(ParseError, match="不支持的文件格式"):
            get_parser(tmp_path / "test.odt")

    def test_raises_for_txt_format(self, tmp_path: Path) -> None:
        with pytest.raises(ParseError, match="不支持的文件格式"):
            get_parser(tmp_path / "notes.txt")

    def test_raises_for_legacy_ppt_format(self, tmp_path: Path) -> None:
        with pytest.raises(ParseError, match="旧版 .ppt"):
            get_parser(tmp_path / "slides.ppt")

    def test_returns_pptx_parser_for_pptx(self, tmp_path: Path) -> None:
        parser = get_parser(tmp_path / "deck.pptx")
        assert parser is parse_pptx

    def test_returns_docx_parser_for_docx(self, tmp_path: Path) -> None:
        parser = get_parser(tmp_path / "notes.docx")
        assert parser is parse_docx

    def test_raises_for_legacy_doc_format(self, tmp_path: Path) -> None:
        with pytest.raises(ParseError, match=r"暂不支持 \.doc"):
            get_parser(tmp_path / "notes.doc")


# ---------------------------------------------------------------------------
# PPTX parser tests
# ---------------------------------------------------------------------------


def _create_pptx(file_path: Path, slides: list[list[str]]) -> Path:
    """Helper: create a .pptx file with the given slide texts."""
    from pptx import Presentation

    prs = Presentation()
    for slide_texts in slides:
        slide_layout = prs.slide_layouts[1]  # Title + Content
        slide = prs.slides.add_slide(slide_layout)
        # Clear default placeholders
        for shape in slide.shapes:
            if shape.has_text_frame:
                shape.text_frame.clear()
        # Add a single text box with all lines
        from pptx.util import Inches

        left = Inches(1)
        top = Inches(1)
        width = Inches(8)
        height = Inches(5)
        textbox = slide.shapes.add_textbox(left, top, width, height)
        tf = textbox.text_frame
        for i, line in enumerate(slide_texts):
            if i == 0:
                tf.paragraphs[0].text = line
            else:
                p = tf.add_paragraph()
                p.text = line
    prs.save(str(file_path))
    return file_path


def _create_pptx_with_table(file_path: Path, table_data: list[list[str]]) -> Path:
    """Helper: create a .pptx file with a table on the first slide."""
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])  # Blank layout
    rows = len(table_data)
    cols = len(table_data[0]) if table_data else 1
    table = slide.shapes.add_table(
        rows, cols, Inches(1), Inches(1), Inches(8), Inches(4)
    ).table
    for r, row in enumerate(table_data):
        for c, cell_text in enumerate(row):
            table.cell(r, c).text = cell_text
    prs.save(str(file_path))
    return file_path


class TestParsePptx:
    def test_extracts_text_from_slides(self, tmp_path: Path) -> None:
        pptx_path = _create_pptx(
            tmp_path / "slides.pptx",
            [
                ["第一张幻灯片标题", "要点一", "要点二"],
                ["第二张幻灯片", "更多内容"],
            ],
        )

        parsed = parse_pptx(pptx_path)

        assert parsed.fileName == "slides.pptx"
        assert parsed.pageCount == 2
        assert len(parsed.pages) == 2
        assert parsed.pages[0].pageNumber == 1
        assert "第一张幻灯片标题" in parsed.pages[0].text
        assert "要点一" in parsed.pages[0].text
        assert "第二张幻灯片" in parsed.pages[1].text

    def test_extracts_table_text(self, tmp_path: Path) -> None:
        pptx_path = _create_pptx_with_table(
            tmp_path / "table.pptx",
            [
                ["名称", "说明"],
                ["功能A", "描述A"],
                ["功能B", "描述B"],
            ],
        )

        parsed = parse_pptx(pptx_path)

        assert len(parsed.pages) == 1
        text = parsed.pages[0].text
        assert "名称" in text
        assert "功能A" in text
        assert "描述B" in text

    def test_skips_empty_slides(self, tmp_path: Path) -> None:
        pptx_path = _create_pptx(
            tmp_path / "mixed.pptx",
            [
                ["有内容"],
                [],  # empty slide
                ["也有内容"],
            ],
        )

        parsed = parse_pptx(pptx_path)

        assert len(parsed.pages) == 2
        assert "有内容" in parsed.pages[0].text
        assert "也有内容" in parsed.pages[1].text

    def test_raises_for_empty_pptx(self, tmp_path: Path) -> None:
        from pptx import Presentation

        pptx_path = tmp_path / "empty.pptx"
        prs = Presentation()
        prs.save(str(pptx_path))

        with pytest.raises(ParseError, match="没有可提取文本"):
            parse_pptx(pptx_path)

    def test_raises_for_missing_file(self, tmp_path: Path) -> None:
        with pytest.raises(ParseError, match="不存在"):
            parse_pptx(tmp_path / "missing.pptx")

    def test_raises_for_legacy_ppt(self, tmp_path: Path) -> None:
        ppt_path = tmp_path / "old.ppt"
        ppt_path.write_bytes(b"not a real ppt")

        with pytest.raises(ParseError, match="旧版 .ppt"):
            parse_pptx(ppt_path)

    def test_raises_for_non_pptx_suffix(self, tmp_path: Path) -> None:
        txt_path = tmp_path / "file.txt"
        txt_path.write_text("not a pptx", encoding="utf-8", newline="\n")

        with pytest.raises(ParseError, match="不是 PPTX"):
            parse_pptx(txt_path)

    def test_raises_for_corrupt_pptx(self, tmp_path: Path) -> None:
        bad_path = tmp_path / "corrupt.pptx"
        bad_path.write_bytes(b"PKnot-a-real-zip")

        with pytest.raises(ParseError, match="解析失败"):
            parse_pptx(bad_path)



class TestParseDocx:
    def test_extracts_headings_and_paragraphs(self, tmp_path: Path) -> None:
        docx_path = _create_docx(
            tmp_path / "outline.docx",
            headings=["一、总体复习策略"],
            paragraphs=["先梳理章节，再按重点概念完成回忆训练。"],
        )

        parsed = parse_docx(docx_path)

        assert parsed.fileName == "outline.docx"
        assert parsed.pageCount == 1
        assert len(parsed.pages) == 1
        text = parsed.pages[0].text
        assert "一、总体复习策略" in text
        assert "先梳理章节" in text

    def test_extracts_table_as_readable_rows(self, tmp_path: Path) -> None:
        docx_path = _create_docx(
            tmp_path / "table.docx",
            tables=[
                [
                    ["概念A", "概念B", "关键区别"],
                    ["腐蚀", "膨胀", "腐蚀向内收缩"],
                ]
            ],
        )

        parsed = parse_docx(docx_path)

        text = parsed.pages[0].text
        assert "概念A | 概念B | 关键区别" in text
        assert "腐蚀 | 膨胀 | 腐蚀向内收缩" in text

    def test_raises_for_missing_file(self, tmp_path: Path) -> None:
        with pytest.raises(ParseError, match="不存在"):
            parse_docx(tmp_path / "missing.docx")

    def test_raises_for_legacy_doc_suffix(self, tmp_path: Path) -> None:
        doc_path = tmp_path / "legacy.doc"
        doc_path.write_bytes(b"not-a-real-doc")

        with pytest.raises(ParseError, match=r"暂不支持 \.doc"):
            parse_docx(doc_path)

    def test_raises_for_non_docx_suffix(self, tmp_path: Path) -> None:
        txt_path = tmp_path / "notes.txt"
        txt_path.write_text("not a docx", encoding="utf-8", newline="\n")

        with pytest.raises(ParseError, match="不是 DOCX"):
            parse_docx(txt_path)

    def test_raises_for_empty_docx(self, tmp_path: Path) -> None:
        docx_path = _create_docx(tmp_path / "empty.docx")

        with pytest.raises(ParseError, match="没有可提取文本"):
            parse_docx(docx_path)


# ---------------------------------------------------------------------------
# Extended DOCX builder with style support
# ---------------------------------------------------------------------------


def _build_docx_bytes_with_styles(
    paragraphs: list[tuple[str, str]],
    tables: list[list[list[str]]] | None = None,
    style_defs: dict[str, str] | None = None,
) -> bytes:
    """Build DOCX bytes from (style, text) pairs.

    style is one of: 'Heading1', 'Heading2', 'TOC1', 'Normal', '' (no style).

    *style_defs* is an optional ``{styleId: styleName}`` mapping written into
    ``word/styles.xml``.  When provided, the parser will resolve opaque style
    IDs (like "1", "2") to their canonical names ("heading 1", "heading 2").
    """
    import io
    import zipfile

    para_xml = []
    for style, text in paragraphs:
        escaped = _xml_escape(text)
        if style:
            para_xml.append(
                f'<w:p><w:pPr><w:pStyle w:val="{style}"/></w:pPr>'
                f'<w:r><w:t>{escaped}</w:t></w:r></w:p>'
            )
        else:
            para_xml.append(
                f'<w:p><w:r><w:t>{escaped}</w:t></w:r></w:p>'
            )

    table_xml = []
    for table_rows in tables or []:
        rows_xml = []
        for row in table_rows:
            cells_xml = ''.join(
                f'<w:tc><w:p><w:r><w:t>{_xml_escape(cell)}</w:t></w:r></w:p></w:tc>'
                for cell in row
            )
            rows_xml.append(f'<w:tr>{cells_xml}</w:tr>')
        table_xml.append(f'<w:tbl>{"".join(rows_xml)}</w:tbl>')

    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f'<w:body>{"".join(para_xml + table_xml)}<w:sectPr/></w:body>'
        '</w:document>'
    )

    core_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/">'
        '<dc:title></dc:title>'
        '</cp:coreProperties>'
    )

    # Build styles.xml if style_defs provided.
    styles_xml = None
    if style_defs:
        style_entries = []
        for sid, sname in style_defs.items():
            style_entries.append(
                f'<w:style w:type="paragraph" w:styleId="{sid}">'
                f'<w:name w:val="{sname}"/>'
                f'</w:style>'
            )
        styles_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f'{"".join(style_entries)}'
            '</w:styles>'
        )

    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
    )
    if styles_xml:
        content_types += '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles.main+xml"/>'
    content_types += '</Types>'

    rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
        '</Relationships>'
    )

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('[Content_Types].xml', content_types)
        archive.writestr('_rels/.rels', rels_xml)
        archive.writestr('docProps/core.xml', core_xml)
        archive.writestr('word/document.xml', document_xml)
        if styles_xml:
            archive.writestr('word/styles.xml', styles_xml)

    return buffer.getvalue()


def _create_docx_with_styles(
    file_path: Path,
    paragraphs: list[tuple[str, str]],
    tables: list[list[list[str]]] | None = None,
    style_defs: dict[str, str] | None = None,
) -> Path:
    file_path.write_bytes(_build_docx_bytes_with_styles(paragraphs, tables, style_defs))
    return file_path


# ---------------------------------------------------------------------------
# DOCX heading-aware parsing tests
# ---------------------------------------------------------------------------


class TestDocxHeadingDetection:
    def test_heading1_paragraphs_returned_as_headings(self, tmp_path: Path) -> None:
        docx_path = _create_docx_with_styles(
            tmp_path / "h1.docx",
            [
                ("Heading1", "数字图像基础"),
                ("Normal", "图像由像素组成，每个像素有灰度值。"),
            ],
        )

        parsed = parse_docx(docx_path)

        assert parsed.headings is not None
        assert len(parsed.headings) == 1
        # (char_offset, text) — offset 0 since it's the first paragraph.
        assert parsed.headings[0][1] == "数字图像基础"
        assert parsed.headings[0][0] == 0

    def test_heading1_and_heading2_both_detected(self, tmp_path: Path) -> None:
        docx_path = _create_docx_with_styles(
            tmp_path / "h1h2.docx",
            [
                ("Heading1", "图像处理基础"),
                ("Normal", "这是图像处理的概述。"),
                ("Heading2", "灰度变换"),
                ("Normal", "灰度变换是对像素值的逐点映射。"),
            ],
        )

        parsed = parse_docx(docx_path)

        assert parsed.headings is not None
        assert len(parsed.headings) == 2
        assert parsed.headings[0][1] == "图像处理基础"
        assert parsed.headings[1][1] == "灰度变换"
        # Second heading offset > 0.
        assert parsed.headings[1][0] > parsed.headings[0][0]

    def test_heading3_retains_its_hierarchy_as_a_section(self, tmp_path: Path) -> None:
        docx_path = _create_docx_with_styles(
            tmp_path / "h3.docx",
            [
                ("Heading1", "主章节"),
                ("Heading3", "小节标题不应作为章节"),
                ("Normal", "正文内容。"),
            ],
        )

        parsed = parse_docx(docx_path)

        # The approved parser contract now preserves all basic heading levels.
        assert parsed.headings is not None
        assert len(parsed.headings) == 2
        assert parsed.headings[0][1] == "主章节"
        assert parsed.headings[1][1] == "小节标题不应作为章节"

    def test_toc_paragraphs_filtered_from_content(self, tmp_path: Path) -> None:
        docx_path = _create_docx_with_styles(
            tmp_path / "toc.docx",
            [
                ("Heading1", "总体复习策略"),
                ("TOC1", "第一章 ………………………… 1"),
                ("TOC2", "1.1 基本概念 ……………… 2"),
                ("Normal", "先梳理章节脉络，再按重点概念完成回忆训练。"),
            ],
        )

        parsed = parse_docx(docx_path)
        text = parsed.pages[0].text

        # TOC content should NOT appear in text.
        assert "…………………………" not in text
        assert "……………" not in text
        # Normal content should appear.
        assert "先梳理章节" in text
        # Heading should still be present.
        assert "总体复习策略" in text

    def test_body_numbers_not_silently_filtered(self, tmp_path: Path) -> None:
        docx_path = _create_docx_with_styles(
            tmp_path / "pagenum.docx",
            [
                ("Normal", "3"),
                ("Normal", "第 3 页"),
                ("Normal", "3 / 15"),
                ("Normal", "- 3 -"),
                ("Normal", "page 3 of 15"),
                ("Heading1", "特征提取"),
                ("Normal", "SIFT 特征点检测使用高斯差分金字塔。"),
            ],
        )

        parsed = parse_docx(docx_path)
        text = parsed.pages[0].text

        # A body number may be a fact/code line. Do not guess header/footer
        # roles from text and discard original material.
        assert "第 3 页" in text
        assert "page 3 of 15" in text
        # Heading and real content should remain.
        assert "特征提取" in text
        assert "SIFT 特征点检测" in text

    def test_opaque_style_ids_resolved_via_style_map(self, tmp_path: Path) -> None:
        """Real-world DOCX files often use numeric style IDs like '1', '2'.

        The parser must read word/styles.xml to resolve these to 'heading 1',
        'heading 2' etc.
        """
        docx_path = _create_docx_with_styles(
            tmp_path / "opaque.docx",
            [
                ("1", "数字图像基础"),
                ("Normal", "图像由像素组成。"),
                ("2", "灰度变换"),
                ("Normal", "灰度变换是逐点映射。"),
                ("10", "第一章 ………………………… 1"),
                ("Normal", "正文内容不应丢失。"),
            ],
            style_defs={
                "1": "heading 1",
                "2": "heading 2",
                "10": "toc 1",
            },
        )

        parsed = parse_docx(docx_path)

        # Headings detected via style map.
        assert parsed.headings is not None
        assert len(parsed.headings) == 2
        assert parsed.headings[0][1] == "数字图像基础"
        assert parsed.headings[1][1] == "灰度变换"

        text = parsed.pages[0].text
        # TOC filtered.
        assert "…………………………" not in text
        # Normal content preserved.
        assert "正文内容不应丢失" in text
        # Headings preserved.
        assert "数字图像基础" in text


# ---------------------------------------------------------------------------
# Chunker heading-awareness tests
# ---------------------------------------------------------------------------


class TestChunkerWithHeadings:
    def test_chunks_get_section_from_headings(self) -> None:
        from app.services.text_chunker import chunk_pages

        # Headings are (char_offset, text) — matching what the DOCX parser returns.
        # "[H1: 数字图像基础]" is 10 chars, then "\n\n" = 2, then content starts at 12.
        heading_text = "数字图像基础"
        content = "图像由像素组成，每个像素有灰度值和颜色信息。灰度图像每个像素用 8 位表示。"
        page_text = heading_text + "\n\n" + content
        # Heading is at offset 0 in the page text.
        headings = [(0, heading_text)]

        pages = [ParsedPage(pageNumber=1, text=page_text)]
        chunks = chunk_pages(pages, chunk_size=200, chunk_overlap=0, headings=headings)

        assert len(chunks) >= 1
        assert chunks[0].section == "数字图像基础"

    def test_heading_text_present_in_chunk_content(self) -> None:
        from app.services.text_chunker import chunk_pages

        heading_text = "特征提取"
        content = "SIFT 特征点检测使用高斯差分金字塔。"
        page_text = heading_text + "\n\n" + content
        headings = [(0, heading_text)]

        pages = [ParsedPage(pageNumber=1, text=page_text)]
        chunks = chunk_pages(pages, chunk_size=200, chunk_overlap=0, headings=headings)

        # Heading text should be in the chunk content (no markers to strip).
        assert "特征提取" in chunks[0].content
        assert "[H1:" not in chunks[0].content

    def test_sections_update_when_heading_changes(self) -> None:
        from app.services.text_chunker import chunk_pages

        long_a = "甲" * 400
        long_b = "乙" * 400
        h1 = "第一章"
        h2 = "第二章"
        # Build text: h1 at 0, long_a, then h2, long_b.
        page_text = h1 + "\n\n" + long_a + "\n\n" + h2 + "\n\n" + long_b
        h1_pos = 0
        h2_pos = len(h1) + 2 + len(long_a) + 2  # account for "\n\n" separators
        headings = [(h1_pos, h1), (h2_pos, h2)]

        pages = [ParsedPage(pageNumber=1, text=page_text)]
        chunks = chunk_pages(pages, chunk_size=500, chunk_overlap=0, headings=headings)

        assert len(chunks) >= 2
        assert chunks[0].section == "第一章"
        assert chunks[-1].section == "第二章"


# ---------------------------------------------------------------------------
# Learning unit title with section tests
# ---------------------------------------------------------------------------


class TestLearningUnitTitleFromSection:
    def test_section_heading_used_as_title(self) -> None:
        from app.services.learning_unit_service import _extract_title

        content = "图像由像素组成，每个像素有灰度值。"
        title = _extract_title(content, section="数字图像基础与OpenCV核心操作")

        assert title == "数字图像基础与OpenCV核心操作"

    def test_section_overrides_chunk_first_line(self) -> None:
        from app.services.learning_unit_service import _extract_title

        # Content starts with a messy line; section heading is clean.
        content = "CHAIN_APPROX_SIMPLE 轮廓近似方法。\n更多细节。"
        title = _extract_title(content, section="特征提取与图像变换")

        assert title == "特征提取与图像变换"

    def test_pure_number_title_rejected(self) -> None:
        from app.services.learning_unit_service import _sanitize_title_candidate

        assert _sanitize_title_candidate("3") == ""
        assert _sanitize_title_candidate("1") == ""
        assert _sanitize_title_candidate("42") == ""
        assert _sanitize_title_candidate("1.2") == ""

    def test_identifier_title_rejected(self) -> None:
        from app.services.learning_unit_service import _sanitize_title_candidate

        assert _sanitize_title_candidate("CHAIN_APPROX_SIMPLE") == ""
        assert _sanitize_title_candidate("cv2_imread") == ""
        assert _sanitize_title_candidate("api_key") == ""

    def test_valid_chinese_heading_kept(self) -> None:
        from app.services.learning_unit_service import _sanitize_title_candidate

        assert _sanitize_title_candidate("数字图像基础与OpenCV核心操作") == "数字图像基础与OpenCV核心操作"
        assert _sanitize_title_candidate("总体复习策略") == "总体复习策略"

    def test_format_unit_title_with_section_heading(self) -> None:
        from app.services.learning_unit_service import _format_learning_unit_title

        result = _format_learning_unit_title("数字图像基础与OpenCV核心操作")
        assert result == "数字图像基础与OpenCV核心操作"

    def test_format_unit_title_falls_back_for_number(self) -> None:
        from app.services.learning_unit_service import (
            _extract_title,
            _format_learning_unit_title,
        )

        # A body line that only looks like a number is not a name: the chapter
        # falls back to neutral text, never "学习单元 03".
        assert _extract_title("3") == ""
        result = _format_learning_unit_title(_extract_title("3"))
        assert result == "未命名小节"

    def test_format_unit_title_adds_secondary_marker_for_repeats(self) -> None:
        from app.services.learning_unit_service import _format_learning_unit_title

        assert _format_learning_unit_title("特征提取与匹配", occurrence=2) == "特征提取与匹配（2）"
