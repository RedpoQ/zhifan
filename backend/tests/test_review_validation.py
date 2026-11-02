from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from threading import Event

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import answer_service, review_task_service, review_validation_service
from app.services.review_task_service import (
    complete_review_task_action,
    get_or_create_review_task,
    start_review_task,
)
from app.services.review_validation_service import submit_review_validation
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


@pytest.fixture(autouse=True)
def _api_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = tmp_path / "api-data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    init_database(db_path)


def _seed_awaiting_task(
    *,
    suffix: str,
    # Transition/transaction tests use an actually closed contract, not open grading.
    question_type: str = "judgment",
    stem: str = "命题：核心概念需要结合适用条件理解。请只输入“正确”或“错误”。",
    answer: str = "正确",
) -> tuple[str, str, str, str]:
    db_path = database.get_default_database_path()
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    document_id = f"doc-{suffix}"
    learning_unit_id = f"lu-{suffix}"
    question_id = f"question-{suffix}"
    original_attempt_id = f"attempt-original-{suffix}"
    weakness_id = f"weakness-{suffix}"

    with database.get_connection(db_path) as conn:
        insert_document(
            conn,
            id=document_id,
            title="验证资料",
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
            title="核心概念",
            summary="摘要",
            key_points_json='["关键点"]',
            difficulties_json='[]',
            source_refs_json='[{"page":1,"excerpt":"会泄题的原文","chunkId":"chunk-1"}]',
            status="active",
            created_at=timestamp,
            updated_at=timestamp,
        )
        insert_question(
            conn,
            id=question_id,
            learning_unit_id=learning_unit_id,
            type=question_type,
            interaction_mode="text",
            stem=stem,
            answer=answer,
            explanation="会泄露正确答案的解释",
            options_json="[]",
            correct_answers_json='["secret"]',
            distractors_json='["secret-distractor"]',
            evaluation_json='{"rubric":"secret-rubric"}',
            source_refs_json='[{"page":1,"excerpt":"会泄题的原文","chunkId":"chunk-1"}]',
            difficulty="basic",
            created_at=timestamp,
        )
        insert_answer_attempt(
            conn,
            id=original_attempt_id,
            question_id=question_id,
            user_answer="完全错误",
            result="wrong",
            missing_points_json='["缺少定义"]',
            error_reason="没有说明定义",
            source_refs_json="[]",
            created_at=timestamp,
        )
        insert_weakness_item(
            conn,
            id=weakness_id,
            document_id=document_id,
            learning_unit_id=learning_unit_id,
            question_id=question_id,
            attempt_id=original_attempt_id,
            concept="核心概念",
            missing_point="缺少定义",
            error_reason="没有说明定义",
            source_refs_json="[]",
            review_status="pending",
            created_at=timestamp,
            updated_at=timestamp,
        )
        conn.commit()

    task = get_or_create_review_task(weakness_id, db_path=db_path)
    assert task is not None
    start_review_task(task.id, db_path=db_path)
    complete_review_task_action(task.id, db_path=db_path)
    return task.id, question_id, weakness_id, original_attempt_id


def _seed_unanswered_question(*, suffix: str) -> tuple[str, str]:
    db_path = database.get_default_database_path()
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    document_id = f"doc-{suffix}"
    learning_unit_id = f"lu-{suffix}"
    question_id = f"question-{suffix}"
    with database.get_connection(db_path) as conn:
        insert_document(
            conn,
            id=document_id,
            title="真实流程资料",
            file_name="flow.pdf",
            file_path="/tmp/flow.pdf",
            page_count=1,
            status="ready",
            created_at=timestamp,
            updated_at=timestamp,
        )
        insert_learning_unit(
            conn,
            id=learning_unit_id,
            document_id=document_id,
            title="真实流程单元",
            summary="摘要",
            key_points_json='["关键点"]',
            difficulties_json='[]',
            source_refs_json='[{"page":1,"excerpt":"原文","chunkId":"chunk-flow"}]',
            status="active",
            created_at=timestamp,
            updated_at=timestamp,
        )
        insert_question(
            conn,
            id=question_id,
            learning_unit_id=learning_unit_id,
            type="judgment",
            stem="命题：真实流程概念需要结合适用条件理解。请只输入“正确”或“错误”。",
            answer="正确",
            explanation="解释",
            source_refs_json='[{"page":1,"excerpt":"原文","chunkId":"chunk-flow"}]',
            difficulty="basic",
            created_at=timestamp,
        )
        conn.commit()
    return document_id, question_id


def test_validation_question_is_exact_and_does_not_leak_answers() -> None:
    task_id, question_id, _, _ = _seed_awaiting_task(suffix="safe-question")

    response = client.get(f"/api/review-tasks/{task_id}/validation-question")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {
        "reviewTaskId",
        "questionId",
        "learningUnitId",
        "type",
        "interactionMode",
        "stem",
        "options",
        "difficulty",
    }
    assert body["questionId"] == question_id
    assert body["stem"] == "命题：核心概念需要结合适用条件理解。请只输入“正确”或“错误”。"
    forbidden = {"answer", "correctAnswers", "explanation", "sourceRefs", "evaluation", "distractors"}
    assert forbidden.isdisjoint(body)
    assert "secret" not in response.text
    assert "会泄题" not in response.text

    # ReviewTask identifiers can lead to the ordinary question list, but that
    # alternate pre-answer read must expose the same learner-safe shape.
    ordinary_read = client.get(f"/api/learning-units/{body['learningUnitId']}/questions")
    assert ordinary_read.status_code == 200
    ordinary_question = ordinary_read.json()["questions"][0]
    assert ordinary_question["id"] == question_id
    assert set(ordinary_question) == {
        "id",
        "learningUnitId",
        "type",
        "interactionMode",
        "stem",
        "options",
        "difficulty",
    }
    assert "secret" not in ordinary_read.text
    assert "会泄题" not in ordinary_read.text


def test_full_e1_to_e2_api_flow_persists_without_api_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in ("DEEPSEEK_API_KEY", "ZHIFAN_LLM_API_KEY", "ZHIFAN_LLM_ENABLED"):
        monkeypatch.delenv(name, raising=False)
    document_id, question_id = _seed_unanswered_question(suffix="product-flow")

    wrong = client.post(
        f"/api/questions/{question_id}/answer",
        json={"answer": "完全错误"},
    )
    assert wrong.status_code == 200
    assert wrong.json()["weaknessItemId"]

    listed = client.get(f"/api/documents/{document_id}/review-tasks")
    task = listed.json()["tasks"][0]
    assert task["status"] == "pending"
    assert client.post(f"/api/review-tasks/{task['id']}/start").json()["status"] == "in_progress"
    assert client.post(f"/api/review-tasks/{task['id']}/complete").json()["status"] == "awaiting_validation"

    safe_question = client.get(f"/api/review-tasks/{task['id']}/validation-question")
    validated = client.post(
        f"/api/review-tasks/{task['id']}/validate",
        json={
            "answer": "正确",
            "idempotencyKey": "full-product-flow-001",
        },
    )
    assert safe_question.status_code == 200
    assert safe_question.json()["questionId"] == question_id
    assert validated.status_code == 200
    assert validated.json()["taskStatus"] == "validated"

    # Re-run startup migration and read through a fresh client to represent a
    # backend restart; the persisted task/result must remain authoritative.
    init_database(database.get_default_database_path())
    restarted_client = TestClient(app)
    restored = restarted_client.get(f"/api/review-tasks/{task['id']}")
    assert restored.status_code == 200
    assert restored.json()["status"] == "validated"
    assert restored.json()["validationAttemptId"] == validated.json()["attemptId"]
    assert restored.json()["validationCount"] == 1


def test_judgment_answer_and_e2_validation_share_visible_text_semantics() -> None:
    stem = "命题：核心概念是用于组织学习材料的理论框架。请只输入“正确”或“错误”。"

    task_id, question_id, _, _ = _seed_awaiting_task(
        suffix="judgment-parity-correct",
        question_type="judgment",
        stem=stem,
        answer="正确",
    )
    delivered = client.get(f"/api/review-tasks/{task_id}/validation-question")
    ordinary = client.post(f"/api/questions/{question_id}/answer", json={"answer": "正确"})
    validated = client.post(
        f"/api/review-tasks/{task_id}/validate",
        json={"answer": "正确", "idempotencyKey": "judgment-parity-correct-001"},
    )

    assert delivered.status_code == 200
    assert delivered.json()["stem"] == stem
    assert delivered.json()["interactionMode"] == "text"
    assert delivered.json()["options"] == []
    assert ordinary.json()["result"] == validated.json()["result"] == "correct"
    assert validated.json()["taskStatus"] == "validated"

    wrong_task, _, _, _ = _seed_awaiting_task(
        suffix="judgment-parity-wrong",
        question_type="judgment",
        stem=stem,
        answer="正确",
    )
    wrong = client.post(
        f"/api/review-tasks/{wrong_task}/validate",
        json={"answer": "错误", "idempotencyKey": "judgment-parity-wrong-001"},
    )
    assert wrong.json()["result"] == "wrong"
    assert wrong.json()["taskStatus"] == "pending"

    empty_task, _, _, _ = _seed_awaiting_task(
        suffix="judgment-parity-empty",
        question_type="judgment",
        stem=stem,
        answer="正确",
    )
    empty = client.post(
        f"/api/review-tasks/{empty_task}/validate",
        json={"answer": "", "idempotencyKey": "judgment-parity-empty-001"},
    )
    assert empty.status_code == 422

    payload_task, _, _, _ = _seed_awaiting_task(
        suffix="judgment-parity-payload",
        question_type="judgment",
        stem=stem,
        answer="正确",
    )
    injected = client.post(
        f"/api/review-tasks/{payload_task}/validate",
        json={
            "answerPayload": {"judgment": True, "selectedOptionKeys": ["true"]},
            "idempotencyKey": "judgment-parity-payload-001",
        },
    )
    assert injected.status_code == 422


def test_correct_validation_is_atomic_traceable_and_idempotent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ZHIFAN_LLM_API_KEY", raising=False)
    task_id, question_id, weakness_id, original_attempt_id = _seed_awaiting_task(
        suffix="correct"
    )
    request = {
        "answer": "正确",
        "idempotencyKey": "correct-request-001",
    }

    first = client.post(f"/api/review-tasks/{task_id}/validate", json=request)
    replay = client.post(f"/api/review-tasks/{task_id}/validate", json=request)

    assert first.status_code == 200
    assert replay.status_code == 200
    assert first.json()["result"] == "correct"
    assert first.json()["taskStatus"] == "validated"
    assert replay.json()["attemptId"] == first.json()["attemptId"]
    assert replay.json()["replayed"] is True

    db_path = database.get_default_database_path()
    with database.get_connection(db_path) as conn:
        task = conn.execute("SELECT * FROM review_tasks WHERE id = ?", (task_id,)).fetchone()
        weakness = conn.execute(
            "SELECT * FROM weakness_items WHERE id = ?", (weakness_id,)
        ).fetchone()
        attempts = conn.execute(
            "SELECT id FROM answer_attempts WHERE question_id = ? ORDER BY created_at, id",
            (question_id,),
        ).fetchall()
        history = conn.execute(
            "SELECT * FROM review_validation_attempts WHERE review_task_id = ?",
            (task_id,),
        ).fetchall()

    assert task is not None and weakness is not None
    assert task["status"] == "validated"
    assert task["validation_count"] == 1
    assert task["validation_attempt_id"] == first.json()["attemptId"]
    assert task["source_attempt_id"] == original_attempt_id
    assert weakness["review_status"] == "validated"
    assert {row["id"] for row in attempts} == {original_attempt_id, first.json()["attemptId"]}
    assert len(history) == 1

    stale = client.post(
        f"/api/review-tasks/{task_id}/validate",
        json={**request, "idempotencyKey": "different-request-002"},
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["currentStatus"] == "validated"


def test_cross_round_replay_returns_the_original_attempt_state() -> None:
    task_id, _, _, _ = _seed_awaiting_task(suffix="cross-round-replay")
    first_request = {
        "answer": "仍然完全错误",
        "idempotencyKey": "cross-round-wrong-001",
    }
    first = client.post(
        f"/api/review-tasks/{task_id}/validate",
        json=first_request,
    )
    assert first.status_code == 200
    assert first.json()["result"] == "wrong"
    assert first.json()["taskStatus"] == "pending"

    assert client.post(f"/api/review-tasks/{task_id}/start").status_code == 200
    assert client.post(f"/api/review-tasks/{task_id}/complete").status_code == 200
    second = client.post(
        f"/api/review-tasks/{task_id}/validate",
        json={
            "answer": "正确",
            "idempotencyKey": "cross-round-correct-002",
        },
    )
    assert second.status_code == 200
    assert second.json()["taskStatus"] == "validated"
    assert second.json()["validationCount"] == 2

    replay = client.post(
        f"/api/review-tasks/{task_id}/validate",
        json=first_request,
    )

    assert replay.status_code == 200
    assert replay.json()["attemptId"] == first.json()["attemptId"]
    assert replay.json()["result"] == "wrong"
    assert replay.json()["taskStatus"] == "pending"
    assert replay.json()["validationCount"] == 1
    assert replay.json()["validatedAt"] == first.json()["validatedAt"]
    assert replay.json()["replayed"] is True

    persisted = client.get(f"/api/review-tasks/{task_id}")
    assert persisted.status_code == 200
    assert persisted.json()["status"] == "validated"
    assert persisted.json()["validationCount"] == 2
    assert persisted.json()["validationAttemptId"] == second.json()["attemptId"]


def test_wrong_validation_returns_to_pending_and_updates_error_evidence() -> None:
    task_id, question_id, weakness_id, original_attempt_id = _seed_awaiting_task(
        suffix="wrong"
    )

    response = client.post(
        f"/api/review-tasks/{task_id}/validate",
        json={"answer": "仍然完全错误", "idempotencyKey": "wrong-request-001"},
    )

    assert response.status_code == 200
    assert response.json()["taskStatus"] == "pending"
    assert response.json()["result"] in {"wrong", "partial", "unknown"}
    validation_attempt_id = response.json()["attemptId"]
    assert validation_attempt_id != original_attempt_id

    with database.get_connection(database.get_default_database_path()) as conn:
        task = conn.execute("SELECT * FROM review_tasks WHERE id = ?", (task_id,)).fetchone()
        weakness = conn.execute(
            "SELECT * FROM weakness_items WHERE id = ?", (weakness_id,)
        ).fetchone()
        trace = conn.execute(
            "SELECT * FROM review_validation_attempts WHERE answer_attempt_id = ?",
            (validation_attempt_id,),
        ).fetchone()

    assert task is not None and weakness is not None and trace is not None
    assert task["source_attempt_id"] == validation_attempt_id
    assert task["validation_attempt_id"] == validation_attempt_id
    assert task["validation_count"] == 1
    assert weakness["attempt_id"] == validation_attempt_id
    assert weakness["review_status"] == "pending"
    assert trace["review_task_id"] == task_id
    assert trace["result"] == response.json()["result"]
    assert question_id

    restarted_review = client.post(f"/api/review-tasks/{task_id}/start")
    assert restarted_review.status_code == 200
    assert restarted_review.json()["status"] == "in_progress"


def test_regular_wrong_answer_reopens_a_validated_task() -> None:
    task_id, question_id, weakness_id, original_attempt_id = _seed_awaiting_task(
        suffix="reopen-after-validated"
    )
    validated = client.post(
        f"/api/review-tasks/{task_id}/validate",
        json={
            "answer": "正确",
            "idempotencyKey": "validated-before-reopen-001",
        },
    )
    assert validated.status_code == 200
    assert validated.json()["taskStatus"] == "validated"

    regular_wrong = client.post(
        f"/api/questions/{question_id}/answer",
        json={"answer": "新的普通错误答案"},
    )

    assert regular_wrong.status_code == 200
    assert regular_wrong.json()["result"] == "wrong"
    new_attempt_id = regular_wrong.json()["attemptId"]
    assert new_attempt_id not in {
        original_attempt_id,
        validated.json()["attemptId"],
    }

    with database.get_connection(database.get_default_database_path()) as conn:
        task = conn.execute(
            "SELECT * FROM review_tasks WHERE id = ?",
            (task_id,),
        ).fetchone()
        weakness = conn.execute(
            "SELECT * FROM weakness_items WHERE id = ?",
            (weakness_id,),
        ).fetchone()

    assert task is not None and weakness is not None
    assert task["status"] == "pending"
    assert task["source_attempt_id"] == new_attempt_id
    assert task["validation_attempt_id"] == validated.json()["attemptId"]
    assert task["validation_result"] == "correct"
    assert task["validation_count"] == 1
    assert weakness["attempt_id"] == new_attempt_id
    assert weakness["review_status"] == "pending"
    assert client.post(f"/api/review-tasks/{task_id}/start").status_code == 200


def test_validation_feedback_is_post_submit_only_and_restores_from_validation_history() -> None:
    task_id, _, _, _ = _seed_awaiting_task(suffix="feedback-recovery")

    before = client.get(f"/api/review-tasks/{task_id}")
    question = client.get(f"/api/review-tasks/{task_id}/validation-question")
    assert before.status_code == 200 and before.json()["validationFeedback"] is None
    assert question.status_code == 200
    assert set(question.json()) == {
        "reviewTaskId", "questionId", "learningUnitId", "type",
        "interactionMode", "stem", "options", "difficulty",
    }

    submitted = client.post(
        f"/api/review-tasks/{task_id}/validate",
        json={
            "answer": "正确",
            "idempotencyKey": "feedback-recovery-001",
        },
    )
    assert submitted.status_code == 200
    assert submitted.json()["explanation"] == "会泄露正确答案的解释"
    assert submitted.json()["sourceRefs"] == [
        {"page": 1, "excerpt": "会泄题的原文", "chunkId": "chunk-1"}
    ]

    detail = client.get(f"/api/review-tasks/{task_id}")
    assert detail.status_code == 200
    feedback = detail.json()["validationFeedback"]
    assert feedback == {
        "result": "correct",
        "missingPoints": [],
        "errorReason": "",
        "explanation": submitted.json()["explanation"],
        "sourceRefs": submitted.json()["sourceRefs"],
        "createdAt": submitted.json()["validatedAt"],
    }

    document_id = detail.json()["documentId"]
    listed = client.get(f"/api/documents/{document_id}/review-tasks")
    assert listed.status_code == 200
    assert listed.json()["tasks"][0]["validationFeedback"] == feedback


def test_regular_blank_answer_does_not_reopen_validated_task() -> None:
    task_id, question_id, weakness_id, _ = _seed_awaiting_task(
        suffix="unknown-reopen-after-validated"
    )
    validated = client.post(
        f"/api/review-tasks/{task_id}/validate",
        json={
            "answer": "正确",
            "idempotencyKey": "validated-before-unknown-001",
        },
    )
    assert validated.status_code == 200
    assert validated.json()["taskStatus"] == "validated"

    regular_unknown = client.post(
        f"/api/questions/{question_id}/answer",
        json={
            "answer": "nonempty transport value",
            "answerPayload": {"text": ""},
        },
    )

    assert regular_unknown.status_code == 422
    with database.get_connection(database.get_default_database_path()) as conn:
        task = conn.execute(
            "SELECT * FROM review_tasks WHERE id = ?",
            (task_id,),
        ).fetchone()
        weakness = conn.execute(
            "SELECT * FROM weakness_items WHERE id = ?",
            (weakness_id,),
        ).fetchone()

    assert task is not None and weakness is not None
    assert task["status"] == "validated"
    assert weakness["attempt_id"] == task["source_attempt_id"]
    assert weakness["review_status"] == "validated"
    assert client.post(f"/api/review-tasks/{task_id}/start").status_code == 409


def test_validation_updates_only_its_own_weakness_when_history_has_duplicates() -> None:
    task_b_id, _, weakness_b_id, original_attempt_id = _seed_awaiting_task(
        suffix="duplicate-weakness"
    )
    db_path = database.get_default_database_path()
    with database.get_connection(db_path) as conn:
        weakness_a_id = "weakness-duplicate-history"
        insert_weakness_item(
            conn,
            id=weakness_a_id,
            document_id="doc-duplicate-weakness",
            learning_unit_id="lu-duplicate-weakness",
            question_id="question-duplicate-weakness",
            attempt_id=original_attempt_id,
            concept="历史重复薄弱点",
            missing_point="历史缺失点",
            error_reason="历史错误原因",
            source_refs_json="[]",
            review_status="pending",
            created_at="2026-07-20T00:00:00+00:00",
            updated_at="2026-07-20T00:00:00+00:00",
        )
        conn.commit()

    task_a = get_or_create_review_task(weakness_a_id, db_path=db_path)
    assert task_a is not None
    assert start_review_task(task_a.id, db_path=db_path) is not None
    assert complete_review_task_action(task_a.id, db_path=db_path) is not None
    validated_a = client.post(
        f"/api/review-tasks/{task_a.id}/validate",
        json={
            "answer": "正确",
            "idempotencyKey": "duplicate-history-correct-001",
        },
    )
    assert validated_a.status_code == 200
    assert validated_a.json()["taskStatus"] == "validated"

    validated_b = client.post(
        f"/api/review-tasks/{task_b_id}/validate",
        json={
            "answer": "本轮仍然错误",
            "idempotencyKey": "duplicate-target-wrong-002",
        },
    )
    assert validated_b.status_code == 200
    assert validated_b.json()["taskStatus"] == "pending"
    target_attempt_id = validated_b.json()["attemptId"]

    with database.get_connection(db_path) as conn:
        task_a_row = conn.execute(
            "SELECT status, source_attempt_id FROM review_tasks WHERE id = ?", (task_a.id,)
        ).fetchone()
        task_b_row = conn.execute(
            "SELECT status, source_attempt_id FROM review_tasks WHERE id = ?", (task_b_id,)
        ).fetchone()
        weakness_a = conn.execute(
            "SELECT attempt_id, review_status FROM weakness_items WHERE id = ?", (weakness_a_id,)
        ).fetchone()
        weakness_b = conn.execute(
            "SELECT attempt_id, review_status FROM weakness_items WHERE id = ?", (weakness_b_id,)
        ).fetchone()

    assert task_a_row is not None and task_b_row is not None
    assert weakness_a is not None and weakness_b is not None
    assert task_a_row["status"] == "validated"
    assert task_a_row["source_attempt_id"] == original_attempt_id
    assert weakness_a["attempt_id"] == original_attempt_id
    assert weakness_a["review_status"] == "validated"
    assert task_b_row["status"] == "pending"
    assert task_b_row["source_attempt_id"] == target_attempt_id
    assert weakness_b["attempt_id"] == target_attempt_id
    assert weakness_b["review_status"] == "pending"


def test_unknown_validation_preserves_current_error_evidence() -> None:
    task_id, question_id, weakness_id, original_attempt_id = _seed_awaiting_task(
        suffix="unknown", question_type="concept_recall", stem="请说明核心概念"
    )
    with database.get_connection(database.get_default_database_path()) as conn:
        conn.execute(
            "UPDATE questions SET answer = 'abc' WHERE id = ?;",
            (question_id,),
        )
        conn.commit()

    response = client.post(
        f"/api/review-tasks/{task_id}/validate",
        json={"answer": "nonempty", "idempotencyKey": "unknown-request-001"},
    )

    assert response.status_code == 200
    assert response.json()["result"] == "unknown"
    assert response.json()["taskStatus"] == "awaiting_validation"
    validation_attempt_id = response.json()["attemptId"]
    assert validation_attempt_id != original_attempt_id

    with database.get_connection(database.get_default_database_path()) as conn:
        task = conn.execute(
            "SELECT * FROM review_tasks WHERE id = ?",
            (task_id,),
        ).fetchone()
        weakness = conn.execute(
            "SELECT * FROM weakness_items WHERE id = ?",
            (weakness_id,),
        ).fetchone()
        attempts = conn.execute(
            "SELECT id FROM answer_attempts WHERE question_id = ?",
            (question_id,),
        ).fetchall()

    assert task is not None and weakness is not None
    assert task["source_attempt_id"] == original_attempt_id
    assert task["validation_attempt_id"] == validation_attempt_id
    assert weakness["attempt_id"] == original_attempt_id
    assert weakness["missing_point"] == "缺少定义"
    assert weakness["error_reason"] == "没有说明定义"
    assert {row["id"] for row in attempts} == {
        original_attempt_id,
        validation_attempt_id,
    }


def test_unmarked_structured_validation_downgrades_to_text_and_rejects_key_injection() -> None:
    task_id, question_id, _, _ = _seed_awaiting_task(suffix="structured")
    with database.get_connection(database.get_default_database_path()) as conn:
        conn.execute(
            """
            UPDATE questions
            SET type = 'single_choice', interaction_mode = 'single_choice',
                options_json = '[{"key":"A","text":"正确选项"},{"key":"B","text":"干扰项"}]',
                correct_answers_json = '["A"]',
                answer = 'A'
            WHERE id = ?;
            """,
            (question_id,),
        )
        conn.commit()

    safe_question = client.get(f"/api/review-tasks/{task_id}/validation-question")
    injected = client.post(
        f"/api/review-tasks/{task_id}/validate",
        json={
            "answerPayload": {"selectedOptionKeys": ["A"]},
            "idempotencyKey": "structured-request-001",
        },
    )

    assert safe_question.status_code == 200
    assert safe_question.json()["interactionMode"] == "text"
    assert safe_question.json()["options"] == []
    assert "correctAnswers" not in safe_question.json()
    assert injected.status_code == 422


def test_marked_structured_validation_still_requires_independent_text() -> None:
    task_id, question_id, _, _ = _seed_awaiting_task(suffix="safe-structured")
    with database.get_connection(database.get_default_database_path()) as conn:
        conn.execute(
            """
            UPDATE questions
            SET type = 'single_choice', interaction_mode = 'single_choice',
                options_json = '[{"key":"B","text":"核心概念包含完整定义和适用条件"},{"key":"A","text":"仅按材料出现顺序整理信息"},{"key":"C","text":"不考虑概念适用的具体条件"}]',
                correct_answers_json = '["B"]',
                answer = '核心概念包含完整定义和适用条件',
                evaluation_json = '{}'
            WHERE id = ?;
            """,
            (question_id,),
        )
        conn.commit()

    safe_question = client.get(f"/api/review-tasks/{task_id}/validation-question")
    injected = client.post(
        f"/api/review-tasks/{task_id}/validate",
        json={
            "answerPayload": {"selectedOptionKeys": ["B"]},
            "idempotencyKey": "safe-structured-request-001",
        },
    )

    assert safe_question.status_code == 200
    assert safe_question.json()["interactionMode"] == "text"
    assert safe_question.json()["options"] == []
    assert injected.status_code == 422


@pytest.mark.parametrize(
    "question_type,interaction_mode",
    [
        ("judgment", "judgment"),
        ("single_choice", "single_choice"),
        ("multiple_choice", "multiple_choice"),
        ("evidence_tracing", "evidence_tracing"),
        ("understanding", "text"),
    ],
)
def test_validation_question_delivery_is_text_only_for_every_persisted_type(
    question_type: str,
    interaction_mode: str,
) -> None:
    task_id, question_id, _, _ = _seed_awaiting_task(suffix=f"delivery-{question_type}")
    with database.get_connection(database.get_default_database_path()) as conn:
        if question_type == "judgment":
            conn.execute(
                """
                UPDATE questions
                SET type = ?, interaction_mode = ?,
                    stem = '命题：核心概念需要结合适用条件理解。请只输入“正确”或“错误”。',
                    options_json = '[]', correct_answers_json = '["正确"]', answer = '正确'
                WHERE id = ?;
                """,
                (question_type, interaction_mode, question_id),
            )
        else:
            conn.execute(
                """
                UPDATE questions
                SET type = ?, interaction_mode = ?,
                    options_json = '[{"key":"A","text":"持久化正确文本"},{"key":"B","text":"持久化其他文本"}]',
                    correct_answers_json = '["A"]', answer = '持久化正确文本'
                WHERE id = ?;
                """,
                (question_type, interaction_mode, question_id),
            )
        conn.commit()

    response = client.get(f"/api/review-tasks/{task_id}/validation-question")

    assert response.status_code == 200
    assert response.json()["type"] == question_type
    assert response.json()["interactionMode"] == "text"
    assert response.json()["options"] == []


def test_damaged_evidence_validation_fails_closed_without_option_hints() -> None:
    task_id, question_id, _, _ = _seed_awaiting_task(suffix="evidence-safe")
    correct_evidence = "主动回忆要求学习者先尝试提取知识，再根据反馈修正理解"
    with database.get_connection(database.get_default_database_path()) as conn:
        conn.execute(
            """
            UPDATE questions
            SET type = 'evidence_tracing',
                interaction_mode = 'evidence_tracing',
                stem = '请选择最能支持结论的原文依据：主动回忆要求独立作答。',
                options_json = ?,
                correct_answers_json = '["A"]',
                answer = 'A',
                explanation = '依据片段：主动回忆要求学习者先尝试提取知识，再根据反馈修正理解'
            WHERE id = ?;
            """,
            (
                '[{"key":"A","text":"主动回忆要求学习者先尝试提取知识，再根据反馈修正理解"},'
                '{"key":"B","text":"这是相近但不能直接支持结论的干扰依据"}]',
                question_id,
            ),
        )
        conn.commit()

    safe_question = client.get(f"/api/review-tasks/{task_id}/validation-question")

    assert safe_question.status_code == 409
    assert safe_question.json()["detail"]["code"] == "QUESTION_TEXT_CONTRACT_UNAVAILABLE"
    assert correct_evidence not in safe_question.text
    assert "不能直接支持" not in safe_question.text


def test_evidence_validation_treats_structured_key_injection_as_unanswered() -> None:
    task_id, question_id, _, _ = _seed_awaiting_task(suffix="evidence-injection")
    correct_evidence = "主动回忆要求学习者先尝试提取知识，再根据反馈修正理解"
    with database.get_connection(database.get_default_database_path()) as conn:
        conn.execute(
            """
            UPDATE questions
            SET type = 'evidence_tracing',
                interaction_mode = 'evidence_tracing',
                options_json = ?,
                correct_answers_json = '["A"]',
                answer = 'A'
            WHERE id = ?;
            """,
            (
                '[{"key":"A","text":"主动回忆要求学习者先尝试提取知识，再根据反馈修正理解"},'
                '{"key":"B","text":"干扰依据"}]',
                question_id,
            ),
        )
        conn.commit()

    empty = client.post(
        f"/api/review-tasks/{task_id}/validate",
        json={"idempotencyKey": "evidence-empty-001"},
    )
    assert empty.status_code == 422

    injected = client.post(
        f"/api/review-tasks/{task_id}/validate",
        json={
            "answerPayload": {
                "selectedEvidenceKeys": ["A"],
                "selectedOptionKeys": ["A"],
                "selectedChunkIds": ["chunk-1"],
            },
            "idempotencyKey": "evidence-injection-001",
        },
    )
    assert injected.status_code == 422
    assert correct_evidence


def test_illegal_state_broken_association_and_idempotency_conflict() -> None:
    task_id, question_id, _, _ = _seed_awaiting_task(suffix="errors")
    submitted = client.post(
        f"/api/review-tasks/{task_id}/validate",
        json={"answer": "仍然错误", "idempotencyKey": "same-key-errors"},
    )
    assert submitted.status_code == 200

    reused = client.post(
        f"/api/review-tasks/{task_id}/validate",
        json={"answer": "不同答案", "idempotencyKey": "same-key-errors"},
    )
    assert reused.status_code == 409
    assert reused.json()["detail"]["code"] == "IDEMPOTENCY_KEY_REUSED"
    assert client.get(f"/api/review-tasks/{task_id}/validation-question").status_code == 409

    broken_task_id, broken_question_id, _, _ = _seed_awaiting_task(suffix="broken")
    raw = database.get_connection(database.get_default_database_path())
    try:
        raw.execute("PRAGMA foreign_keys = OFF")
        raw.execute("DELETE FROM questions WHERE id = ?", (broken_question_id,))
        raw.commit()
    finally:
        raw.close()

    broken = client.get(f"/api/review-tasks/{broken_task_id}/validation-question")
    assert broken.status_code == 409
    assert broken.json()["detail"]["code"] == "REVIEW_TASK_ASSOCIATION_BROKEN"
    assert question_id


def test_damaged_learner_text_contract_fails_closed_without_new_attempt() -> None:
    task_id, question_id, _, _ = _seed_awaiting_task(
        suffix="damaged-contract",
        question_type="judgment",
        stem="核心概念",
        answer="正确",
    )

    before = database.get_connection(database.get_default_database_path())
    try:
        initial_attempts = before.execute(
            "SELECT COUNT(*) AS count FROM answer_attempts WHERE question_id = ?",
            (question_id,),
        ).fetchone()["count"]
    finally:
        before.close()

    read = client.get(f"/api/review-tasks/{task_id}/validation-question")
    submitted = client.post(
        f"/api/review-tasks/{task_id}/validate",
        json={"answer": "正确", "idempotencyKey": "damaged-contract-001"},
    )

    assert read.status_code == submitted.status_code == 409
    assert read.json()["detail"]["code"] == "QUESTION_TEXT_CONTRACT_UNAVAILABLE"
    assert submitted.json()["detail"]["code"] == "QUESTION_TEXT_CONTRACT_UNAVAILABLE"
    with database.get_connection(database.get_default_database_path()) as conn:
        attempts = conn.execute(
            "SELECT COUNT(*) AS count FROM answer_attempts WHERE question_id = ?",
            (question_id,),
        ).fetchone()["count"]
        task = conn.execute("SELECT status FROM review_tasks WHERE id = ?", (task_id,)).fetchone()
    assert attempts == initial_attempts
    assert task["status"] == "awaiting_validation"


def test_cross_question_task_and_weakness_attempts_fail_closed_without_writes() -> None:
    task_id, question_id, weakness_id, original_attempt_id = _seed_awaiting_task(
        suffix="cross-question-attempts",
    )
    db_path = database.get_default_database_path()
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    other_question_id = "question-cross-question-attempts-other"
    other_attempt_id = "attempt-cross-question-attempts-other"
    with database.get_connection(db_path) as conn:
        task = conn.execute("SELECT * FROM review_tasks WHERE id = ?", (task_id,)).fetchone()
        assert task is not None
        insert_question(
            conn,
            id=other_question_id,
            learning_unit_id=str(task["learning_unit_id"]),
            type="concept_recall",
            stem="请说明另一条概念",
            answer="另一条概念包含完整定义",
            explanation="另一题解释",
            source_refs_json="[]",
            difficulty="basic",
            created_at=timestamp,
        )
        insert_answer_attempt(
            conn,
            id=other_attempt_id,
            question_id=other_question_id,
            user_answer="另一题错误答案",
            result="wrong",
            missing_points_json="[]",
            error_reason="错误",
            source_refs_json="[]",
            created_at=timestamp,
        )
        conn.execute(
            "UPDATE review_tasks SET source_attempt_id = ? WHERE id = ?",
            (other_attempt_id, task_id),
        )
        conn.commit()

    source_broken = client.post(
        f"/api/review-tasks/{task_id}/validate",
        json={"answer": "核心概念包含完整定义和适用条件", "idempotencyKey": "source-cross-001"},
    )
    assert source_broken.status_code == 409
    assert source_broken.json()["detail"]["code"] == "REVIEW_TASK_ASSOCIATION_BROKEN"

    with database.get_connection(db_path) as conn:
        conn.execute(
            "UPDATE review_tasks SET source_attempt_id = ? WHERE id = ?",
            (original_attempt_id, task_id),
        )
        conn.execute(
            "UPDATE weakness_items SET attempt_id = ? WHERE id = ?",
            (other_attempt_id, weakness_id),
        )
        conn.commit()

    weakness_broken = client.post(
        f"/api/review-tasks/{task_id}/validate",
        json={"answer": "核心概念包含完整定义和适用条件", "idempotencyKey": "weakness-cross-001"},
    )
    assert weakness_broken.status_code == 409
    assert weakness_broken.json()["detail"]["code"] == "REVIEW_TASK_ASSOCIATION_BROKEN"
    with database.get_connection(db_path) as conn:
        validation_count = conn.execute(
            "SELECT COUNT(*) AS count FROM review_validation_attempts WHERE review_task_id = ?",
            (task_id,),
        ).fetchone()["count"]
        attempt_count = conn.execute(
            "SELECT COUNT(*) AS count FROM answer_attempts WHERE question_id = ?",
            (question_id,),
        ).fetchone()["count"]
    assert validation_count == 0
    assert attempt_count == 1


def test_failure_after_attempt_insert_rolls_back_everything(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task_id, question_id, _, _ = _seed_awaiting_task(suffix="rollback")

    def fail_update(*args: object, **kwargs: object) -> bool:
        raise RuntimeError("forced state update failure")

    monkeypatch.setattr(review_validation_service, "update_review_task_validation", fail_update)
    with pytest.raises(RuntimeError, match="forced state update failure"):
        submit_review_validation(
            task_id,
            answer="正确",
            answer_payload=None,
            idempotency_key="rollback-request-001",
            db_path=database.get_default_database_path(),
        )

    with database.get_connection(database.get_default_database_path()) as conn:
        task = conn.execute("SELECT * FROM review_tasks WHERE id = ?", (task_id,)).fetchone()
        attempt_count = conn.execute(
            "SELECT COUNT(*) AS count FROM answer_attempts WHERE question_id = ?",
            (question_id,),
        ).fetchone()["count"]
        history_count = conn.execute(
            "SELECT COUNT(*) AS count FROM review_validation_attempts WHERE review_task_id = ?",
            (task_id,),
        ).fetchone()["count"]

    assert task is not None
    assert task["status"] == "awaiting_validation"
    assert task["validation_count"] == 0
    assert attempt_count == 1
    assert history_count == 0


def test_two_fast_identical_submissions_create_one_attempt() -> None:
    task_id, question_id, _, _ = _seed_awaiting_task(suffix="concurrent")

    def submit_once():
        return submit_review_validation(
            task_id,
            answer="正确",
            answer_payload=None,
            idempotency_key="concurrent-request-001",
            db_path=database.get_default_database_path(),
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: submit_once(), range(2)))

    assert all(result is not None for result in results)
    assert len({result.attempt_id for result in results if result is not None}) == 1
    assert {result.replayed for result in results if result is not None} == {False, True}
    with database.get_connection(database.get_default_database_path()) as conn:
        attempt_count = conn.execute(
            "SELECT COUNT(*) AS count FROM answer_attempts WHERE question_id = ?",
            (question_id,),
        ).fetchone()["count"]
    assert attempt_count == 2  # original error + one validation attempt


def test_regular_answer_reserves_write_before_replay_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task_id, question_id, _, _ = _seed_awaiting_task(suffix="answer-replay-lock")
    validation_request = {
        "answer": "正确",
        "idempotencyKey": "answer-replay-lock-001",
    }
    validated = client.post(
        f"/api/review-tasks/{task_id}/validate",
        json=validation_request,
    )
    assert validated.status_code == 200

    regular_read = Event()
    release_regular = Event()
    replay_read = Event()
    release_replay = Event()
    original_get_question = answer_service.get_question
    original_get_by_key = review_validation_service.get_review_validation_attempt_by_key

    def paused_get_question(conn: object, requested_id: str):
        row = original_get_question(conn, requested_id)
        if requested_id == question_id:
            regular_read.set()
            assert release_regular.wait(5)
        return row

    def paused_get_by_key(*args: object, **kwargs: object):
        replay_read.set()
        assert release_replay.wait(5)
        return original_get_by_key(*args, **kwargs)

    monkeypatch.setattr(answer_service, "get_question", paused_get_question)
    monkeypatch.setattr(
        review_validation_service,
        "get_review_validation_attempt_by_key",
        paused_get_by_key,
    )

    with ThreadPoolExecutor(max_workers=2) as executor:
        regular_future = executor.submit(
            answer_service.submit_answer,
            question_id,
            "新的普通错误答案",
            db_path=database.get_default_database_path(),
        )
        assert regular_read.wait(5)
        replay_future = executor.submit(
            submit_review_validation,
            task_id,
            answer=validation_request["answer"],
            answer_payload=None,
            idempotency_key=validation_request["idempotencyKey"],
            db_path=database.get_default_database_path(),
        )

        replay_reached_before_regular_commit = replay_read.wait(0.2)
        release_regular.set()
        regular_result = regular_future.result(timeout=5)
        assert replay_read.wait(5)
        release_replay.set()
        replay_result = replay_future.result(timeout=5)

    assert replay_reached_before_regular_commit is False
    assert regular_result is not None and regular_result.result == "wrong"
    assert replay_result is not None and replay_result.replayed is True
    persisted = client.get(f"/api/review-tasks/{task_id}")
    assert persisted.status_code == 200
    assert persisted.json()["status"] == "pending"


# ---------------------------------------------------------------------------
# W1b: reopening a validated ReviewTask is a Review-domain decision.
# The answering domain only supplies Attempt/Weakness facts.
# ---------------------------------------------------------------------------


def _task_row(review_task_id: str) -> dict[str, object]:
    with database.get_connection(database.get_default_database_path()) as conn:
        row = conn.execute("SELECT * FROM review_tasks WHERE id = ?", (review_task_id,)).fetchone()
    assert row is not None
    return dict(row)


def _set_task_status(review_task_id: str, status: str) -> None:
    with database.get_connection(database.get_default_database_path()) as conn:
        conn.execute("UPDATE review_tasks SET status = ? WHERE id = ?", (status, review_task_id))
        conn.commit()


def _answer_count(question_id: str) -> int:
    with database.get_connection(database.get_default_database_path()) as conn:
        return int(
            conn.execute(
                "SELECT COUNT(*) AS count FROM answer_attempts WHERE question_id = ?",
                (question_id,),
            ).fetchone()["count"]
        )


def test_first_wrong_answer_creates_the_review_task_in_the_same_write() -> None:
    """New spec (was: answering never creates a task; GET materialized it).

    The task now appears as part of the failing write, so a learner never needs
    a separate list read to own an executable task.
    """
    document_id, question_id = _seed_unanswered_question(suffix="first-failure")

    answered = client.post(f"/api/questions/{question_id}/answer", json={"answer": "完全错误"})

    assert answered.status_code == 200
    assert answered.json()["result"] == "wrong"
    weakness_item_id = answered.json()["weaknessItemId"]
    assert weakness_item_id is not None
    with database.get_connection(database.get_default_database_path()) as conn:
        tasks = conn.execute(
            "SELECT * FROM review_tasks WHERE document_id = ?", (document_id,)
        ).fetchall()
        attempts = conn.execute(
            "SELECT COUNT(*) AS count FROM answer_attempts WHERE question_id = ?",
            (question_id,),
        ).fetchone()["count"]
    assert attempts == 1
    assert len(tasks) == 1
    task = dict(tasks[0])
    assert task["weakness_item_id"] == weakness_item_id
    assert task["status"] == "pending"
    # The task points at the Attempt that created it, in that same transaction.
    assert task["source_attempt_id"] == answered.json()["attemptId"]
    # Reading the list is a pure read and yields the already-created task.
    listed = client.get(f"/api/documents/{document_id}/review-tasks")
    assert listed.json()["total"] == 1
    assert listed.json()["tasks"][0]["sourceAttemptId"] == answered.json()["attemptId"]


def test_created_task_failure_rolls_back_attempt_weakness_and_task(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, question_id = _seed_unanswered_question(suffix="create-rollback")
    original = review_task_service.ensure_review_task_for_weakness_in_connection
    inserted: list[str] = []

    def fail_after_insert(conn, weakness_item_id: str):
        row = original(conn, weakness_item_id)
        inserted.append(str(row["id"]) if row is not None else "missing")
        raise RuntimeError("injected after review task insert")

    monkeypatch.setattr(
        review_task_service,
        "ensure_review_task_for_weakness_in_connection",
        fail_after_insert,
    )
    with pytest.raises(RuntimeError, match="injected after review task insert"):
        answer_service.submit_answer(
            question_id,
            "完全错误",
            db_path=database.get_default_database_path(),
        )

    # The insert really happened before the failure...
    assert len(inserted) == 1 and inserted[0] != "missing"
    # ...and the whole write rolled back with it.
    assert _answer_count(question_id) == 0
    with database.get_connection(database.get_default_database_path()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM weakness_items").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM review_tasks").fetchone()[0] == 0


def test_real_task_insert_failure_aborts_the_whole_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A genuine insert failure must not be mistaken for "no task".

    Regression: an unconditional ``except sqlite3.IntegrityError: pass`` let a
    real failure (id collision, missing foreign key, ...) look like a missing
    task, so the failing answer committed without its review task.
    """
    _, question_id = _seed_unanswered_question(suffix="insert-failure")

    def fail_insert(conn, weakness: object) -> None:
        raise sqlite3.IntegrityError("injected constraint failure")

    monkeypatch.setattr(review_task_service, "_insert_for_weakness", fail_insert)
    with pytest.raises(sqlite3.IntegrityError, match="injected constraint failure"):
        answer_service.submit_answer(
            question_id,
            "完全错误",
            db_path=database.get_default_database_path(),
        )

    assert _answer_count(question_id) == 0
    with database.get_connection(database.get_default_database_path()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM weakness_items").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM review_tasks").fetchone()[0] == 0


def _seed_taskless_weakness(*, suffix: str) -> tuple[str, str]:
    """Legacy fact: a WeaknessItem that predates write-path task creation."""
    document_id, question_id = _seed_unanswered_question(suffix=suffix)
    db_path = database.get_default_database_path()
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    attempt_id = f"attempt-{suffix}"
    weakness_id = f"weakness-{suffix}"
    with database.get_connection(db_path) as conn:
        insert_answer_attempt(
            conn,
            id=attempt_id,
            question_id=question_id,
            user_answer="完全错误",
            result="wrong",
            missing_points_json="[]",
            error_reason="错误原因",
            source_refs_json="[]",
            created_at=timestamp,
        )
        insert_weakness_item(
            conn,
            id=weakness_id,
            document_id=document_id,
            learning_unit_id=f"lu-{suffix}",
            question_id=question_id,
            attempt_id=attempt_id,
            concept="遗留概念",
            missing_point="遗留遗漏点",
            error_reason="错误原因",
            source_refs_json="[]",
            review_status="pending",
            created_at=timestamp,
            updated_at=timestamp,
        )
        conn.commit()
    with database.get_connection(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM review_tasks").fetchone()[0] == 0
    return document_id, weakness_id


def test_lost_unique_race_is_still_treated_as_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The benign case stays benign: if the winner's row is visible, reuse it.

    The helper only tolerates an IntegrityError when the task for that
    WeaknessItem is readable afterwards (the UNIQUE race lost to a concurrent
    writer). Every other integrity failure is re-raised.
    """
    _, weakness_id = _seed_taskless_weakness(suffix="unique-race")
    db_path = database.get_default_database_path()
    original = review_task_service._insert_for_weakness

    def insert_then_lose(conn, weakness) -> None:
        # The concurrent winner's row is now visible in this transaction.
        original(conn, weakness)
        raise sqlite3.IntegrityError(
            "UNIQUE constraint failed: review_tasks.weakness_item_id"
        )

    monkeypatch.setattr(review_task_service, "_insert_for_weakness", insert_then_lose)
    with database.get_connection(db_path) as conn:
        try:
            conn.execute("BEGIN IMMEDIATE;")
            row = review_task_service.ensure_review_task_for_weakness_in_connection(
                conn, weakness_id
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    assert row is not None
    assert str(row["weakness_item_id"]) == weakness_id
    with database.get_connection(db_path) as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM review_tasks WHERE weakness_item_id = ?", (weakness_id,)
            ).fetchone()[0]
            == 1
        )


def test_reconcile_propagates_a_real_insert_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    """Reconcile must roll back and raise, not silently skip a real failure."""
    document_id, _ = _seed_taskless_weakness(suffix="reconcile-failure")
    db_path = database.get_default_database_path()

    def fail_insert(conn, weakness: object) -> None:
        raise sqlite3.IntegrityError("injected reconcile constraint failure")

    monkeypatch.setattr(review_task_service, "_insert_for_weakness", fail_insert)
    with pytest.raises(sqlite3.IntegrityError, match="injected reconcile constraint failure"):
        review_task_service.reconcile_review_tasks_for_document(document_id, db_path=db_path)

    with database.get_connection(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM review_tasks").fetchone()[0] == 0


def test_repeated_wrong_answers_keep_one_task_on_the_latest_attempt() -> None:
    document_id, question_id = _seed_unanswered_question(suffix="repeat-wrong")
    first = client.post(f"/api/questions/{question_id}/answer", json={"answer": "完全错误"})
    assert first.status_code == 200
    with database.get_connection(database.get_default_database_path()) as conn:
        created = dict(conn.execute("SELECT * FROM review_tasks").fetchone())

    second = client.post(f"/api/questions/{question_id}/answer", json={"answer": "还是完全错误"})

    assert second.status_code == 200 and second.json()["result"] == "wrong"
    with database.get_connection(database.get_default_database_path()) as conn:
        rows = conn.execute(
            "SELECT * FROM review_tasks WHERE document_id = ?", (document_id,)
        ).fetchall()
    assert len(rows) == 1
    task = dict(rows[0])
    assert task["id"] == created["id"]
    assert task["source_attempt_id"] == second.json()["attemptId"]
    assert task["source_attempt_id"] != created["source_attempt_id"]
    assert task["status"] == "pending"
    assert task["validation_count"] == created["validation_count"] == 0
    assert task["validation_attempt_id"] is None
    assert task["validated_at"] is None
    assert _answer_count(question_id) == 2


def test_pending_task_keeps_status_and_advances_source_attempt() -> None:
    task_id, question_id, weakness_id, original_attempt_id = _seed_awaiting_task(
        suffix="pending-preserved"
    )
    _set_task_status(task_id, "pending")

    answered = client.post(f"/api/questions/{question_id}/answer", json={"answer": "仍然完全错误"})

    assert answered.status_code == 200
    assert answered.json()["result"] == "wrong"
    task = _task_row(task_id)
    assert task["status"] == "pending"
    assert task["source_attempt_id"] == answered.json()["attemptId"]
    assert task["source_attempt_id"] != original_attempt_id
    with database.get_connection(database.get_default_database_path()) as conn:
        weakness = conn.execute(
            "SELECT attempt_id FROM weakness_items WHERE id = ?", (weakness_id,)
        ).fetchone()
    assert weakness["attempt_id"] == task["source_attempt_id"]


@pytest.mark.parametrize("status", ["in_progress", "awaiting_validation"])
def test_unvalidated_task_status_is_preserved_on_new_failure(status: str) -> None:
    task_id, question_id, weakness_id, original_attempt_id = _seed_awaiting_task(
        suffix=f"preserved-{status}"
    )
    _set_task_status(task_id, status)
    before = _task_row(task_id)

    answered = client.post(f"/api/questions/{question_id}/answer", json={"answer": "仍然完全错误"})

    assert answered.status_code == 200
    assert answered.json()["result"] == "wrong"
    task = _task_row(task_id)
    # Pins the current behaviour: only `validated` reopens.
    assert task["status"] == status
    assert task["source_attempt_id"] == answered.json()["attemptId"]
    assert task["source_attempt_id"] != original_attempt_id
    assert task["validation_count"] == before["validation_count"]
    assert task["validation_attempt_id"] == before["validation_attempt_id"]
    with database.get_connection(database.get_default_database_path()) as conn:
        weakness = conn.execute(
            "SELECT attempt_id FROM weakness_items WHERE id = ?", (weakness_id,)
        ).fetchone()
    assert weakness["attempt_id"] == task["source_attempt_id"]


def test_reopen_preserves_validation_history_columns_and_rows() -> None:
    task_id, question_id, _, _ = _seed_awaiting_task(suffix="reopen-history")
    validated = client.post(
        f"/api/review-tasks/{task_id}/validate",
        json={"answer": "正确", "idempotencyKey": "reopen-history-001"},
    )
    assert validated.status_code == 200
    assert validated.json()["taskStatus"] == "validated"
    before = _task_row(task_id)
    with database.get_connection(database.get_default_database_path()) as conn:
        history_before = conn.execute(
            "SELECT COUNT(*) AS count FROM review_validation_attempts WHERE review_task_id = ?",
            (task_id,),
        ).fetchone()["count"]
    assert history_before == 1

    answered = client.post(f"/api/questions/{question_id}/answer", json={"answer": "新的普通错误答案"})

    assert answered.status_code == 200
    assert answered.json()["result"] == "wrong"
    after = _task_row(task_id)
    assert after["status"] == "pending"
    assert after["source_attempt_id"] == answered.json()["attemptId"]
    # Reopening is a status-only transition: validation history is preserved.
    for column in (
        "validation_attempt_id",
        "validation_count",
        "validation_result",
        "validated_at",
        "action_completed_at",
        "started_at",
        "created_at",
    ):
        assert after[column] == before[column], column
    with database.get_connection(database.get_default_database_path()) as conn:
        history_after = conn.execute(
            "SELECT COUNT(*) AS count FROM review_validation_attempts WHERE review_task_id = ?",
            (task_id,),
        ).fetchone()["count"]
    assert history_after == history_before


def test_review_evidence_write_failure_rolls_back_the_whole_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task_id, question_id, weakness_id, _ = _seed_awaiting_task(suffix="evidence-rollback")
    validated = client.post(
        f"/api/review-tasks/{task_id}/validate",
        json={"answer": "正确", "idempotencyKey": "evidence-rollback-001"},
    )
    assert validated.status_code == 200
    task_before = _task_row(task_id)
    attempts_before = _answer_count(question_id)
    with database.get_connection(database.get_default_database_path()) as conn:
        weakness_before = dict(
            conn.execute("SELECT * FROM weakness_items WHERE id = ?", (weakness_id,)).fetchone()
        )

    original = review_task_service.sync_review_task_evidence_in_connection

    def fail_after_write(*args: object, **kwargs: object):
        original(*args, **kwargs)
        raise RuntimeError("injected after review evidence write")

    monkeypatch.setattr(
        review_task_service,
        "sync_review_task_evidence_in_connection",
        fail_after_write,
    )
    with pytest.raises(RuntimeError, match="injected after review evidence write"):
        answer_service.submit_answer(
            question_id,
            "新的普通错误答案",
            db_path=database.get_default_database_path(),
        )

    assert _answer_count(question_id) == attempts_before
    assert _task_row(task_id) == task_before
    with database.get_connection(database.get_default_database_path()) as conn:
        weakness_after = dict(
            conn.execute("SELECT * FROM weakness_items WHERE id = ?", (weakness_id,)).fetchone()
        )
    assert weakness_after == weakness_before
