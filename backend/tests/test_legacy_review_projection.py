"""Legacy review union projection: two shapes, one identity, strictly read-only.

Contract: plan §5.5 / A20 and the compat ADR ``.logs/review-compat-adr.md`` §2.

The projection must (a) expose both old shapes, (b) keep ``review_tasks.id`` as
the identity, (c) never copy state into a second owner, and (d) never upgrade an
old ``validated`` into mastery.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.review_sessions import router
from app.services import legacy_review_adapter
from app.services.review_task_service import get_or_create_review_task
from app.storage import (
    database,
    init_database,
    insert_answer_attempt,
    insert_document,
    insert_learning_unit,
    insert_question,
    insert_recall_review_task,
    insert_weakness_item,
    update_recall_review_task_completed,
)


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "legacy.sqlite3"
    init_database(path)
    return path


@pytest.fixture()
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    data_dir = tmp_path / "api-data"
    path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    init_database(path)
    app = FastAPI()
    app.include_router(router, prefix="/api")
    return TestClient(app)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _seed_weakness_task(db_path: Path) -> tuple[str, str]:
    timestamp = _now()
    with closing(database.get_connection(db_path)) as conn:
        insert_document(
            conn,
            id="doc-1",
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
            id="lu-1",
            document_id="doc-1",
            title="学习单元 01",
            summary="摘要。",
            key_points_json='["关键点"]',
            difficulties_json='["易混淆点"]',
            source_refs_json='[{"page": 1, "excerpt": "原文依据", "chunkId": "chunk-1"}]',
            status="active",
            created_at=timestamp,
            updated_at=timestamp,
        )
        insert_question(
            conn,
            id="question-1",
            learning_unit_id="lu-1",
            type="judgment",
            stem="命题：核心概念需要结合适用条件理解。",
            answer="正确",
            explanation="解释",
            source_refs_json='[{"page": 1, "excerpt": "原文依据", "chunkId": "chunk-1"}]',
            difficulty=None,
            created_at=timestamp,
        )
        insert_answer_attempt(
            conn,
            id="attempt-1",
            question_id="question-1",
            user_answer="错误答案",
            result="wrong",
            missing_points_json='["缺少定义"]',
            error_reason="没有说明核心定义。",
            source_refs_json='[{"page": 1, "excerpt": "原文依据", "chunkId": "chunk-1"}]',
            created_at=timestamp,
        )
        insert_weakness_item(
            conn,
            id="weakness-1",
            document_id="doc-1",
            learning_unit_id="lu-1",
            question_id="question-1",
            attempt_id="attempt-1",
            concept="核心概念",
            missing_point="缺少定义",
            error_reason="没有说明核心定义。",
            source_refs_json='[{"page": 1, "excerpt": "原文依据", "chunkId": "chunk-1"}]',
            review_status="pending",
            created_at=timestamp,
            updated_at=timestamp,
        )
        conn.commit()

    task = get_or_create_review_task("weakness-1", db_path=db_path)
    assert task is not None

    # The recall shape has no WeaknessItem: insert it through the same storage
    # primitive the recall service uses.
    with closing(database.get_connection(db_path)) as conn:
        insert_question(
            conn,
            id="question-2",
            learning_unit_id="lu-1",
            type="short_answer",
            stem="不看原文复述要点。",
            answer="参考内容",
            explanation="",
            source_refs_json="[]",
            difficulty=None,
            created_at=timestamp,
        )
        insert_answer_attempt(
            conn,
            id="attempt-2",
            question_id="question-2",
            user_answer="我的复述",
            result="unknown",
            missing_points_json="[]",
            error_reason="",
            source_refs_json="[]",
            created_at=timestamp,
        )
        insert_recall_review_task(
            conn,
            id="recall-review-1",
            document_id="doc-1",
            learning_unit_id="lu-1",
            question_id="question-2",
            source_attempt_id="attempt-2",
            created_at=timestamp,
            started_at=timestamp,
        )
        conn.commit()
    return task.id, "recall-review-1"


def _review_task_snapshot(db_path: Path) -> list[tuple]:
    with closing(database.get_connection(db_path)) as conn:
        return [
            tuple(row)
            for row in conn.execute(
                "SELECT id, weakness_item_id, status, validation_count,"
                " validation_result, validated_at FROM review_tasks ORDER BY id"
            )
        ]


def test_both_shapes_are_listed_with_their_own_legacy_status(db_path: Path) -> None:
    weakness_task_id, recall_task_id = _seed_weakness_task(db_path)

    projection = legacy_review_adapter.list_legacy_review_items(db_path=db_path)

    assert projection["readOnly"] is True
    assert projection["copiedState"] is False
    assert projection["mastery"] is None
    assert projection["counts"] == {"legacy_weakness": 1, "legacy_recall": 1}
    by_id = {item["reviewTaskId"]: item for item in projection["items"]}
    assert set(by_id) == {weakness_task_id, recall_task_id}

    weakness = by_id[weakness_task_id]
    assert weakness["source"] == "legacy_weakness"
    assert weakness["identity"] == {
        "reviewTaskId": weakness_task_id,
        "shape": "legacy_weakness",
        "documentId": "doc-1",
        "learningUnitId": "lu-1",
        "questionId": "question-1",
    }
    assert weakness["legacyStatus"] == "pending"
    assert weakness["mastery"] is None
    assert weakness["verification"]["mastery"] is None
    assert weakness["transform"]["owner"] == "review_task_service"

    recall = by_id[recall_task_id]
    assert recall["source"] == "legacy_recall"
    assert recall["legacyStatus"] == "in_progress"
    # The frozen snapshot is read verbatim; this fixture's question carries the
    # storage default, so the projection must not claim a recall provenance.
    assert recall["generationPath"] == "unknown"
    assert recall["transform"]["owner"] == "recall_service"
    assert recall["mastery"] is None


def test_projection_is_read_only_and_keeps_the_original_identity(db_path: Path) -> None:
    weakness_task_id, recall_task_id = _seed_weakness_task(db_path)
    before = _review_task_snapshot(db_path)

    first = legacy_review_adapter.list_legacy_review_items(db_path=db_path)
    second = legacy_review_adapter.list_legacy_review_items(db_path=db_path)
    detail = legacy_review_adapter.get_legacy_review_item(
        review_task_id=weakness_task_id, db_path=db_path
    )

    assert _review_task_snapshot(db_path) == before
    assert [item["reviewTaskId"] for item in first["items"]] == [
        item["reviewTaskId"] for item in second["items"]
    ]
    assert detail is not None
    assert detail["reviewTaskId"] == weakness_task_id
    assert detail["identity"]["reviewTaskId"] == weakness_task_id
    # The recall task's identity is its own id, not a derived one.
    assert recall_task_id in {item["reviewTaskId"] for item in first["items"]}
    # No state was copied into the new session tables.
    with closing(database.get_connection(db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM review_sessions").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM review_schedules").fetchone()[0] == 0


def test_validated_stays_a_this_round_result_not_mastery(db_path: Path) -> None:
    weakness_task_id, _ = _seed_weakness_task(db_path)
    with closing(database.get_connection(db_path)) as conn:
        conn.execute(
            "UPDATE review_tasks SET status = 'validated', validation_count = 1,"
            " validation_result = 'correct', validated_at = ? WHERE id = ?",
            (_now(), weakness_task_id),
        )
        conn.commit()

    item = legacy_review_adapter.get_legacy_review_item(
        review_task_id=weakness_task_id, db_path=db_path
    )

    assert item is not None
    assert item["legacyStatus"] == "validated"
    assert item["verification"]["roundStatus"] == "verified_this_round"
    assert item["verification"]["scope"] == "this_round"
    assert item["verification"]["result"] == "correct"
    assert item["verification"]["mastery"] is None
    assert item["mastery"] is None
    assert "mastered" not in str(item["verification"])


def test_recall_completion_keeps_its_unknown_result(db_path: Path) -> None:
    _, recall_task_id = _seed_weakness_task(db_path)
    with closing(database.get_connection(db_path)) as conn:
        update_recall_review_task_completed(
            conn,
            review_task_id=recall_task_id,
            action_completed_at=_now(),
            validation_attempt_id="attempt-2",
            validated_at=_now(),
        )
        conn.commit()

    item = legacy_review_adapter.get_legacy_review_item(
        review_task_id=recall_task_id, db_path=db_path
    )

    assert item is not None
    assert item["legacyStatus"] == "awaiting_validation"
    assert item["verification"]["result"] == "unknown"
    assert item["verification"]["roundStatus"] == "awaiting_this_round_check"
    assert item["mastery"] is None


def test_superseded_scope_is_reported_not_hidden(db_path: Path) -> None:
    weakness_task_id, _ = _seed_weakness_task(db_path)
    with closing(database.get_connection(db_path)) as conn:
        conn.execute(
            "UPDATE documents SET current_content_revision_id = 'revision-2'"
            " WHERE id = 'doc-1'"
        )
        conn.commit()

    projection = legacy_review_adapter.list_legacy_review_items(db_path=db_path)

    item = next(
        entry for entry in projection["items"] if entry["reviewTaskId"] == weakness_task_id
    )
    assert item["scopeCurrent"] is False
    assert item["legacyStatus"] == "pending"


def test_missing_database_is_an_error_not_an_empty_projection(tmp_path: Path) -> None:
    with pytest.raises(sqlite3.OperationalError):
        legacy_review_adapter.list_legacy_review_items(
            db_path=tmp_path / "absent.sqlite3"
        )


def test_api_lists_both_shapes_and_refuses_legacy_writes(api: TestClient) -> None:
    # The API fixture uses the patched default database path, so seeding goes
    # through the same path the router resolves.
    db_path = database.get_default_database_path()
    weakness_task_id, recall_task_id = _seed_weakness_task(db_path)

    listed = api.get("/api/review/legacy-tasks")
    assert listed.status_code == 200
    body = listed.json()
    assert body["readOnly"] is True
    assert body["copiedState"] is False
    assert body["counts"] == {"legacy_weakness": 1, "legacy_recall": 1}

    detail = api.get(f"/api/review/legacy-tasks/{weakness_task_id}")
    assert detail.status_code == 200
    assert detail.json()["reviewTaskId"] == weakness_task_id
    assert detail.json()["mastery"] is None

    assert api.get("/api/review/legacy-tasks/recall-review-absent").status_code == 404
    assert api.post(f"/api/review/legacy-tasks/{recall_task_id}", json={}).status_code == 405
