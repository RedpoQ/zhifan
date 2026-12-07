"""Issue #414: import produces coarse chapters the reader can study immediately.

Product decision (#396, 2026-12-04): fine knowledge points are what the reader
builds *after* studying, not what import invents. So imported material is
organized at its **outermost heading level**: one chapter per top-level section,
and one chapter named after the material when it has no headings at all.

Chunks stay readable: adjacent sections of one chapter merge until a chunk holds
``MIN_CHUNK_CHARS``..``MAX_CHUNK_CHARS`` characters, and a chunk never spans two
chapters - a chapter is also a learning unit, so its anchors must stay inside it.

This file replaces #171 item 4 (``test_import_unit_merge.py``): that behaviour,
one chapter per subsection with small siblings folded into the previous one, was
superseded by #396 and its code is gone, not switched off.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.services import document_processor
from app.services.learning_unit_service import generate_learning_units_for_document
from app.storage import database

#: The reading size one chunk aims for (#414). Written out here, not imported, so
#: the contract stays pinned even if the implementation's constant drifts.
MIN_CHUNK_CHARS = 800
MAX_CHUNK_CHARS = 1200

FILLER = "三次握手的核心是双方各自确认收发能力，四次挥手则分别关闭两个方向的数据流。"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    root = tmp_path / "data"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: root)
    monkeypatch.setattr(
        database, "get_default_database_path", lambda: root / "index" / "zhifan.sqlite3"
    )
    database.init_database(database.get_default_database_path())
    return root


def _body(chars: int, marker: str = "") -> str:
    """A paragraph of exactly *chars* characters that starts with *marker*."""
    body = (marker + FILLER * (chars // len(FILLER) + 1))[:chars]
    assert len(body) == chars
    return body


def _import(tmp_path: Path, text: str, isolated: Path, name: str = "三次握手与四次挥手.md"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8", newline="\n")
    db = database.get_default_database_path()
    result = document_processor.process_document(path, db_path=db, data_dir=isolated)
    assert result.status == "ready", result.error_message
    units = generate_learning_units_for_document(result.document_id, db_path=db)
    return result, _chunks(result.document_id), units


def _chunks(document_id: str) -> list[str]:
    with database.get_connection(database.get_default_database_path()) as conn:
        rows = conn.execute(
            "SELECT content FROM chunks WHERE document_id = ? ORDER BY id;",
            (document_id,),
        ).fetchall()
    return [str(row["content"]) for row in rows]


# ---------------------------------------------------------------------------
# a) the chapter is the outermost heading level, not every subsection
# ---------------------------------------------------------------------------


def test_subsections_of_one_chapter_are_one_unit(tmp_path: Path, isolated: Path) -> None:
    """A note with one H1 and several H2 subsections is *one* chapter."""

    note = (
        "# 三次握手与四次挥手\n\n"
        f"## 一句话结论\n\n{_body(60, '结论标记')}\n\n"
        f"## 三次握手真正同步什么\n\n{_body(60, '握手标记')}\n\n"
        f"## 第四次挥手为什么不能合并\n\n{_body(60, '挥手标记')}\n"
    )
    _result, chunks, units = _import(tmp_path, note, isolated)

    assert len(units) == 1
    assert units[0].title == "三次握手与四次挥手"
    # Nothing is dropped: the three subsection bodies stay in the material.
    text = "\n".join([units[0].summary, *(ref.excerpt for ref in units[0].source_refs)])
    for marker in ("结论标记", "握手标记", "挥手标记"):
        assert marker in text
    assert len(chunks) == 1


def test_material_without_headings_is_one_unit_named_by_the_material(
    tmp_path: Path, isolated: Path
) -> None:
    """No chapter in the file means the whole material is the chapter."""

    note = "\n\n".join(_body(350, f"第{index}段标记") for index in range(1, 5))
    _result, chunks, units = _import(
        tmp_path, note, isolated, name="三次握手笔记.md"
    )

    assert len(units) == 1
    # The material's own name, never a line of its first paragraph.
    assert units[0].title == "三次握手笔记"
    assert len(chunks) >= 2
    for chunk in chunks:
        assert "第1段标记" not in chunk or "第4段标记" not in chunk


def test_units_equal_top_level_chapters(tmp_path: Path, isolated: Path) -> None:
    """Two top-level sections are two units; their subsections are not."""

    def chapter(heading: str, marker: str) -> str:
        return heading + "\n\n" + "\n\n".join(
            f"## {heading[2:]} 第{index}小节\n\n{_body(150, marker + str(index))}"
            for index in range(1, 4)
        )

    note = chapter("# 三次握手", "握手标记") + "\n\n" + chapter("# 四次挥手", "挥手标记")
    _result, _chunks_, units = _import(tmp_path, note, isolated)

    assert [unit.title for unit in units] == ["三次握手", "四次挥手"]
    assert all(" / " not in unit.title for unit in units)


# ---------------------------------------------------------------------------
# b) adjacent sections merge until a chunk is readable, and never across chapters
# ---------------------------------------------------------------------------


def test_adjacent_sections_merge_to_reading_size(tmp_path: Path, isolated: Path) -> None:
    note = "# 排错流程\n\n" + "\n\n".join(
        f"## 第{index}步\n\n{_body(200, f'步骤{index}标记')}" for index in range(1, 9)
    )
    _result, chunks, units = _import(tmp_path, note, isolated)

    assert len(units) == 1
    assert len(chunks) == 2
    for chunk in chunks:
        assert MIN_CHUNK_CHARS <= len(chunk) <= MAX_CHUNK_CHARS


def test_a_chunk_never_spans_two_chapters(tmp_path: Path, isolated: Path) -> None:
    note = (
        "# 三次握手\n\n" + _body(700, "握手标记") + "\n\n"
        "# 四次挥手\n\n" + _body(700, "挥手标记") + "\n"
    )
    _result, chunks, units = _import(tmp_path, note, isolated)

    assert [unit.title for unit in units] == ["三次握手", "四次挥手"]
    assert len(chunks) == 2
    for chunk in chunks:
        assert ("握手标记" in chunk) != ("挥手标记" in chunk)


def test_an_oversized_paragraph_stays_intact(tmp_path: Path, isolated: Path) -> None:
    """A single atomic block is never cut; the budget is not a size guarantee."""

    paragraph = _body(2000, "长段落标记")
    _result, chunks, _units = _import(tmp_path, f"# 长章节\n\n{paragraph}\n", isolated)

    assert any(chunk.strip() == paragraph for chunk in chunks)
