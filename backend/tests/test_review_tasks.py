from __future__ import annotations

from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.review_task_service import (
    ReopenDecision,
    ReviewTaskTransitionError,
    complete_review_task_action,
    get_or_create_review_task,
    get_review_task_by_id,
    list_review_tasks_for_document,
    reconcile_decision,
    start_review_task,
    sync_review_task_evidence_in_connection,
)
from app.storage import (
    database,
    get_connection,
    init_database,
    insert_answer_attempt,
    insert_document,
    insert_learning_unit,
    insert_question,
    insert_weakness_item,
)

client = TestClient(app)


@pytest.fixture()
def db(tmp_path: Path) -> Path:
    db_path = tmp_path / "review.sqlite3"
    init_database(db_path)
    return db_path


@pytest.fixture(autouse=True)
def _patch_api_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = tmp_path / "api-data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    init_database(db_path)


def _seed_chain(db_path: Path, *, suffix: str = "1") -> tuple[str, str]:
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
            title="测试资料",
            file_name="test.pdf",
            file_path="/tmp/test.pdf",
            page_count=1,
            status="ready",
            created_at=timestamp,
            updated_at=timestamp,
        )
        insert_learning_unit(
            conn,
            id=learning_unit_id,
            document_id=document_id,
            title="学习单元 01 · 核心概念",
            summary="核心概念的摘要。",
            key_points_json='["关键点"]',
            difficulties_json='["易混淆点"]',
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
            stem="命题：核心概念需要结合适用条件理解。请只输入“正确”或“错误”。",
            answer="正确",
            explanation="解释",
            source_refs_json='[{"page": 1, "excerpt": "原文依据", "chunkId": "chunk-1"}]',
            difficulty=None,
            created_at=timestamp,
        )
        insert_answer_attempt(
            conn,
            id=attempt_id,
            question_id=question_id,
            user_answer="错误答案",
            result="wrong",
            missing_points_json='["缺少定义"]',
            error_reason="没有说明核心定义。",
            source_refs_json='[{"page": 1, "excerpt": "原文依据", "chunkId": "chunk-1"}]',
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
            error_reason="没有说明核心定义。",
            source_refs_json='[{"page": 1, "excerpt": "原文依据", "chunkId": "chunk-1"}]',
            review_status="pending",
            created_at=timestamp,
            updated_at=timestamp,
        )
        conn.commit()

    return document_id, weakness_id


def test_get_or_create_is_unique_and_traceable(db: Path) -> None:
    document_id, weakness_id = _seed_chain(db)

    first = get_or_create_review_task(weakness_id, db_path=db)
    second = get_or_create_review_task(weakness_id, db_path=db)

    assert first is not None
    assert second is not None
    assert second.id == first.id
    assert first.document_id == document_id
    assert first.learning_unit_id == "lu-1"
    assert first.question_id == "question-1"
    assert first.source_attempt_id == "attempt-1"
    assert first.action_type == "review_learning_unit"
    assert first.status == "pending"
    assert first.source_refs[0]["chunkId"] == "chunk-1"


def test_list_backfills_existing_weakness_once_and_detail_reads_it(db: Path) -> None:
    document_id, _ = _seed_chain(db)

    first = list_review_tasks_for_document(document_id, db_path=db)
    second = list_review_tasks_for_document(document_id, db_path=db)

    assert len(first) == 1
    assert len(second) == 1
    assert first[0].id == second[0].id
    detail = get_review_task_by_id(first[0].id, db_path=db)
    assert detail is not None
    assert detail.learning_unit_title.endswith("核心概念")
    assert detail.question_stem == "命题：核心概念需要结合适用条件理解。请只输入“正确”或“错误”。"


def test_list_places_awaiting_validation_before_validated(db: Path) -> None:
    document_id, first_weakness_id = _seed_chain(db)
    first_task = get_or_create_review_task(first_weakness_id, db_path=db)
    assert first_task is not None

    with database.get_connection(db) as conn:
        insert_question(
            conn,
            id="question-awaiting",
            learning_unit_id="lu-1",
            type="concept_recall",
            stem="什么是待验证概念？",
            answer="标准答案",
            explanation="解释",
            source_refs_json="[]",
            difficulty=None,
            created_at="2026-07-21T09:00:00+00:00",
        )
        insert_answer_attempt(
            conn,
            id="attempt-awaiting",
            question_id="question-awaiting",
            user_answer="错误答案",
            result="wrong",
            missing_points_json='["缺少定义"]',
            error_reason="没有说明定义",
            source_refs_json="[]",
            created_at="2026-07-21T09:00:00+00:00",
        )
        insert_weakness_item(
            conn,
            id="weakness-awaiting",
            document_id=document_id,
            learning_unit_id="lu-1",
            question_id="question-awaiting",
            attempt_id="attempt-awaiting",
            concept="待验证概念",
            missing_point="缺少定义",
            error_reason="没有说明定义",
            source_refs_json="[]",
            review_status="awaiting_validation",
            created_at="2026-07-21T09:00:00+00:00",
            updated_at="2026-07-21T09:00:00+00:00",
        )
        conn.commit()

    awaiting_task = get_or_create_review_task("weakness-awaiting", db_path=db)
    assert awaiting_task is not None
    with database.get_connection(db) as conn:
        conn.execute(
            """
            UPDATE review_tasks
            SET status = 'validated', created_at = '2026-07-21T10:00:00+00:00'
            WHERE id = ?;
            """,
            (first_task.id,),
        )
        conn.execute(
            """
            UPDATE review_tasks
            SET status = 'awaiting_validation', created_at = '2026-07-21T09:00:00+00:00'
            WHERE id = ?;
            """,
            (awaiting_task.id,),
        )
        conn.commit()

    listed = list_review_tasks_for_document(document_id, db_path=db)
    assert [item.id for item in listed] == [awaiting_task.id, first_task.id]


def test_state_machine_and_idempotent_repeats(db: Path) -> None:
    _, weakness_id = _seed_chain(db)
    task = get_or_create_review_task(weakness_id, db_path=db)
    assert task is not None

    started = start_review_task(task.id, db_path=db)
    started_again = start_review_task(task.id, db_path=db)
    assert started is not None
    assert started_again is not None
    assert started.status == "in_progress"
    assert started.started_at is not None
    assert started_again.started_at == started.started_at

    completed = complete_review_task_action(task.id, db_path=db)
    completed_again = complete_review_task_action(task.id, db_path=db)
    assert completed is not None
    assert completed_again is not None
    assert completed.status == "awaiting_validation"
    assert completed.action_completed_at is not None
    assert completed_again.action_completed_at == completed.action_completed_at

    persisted = get_review_task_by_id(task.id, db_path=db)
    assert persisted is not None
    assert persisted.status == "awaiting_validation"


def test_cannot_complete_before_start_or_restart_completed_task(db: Path) -> None:
    _, weakness_id = _seed_chain(db)
    task = get_or_create_review_task(weakness_id, db_path=db)
    assert task is not None

    with pytest.raises(ReviewTaskTransitionError):
        complete_review_task_action(task.id, db_path=db)

    start_review_task(task.id, db_path=db)
    complete_review_task_action(task.id, db_path=db)

    with pytest.raises(ReviewTaskTransitionError):
        start_review_task(task.id, db_path=db)


def test_cannot_complete_a_task_after_validation(db: Path) -> None:
    _, weakness_id = _seed_chain(db, suffix="validated-complete")
    task = get_or_create_review_task(weakness_id, db_path=db)
    assert task is not None

    with database.get_connection(db) as conn:
        conn.execute(
            "UPDATE review_tasks SET status = 'validated' WHERE id = ?;",
            (task.id,),
        )
        conn.commit()

    with pytest.raises(ReviewTaskTransitionError) as exc_info:
        complete_review_task_action(task.id, db_path=db)

    assert exc_info.value.current_status == "validated"
    assert exc_info.value.action == "complete"


def test_missing_objects_return_none(db: Path) -> None:
    assert get_or_create_review_task("missing", db_path=db) is None
    assert get_review_task_by_id("missing", db_path=db) is None
    assert start_review_task("missing", db_path=db) is None
    assert complete_review_task_action("missing", db_path=db) is None


def test_review_task_api_full_flow_without_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ZHIFAN_LLM_API_KEY", raising=False)
    document_id, _ = _seed_chain(database.get_default_database_path(), suffix="api")

    list_response = client.get(f"/api/documents/{document_id}/review-tasks")
    assert list_response.status_code == 200
    assert list_response.json()["total"] == 1
    task = list_response.json()["tasks"][0]
    assert task["status"] == "pending"
    assert task["learningUnitId"] == "lu-api"
    assert task["sourceAttemptId"] == "attempt-api"

    detail_response = client.get(f"/api/review-tasks/{task['id']}")
    assert detail_response.status_code == 200
    assert detail_response.json()["id"] == task["id"]

    invalid_complete = client.post(f"/api/review-tasks/{task['id']}/complete")
    assert invalid_complete.status_code == 409
    assert invalid_complete.json()["detail"]["code"] == "INVALID_REVIEW_TASK_TRANSITION"

    started = client.post(f"/api/review-tasks/{task['id']}/start")
    assert started.status_code == 200
    assert started.json()["status"] == "in_progress"
    assert client.post(f"/api/review-tasks/{task['id']}/start").status_code == 200

    refreshed = client.get(f"/api/documents/{document_id}/review-tasks")
    assert refreshed.json()["tasks"][0]["status"] == "in_progress"

    completed = client.post(f"/api/review-tasks/{task['id']}/complete")
    assert completed.status_code == 200
    assert completed.json()["status"] == "awaiting_validation"
    assert client.post(f"/api/review-tasks/{task['id']}/complete").status_code == 200

    invalid_restart = client.post(f"/api/review-tasks/{task['id']}/start")
    assert invalid_restart.status_code == 409
    assert invalid_restart.json()["detail"] == {
        "code": "INVALID_REVIEW_TASK_TRANSITION",
        "message": "当前复习任务状态不允许执行此操作。",
        "currentStatus": "awaiting_validation",
    }

    final_read = client.get(f"/api/review-tasks/{task['id']}")
    assert final_read.json()["status"] == "awaiting_validation"
    assert "master" not in str(final_read.json()).lower()


def test_repeated_wrong_answer_keeps_task_on_latest_weakness_evidence() -> None:
    document_id, _ = _seed_chain(
        database.get_default_database_path(),
        suffix="latest-evidence",
    )
    task = client.get(f"/api/documents/{document_id}/review-tasks").json()["tasks"][0]
    assert task["sourceAttemptId"] == "attempt-latest-evidence"

    answered = client.post(
        "/api/questions/question-latest-evidence/answer",
        json={"answer": "再次给出完全错误的回答"},
    )
    assert answered.status_code == 200
    assert answered.json()["result"] == "wrong"

    refreshed = client.get(f"/api/review-tasks/{task['id']}")
    assert refreshed.status_code == 200
    assert refreshed.json()["sourceAttemptId"] == answered.json()["attemptId"]
    assert refreshed.json()["sourceAttemptId"] != "attempt-latest-evidence"


def test_review_task_api_not_found_errors() -> None:
    assert client.get("/api/documents/missing/review-tasks").status_code == 404
    assert client.get("/api/review-tasks/missing").status_code == 404
    assert client.post("/api/review-tasks/missing/start").status_code == 404
    assert client.post("/api/review-tasks/missing/complete").status_code == 404


@pytest.mark.parametrize(
    "current_status,observed_result,expected_status,expected_reopen,expected_reason",
    [
        # A real failure observation advances evidence without moving a task
        # that was never validated.
        ("pending", "wrong", "pending", False, "status_preserved"),
        ("pending", "partial", "pending", False, "status_preserved"),
        ("in_progress", "wrong", "in_progress", False, "status_preserved"),
        ("in_progress", "partial", "in_progress", False, "status_preserved"),
        ("awaiting_validation", "wrong", "awaiting_validation", False, "status_preserved"),
        ("awaiting_validation", "partial", "awaiting_validation", False, "status_preserved"),
        # Only a previously validated task reopens.
        ("validated", "wrong", "pending", True, "reopened_from_validated"),
        ("validated", "partial", "pending", True, "reopened_from_validated"),
        # Non-failure observations never move a task, in any status.
        ("pending", "correct", "pending", False, "not_a_failure_observation"),
        ("pending", "unknown", "pending", False, "not_a_failure_observation"),
        ("in_progress", "correct", "in_progress", False, "not_a_failure_observation"),
        ("in_progress", "unknown", "in_progress", False, "not_a_failure_observation"),
        ("awaiting_validation", "correct", "awaiting_validation", False, "not_a_failure_observation"),
        ("awaiting_validation", "unknown", "awaiting_validation", False, "not_a_failure_observation"),
        ("validated", "correct", "validated", False, "not_a_failure_observation"),
        ("validated", "unknown", "validated", False, "not_a_failure_observation"),
    ],
)
def test_reconcile_decision_table(
    current_status: str,
    observed_result: str,
    expected_status: str,
    expected_reopen: bool,
    expected_reason: str,
) -> None:
    decision = reconcile_decision(current_status, observed_result)

    assert isinstance(decision, ReopenDecision)
    assert decision.next_status == expected_status
    assert decision.reopen is expected_reopen
    assert decision.reason == expected_reason


def test_sync_review_task_evidence_requires_caller_owned_transaction(db: Path) -> None:
    with closing(get_connection(db)) as conn:
        assert conn.in_transaction is False
        with pytest.raises(RuntimeError, match="caller-owned transaction"):
            sync_review_task_evidence_in_connection(
                conn,
                weakness_item_id="weakness-1",
                attempt_id="attempt-1",
                observed_result="wrong",
            )
        # The guard must not leave a write reservation behind.
        assert conn.in_transaction is False


def test_sync_review_task_evidence_without_weakness_reports_no_task(db: Path) -> None:
    with closing(get_connection(db)) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        outcome = sync_review_task_evidence_in_connection(
            conn,
            weakness_item_id=None,
            attempt_id="attempt-1",
            observed_result="wrong",
        )
        conn.rollback()

    assert outcome.applied is False
    assert outcome.task_id is None
    assert outcome.reason == "no_task"
