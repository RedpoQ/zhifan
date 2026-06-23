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
            encoding="utf-8",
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

    def test_strips_markdown_syntax(self, tmp_path: Path) -> None:
        md_path = tmp_path / "syntax.md"
        md_path.write_text(
            "**粗体** 和 *斜体*\n"
            "[链接文字](https://example.com)\n"
            "![图片描述](image.png)\n"
            "> 引用内容\n"
            "`行内代码`\n",
            encoding="utf-8",
        )

        parsed = parse_markdown(md_path)
        text = parsed.pages[0].text

        assert "粗体" in text
        assert "斜体" in text
        assert "链接文字" in text
        assert "https://example.com" not in text
        assert "图片描述" not in text
        assert "引用内容" in text
        assert "行内代码" in text

    def test_handles_utf8_content(self, tmp_path: Path) -> None:
        md_path = tmp_path / "中文.md"
        md_path.write_text(
            "# 中文标题\n\n这是一段中文内容，包含特殊字符：「引号」、——破折号、……省略号。",
            encoding="utf-8",
        )

        parsed = parse_markdown(md_path)

        assert parsed.title == "中文"
        assert "中文标题" in parsed.pages[0].text
        assert "「引号」" in parsed.pages[0].text

    def test_handles_markdown_extension(self, tmp_path: Path) -> None:
        md_path = tmp_path / "file.markdown"
        md_path.write_text("正文内容。", encoding="utf-8")

        parsed = parse_markdown(md_path)

        assert parsed.fileName == "file.markdown"
        assert parsed.pages[0].text == "正文内容。"

    def test_raises_for_missing_file(self, tmp_path: Path) -> None:
        with pytest.raises(ParseError, match="不存在"):
            parse_markdown(tmp_path / "missing.md")

    def test_raises_for_non_markdown_suffix(self, tmp_path: Path) -> None:
        txt_path = tmp_path / "notes.txt"
        txt_path.write_text("not markdown", encoding="utf-8")

        with pytest.raises(ParseError, match="不是 Markdown"):
            parse_markdown(txt_path)

    def test_raises_for_empty_text(self, tmp_path: Path) -> None:
        md_path = tmp_path / "empty.md"
        md_path.write_text("![](image.png)\n\n---\n", encoding="utf-8")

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
            encoding="utf-8",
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
            encoding="utf-8",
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
        txt_path.write_text("not a pptx", encoding="utf-8")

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
        txt_path.write_text("not a docx", encoding="utf-8")

        with pytest.raises(ParseError, match="不是 DOCX"):
            parse_docx(txt_path)

    def test_raises_for_empty_docx(self, tmp_path: Path) -> None:
        docx_path = _create_docx(tmp_path / "empty.docx")

        with pytest.raises(ParseError, match="没有可提取文本"):
            parse_docx(docx_path)
