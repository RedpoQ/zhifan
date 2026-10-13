"""answer_service 答案判定与未掌握点记录测试。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.services.answer_service import _judge_answer, submit_answer
from app.services.learning_unit_service import (
    generate_learning_units_for_document,
    save_learning_units,
)
from app.services.question_service import (
    generate_questions_for_learning_unit,
    save_questions,
)
from app.storage import database, init_database, insert_chunks, insert_document, insert_question
from app.storage.repositories import list_answer_attempts, list_questions, list_weakness_items


@pytest.fixture()
def db(tmp_path: Path) -> Path:
    db_path = tmp_path / "test.sqlite3"
    init_database(db_path)
    return db_path


def _seed_full(db_path: Path) -> str:
    """Seed document + chunks + learning units + questions, return first question id."""
    from datetime import UTC, datetime

    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    doc_id = "doc-001"
    with database.get_connection(db_path) as conn:
        insert_document(
            conn,
            id=doc_id,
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
                    "id": f"{doc_id}-chunk-0001",
                    "document_id": doc_id,
                    "page_start": 1,
                    "page_end": 1,
                    "section": "",
                    "content": "概念 A 是指某种特定的理论框架。它与概念 B 有重要区别。注意不要混淆两者。",
                    "token_count": 40,
                    "created_at": timestamp,
                },
            ],
        )
        conn.commit()

    units = generate_learning_units_for_document(doc_id, db_path=db_path, chunks_per_unit=1)
    save_learning_units(doc_id, units, db_path=db_path)

    questions = generate_questions_for_learning_unit(units[0].id, db_path=db_path)
    save_questions(questions, db_path=db_path)

    return questions[0].id


def _ensure_second_question(db_path: Path, first_question_id: str) -> list[str]:
    from datetime import UTC, datetime

    with database.get_connection(db_path) as conn:
        first_question = conn.execute(
            "SELECT * FROM questions WHERE id = ?;",
            (first_question_id,),
        ).fetchone()
        question_rows = [row for row in list_questions(conn, first_question["learning_unit_id"]) if row['type'] == 'judgment']
        if len(question_rows) >= 2:
            return [row["id"] for row in question_rows[:2]]

        second_question_id = f"{first_question['learning_unit_id']}-q-extra"
        timestamp = datetime.now(UTC).isoformat(timespec="seconds")
        insert_question(
            conn,
            id=second_question_id,
            learning_unit_id=first_question["learning_unit_id"],
            type="judgment",
            stem="命题：概念 B 与概念 A 是不同的理论框架。请只输入“正确”或“错误”。",
            answer="正确",
            explanation="标准要点：概念 B 与概念 A 有重要区别",
            source_refs_json=first_question["source_refs_json"],
            difficulty=None,
            created_at=timestamp,
        )
        conn.commit()

    return [first_question_id, second_question_id]


def test_judge_answer_correct() -> None:
    judgment = _judge_answer(
        "概念 A 是指某种特定的理论框架",
        "概念 A 是指某种特定的理论框架。它与概念 B 有重要区别。",
    )
    assert judgment.result == "correct"


def test_judge_answer_partial() -> None:
    judgment = _judge_answer(
        "概念 A 是一种理论",
        "概念 A 是指某种特定的理论框架。它与概念 B 有重要区别。注意不要混淆两者。",
    )
    assert judgment.result in ("partial", "wrong")


def test_judge_answer_wrong() -> None:
    judgment = _judge_answer(
        "完全无关的答案",
        "概念 A 是指某种特定的理论框架。它与概念 B 有重要区别。",
    )
    assert judgment.result == "wrong"
    assert judgment.missing_points


def test_judge_answer_empty() -> None:
    judgment = _judge_answer("", "标准答案")
    assert judgment.result == "unknown"


def test_submit_answer_correct(db: Path) -> None:
    q_id = _seed_full(db)
    # 获取标准答案
    with database.get_connection(db) as conn:
        from app.storage.repositories import get_question
        q = get_question(conn, q_id)

    result = submit_answer(q_id, q["answer"], db_path=db)
    assert result is not None
    assert result.result == "correct"
    assert result.weakness_item_id is None


def test_submit_answer_wrong_creates_weakness(db: Path) -> None:
    q_id = _seed_full(db)
    result = submit_answer(q_id, "完全不相关的回答", db_path=db)
    assert result is not None
    assert result.result == "wrong"
    assert result.weakness_item_id is not None

    # 验证 weakness item 已写入
    from app.storage.repositories import get_weakness_item
    with database.get_connection(db) as conn:
        wi = get_weakness_item(conn, result.weakness_item_id)
    assert wi is not None
    assert wi["question_id"] == q_id
    assert wi["review_status"] == "pending"


def test_submit_answer_repeated_wrong_reuses_existing_weakness(db: Path) -> None:
    q_id = _seed_full(db)

    first = submit_answer(q_id, "第一次错误回答", db_path=db)
    second = submit_answer(q_id, "第二次错误回答", db_path=db)

    assert first is not None
    assert second is not None
    assert first.result == "wrong"
    assert second.result == "wrong"
    assert first.weakness_item_id is not None
    assert second.weakness_item_id == first.weakness_item_id

    with database.get_connection(db) as conn:
        attempts = list_answer_attempts(conn, q_id)
        weakness_items = list_weakness_items(conn, "doc-001")

    assert len(attempts) == 2
    assert len(weakness_items) == 1
    assert weakness_items[0]["attempt_id"] == second.attempt_id


def test_submit_answer_wrong_for_different_questions_creates_multiple_weakness_items(db: Path) -> None:
    q_id = _seed_full(db)
    question_ids = _ensure_second_question(db, q_id)

    submit_answer(question_ids[0], "第一个问题错误回答", db_path=db)
    submit_answer(question_ids[1], "第二个问题错误回答", db_path=db)

    with database.get_connection(db) as conn:
        weakness_items = list_weakness_items(conn, "doc-001")

    assert len(weakness_items) == 2
    assert {item["question_id"] for item in weakness_items} == set(question_ids)


def test_submit_answer_nonexistent(db: Path) -> None:
    result = submit_answer("nonexistent", "答案", db_path=db)
    assert result is None
