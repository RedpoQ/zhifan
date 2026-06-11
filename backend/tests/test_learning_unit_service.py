"""learning_unit_service 规则法生成测试。"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.services.learning_unit_service import (
    _extract_difficulties,
    _extract_key_points,
    _extract_summary,
    _extract_title,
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


def test_extract_title_from_first_line() -> None:
    assert _extract_title("第一章 介绍\n这是正文内容") == "第一章 介绍"


def test_extract_title_truncates_long_line() -> None:
    long = "这是一段非常非常长的标题文字用来测试截断逻辑是否正确工作"
    result = _extract_title(long)
    assert len(result) <= 63  # 60 + "..."
    assert result.endswith("...") or len(long) <= 60


def test_extract_title_empty() -> None:
    assert _extract_title("") == "学习单元"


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
    assert "学习单元" in units[0].title
    assert units[0].summary
    assert units[0].key_points
    assert units[0].source_refs
    assert units[0].source_refs[0].page >= 1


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
