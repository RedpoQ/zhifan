"""ReviewTask detail reads are pure reads: no writes, no implicit database creation.

Covers ``GET /api/review-tasks/{id}`` and
``GET /api/review-tasks/{id}/validation-question``. Both must keep their
existing success/error semantics while never writing business state, never
creating a missing SQLite file, and closing every connection they open.
"""
from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import review_task_service, review_validation_service
from app.services.review_task_service import (
    complete_review_task_action,
    get_or_create_review_task,
    start_review_task,
)
from app.storage import (
    database,
    init_database,
    insert_answer_attempt,
    insert_document,
    insert_learning_unit,
    insert_question,
    insert_weakness_item,
)

client = TestClient(app)

TASK_FIELDS = {
    "id",
    "weaknessItemId",
    "documentId",
    "learningUnitId",
    "learningUnitTitle",
    "questionId",
    "questionStem",
    "sourceAttemptId",
    "actionType",
    "status",
    "concept",
    "missingPoint",
    "errorReason",
    "sourceRefs",
    "createdAt",
    "startedAt",
    "actionCompletedAt",
    "validationAttemptId",
    "validationCount",
    "validationResult",
    "validatedAt",
    "validationFeedback",
}

QUESTION_FIELDS = {
    "reviewTaskId",
    "questionId",
    "learningUnitId",
    "type",
    "interactionMode",
    "stem",
    "options",
    "difficulty",
}


@pytest.fixture(autouse=True)
def _api_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data_dir = tmp_path / "api-data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    init_database(db_path)
    return db_path


def _seed_task(*, suffix: str = "detail", status: str = "pending") -> str:
    """Persist one executable task and advance it to ``status`` via the public API."""
    db_path = database.get_default_database_path()
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    document_id = f"doc-{suffix}"
    learning_unit_id = f"lu-{suffix}"
    question_id = f"question-{suffix}"
    attempt_id = f"attempt-{suffix}"
    weakness_id = f"weakness-{suffix}"

    with database.get_connection(db_path) as conn:
        insert_document(
            conn,
            id=document_id,
            title="只读资料",
            file_name="readonly.md",
            file_path="/tmp/readonly.md",
            page_count=1,
            status="ready",
            created_at=timestamp,
            updated_at=timestamp,
        )
        insert_learning_unit(
            conn,
            id=learning_unit_id,
            document_id=document_id,
            title="只读单元 · 核心概念",
            summary="摘要",
            key_points_json='["关键点"]',
            difficulties_json='[]',
            source_refs_json='[{"page": 1, "excerpt": "原文依据", "chunkId": "chunk-1"}]',
            status="active",
            created_at=timestamp,
            updated_at=timestamp,
        )
        insert_question(
            conn,
            id=question_id,
            learning_unit_id=learning_unit_id,
            type="judgment",
            interaction_mode="text",
            stem="命题：核心概念需要结合适用条件理解。请只输入“正确”或“错误”。",
            answer="正确",
            explanation="解释",
            options_json="[]",
            source_refs_json='[{"page": 1, "excerpt": "原文依据", "chunkId": "chunk-1"}]',
            difficulty="basic",
            created_at=timestamp,
        )
        insert_answer_attempt(
            conn,
            id=attempt_id,
            question_id=question_id,
            user_answer="错误",
            result="wrong",
            missing_points_json='["缺少定义"]',
            error_reason="没有说明定义。",
            source_refs_json="[]",
            created_at=timestamp,
        )
        insert_weakness_item(
            conn,
            id=weakness_id,
            document_id=document_id,
            learning_unit_id=learning_unit_id,
            question_id=question_id,
            attempt_id=attempt_id,
            concept="核心概念",
            missing_point="缺少定义",
            error_reason="没有说明定义。",
            source_refs_json='[{"page": 1, "excerpt": "原文依据", "chunkId": "chunk-1"}]',
            review_status="pending",
            created_at=timestamp,
            updated_at=timestamp,
        )
        conn.commit()

    task = get_or_create_review_task(weakness_id, db_path=db_path)
    assert task is not None
    if status in {"in_progress", "awaiting_validation"}:
        assert start_review_task(task.id, db_path=db_path) is not None
    if status == "awaiting_validation":
        assert complete_review_task_action(task.id, db_path=db_path) is not None
    return task.id


def _unreadable_database_response(path: str) -> tuple[int, bool]:
    """Delete the database after startup and read ``path`` through the app."""
    db_path = database.get_default_database_path()
    with TestClient(app, raise_server_exceptions=False) as tolerant:
        # Startup initialises (and reconciles) storage; simulate the file vanishing.
        db_path.unlink()
        response = tolerant.get(path)
    return response.status_code, db_path.exists()


# ---------------------------------------------------------------------------
# Missing database: reads must fail instead of creating storage
# ---------------------------------------------------------------------------


def test_task_detail_does_not_create_a_missing_database() -> None:
    task_id = _seed_task()

    status_code, still_exists = _unreadable_database_response(f"/api/review-tasks/{task_id}")

    assert status_code >= 500
    assert still_exists is False


def test_validation_question_does_not_create_a_missing_database() -> None:
    task_id = _seed_task(suffix="missing-question", status="awaiting_validation")

    status_code, still_exists = _unreadable_database_response(
        f"/api/review-tasks/{task_id}/validation-question"
    )

    assert status_code >= 500
    assert still_exists is False


def test_service_reads_refuse_a_missing_database(tmp_path: Path) -> None:
    # The parent directory exists: only a read-only connection refuses here. A
    # write connection would silently create the file instead.
    parent = tmp_path / "data" / "index"
    parent.mkdir(parents=True)
    missing = parent / "never-created.sqlite3"

    with pytest.raises(sqlite3.OperationalError):
        review_task_service.get_review_task_by_id("review-task-x", db_path=missing)
    assert not missing.exists()

    with pytest.raises(sqlite3.OperationalError):
        review_validation_service.get_review_validation_question(
            "review-task-x", db_path=missing
        )
    assert not missing.exists()


# ---------------------------------------------------------------------------
# Existing error semantics are preserved
# ---------------------------------------------------------------------------


def test_task_detail_not_found_keeps_its_error_contract() -> None:
    _seed_task()
    db_path = database.get_default_database_path()
    before = db_path.read_bytes()

    response = client.get("/api/review-tasks/missing")

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "REVIEW_TASK_NOT_FOUND"
    assert db_path.read_bytes() == before


def test_validation_question_not_found_keeps_its_error_contract() -> None:
    _seed_task(status="awaiting_validation")

    response = client.get("/api/review-tasks/missing/validation-question")

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "REVIEW_TASK_NOT_FOUND"


def test_validation_question_rejects_a_task_that_is_not_awaiting_validation() -> None:
    task_id = _seed_task(suffix="still-pending")

    response = client.get(f"/api/review-tasks/{task_id}/validation-question")

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "INVALID_REVIEW_TASK_VALIDATION_STATE"
    assert response.json()["detail"]["currentStatus"] == "pending"


def test_detail_reads_report_a_superseded_revision_without_writing() -> None:
    task_id = _seed_task(suffix="superseded")
    db_path = database.get_default_database_path()
    with database.get_connection(db_path) as conn, conn:
        conn.execute("UPDATE documents SET current_content_revision_id = 'later' WHERE id = 'doc-superseded'")
    before = db_path.read_bytes()

    response = client.get(f"/api/review-tasks/{task_id}")

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "CONTENT_REVISION_SUPERSEDED"
    assert db_path.read_bytes() == before


# ---------------------------------------------------------------------------
# Success path: stable payload, repeatable, zero writes
# ---------------------------------------------------------------------------


def test_task_detail_is_a_pure_read_and_repeatable() -> None:
    task_id = _seed_task()
    db_path = database.get_default_database_path()
    before = db_path.read_bytes()

    first = client.get(f"/api/review-tasks/{task_id}")
    second = client.get(f"/api/review-tasks/{task_id}")

    assert first.status_code == 200 and second.status_code == 200
    assert first.json() == second.json()
    assert set(first.json()) == TASK_FIELDS
    task = first.json()
    assert task["id"] == task_id
    assert task["status"] == "pending"
    assert task["actionType"] == "review_learning_unit"
    assert task["sourceAttemptId"] == "attempt-detail"
    assert task["validationFeedback"] is None
    assert set(task["sourceRefs"][0]) == {"page", "excerpt", "chunkId"}
    assert db_path.read_bytes() == before


def test_validation_question_is_a_pure_read_and_repeatable() -> None:
    task_id = _seed_task(suffix="readable-question", status="awaiting_validation")
    db_path = database.get_default_database_path()
    before = db_path.read_bytes()

    first = client.get(f"/api/review-tasks/{task_id}/validation-question")
    second = client.get(f"/api/review-tasks/{task_id}/validation-question")

    assert first.status_code == 200 and second.status_code == 200
    assert first.json() == second.json()
    assert set(first.json()) == QUESTION_FIELDS
    body = first.json()
    assert body["reviewTaskId"] == task_id
    assert body["questionId"] == "question-readable-question"
    assert body["interactionMode"] == "text"
    assert body["options"] == []
    assert "explanation" not in body and "answer" not in body
    assert db_path.read_bytes() == before


def test_detail_reads_do_not_change_any_business_row() -> None:
    task_id = _seed_task(suffix="no-writes", status="awaiting_validation")
    db_path = database.get_default_database_path()

    def snapshot() -> dict[str, list[dict[str, object]]]:
        tables = ("documents", "learning_units", "questions", "answer_attempts",
                  "weakness_items", "review_tasks", "review_validation_attempts")
        with database.get_connection(db_path) as conn:
            return {table: [dict(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY rowid")]
                    for table in tables}

    before = snapshot()
    assert client.get(f"/api/review-tasks/{task_id}").status_code == 200
    assert client.get(f"/api/review-tasks/{task_id}/validation-question").status_code == 200
    assert snapshot() == before


# ---------------------------------------------------------------------------
# Connections are closed
# ---------------------------------------------------------------------------


def test_detail_reads_close_every_connection_they_open(monkeypatch: pytest.MonkeyPatch) -> None:
    task_id = _seed_task(suffix="closed", status="awaiting_validation")
    opened: list[sqlite3.Connection] = []

    def track(real):
        def wrapper(*args, **kwargs):
            connection = real(*args, **kwargs)
            opened.append(connection)
            return connection

        return wrapper

    monkeypatch.setattr(
        review_task_service, "get_readonly_connection",
        track(review_task_service.get_readonly_connection),
    )
    monkeypatch.setattr(
        review_validation_service, "get_readonly_connection",
        track(review_validation_service.get_readonly_connection),
    )

    assert client.get(f"/api/review-tasks/{task_id}").status_code == 200
    assert client.get(f"/api/review-tasks/{task_id}/validation-question").status_code == 200

    assert len(opened) == 2
    for connection in opened:
        with pytest.raises(sqlite3.ProgrammingError):
            connection.execute("SELECT 1")
