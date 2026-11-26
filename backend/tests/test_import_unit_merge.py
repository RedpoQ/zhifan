"""Issue #171 item 4: adjacent small sibling sections merge into one chapter.

The reported defect: a note whose parent chapter has four subsections of 59 / 112
/ 43 / 203 characters produced four chapters, three of them two lines long and too
small to carry a question. Chapters are now merged while the body is under
``MIN_UNIT_BODY_CHARS`` (200) and never past ``MAX_UNIT_BODY_CHARS`` (1200); only
siblings (same parent heading path) merge.

Items 1/2/3 (frontmatter, empty sections, title cleaning) are covered by
``test_import_unit_hygiene.py``; item 5 (directory import) is out of scope.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.services import document_processor
from app.services.learning_unit_service import (
    MAX_UNIT_BODY_CHARS,
    MIN_UNIT_BODY_CHARS,
    generate_learning_units_for_document,
)
from app.storage import database

PARENT = "# 常见网络排错命令"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    root = tmp_path / "data"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: root)
    monkeypatch.setattr(
        database, "get_default_database_path", lambda: root / "index" / "zhifan.sqlite3"
    )
    return root


def _text(chars: int, marker: str = "") -> str:
    """A body of exactly *chars* characters that starts with *marker*."""
    filler = "网络排错要按顺序逐层缩小范围，先看现象再看配置。"
    body = (marker + filler * (chars // len(filler) + 1))[:chars]
    assert len(body) == chars
    return body


def _note(sections: list[tuple[str, str]], parent: str | None = PARENT) -> str:
    parts = [parent, ""] if parent else []
    for heading, body in sections:
        parts += [f"## {heading}", "", body, ""]
    return "\n".join(parts)


def _import_units(tmp_path: Path, text: str, isolated: Path):
    path = tmp_path / "note.md"
    path.write_text(text, encoding="utf-8", newline="\n")
    db = database.get_default_database_path()
    result = document_processor.process_document(path, db_path=db, data_dir=isolated)
    assert result.status == "ready", result.error_message
    return result, generate_learning_units_for_document(result.document_id, db_path=db)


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


def _body_chars(unit) -> int:
    """Body characters behind a chapter, heading lines excluded."""
    return sum(len(ref.excerpt) for ref in unit.source_refs)


# ---------------------------------------------------------------------------
# a) three adjacent small siblings -> one chapter that keeps all three bodies
# ---------------------------------------------------------------------------


def test_three_small_siblings_merge_into_one_chapter(
    tmp_path: Path, isolated: Path
) -> None:
    _result, units = _import_units(
        tmp_path,
        _note(
            [
                ("一句话定义", _text(55, "定义标记")),
                ("它解决什么问题", _text(101, "问题标记")),
                ("核心概念", _text(34, "概念标记")),
            ]
        ),
        isolated,
    )

    assert len(units) == 1
    unit = units[0]
    assert unit.title == "常见网络排错命令 / 一句话定义"
    text = _unit_text(unit)
    for marker in ("定义标记", "问题标记", "概念标记"):
        assert marker in text
    # Every merged subsection keeps its own source ref: nothing is dropped.
    assert len(unit.source_refs) == 3


def test_merged_chapter_keeps_each_subsection_heading_in_its_body(
    tmp_path: Path, isolated: Path
) -> None:
    """The merged body reads as small sections, not as one undifferentiated blob."""

    _result, units = _import_units(
        tmp_path,
        _note(
            [
                ("一句话定义", _text(80, "定义标记")),
                ("核心概念", _text(80, "概念标记")),
            ]
        ),
        isolated,
    )

    assert len(units) == 1
    excerpts = [ref.excerpt for ref in units[0].source_refs]
    assert excerpts[0].startswith("一句话定义")
    assert excerpts[1].startswith("核心概念")


# ---------------------------------------------------------------------------
# b) siblings that are already big enough stay separate
# ---------------------------------------------------------------------------


def test_three_large_siblings_are_not_merged(tmp_path: Path, isolated: Path) -> None:
    _result, units = _import_units(
        tmp_path,
        _note(
            [
                ("第一个主题", _text(300, "标记甲")),
                ("第二个主题", _text(300, "标记乙")),
                ("第三个主题", _text(300, "标记丙")),
            ]
        ),
        isolated,
    )

    assert [unit.title for unit in units] == [
        "常见网络排错命令 / 第一个主题",
        "常见网络排错命令 / 第二个主题",
        "常见网络排错命令 / 第三个主题",
    ]


def test_small_sibling_is_not_absorbed_into_a_large_neighbour(
    tmp_path: Path, isolated: Path
) -> None:
    """Merging stops once the body reaches the minimum; the neighbour keeps its own chapter."""

    _result, units = _import_units(
        tmp_path,
        _note([("一句话定义", _text(120, "小标记")), ("核心概念", _text(400, "大标记"))]),
        isolated,
    )

    assert len(units) == 2
    assert units[0].title == "常见网络排错命令 / 一句话定义"
    assert "大标记" not in _unit_text(units[0])


# ---------------------------------------------------------------------------
# c) a merge never exceeds the upper bound: it stops, leaving a second chapter
# ---------------------------------------------------------------------------


def test_merge_stops_before_exceeding_the_upper_bound(
    tmp_path: Path, isolated: Path
) -> None:
    sections = [(f"第{n}个小节", _text(190, f"标记{n}")) for n in range(1, 8)]
    _result, units = _import_units(tmp_path, _note(sections), isolated)

    assert MIN_UNIT_BODY_CHARS == 200
    assert MAX_UNIT_BODY_CHARS == 1200
    # 6 x 190 = 1140 fits, the 7th would make 1330 > 1200.
    assert len(units) == 2
    assert len(units[0].source_refs) == 6
    assert len(units[1].source_refs) == 1
    assert _body_chars(units[0]) <= MAX_UNIT_BODY_CHARS
    assert units[1].title == "常见网络排错命令 / 第7个小节"


# ---------------------------------------------------------------------------
# d) siblings only: different parents never merge, however short they are
# ---------------------------------------------------------------------------


def test_short_sections_under_different_parents_do_not_merge(
    tmp_path: Path, isolated: Path
) -> None:
    note = (
        "# 常见网络排错命令\n\n## 一句话定义\n\n" + _text(60, "甲标记") + "\n\n"
        "# 常用命令清单\n\n## ping\n\n" + _text(60, "乙标记") + "\n"
    )
    _result, units = _import_units(tmp_path, note, isolated)

    assert [unit.title for unit in units] == [
        "常见网络排错命令 / 一句话定义",
        "常用命令清单 / ping",
    ]
    assert "乙标记" not in _unit_text(units[0])


def test_top_level_sections_have_no_parent_and_do_not_merge(
    tmp_path: Path, isolated: Path
) -> None:
    """Without a parent path there is no sibling relation to merge on."""

    note = (
        "## 一句话定义\n\n" + _text(60, "甲标记") + "\n\n"
        "## 核心概念与边界\n\n" + _text(60, "乙标记") + "\n"
    )
    _result, units = _import_units(tmp_path, note, isolated)

    assert [unit.title for unit in units] == ["一句话定义", "核心概念与边界"]


def test_lone_small_section_is_kept(tmp_path: Path, isolated: Path) -> None:
    """A small chapter with no small sibling is kept; content is never dropped."""

    _result, units = _import_units(
        tmp_path,
        _note([("一句话定义", _text(40, "孤立标记")), ("核心概念", _text(400, "大标记"))]),
        isolated,
    )

    assert units[0].title == "常见网络排错命令 / 一句话定义"
    assert "孤立标记" in _unit_text(units[0])


# ---------------------------------------------------------------------------
# e) merged titles are heading text only
# ---------------------------------------------------------------------------


def test_merged_title_is_the_first_section_heading(
    tmp_path: Path, isolated: Path
) -> None:
    _result, units = _import_units(
        tmp_path,
        _note([("一句话定义", _text(60, "甲标记")), ("核心概念", _text(60, "乙标记"))]),
        isolated,
    )

    assert len(units) == 1
    title = units[0].title
    assert title == "常见网络排错命令 / 一句话定义"
    assert not title.startswith("学习单元 ")
    assert "学习单元" not in title
    assert "[markdown:" not in title
    assert "[docx:" not in title
