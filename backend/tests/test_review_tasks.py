from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import review_task_service
from app.services.review_task_service import (
    ReopenDecision,
    ReviewTaskTransitionError,
    complete_review_task_action,
    get_or_create_review_task,
    get_review_task_by_id,
    list_review_tasks_for_document,
    reconcile_all_review_tasks,
    reconcile_decision,
    reconcile_review_tasks_for_document,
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

    # closing() is load-bearing: `with conn:` only commits, and an unclosed
    # connection keeps the database file handle open until the cyclic GC runs
    # (Connection <-> statement cache). POSIX tolerates deleting an open file,
    # Windows raises PermissionError, so the helper must not leak the handle.
    with closing(database.get_connection(db_path)) as conn:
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


def test_list_is_a_pure_read_and_reconcile_fills_missing_tasks_once(db: Path) -> None:
    document_id, weakness_id = _seed_chain(db)
    before = db.read_bytes()

    # A directly seeded WeaknessItem (legacy fact) has no task yet: GET must not
    # invent one, and must not touch the database at all.
    assert list_review_tasks_for_document(document_id, db_path=db) == []
    assert list_review_tasks_for_document(document_id, db_path=db) == []
    assert db.read_bytes() == before

    dry = reconcile_review_tasks_for_document(document_id, db_path=db, dry_run=True)
    assert dry.dry_run is True
    assert dry.scanned == 1
    assert dry.created == 0
    assert dry.candidates == (weakness_id,)
    assert db.read_bytes() == before

    repaired = reconcile_review_tasks_for_document(document_id, db_path=db)
    assert repaired.created == 1
    assert repaired.candidates == ()
    assert repaired.skipped == ()

    again = reconcile_review_tasks_for_document(document_id, db_path=db)
    assert again.created == 0
    assert again.scanned == 1

    listed = list_review_tasks_for_document(document_id, db_path=db)
    assert len(listed) == 1
    assert listed[0].weakness_item_id == weakness_id
    detail = get_review_task_by_id(listed[0].id, db_path=db)
    assert detail is not None
    assert detail.learning_unit_title.endswith("核心概念")
    assert detail.question_stem == "命题：核心概念需要结合适用条件理解。请只输入“正确”或“错误”。"


def test_list_endpoint_is_read_only_and_reconcile_backfills() -> None:
    """Replaces the retired lazy-GET spec: reads never write, repair is explicit."""
    db_path = database.get_default_database_path()
    with TestClient(app):
        # Warm up startup so init_database + startup reconcile have already run.
        pass
    document_id, weakness_id = _seed_chain(db_path, suffix="read-only-get")
    before = db_path.read_bytes()

    first = client.get(f"/api/documents/{document_id}/review-tasks")
    second = client.get(f"/api/documents/{document_id}/review-tasks")

    assert first.status_code == 200 and second.status_code == 200
    assert first.json()["total"] == 0
    assert second.json()["total"] == 0
    assert db_path.read_bytes() == before

    repaired = reconcile_review_tasks_for_document(document_id, db_path=db_path)
    assert repaired.created == 1

    listed = client.get(f"/api/documents/{document_id}/review-tasks")
    assert listed.json()["total"] == 1
    assert listed.json()["tasks"][0]["weaknessItemId"] == weakness_id


def test_startup_reconcile_backfills_historical_tasks_once() -> None:
    db_path = database.get_default_database_path()
    document_id, weakness_id = _seed_chain(db_path, suffix="startup-reconcile")

    with TestClient(app) as warmed:
        listed = warmed.get(f"/api/documents/{document_id}/review-tasks").json()
    assert listed["total"] == 1
    assert listed["tasks"][0]["weaknessItemId"] == weakness_id

    # Idempotent: a second startup must not add or rewrite anything.
    with TestClient(app):
        pass
    with closing(database.get_connection(db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM review_tasks").fetchone()[0] == 1


def _seed_revision_mix(db_path: Path, *, suffix: str) -> tuple[str, list[str], str]:
    """Two current WeaknessItems plus one owned by a superseded revision."""
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    document_id = f"doc-{suffix}"
    with database.get_connection(db_path) as conn:
        insert_document(
            conn,
            id=document_id,
            title="混合版本资料",
            file_name="mix.pdf",
            file_path="/tmp/mix.pdf",
            page_count=1,
            status="ready",
            created_at=timestamp,
            updated_at=timestamp,
            current_content_revision_id="rev-old",
        )
        insert_learning_unit(
            conn,
            id=f"lu-old-{suffix}",
            document_id=document_id,
            title="旧版本单元",
            summary="旧摘要",
            key_points_json="[]",
            difficulties_json="[]",
            source_refs_json="[]",
            status="active",
            created_at=timestamp,
            updated_at=timestamp,
            content_revision_id="rev-old",
        )
        conn.commit()

    stale_weakness = f"weakness-stale-{suffix}"
    with database.get_connection(db_path) as conn:
        insert_question(
            conn,
            id=f"question-stale-{suffix}",
            learning_unit_id=f"lu-old-{suffix}",
            type="concept_recall",
            stem="旧版本题目是什么？",
            answer="旧答案",
            explanation="旧解释",
            source_refs_json="[]",
            difficulty=None,
            created_at=timestamp,
        )
        insert_answer_attempt(
            conn,
            id=f"attempt-stale-{suffix}",
            question_id=f"question-stale-{suffix}",
            user_answer="旧错误答案",
            result="wrong",
            missing_points_json="[]",
            error_reason="旧错误原因",
            source_refs_json="[]",
            created_at=timestamp,
        )
        insert_weakness_item(
            conn,
            id=stale_weakness,
            document_id=document_id,
            learning_unit_id=f"lu-old-{suffix}",
            question_id=f"question-stale-{suffix}",
            attempt_id=f"attempt-stale-{suffix}",
            concept="旧概念",
            missing_point="旧遗漏点",
            error_reason="旧错误原因",
            source_refs_json="[]",
            review_status="pending",
            created_at=timestamp,
            updated_at=timestamp,
        )
        conn.execute(
            "UPDATE documents SET current_content_revision_id = 'rev-new' WHERE id = ?",
            (document_id,),
        )
        conn.commit()

    current: list[str] = []
    with database.get_connection(db_path) as conn:
        insert_learning_unit(
            conn,
            id=f"lu-new-{suffix}",
            document_id=document_id,
            title="新版本单元",
            summary="新摘要",
            key_points_json="[]",
            difficulties_json="[]",
            source_refs_json="[]",
            status="active",
            created_at=timestamp,
            updated_at=timestamp,
            content_revision_id="rev-new",
        )
        conn.commit()

    for index in (1, 2):
        question_id = f"question-new{index}-{suffix}"
        attempt_id = f"attempt-new{index}-{suffix}"
        weakness_id = f"weakness-new{index}-{suffix}"
        with database.get_connection(db_path) as conn:
            insert_question(
                conn,
                id=question_id,
                learning_unit_id=f"lu-new-{suffix}",
                type="concept_recall",
                stem=f"新版本题目 {index} 是什么？",
                answer="新答案",
                explanation="新解释",
                source_refs_json="[]",
                difficulty=None,
                created_at=timestamp,
            )
            insert_answer_attempt(
                conn,
                id=attempt_id,
                question_id=question_id,
                user_answer="新错误答案",
                result="wrong",
                missing_points_json="[]",
                error_reason="新错误原因",
                source_refs_json="[]",
                created_at=timestamp,
            )
            insert_weakness_item(
                conn,
                id=weakness_id,
                document_id=document_id,
                learning_unit_id=f"lu-new-{suffix}",
                question_id=question_id,
                attempt_id=attempt_id,
                concept=f"新概念 {index}",
                missing_point="新遗漏点",
                error_reason="新错误原因",
                source_refs_json="[]",
                review_status="pending",
                created_at=timestamp,
                updated_at=timestamp,
            )
            conn.commit()
        current.append(weakness_id)

    return document_id, current, stale_weakness


def test_reconcile_reports_candidates_and_skips_superseded_weaknesses(db: Path) -> None:
    document_id, current, stale = _seed_revision_mix(db, suffix="mix")
    before = db.read_bytes()

    dry = reconcile_review_tasks_for_document(document_id, db_path=db, dry_run=True)

    assert dry.dry_run is True
    assert dry.created == 0
    assert dry.scanned == 3
    assert set(dry.candidates) == set(current)
    assert [skip.weakness_item_id for skip in dry.skipped] == [stale]
    assert dry.skipped[0].reason == "superseded_scope"
    assert db.read_bytes() == before

    repaired = reconcile_review_tasks_for_document(document_id, db_path=db)

    assert repaired.created == 2
    assert repaired.candidates == ()
    assert [skip.weakness_item_id for skip in repaired.skipped] == [stale]
    with database.get_connection(db) as conn:
        created_for = {
            row[0] for row in conn.execute("SELECT weakness_item_id FROM review_tasks")
        }
    assert created_for == set(current)

    again = reconcile_review_tasks_for_document(document_id, db_path=db)
    assert again.created == 0
    assert [skip.weakness_item_id for skip in again.skipped] == [stale]


def test_reconcile_rolls_back_every_insert_when_a_later_one_fails(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failure on any insert rolls back the tasks already inserted."""
    document_id, current, _ = _seed_revision_mix(db, suffix="rollback")
    assert len(current) == 2
    original = review_task_service._insert_for_weakness
    calls = 0

    def insert_then_fail(conn: sqlite3.Connection, weakness: sqlite3.Row) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            original(conn, weakness)
            return
        raise sqlite3.IntegrityError("injected second insert failure")

    monkeypatch.setattr(review_task_service, "_insert_for_weakness", insert_then_fail)

    with pytest.raises(sqlite3.IntegrityError, match="injected second insert failure"):
        reconcile_review_tasks_for_document(document_id, db_path=db)

    assert calls == 2
    with database.get_connection(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM review_tasks").fetchone()[0] == 0


def test_reconcile_never_rewrites_an_existing_task(db: Path) -> None:
    document_id, weakness_id = _seed_chain(db, suffix="preserve")
    task = get_or_create_review_task(weakness_id, db_path=db)
    assert task is not None
    start_review_task(task.id, db_path=db)
    before = get_review_task_by_id(task.id, db_path=db)
    assert before is not None

    repaired = reconcile_review_tasks_for_document(document_id, db_path=db)

    assert repaired.created == 0
    after = get_review_task_by_id(task.id, db_path=db)
    assert after is not None
    assert after.status == "in_progress"
    assert after.started_at == before.started_at
    assert after.source_attempt_id == before.source_attempt_id


def test_reconcile_concurrent_runs_create_one_task_per_weakness(db: Path) -> None:
    document_id, weakness_id = _seed_chain(db, suffix="race")

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(reconcile_review_tasks_for_document, document_id, db_path=db)
            for _ in range(2)
        ]
        results = [future.result(timeout=10) for future in futures]

    assert sum(result.created for result in results) == 1
    assert all(not result.skipped for result in results)
    with database.get_connection(db) as conn:
        rows = conn.execute(
            "SELECT weakness_item_id, COUNT(*) FROM review_tasks GROUP BY weakness_item_id"
        ).fetchall()
    assert [(row[0], row[1]) for row in rows] == [(weakness_id, 1)]


def test_readonly_connection_refuses_to_create_a_missing_database(tmp_path: Path) -> None:
    missing = tmp_path / "nested" / "does-not-exist.sqlite3"

    with pytest.raises(sqlite3.OperationalError):
        database.get_readonly_connection(missing)

    assert not missing.exists()
    assert not missing.parent.exists()


def test_get_review_tasks_does_not_recreate_a_missing_database() -> None:
    """The GET precondition must not fall back to a write connection."""
    db_path = database.get_default_database_path()
    document_id, _ = _seed_chain(db_path, suffix="missing-db")
    with TestClient(app, raise_server_exceptions=False) as tolerant:
        # Startup initialized storage above; now simulate the file vanishing.
        db_path.unlink()
        response = tolerant.get(f"/api/documents/{document_id}/review-tasks")

    assert response.status_code >= 500
    assert not db_path.exists()


def test_reconcile_all_covers_every_document_with_weaknesses(db: Path) -> None:
    first_document, _ = _seed_chain(db, suffix="all-a")
    second_document, _ = _seed_chain(db, suffix="all-b")

    dry = reconcile_all_review_tasks(db_path=db, dry_run=True)
    assert dry.created == 0
    assert dry.documents == 2
    assert len(dry.candidates) == 2

    repaired = reconcile_all_review_tasks(db_path=db)
    assert repaired.created == 2
    assert repaired.documents == 2

    again = reconcile_all_review_tasks(db_path=db)
    assert again.created == 0
    assert list_review_tasks_for_document(first_document, db_path=db)
    assert list_review_tasks_for_document(second_document, db_path=db)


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
    document_id, weakness_id = _seed_chain(
        database.get_default_database_path(), suffix="api"
    )
    # Directly seeded legacy facts are repaired explicitly, not by GET.
    assert get_or_create_review_task(weakness_id, db_path=database.get_default_database_path())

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
    document_id, weakness_id = _seed_chain(
        database.get_default_database_path(),
        suffix="latest-evidence",
    )
    assert get_or_create_review_task(
        weakness_id, db_path=database.get_default_database_path()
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
