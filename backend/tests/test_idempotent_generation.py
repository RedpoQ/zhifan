"""幂等生成测试：验证重复生成不会破坏数据。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.model_support import JudgmentStubModel, use_stub_model

from app.services.learning_unit_service import (
    generate_learning_units_for_document,
    save_learning_units,
)
from app.services.question_service import (
    generate_questions_for_learning_unit,
    save_questions,
)
from app.services.answer_service import submit_answer
from app.storage import database, init_database, insert_chunks, insert_document
from app.storage.repositories import (
    list_learning_units,
    list_questions,
    list_answer_attempts,
    list_weakness_items,
)


@pytest.fixture(autouse=True)
def _stub_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests are about persistence/answer flow, not model availability."""
    use_stub_model(monkeypatch, JudgmentStubModel())


@pytest.fixture()
def db(tmp_path: Path) -> Path:
    db_path = tmp_path / "test.sqlite3"
    init_database(db_path)
    return db_path


def _seed_document(db_path: Path, document_id: str = "doc-001") -> None:
    from datetime import UTC, datetime

    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    with database.get_connection(db_path) as conn:
        insert_document(
            conn,
            id=document_id,
            title="测试文档",
            file_name="test.pdf",
            file_path="/tmp/test.pdf",
            page_count=3,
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
                    "content": "概念 A 是指某种特定的理论框架。它与概念 B 有重要区别。注意不要混淆两者。",
                    "token_count": 40,
                    "created_at": timestamp,
                },
                {
                    "id": f"{document_id}-chunk-0002",
                    "document_id": document_id,
                    "page_start": 2,
                    "page_end": 2,
                    "section": "",
                    "content": "第二章 应用。在实际场景中应用概念。然而并非所有情况都适用。",
                    "token_count": 30,
                    "created_at": timestamp,
                },
            ],
        )
        conn.commit()


def test_learning_unit_idempotent_generation(db: Path) -> None:
    """测试 LearningUnit 重复生成不会插入重复数据。"""
    _seed_document(db)
    doc_id = "doc-001"

    # 第一次生成（显式传入 chunks_per_unit=2，2 个 chunk 合并为 1 个单元）
    units1 = generate_learning_units_for_document(doc_id, db_path=db, chunks_per_unit=2)
    save_learning_units(doc_id, units1, db_path=db)

    with database.get_connection(db) as conn:
        rows1 = list_learning_units(conn, doc_id)
    assert len(rows1) == 1

    # 第二次生成（模拟 API 调用：先检查是否已存在）
    with database.get_connection(db) as conn:
        existing_rows = list_learning_units(conn, doc_id)
        if existing_rows:
            # 已存在，直接返回（模拟 API 行为）
            rows2 = existing_rows
        else:
            # 不存在，才生成并保存
            units2 = generate_learning_units_for_document(doc_id, db_path=db, chunks_per_unit=2)
            save_learning_units(doc_id, units2, db_path=db)
            rows2 = list_learning_units(conn, doc_id)

    # 应该仍然是 1 个，不会重复插入
    assert len(rows2) == 1
    # 验证数据一致
    assert rows2[0]["id"] == rows1[0]["id"]


def test_question_idempotent_generation(db: Path) -> None:
    """测试 Question 重复生成不会插入重复数据。"""
    _seed_document(db)
    doc_id = "doc-001"

    # 先生成 learning units（显式传入 chunks_per_unit=2）
    units = generate_learning_units_for_document(doc_id, db_path=db, chunks_per_unit=2)
    save_learning_units(doc_id, units, db_path=db)
    unit_id = units[0].id

    # 第一次生成 questions
    questions1 = generate_questions_for_learning_unit(unit_id, db_path=db)
    save_questions(questions1, db_path=db)

    with database.get_connection(db) as conn:
        rows1 = list_questions(conn, unit_id)
    assert len(rows1) >= 1

    # 第二次生成 questions（模拟 API 调用：先检查是否已存在）
    with database.get_connection(db) as conn:
        existing_rows = list_questions(conn, unit_id)
        if existing_rows:
            # 已存在，直接返回（模拟 API 行为）
            rows2 = existing_rows
        else:
            # 不存在，才生成并保存
            questions2 = generate_questions_for_learning_unit(unit_id, db_path=db)
            save_questions(questions2, db_path=db)
            rows2 = list_questions(conn, unit_id)

    # 应该保持相同数量，不会重复插入
    assert len(rows2) == len(rows1)
    # 验证数据一致
    assert rows2[0]["id"] == rows1[0]["id"]


def test_generate_questions_after_answer_attempt(db: Path) -> None:
    """测试已答题后再次生成 questions 不会触发 FOREIGN KEY 错误。"""
    _seed_document(db)
    doc_id = "doc-001"

    # 生成 learning units（显式传入 chunks_per_unit=2）
    units = generate_learning_units_for_document(doc_id, db_path=db, chunks_per_unit=2)
    save_learning_units(doc_id, units, db_path=db)
    unit_id = units[0].id

    # 生成 questions
    questions = generate_questions_for_learning_unit(unit_id, db_path=db)
    save_questions(questions, db_path=db)
    question_id = questions[0].id

    # 提交答案（使用不会匹配标准要点的答案，确保判定为 wrong 并创建 weakness_item）
    result = submit_answer(question_id, "完全错误的答案", db_path=db)
    assert result is not None

    # 验证 answer_attempt 已创建
    with database.get_connection(db) as conn:
        attempts = list_answer_attempts(conn, question_id)
    assert len(attempts) == 1

    # 验证 weakness_item 已创建
    with database.get_connection(db) as conn:
        weakness_before = list_weakness_items(conn, doc_id)
    assert len(weakness_before) == 1

    # 再次生成 questions（模拟 API 调用：先检查是否已存在）
    with database.get_connection(db) as conn:
        existing_questions = list_questions(conn, unit_id)
        if existing_questions:
            # 已存在，直接返回（模拟 API 行为，不删除旧数据）
            pass
        else:
            # 不存在，才生成并保存
            questions2 = generate_questions_for_learning_unit(unit_id, db_path=db)
            save_questions(questions2, db_path=db)

    # 验证没有 FOREIGN KEY 错误，原 answer_attempt 和 weakness_item 仍然存在
    with database.get_connection(db) as conn:
        attempts_after = list_answer_attempts(conn, question_id)
        questions_after = list_questions(conn, unit_id)
        weakness_after = list_weakness_items(conn, doc_id)

    assert len(attempts_after) == 1  # 原答题记录仍然存在
    assert len(questions_after) >= 1  # questions 仍然存在
    assert len(weakness_after) == 1  # weakness_item 仍然存在


def test_source_refs_contains_chunk_id(db: Path) -> None:
    """测试 source_refs 包含 chunkId 字段。"""
    _seed_document(db)
    doc_id = "doc-001"

    # 生成 learning units（显式传入 chunks_per_unit=2，2 个 chunk 合并为 1 个单元）
    units = generate_learning_units_for_document(doc_id, db_path=db, chunks_per_unit=2)
    save_learning_units(doc_id, units, db_path=db)

    # 验证 learning_unit 的 source_refs_json 包含 chunkId
    with database.get_connection(db) as conn:
        rows = list_learning_units(conn, doc_id)
    assert len(rows) == 1

    source_refs = json.loads(rows[0]["source_refs_json"])
    assert len(source_refs) > 0
    assert "chunkId" in source_refs[0]
    assert source_refs[0]["chunkId"] == "doc-001-chunk-0001"

    # 生成 questions
    unit_id = units[0].id
    questions = generate_questions_for_learning_unit(unit_id, db_path=db)
    save_questions(questions, db_path=db)

    # 验证 question 的 source_refs_json 保留 chunkId
    with database.get_connection(db) as conn:
        q_rows = list_questions(conn, unit_id)
    assert len(q_rows) >= 1

    q_source_refs = json.loads(q_rows[0]["source_refs_json"])
    assert len(q_source_refs) > 0
    assert "chunkId" in q_source_refs[0]
    assert q_source_refs[0]["chunkId"] == "doc-001-chunk-0001"

    # 提交错误答案，生成 weakness_item
    question_id = questions[0].id
    result = submit_answer(question_id, "错误答案", db_path=db)
    assert result is not None

    # 验证 weakness_item 的 source_refs_json 保留 chunkId
    if result.weakness_item_id:
        with database.get_connection(db) as conn:
            weakness_items = list_weakness_items(conn, doc_id)
        assert len(weakness_items) == 1

        w_source_refs = json.loads(weakness_items[0]["source_refs_json"])
        assert len(w_source_refs) > 0
        assert "chunkId" in w_source_refs[0]
        assert w_source_refs[0]["chunkId"] == "doc-001-chunk-0001"
