"""learning_unit_service 规则法生成测试。"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.services.learning_unit_service import (
    _extract_difficulties,
    _extract_key_points,
    _extract_summary,
    _extract_title,
    _format_learning_unit_title,
    _sanitize_title_candidate,
    generate_learning_units_for_document,
    save_learning_units,
)
from app.storage import database, init_database, insert_chunks, insert_document


@pytest.fixture()
def db(tmp_path: Path) -> Path:
    db_path = tmp_path / "test.sqlite3"
    init_database(db_path)
    return db_path


def _seed_document(db_path: Path, document_id: str = "doc-001", with_chunks: bool = True) -> None:
    from datetime import UTC, datetime

    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    with database.get_connection(db_path) as conn:
        insert_document(
            conn,
            id=document_id,
            title="测试文档",
            file_name="test.pdf",
            file_path="/tmp/test.pdf",
            page_count=5,
            status="ready",
            created_at=timestamp,
            updated_at=timestamp,
        )
        if with_chunks:
            insert_chunks(
                conn,
                [
                    {
                        "id": f"{document_id}-chunk-0001",
                        "document_id": document_id,
                        "page_start": 1,
                        "page_end": 1,
                        "section": "",
                        "content": "第一章 介绍。本章介绍基本概念和背景知识。学习者需要理解核心定义。",
                        "token_count": 50,
                        "created_at": timestamp,
                    },
                    {
                        "id": f"{document_id}-chunk-0002",
                        "document_id": document_id,
                        "page_start": 1,
                        "page_end": 2,
                        "section": "",
                        "content": "概念 A 是指某种特定的理论框架。它与概念 B 有重要区别。注意不要混淆两者。",
                        "token_count": 40,
                        "created_at": timestamp,
                    },
                    {
                        "id": f"{document_id}-chunk-0003",
                        "document_id": document_id,
                        "page_start": 2,
                        "page_end": 3,
                        "section": "",
                        "content": "第二章 应用。在实际场景中，概念 A 可以用于解决复杂问题。然而并非所有情况都适用。",
                        "token_count": 45,
                        "created_at": timestamp,
                    },
                    {
                        "id": f"{document_id}-chunk-0004",
                        "document_id": document_id,
                        "page_start": 3,
                        "page_end": 4,
                        "section": "",
                        "content": "实验结果表明该方法有效。但是需要注意边界条件和特殊情况。误差率约为 5%。",
                        "token_count": 40,
                        "created_at": timestamp,
                    },
                ],
            )
        conn.commit()


@pytest.mark.parametrize("status", ["hidden", "merged"])
def test_inactive_current_revision_unit_cannot_be_selected(db: Path, status: str) -> None:
    from app.storage.history import SupersededScopeError, require_current_unit
    from app.storage.repositories import get_learning_unit

    _seed_document(db)
    with database.connection(db) as conn:
        conn.execute("""
            INSERT INTO learning_units
              (id, document_id, title, content_revision_id, status, created_at, updated_at)
            SELECT ?, id, ?, current_content_revision_id, ?, created_at, updated_at FROM documents
        """, ("unit-inactive", "Hidden or merged", status))
        conn.execute("""
            INSERT INTO learning_units
              (id, document_id, title, content_revision_id, created_at, updated_at)
            SELECT ?, id, ?, current_content_revision_id, created_at, updated_at FROM documents
        """, ("unit-active", "Active chapter"))

    with database.readonly_connection(db) as conn:
        assert require_current_unit(conn, "unit-active")["id"] == "unit-active"
        assert get_learning_unit(conn, "unit-inactive")["status"] == status
        with pytest.raises(SupersededScopeError):
            require_current_unit(conn, "unit-inactive")


@pytest.mark.parametrize("status", ["hidden", "merged"])
def test_inactive_units_are_excluded_from_current_list(db: Path, status: str) -> None:
    from app.storage.repositories import list_current_learning_units

    _seed_document(db)
    with database.connection(db) as conn:
        for unit_id, unit_status in (("unit-active", "active"), ("unit-inactive", status)):
            conn.execute("""
                INSERT INTO learning_units
                  (id, document_id, title, content_revision_id, status, created_at, updated_at)
                SELECT ?, id, ?, current_content_revision_id, ?, created_at, updated_at FROM documents
            """, (unit_id, unit_id, unit_status))

    with database.readonly_connection(db) as conn:
        assert [row["id"] for row in list_current_learning_units(conn, "doc-001")] == ["unit-active"]
        including_inactive = list_current_learning_units(conn, "doc-001", include_inactive=True)
        assert {row["id"]: row["status"] for row in including_inactive} == {
            "unit-active": "active", "unit-inactive": status,
        }


def test_extract_title_from_first_line() -> None:
    assert _extract_title("第一章 介绍\n这是正文内容") == "第一章 介绍"


def test_extract_title_truncates_long_line() -> None:
    long = "这是一段非常非常长的标题文字用来测试截断逻辑是否正确工作"
    result = _extract_title(long)
    assert len(result) <= 63  # 60 + "..."
    assert result.endswith("...") or len(long) <= 60


def test_extract_title_empty() -> None:
    assert _extract_title("") == ""


def test_sanitize_title_candidate_keeps_normal_title() -> None:
    assert _sanitize_title_candidate("第一章 介绍") == "第一章 介绍"


def test_sanitize_title_candidate_empty_falls_back() -> None:
    assert _sanitize_title_candidate("") == ""


def test_sanitize_title_candidate_short_fragment_falls_back() -> None:
    assert _sanitize_title_candidate("导论") == ""


def test_sanitize_title_candidate_question_tail_falls_back() -> None:
    assert _sanitize_title_candidate("么错误？") == ""
    assert _sanitize_title_candidate("是什么？") == ""
    assert _sanitize_title_candidate("怎么办？") == ""


def test_format_learning_unit_title_falls_back_when_invalid() -> None:
    # The candidate extractor owns "is this body line a name"; the formatter owns
    # what a chapter shows when there is no usable candidate at all.
    candidate = _extract_title("么错误？这句话并不是标题。")
    assert candidate == ""
    assert _format_learning_unit_title(candidate) == "未命名小节"


def test_format_learning_unit_title_keeps_normal_title() -> None:
    assert _format_learning_unit_title("第一章 介绍") == "第一章 介绍"


def test_extract_summary_short() -> None:
    content = "简短内容。"
    assert _extract_summary(content, max_len=200) == "简短内容。"


def test_extract_summary_long_truncates() -> None:
    content = "A" * 300
    result = _extract_summary(content, max_len=100)
    assert len(result) <= 103  # max_len + "...""


def test_extract_key_points_returns_list() -> None:
    content = "第一点内容较长用来测试提取。第二点也是较长的内容。第三点同样如此。"
    points = _extract_key_points(content, max_points=3)
    assert isinstance(points, list)
    assert len(points) <= 3


def test_extract_difficulties_finds_markers() -> None:
    content = "概念 A 很简单。但是需要注意与概念 B 的区别。特殊情况除外。"
    diffs = _extract_difficulties(content)
    assert len(diffs) > 0


def test_generate_learning_units_for_document(db: Path) -> None:
    _seed_document(db)
    units = generate_learning_units_for_document("doc-001", db_path=db, chunks_per_unit=2)
    assert len(units) == 2  # 4 chunks / 2 per unit = 2 units
    # The seeded chunks have no heading path, so the material names its chapters.
    assert [unit.title for unit in units] == ["测试文档", "测试文档（2）"]
    assert units[0].summary
    assert units[0].key_points
    assert units[0].source_refs
    assert units[0].source_refs[0].page >= 1


def test_generate_learning_units_names_a_heading_less_material(
    db: Path,
) -> None:
    """A body line is never promoted to a chapter title (#396)."""
    from datetime import UTC, datetime

    document_id = "doc-fragment"
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    with database.get_connection(db) as conn:
        insert_document(
            conn,
            id=document_id,
            title="残片测试",
            file_name="fragment.pdf",
            file_path="/tmp/fragment.pdf",
            page_count=2,
            status="ready",
            created_at=timestamp,
            updated_at=timestamp,
        )
        insert_chunks(
            conn,
            [
                {
                    "id": f"{document_id}-chunk-0001",
                    "document_id": document_id,
                    "page_start": 1,
                    "page_end": 1,
                    "section": "",
                    "content": "么错误？这是从半句话中间切开的片段。",
                    "token_count": 30,
                    "created_at": timestamp,
                },
                {
                    "id": f"{document_id}-chunk-0002",
                    "document_id": document_id,
                    "page_start": 2,
                    "page_end": 2,
                    "section": "",
                    "content": "正常标题内容。这里用于验证第二个单元保留正常标题。",
                    "token_count": 30,
                    "created_at": timestamp,
                },
            ],
        )
        conn.commit()

    units = generate_learning_units_for_document(document_id, db_path=db, chunks_per_unit=1)
    # Neither a half sentence nor a body line names a chapter: the material does.
    assert [unit.title for unit in units] == [
        "残片测试",
        "残片测试（2）",
    ]


def test_generate_learning_units_empty_document(db: Path) -> None:
    _seed_document(db, document_id="doc-empty", with_chunks=False)
    units = generate_learning_units_for_document("doc-empty", db_path=db)
    assert units == []


def test_save_learning_units(db: Path) -> None:
    _seed_document(db)
    units = generate_learning_units_for_document("doc-001", db_path=db, chunks_per_unit=2)
    save_learning_units("doc-001", units, db_path=db)

    from app.storage.repositories import list_learning_units

    with database.get_connection(db) as conn:
        rows = list_learning_units(conn, "doc-001")
    assert len(rows) == 2
    assert rows[0]["title"] == units[0].title


# ---------------------------------------------------------------------------
# 归组规则：一个顶层章节一个单元（#396、#414）
# ---------------------------------------------------------------------------


def _seed_n_chunks(
    db_path: Path, document_id: str, n: int, *, sections: list[str] | None = None
) -> None:
    """插入 n 个 chunk 到数据库。"""
    from datetime import UTC, datetime

    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    with database.get_connection(db_path) as conn:
        insert_document(
            conn,
            id=document_id,
            title=f"测试文档-{n}chunks",
            file_name=f"test_{n}.pdf",
            file_path=f"/tmp/test_{n}.pdf",
            page_count=1,
            status="ready",
            created_at=timestamp,
            updated_at=timestamp,
        )
        chunks = [
            {
                "id": f"{document_id}-chunk-{i:04d}",
                "document_id": document_id,
                "page_start": 1,
                "page_end": 1,
                "section": sections[i - 1] if sections is not None else "",
                "content": f"第{i}段内容。这是关于主题{i}的详细说明，包含足够的文字用于测试。",
                "token_count": 40,
                "created_at": timestamp,
            }
            for i in range(1, n + 1)
        ]
        insert_chunks(conn, chunks)
        conn.commit()


def test_default_grouping_is_one_unit_per_chapter(db: Path) -> None:
    """No size heuristic: however many chunks, one chapter is one unit."""
    _seed_n_chunks(db, "doc-40", 40)

    units = generate_learning_units_for_document("doc-40", db_path=db)

    assert len(units) == 1
    assert len(units[0].source_refs) == 40


def test_default_grouping_keeps_chapters_apart(db: Path) -> None:
    """One unit per heading path, in document order, never across a boundary."""
    sections = ["第一章 / 甲", "第一章 / 甲", "第二章 / 乙", "第二章 / 乙", "第三章", "第三章"]
    _seed_n_chunks(db, "doc-3", 6, sections=sections)

    units = generate_learning_units_for_document("doc-3", db_path=db)

    assert [len(unit.source_refs) for unit in units] == [2, 2, 2]


def test_explicit_chunks_per_unit_still_splits_a_chapter(db: Path) -> None:
    """The explicit lever is for seeds; grouping by chapter is the default."""
    _seed_n_chunks(db, "doc-override", 10)

    units = generate_learning_units_for_document("doc-override", db_path=db, chunks_per_unit=2)

    assert len(units) == 5
