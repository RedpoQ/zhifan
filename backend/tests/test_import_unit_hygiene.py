"""Issue #171 (items 1/2/3): importing a note must not cut dirty learning units.

Three defects, all reproduced from a real Obsidian note (``常见网络排错命令``):

1. YAML frontmatter was body text, so the first chapter was
   ``学习单元 01 · priority: P1 status: draft ...``;
2. a section that is only its own heading produced a chapter with nothing in it;
3. chapter titles carried a ``学习单元 NN ·`` ordinal prefix and an internal
   ``[markdown:N]`` locator, which pushed the real difference off the sidebar.

Item 4 (merging adjacent small sections) lives in ``test_import_unit_merge.py``;
item 5 (directory import) is out of scope.

The title rules are pinned here too: a chapter is named by its own heading, never
by its ancestor path, and a short authored heading (``DNS``, ``A.1``) stays a
title instead of being discarded as a body fragment.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from app.services import document_processor
from app.services.document_parsers import parse_markdown
from app.services.learning_unit_service import generate_learning_units_for_document
from app.services.source_traceability import get_chunk_sources
from app.services.text_chunker import chunk_pages
from app.storage import database

#: A note shaped like the reported one: frontmatter, a container heading, a
#: placeholder heading with no body, and two real subsections.
FRONTMATTER_NOTE = (
    "---\n"
    "priority: P1\n"
    "status: draft\n"
    "area: 计算机网络\n"
    "type: reference\n"
    "---\n"
    "\n"
    "# 常见网络排错命令\n"
    "\n"
    "## 待补充\n"
    "\n"
    "## 一句话定义\n"
    "\n"
    "网络排错是从现象出发定位到具体故障点的过程。\n"
    "\n"
    "## 它解决什么问题\n"
    "\n"
    "它把“网络有点慢”这类模糊描述收敛成可逐项验证的检查。\n"
)

FRONTMATTER_MARKERS = ("priority:", "status: draft", "area: 计算机网络", "type: reference")


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    root = tmp_path / "data"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: root)
    monkeypatch.setattr(
        database, "get_default_database_path", lambda: root / "index" / "zhifan.sqlite3"
    )
    database.init_database(database.get_default_database_path())
    return root


def _write_note(tmp_path: Path, text: str, name: str = "note.md") -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def _import_units(path: Path, isolated: Path):
    """Parse → chunk → persist → generate chapters, one chapter per chunk."""

    db = database.get_default_database_path()
    result = document_processor.process_document(path, db_path=db, data_dir=isolated)
    assert result.status == "ready", result.error_message
    units = generate_learning_units_for_document(
        result.document_id, db_path=db, chunks_per_unit=1
    )
    return result, units


def _unit_text(unit) -> str:
    return "\n".join(
        [
            unit.title,
            unit.summary,
            *unit.key_points,
            *unit.difficulties,
            *(ref.excerpt for ref in unit.source_refs),
        ]
    )


# ---------------------------------------------------------------------------
# 1) YAML frontmatter is file metadata, not body text
# ---------------------------------------------------------------------------


def test_frontmatter_is_not_parsed_as_body_text(tmp_path: Path) -> None:
    parsed = parse_markdown(_write_note(tmp_path, FRONTMATTER_NOTE))

    body = parsed.pages[0].text
    assert body.startswith("常见网络排错命令")
    for marker in FRONTMATTER_MARKERS:
        assert marker not in body
    assert "---" not in body


def test_frontmatter_never_reaches_a_learning_unit(tmp_path: Path, isolated: Path) -> None:
    _result, units = _import_units(_write_note(tmp_path, FRONTMATTER_NOTE), isolated)

    assert units
    for unit in units:
        text = _unit_text(unit)
        for marker in FRONTMATTER_MARKERS:
            assert marker not in text
        assert not unit.title.startswith("priority")


def test_frontmatter_stripping_keeps_source_locators_on_original_lines(
    tmp_path: Path,
) -> None:
    """Stripping must not shift line numbers: `markdown:N` is a real file line."""

    raw = (
        "---\n"
        "priority: P1\n"
        "status: draft\n"
        "---\n"
        "# 标题\n"
        "\n"
        "正文第一段。\n"
    )
    path = _write_note(tmp_path, raw)
    parsed = parse_markdown(path)

    blocks = {block.text: block for block in parsed.blocks}
    heading = blocks["标题"]
    assert heading.id == "markdown:5"
    heading_locator = heading.sources[0]["locator"]
    assert heading_locator["lines1BasedHalfOpen"] == [5, 6]
    start, end = heading_locator["charRange"]
    assert raw[start:end] == "# 标题\n"
    byte_start, byte_end = heading_locator["byteRange"]
    assert raw.encode("utf-8")[byte_start:byte_end].decode("utf-8") == "# 标题\n"

    body = blocks["正文第一段。"]
    assert body.id == "markdown:7"
    body_locator = body.sources[0]["locator"]
    assert body_locator["lines1BasedHalfOpen"] == [7, 8]
    start, end = body_locator["charRange"]
    assert raw[start:end] == "正文第一段。\n"


def test_frontmatter_document_sources_resolve_against_the_original_file(
    tmp_path: Path, isolated: Path
) -> None:
    """Every persisted source range must slice the original file, frontmatter included."""

    path = _write_note(tmp_path, FRONTMATTER_NOTE)
    raw = path.read_text(encoding="utf-8")
    result, units = _import_units(path, isolated)
    db = database.get_default_database_path()

    resolved_ranges = 0
    for unit in units:
        for ref in unit.source_refs:
            resolved = get_chunk_sources(
                result.document_id, unit.content_revision_id, ref.chunkId, db_path=db
            )
            assert resolved["status"] == "RESOLVED"
            for source in resolved["sources"]:
                start, end = source["locator"]["charRange"]
                assert raw[start:end] == source["quote"]
                resolved_ranges += 1
    assert resolved_ranges >= 2


def test_unterminated_opener_stays_body_text(tmp_path: Path) -> None:
    """A `---` with no closer is a thematic break, not frontmatter."""

    parsed = parse_markdown(_write_note(tmp_path, "---\n\n# 标题\n\n正文内容。\n"))

    assert "正文内容。" in parsed.pages[0].text
    assert "标题" in parsed.pages[0].text


# ---------------------------------------------------------------------------
# 2) A title-only section produces no chunk, therefore no chapter
# ---------------------------------------------------------------------------


def test_title_only_section_produces_no_chunk(tmp_path: Path) -> None:
    parsed = parse_markdown(_write_note(tmp_path, FRONTMATTER_NOTE))
    chunks = chunk_pages(parsed.pages, blocks=parsed.blocks)

    # All three subsections of the note's one chapter read as a single chunk, and
    # the placeholder contributes nothing to it (#414 merged the two real ones).
    assert [chunk.section for chunk in chunks] == ["常见网络排错命令"]
    assert "网络排错是从现象出发定位到具体故障点的过程。" in chunks[0].content
    assert all("待补充" not in chunk.content for chunk in chunks)


def test_title_only_section_produces_no_learning_unit(
    tmp_path: Path, isolated: Path
) -> None:
    _result, units = _import_units(_write_note(tmp_path, FRONTMATTER_NOTE), isolated)

    titles = [unit.title for unit in units]
    # The note has one chapter (its top-level heading); the placeholder never
    # becomes a chapter of its own, nor part of any body.
    assert titles == ["常见网络排错命令"]
    assert all("待补充" not in title for title in titles)
    assert all("待补充" not in _unit_text(unit) for unit in units)


# ---------------------------------------------------------------------------
# 3) Chapter titles are heading text only
# ---------------------------------------------------------------------------


def test_unit_titles_carry_no_ordinal_prefix_and_no_locator(
    tmp_path: Path, isolated: Path
) -> None:
    _result, units = _import_units(_write_note(tmp_path, FRONTMATTER_NOTE), isolated)

    for unit in units:
        assert not unit.title.startswith("学习单元 ")
        assert "学习单元" not in unit.title
        assert "[markdown:" not in unit.title
        assert "[docx:" not in unit.title


def test_three_h2_sections_become_three_units_titled_by_heading(
    tmp_path: Path, isolated: Path
) -> None:
    note = (
        "## 一句话定义\n\n"
        "网络排错是从现象出发定位到具体故障点的过程。\n\n"
        "## 它解决什么问题\n\n"
        "它把模糊描述收敛成可逐项验证的检查。\n\n"
        "## 常见排错顺序\n\n"
        "先物理链路，再本机配置，最后远端服务。\n"
    )
    result, units = _import_units(_write_note(tmp_path, note), isolated)

    assert result.chunk_count == 3
    assert [unit.title for unit in units] == [
        "一句话定义",
        "它解决什么问题",
        "常见排错顺序",
    ]


def test_repeated_section_titles_stay_distinguishable(tmp_path: Path, isolated: Path) -> None:
    """One chapter split into two chunks must not show two identical titles."""

    paragraph = "物理链路检查。" * 80  # one atomic block, ~560 chars
    note = f"## 排错流程与顺序\n\n{paragraph}\n\n{paragraph}\n\n{paragraph}\n"
    _result, units = _import_units(_write_note(tmp_path, note), isolated)

    assert len(units) == 2
    assert units[0].title == "排错流程与顺序"
    assert units[1].title == "排错流程与顺序（2）"
    assert units[0].title != units[1].title


def test_repeated_heading_text_stays_separate_and_distinguishable(
    tmp_path: Path, isolated: Path
) -> None:
    """Two sibling sections with the same heading are two chapters, told apart."""

    note = (
        "## 排错示例与结论\n\n"
        "第一个示例讨论链路层的丢包。\n\n"
        "## 排错示例与结论\n\n"
        "第二个示例讨论 DNS 解析失败。\n"
    )
    _result, units = _import_units(_write_note(tmp_path, note), isolated)

    assert [unit.title for unit in units] == ["排错示例与结论", "排错示例与结论（2）"]
    assert "链路层" in units[0].summary
    assert "DNS" in units[1].summary


# ---------------------------------------------------------------------------
# 4) A chapter is named by its own heading, never by a heading path
# ---------------------------------------------------------------------------


def _body(chars: int, marker: str) -> str:
    """A body long enough to be read as a chapter of its own."""

    filler = "排错时先看现象再缩小范围，逐层确认链路、路由、解析与应用。"
    body = (marker + filler * (chars // len(filler) + 1))[:chars]
    return body


def test_subsections_do_not_become_chapter_titles(
    tmp_path: Path, isolated: Path
) -> None:
    """The chapter is the top-level heading; a subsection heading is not a title."""

    note = (
        "# 常见网络排错命令\n\n"
        f"## 一句话定义\n\n{_body(300, '定义标记')}\n\n"
        f"## 核心概念\n\n{_body(300, '概念标记')}\n"
    )
    _result, units = _import_units(_write_note(tmp_path, note), isolated)

    assert [unit.title for unit in units] == ["常见网络排错命令"]
    for unit in units:
        assert " / " not in unit.title


def test_oversized_chapter_keeps_its_title_across_its_chunks(
    tmp_path: Path, isolated: Path
) -> None:
    """A long chapter is split by reading size; every part keeps the chapter's name."""

    paragraph = "物理链路检查。" * 80  # one atomic block, ~560 chars
    note = f"# 常见网络排错命令\n\n## 长章节\n\n{paragraph}\n\n{paragraph}\n\n{paragraph}\n"
    _result, units = _import_units(_write_note(tmp_path, note), isolated)

    assert len(units) == 2
    assert units[0].title == "常见网络排错命令"
    assert units[1].title == "常见网络排错命令（2）"
    for unit in units:
        assert " / " not in unit.title


def test_short_headings_stay_titles_and_stay_distinct(
    tmp_path: Path, isolated: Path
) -> None:
    """``DNS`` / ``A.1`` are authored headings, not body fragments to discard."""

    note = "".join(
        f"## {heading}\n\n{_body(300, heading + '标记')}\n\n"
        for heading in ("DNS", "MTU", "A.1", "ARP")
    )
    _result, units = _import_units(_write_note(tmp_path, note), isolated)

    titles = [unit.title for unit in units]
    assert titles == ["DNS", "MTU", "A.1", "ARP"]
    assert "未命名小节" not in titles


def test_two_top_level_chapters_are_told_apart(
    tmp_path: Path, isolated: Path
) -> None:
    """Two top-level headings are two chapters, each named by its own heading."""

    note = (
        "# 链路层\n\n"
        f"## 概述\n\n{_body(300, '链路标记')}\n\n"
        "# 应用层\n\n"
        f"## 概述\n\n{_body(300, '应用标记')}\n"
    )
    _result, units = _import_units(_write_note(tmp_path, note), isolated)

    assert [unit.title for unit in units] == ["链路层", "应用层"]
    assert "链路标记" in units[0].summary
    assert "应用标记" in units[1].summary
