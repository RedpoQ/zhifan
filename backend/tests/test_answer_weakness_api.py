"""Answer & Weakness Items API 测试。"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.model_support import JudgmentStubModel, use_stub_model
from fastapi.testclient import TestClient

from app.main import app
from app.services.learning_unit_service import (
    generate_learning_units_for_document,
    save_learning_units,
)
from app.services.question_service import (
    generate_questions_for_learning_unit,
    save_questions,
)
from app.storage import database, init_database, insert_chunks, insert_document, insert_question
from app.storage.repositories import list_questions

@pytest.fixture(autouse=True)
def _stub_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests are about persistence/answer flow, not model availability."""
    use_stub_model(monkeypatch, JudgmentStubModel())


client = TestClient(app)


@pytest.fixture(autouse=True)
def _patch_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    from app.storage import init_database as init_db

    db_path.parent.mkdir(parents=True, exist_ok=True)
    init_db(db_path)


def _seed_full(document_id: str = "doc-001") -> tuple[str, str]:
    """Seed full chain, return (learning_unit_id, question_id)."""
    from datetime import UTC, datetime

    db_path = database.get_default_database_path()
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
            ],
        )
        conn.commit()

    units = generate_learning_units_for_document(document_id, db_path=db_path, chunks_per_unit=1)
    save_learning_units(document_id, units, db_path=db_path)
    unit_id = units[0].id

    questions = generate_questions_for_learning_unit(unit_id, db_path=db_path)
    save_questions(questions, db_path=db_path)
    question_id = questions[0].id

    return unit_id, question_id


def _ensure_second_question(document_id: str, first_question_id: str) -> list[str]:
    from datetime import UTC, datetime

    db_path = database.get_default_database_path()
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


def test_answer_correct() -> None:
    _, q_id = _seed_full("doc-ans-correct")
    # 获取标准答案
    db_path = database.get_default_database_path()
    with database.get_connection(db_path) as conn:
        from app.storage.repositories import get_question
        q = get_question(conn, q_id)

    response = client.post(
        f"/api/questions/{q_id}/answer",
        json={"answer": q["answer"]},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["result"] == "correct"
    assert body["weaknessItemId"] is None


def test_answer_wrong_creates_weakness() -> None:
    _, q_id = _seed_full("doc-ans-wrong")
    response = client.post(
        f"/api/questions/{q_id}/answer",
        json={"answer": "完全无关的回答"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["result"] == "wrong"
    assert body["weaknessItemId"] is not None
    assert body["missingPoints"]


def test_answer_empty_is_rejected() -> None:
    _, q_id = _seed_full("doc-ans-empty")
    response = client.post(
        f"/api/questions/{q_id}/answer",
        json={"answer": ""},
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "INVALID_OBSERVATION_SUBMISSION"


def test_answer_nonexistent_question() -> None:
    response = client.post(
        "/api/questions/nonexistent/answer",
        json={"answer": "答案"},
    )
    assert response.status_code == 404


def test_weakness_items_empty() -> None:
    _seed_full("doc-wi-empty")
    response = client.get("/api/documents/doc-wi-empty/weakness-items")
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 0
    assert body["items"] == []


def test_weakness_items_after_wrong_answer() -> None:
    _, q_id = _seed_full("doc-wi-wrong")
    client.post(f"/api/questions/{q_id}/answer", json={"answer": "无关回答"})

    response = client.get("/api/documents/doc-wi-wrong/weakness-items")
    assert response.status_code == 200
    body = response.json()
    assert body["total"] >= 1
    item = body["items"][0]
    assert item["questionId"] == q_id
    assert item["reviewStatus"] == "pending"
    assert item["concept"]
    assert item["errorReason"]


def test_repeated_wrong_answer_does_not_increase_weakness_total() -> None:
    _, q_id = _seed_full("doc-wi-dedupe")

    first = client.post(f"/api/questions/{q_id}/answer", json={"answer": "第一次错误"})
    second = client.post(f"/api/questions/{q_id}/answer", json={"answer": "第二次错误"})

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["weaknessItemId"] == first.json()["weaknessItemId"]

    response = client.get("/api/documents/doc-wi-dedupe/weakness-items")
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert len(body["items"]) == 1
    assert body["items"][0]["questionId"] == q_id
    assert body["items"][0]["attemptId"] == second.json()["attemptId"]


def test_wrong_answers_for_different_questions_still_create_distinct_weakness_items() -> None:
    _, q_id = _seed_full("doc-wi-multi")
    question_ids = _ensure_second_question("doc-wi-multi", q_id)

    first = client.post(f"/api/questions/{question_ids[0]}/answer", json={"answer": "问题一错误"})
    second = client.post(f"/api/questions/{question_ids[1]}/answer", json={"answer": "问题二错误"})

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["weaknessItemId"] != second.json()["weaknessItemId"]

    response = client.get("/api/documents/doc-wi-multi/weakness-items")
    body = response.json()
    assert body["total"] == 2
    assert {item["questionId"] for item in body["items"]} == set(question_ids)


def test_weakness_item_detail() -> None:
    _, q_id = _seed_full("doc-wi-detail")
    ans_response = client.post(
        f"/api/questions/{q_id}/answer",
        json={"answer": "无关回答"},
    )
    wi_id = ans_response.json()["weaknessItemId"]

    response = client.get(f"/api/weakness-items/{wi_id}")
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == wi_id
    assert body["questionId"] == q_id


def test_weakness_item_not_found() -> None:
    response = client.get("/api/weakness-items/nonexistent")
    assert response.status_code == 404
