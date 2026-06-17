from pathlib import Path

import pytest

from app.services.document_parsers import (
    ParseError,
    ParsedDocument,
    ParsedPage,
    get_parser,
    parse_markdown,
)
from app.services.pdf_parser import parse_pdf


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

    def test_strips_code_blocks(self, tmp_path: Path) -> None:
        md_path = tmp_path / "code.md"
        md_path.write_text(
            "前面的文本\n\n```python\nprint('hello')\n```\n\n后面的文本",
            encoding="utf-8",
        )

        parsed = parse_markdown(md_path)
        text = parsed.pages[0].text

        assert "前面的文本" in text
        assert "后面的文本" in text
        assert "print" not in text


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
            get_parser(tmp_path / "test.docx")

    def test_raises_for_txt_format(self, tmp_path: Path) -> None:
        with pytest.raises(ParseError, match="不支持的文件格式"):
            get_parser(tmp_path / "notes.txt")
