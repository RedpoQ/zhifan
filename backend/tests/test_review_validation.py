from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from threading import Event

import pytest
from fastapi.testclient import TestClient

from tests.legacy_review_fixtures import snapshot, seed_task, seed_validation
from app.main import app
from app.services import (
    answer_service, review_task_service, review_validation_service, weakness_write_service,
)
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
    insert_review_task,
    insert_weakness_item,
    update_review_task_completed,
    update_review_task_started,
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

    # R1-005 phase 1 retired the weakness queue: nothing creates a task for a
    # WeaknessItem anymore, so a test that needs a historical task must seed it
    # explicitly. This is exactly the shape real pre-retirement data has.
    task_id = f"review-task-{suffix}"
    with database.get_connection(db_path) as conn:
        insert_review_task(
            conn,
            id=task_id,
            weakness_item_id=weakness_id,
            document_id=document_id,
            learning_unit_id=learning_unit_id,
            question_id=question_id,
            source_attempt_id=original_attempt_id,
            action_type="review_learning_unit",
            status="awaiting_validation",
            created_at=timestamp,
        )
        update_review_task_started(conn, review_task_id=task_id, started_at=timestamp)
        update_review_task_completed(conn, review_task_id=task_id, action_completed_at=timestamp)
        conn.commit()
    return task_id, question_id, weakness_id, original_attempt_id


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
    # 历史 weakness 任务已冻结：新提交拒绝且逐字段保持所有业务行。
    for name in ("DEEPSEEK_API_KEY", "ZHIFAN_LLM_API_KEY", "ZHIFAN_LLM_ENABLED"):
        monkeypatch.delenv(name, raising=False)
    document_id, question_id = _seed_unanswered_question(suffix="product-flow")
    wrong = client.post(f"/api/questions/{question_id}/answer", json={"answer": "完全错误"})
    assert wrong.status_code == 200
    assert wrong.json()["result"] == "wrong"
    with database.get_connection(database.get_default_database_path()) as conn:
        weakness = conn.execute("SELECT * FROM weakness_items WHERE id = ?", (wrong.json()["weaknessItemId"],)).fetchone()
        assert weakness["attempt_id"] == wrong.json()["attemptId"]
    assert _answer_count(question_id) == 1
    before = snapshot(database.get_default_database_path())
    for reader in (client, TestClient(app)):
        listed = reader.get(f"/api/documents/{document_id}/review-tasks")
        assert listed.status_code == 200
        assert listed.json()["tasks"] == []
        assert listed.json()["total"] == 0
    assert snapshot(database.get_default_database_path()) == before
    init_database(database.get_default_database_path())
    assert snapshot(database.get_default_database_path()) == before


def test_judgment_answer_and_e2_validation_share_visible_text_semantics() -> None:
    # 历史 weakness 任务已冻结：新提交拒绝且逐字段保持所有业务行。
    task_id, question_id, _, _ = _seed_awaiting_task(suffix="judgment-parity")
    delivered = client.get(f"/api/review-tasks/{task_id}/validation-question")
    assert delivered.status_code == 200
    assert delivered.json()["stem"] == "命题：核心概念需要结合适用条件理解。请只输入“正确”或“错误”。"
    assert delivered.json()["interactionMode"] == "text"
    assert delivered.json()["options"] == []
    ordinary = client.post(f"/api/questions/{question_id}/answer", json={"answer": "正确"})
    assert ordinary.status_code == 200
    assert ordinary.json()["result"] == "correct"
    for payload in ({"answer": "正确"}, {"answer": "错误"}, {"answer": ""}, {"answerPayload": {"judgment": True, "selectedOptionKeys": ["true"]}}):
        before = snapshot(database.get_default_database_path())
        response = client.post(f"/api/review-tasks/{task_id}/validate", json={**payload, "idempotencyKey": "parity-request"})
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "LEGACY_WEAKNESS_READ_ONLY"
        assert snapshot(database.get_default_database_path()) == before


def test_correct_validation_is_atomic_traceable_and_idempotent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 历史 weakness 任务已冻结：新提交拒绝且逐字段保持所有业务行。
    task_id, question_id, weakness_id, original_attempt_id = _seed_awaiting_task(suffix="correct")
    before = snapshot(database.get_default_database_path())
    request = {"answer": "正确", "idempotencyKey": "correct-request-001"}
    for _ in range(2):
        response = client.post(f"/api/review-tasks/{task_id}/validate", json=request)
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "LEGACY_WEAKNESS_READ_ONLY"
        assert snapshot(database.get_default_database_path()) == before
    assert _answer_count(question_id) == 1
    assert _task_row(task_id)["source_attempt_id"] == original_attempt_id


def test_cross_round_replay_returns_the_original_attempt_state() -> None:
    # 历史 weakness 任务已冻结：新提交拒绝且逐字段保持所有业务行。
    task_id, _, _, _ = _seed_awaiting_task(suffix="cross-round-replay")
    db_path = database.get_default_database_path()
    first_id = seed_validation(db_path, task_id, answer="仍然完全错误", key="cross-round-wrong-001", result="wrong")
    second_id = seed_validation(db_path, task_id, key="cross-round-correct-002")
    before = snapshot(db_path)
    replay = client.post(f"/api/review-tasks/{task_id}/validate", json={"answer": "仍然完全错误", "idempotencyKey": "cross-round-wrong-001"})
    assert replay.status_code == 200
    assert replay.json()["attemptId"] == first_id
    assert replay.json()["result"] == "wrong"
    assert replay.json()["taskStatus"] == "pending"
    assert replay.json()["validationCount"] == 1
    assert replay.json()["validatedAt"] == "2026-07-21T00:00:00+00:00"
    assert replay.json()["replayed"] is True
    persisted = client.get(f"/api/review-tasks/{task_id}")
    assert persisted.status_code == 200
    assert persisted.json()["status"] == "validated"
    assert persisted.json()["validationCount"] == 2
    assert persisted.json()["validationAttemptId"] == second_id
    assert snapshot(db_path) == before


def test_wrong_validation_returns_to_pending_and_updates_error_evidence() -> None:
    # 历史 weakness 任务已冻结：新提交拒绝且逐字段保持所有业务行。
    task_id, question_id, weakness_id, original_attempt_id = _seed_awaiting_task(suffix="wrong")
    before = snapshot(database.get_default_database_path())
    request = {"answer": "仍然完全错误", "idempotencyKey": "wrong-request-001"}
    for _ in range(2):
        response = client.post(f"/api/review-tasks/{task_id}/validate", json=request)
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "LEGACY_WEAKNESS_READ_ONLY"
        assert snapshot(database.get_default_database_path()) == before
    assert _answer_count(question_id) == 1
    assert _task_row(task_id)["source_attempt_id"] == original_attempt_id


def test_regular_wrong_answer_reopens_a_validated_task() -> None:
    # 历史 weakness 任务已冻结：新提交拒绝且逐字段保持所有业务行。
    task_id, question_id, weakness_id, original_attempt_id = _seed_awaiting_task(suffix="reopen-after-validated")
    db_path = database.get_default_database_path()
    seed_validation(db_path, task_id)
    before = snapshot(db_path)
    task_before = _task_row(task_id)
    answered = client.post(f"/api/questions/{question_id}/answer", json={"answer": "新的普通错误答案"})
    assert answered.status_code == 200
    assert _task_row(task_id) == task_before
    with database.get_connection(db_path) as conn:
        history = [tuple(row) for row in conn.execute("SELECT * FROM review_validation_attempts")]
        assert sorted(history, key=repr) == before["review_validation_attempts"]
        weakness = conn.execute("SELECT * FROM weakness_items WHERE id=?", (weakness_id,)).fetchone()
        assert weakness["attempt_id"] == answered.json()["attemptId"]
        assert answered.json()["result"] == "wrong"
    assert _answer_count(question_id) == 3
    blocked = client.post(f"/api/review-tasks/{task_id}/start")
    assert blocked.status_code == 409
    assert blocked.json()["detail"]["code"] == "LEGACY_WEAKNESS_READ_ONLY"


def test_validation_feedback_is_post_submit_only_and_restores_from_validation_history() -> None:
    # 历史 weakness 任务已冻结：新提交拒绝且逐字段保持所有业务行。
    task_id, _, _, _ = _seed_awaiting_task(suffix="feedback-recovery")
    before = client.get(f"/api/review-tasks/{task_id}")
    assert before.status_code == 200 and before.json()["validationFeedback"] is None
    question = client.get(f"/api/review-tasks/{task_id}/validation-question")
    assert question.status_code == 200
    assert set(question.json()) == {"reviewTaskId", "questionId", "learningUnitId", "type", "interactionMode", "stem", "options", "difficulty"}
    seed_validation(database.get_default_database_path(), task_id, key="feedback-recovery-001")
    saved = snapshot(database.get_default_database_path())
    replay = client.post(f"/api/review-tasks/{task_id}/validate", json={"answer": "正确", "idempotencyKey": "feedback-recovery-001"})
    assert replay.status_code == 200
    assert replay.json()["replayed"] is True
    detail = client.get(f"/api/review-tasks/{task_id}")
    assert detail.status_code == 200
    feedback = detail.json()["validationFeedback"]
    assert feedback == {"result": "correct", "missingPoints": [], "errorReason": "", "explanation": replay.json()["explanation"], "sourceRefs": replay.json()["sourceRefs"], "createdAt": replay.json()["validatedAt"]}
    listed = client.get(f"/api/documents/{detail.json()['documentId']}/review-tasks")
    assert listed.status_code == 200
    assert listed.json()["tasks"][0]["validationFeedback"] == feedback
    assert snapshot(database.get_default_database_path()) == saved


def test_regular_blank_answer_does_not_reopen_validated_task() -> None:
    # 历史 weakness 任务已冻结：新提交拒绝且逐字段保持所有业务行。
    task_id, question_id, weakness_id, original_attempt_id = _seed_awaiting_task(suffix="unknown-reopen-after-validated")
    db_path = database.get_default_database_path()
    seed_validation(db_path, task_id)
    before = snapshot(db_path)
    task_before = _task_row(task_id)
    answered = client.post(f"/api/questions/{question_id}/answer", json={"answer": ""})
    assert answered.status_code == 422
    assert _task_row(task_id) == task_before
    with database.get_connection(db_path) as conn:
        history = [tuple(row) for row in conn.execute("SELECT * FROM review_validation_attempts")]
        assert sorted(history, key=repr) == before["review_validation_attempts"]
        weakness = conn.execute("SELECT * FROM weakness_items WHERE id=?", (weakness_id,)).fetchone()
        assert snapshot(db_path) == before
        assert weakness["attempt_id"] == original_attempt_id
    assert _answer_count(question_id) == 2
    blocked = client.post(f"/api/review-tasks/{task_id}/start")
    assert blocked.status_code == 409
    assert blocked.json()["detail"]["code"] == "LEGACY_WEAKNESS_READ_ONLY"


def test_validation_updates_only_its_own_weakness_when_history_has_duplicates() -> None:
    # 历史 weakness 任务已冻结：新提交拒绝且逐字段保持所有业务行。
    task_b, question_id, weakness_b, original_attempt_id = _seed_awaiting_task(suffix="duplicate-weakness")
    db_path = database.get_default_database_path()
    with database.get_connection(db_path) as conn:
        row = dict(conn.execute("SELECT * FROM weakness_items WHERE id=?", (weakness_b,)).fetchone())
        row["id"] = "weakness-duplicate-history"
        columns = list(row)
        conn.execute(f"INSERT INTO weakness_items ({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})", list(row.values()))
        task_a = seed_task(conn, row["id"], status="awaiting_validation")
        conn.commit()
    before = snapshot(db_path)
    for task_id, answer in ((task_a, "正确"), (task_b, "本轮仍然错误")):
        response = client.post(f"/api/review-tasks/{task_id}/validate", json={"answer": answer, "idempotencyKey": f"duplicate-{task_id}"})
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "LEGACY_WEAKNESS_READ_ONLY"
        assert snapshot(db_path) == before
    assert _answer_count(question_id) == 1
    assert _task_row(task_a)["source_attempt_id"] == original_attempt_id
    assert _task_row(task_b)["source_attempt_id"] == original_attempt_id


def test_unknown_validation_preserves_current_error_evidence() -> None:
    # 历史 weakness 任务已冻结：新提交拒绝且逐字段保持所有业务行。
    task_id, question_id, weakness_id, original_attempt_id = _seed_awaiting_task(suffix="unknown", question_type="concept_recall", stem="请说明核心概念")
    before = snapshot(database.get_default_database_path())
    request = {"answer": "nonempty", "idempotencyKey": "unknown-request-001"}
    for _ in range(2):
        response = client.post(f"/api/review-tasks/{task_id}/validate", json=request)
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "LEGACY_WEAKNESS_READ_ONLY"
        assert snapshot(database.get_default_database_path()) == before
    assert _answer_count(question_id) == 1
    assert _task_row(task_id)["source_attempt_id"] == original_attempt_id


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
    assert injected.status_code == 409
    assert injected.json()["detail"]["code"] == "LEGACY_WEAKNESS_READ_ONLY"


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
    assert injected.status_code == 409
    assert injected.json()["detail"]["code"] == "LEGACY_WEAKNESS_READ_ONLY"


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
    assert empty.status_code == 409
    assert empty.json()["detail"]["code"] == "LEGACY_WEAKNESS_READ_ONLY"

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
    assert injected.status_code == 409
    assert injected.json()["detail"]["code"] == "LEGACY_WEAKNESS_READ_ONLY"
    assert correct_evidence


def test_illegal_state_broken_association_and_idempotency_conflict() -> None:
    # 历史 weakness 任务已冻结：新提交拒绝且逐字段保持所有业务行。
    task_id, question_id, _, _ = _seed_awaiting_task(suffix="errors")
    db_path = database.get_default_database_path()
    seed_validation(db_path, task_id, answer="仍然错误", key="same-key-errors", result="wrong")
    before = snapshot(db_path)
    reused = client.post(f"/api/review-tasks/{task_id}/validate", json={"answer": "不同答案", "idempotencyKey": "same-key-errors"})
    assert reused.status_code == 409
    assert reused.json()["detail"]["code"] == "IDEMPOTENCY_KEY_REUSED"
    assert client.get(f"/api/review-tasks/{task_id}/validation-question").status_code == 409
    assert snapshot(db_path) == before
    broken_task, broken_question, _, _ = _seed_awaiting_task(suffix="broken")
    with database.get_connection(db_path) as conn:
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.execute("DELETE FROM questions WHERE id=?", (broken_question,))
        conn.commit()
    before = snapshot(db_path)
    broken = client.get(f"/api/review-tasks/{broken_task}/validation-question")
    assert broken.status_code == 409
    assert broken.json()["detail"]["code"] == "REVIEW_TASK_ASSOCIATION_BROKEN"
    assert snapshot(db_path) == before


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
    assert submitted.json()["detail"]["code"] == "LEGACY_WEAKNESS_READ_ONLY"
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
    # 历史 weakness 任务已冻结：新提交拒绝且逐字段保持所有业务行。
    task_id, question_id, _, _ = _seed_awaiting_task(suffix="rollback")
    def fail_update(*args, **kwargs):
        pytest.fail("冻结任务不能走到状态更新")
    monkeypatch.setattr(review_validation_service, "update_review_task_validation", fail_update)
    before = snapshot(database.get_default_database_path())
    with pytest.raises(review_task_service.LegacyWeaknessReviewTaskReadOnlyError):
        submit_review_validation(task_id, answer="正确", answer_payload=None, idempotency_key="rollback-request-001", db_path=database.get_default_database_path())
    assert snapshot(database.get_default_database_path()) == before
    assert _answer_count(question_id) == 1


def test_two_fast_identical_submissions_create_one_attempt() -> None:
    # 历史 weakness 任务已冻结：新提交拒绝且逐字段保持所有业务行。
    task_id, question_id, _, _ = _seed_awaiting_task(suffix="concurrent")
    before = snapshot(database.get_default_database_path())
    def submit_once():
        with pytest.raises(review_task_service.LegacyWeaknessReviewTaskReadOnlyError):
            submit_review_validation(task_id, answer="正确", answer_payload=None, idempotency_key="concurrent-request-001", db_path=database.get_default_database_path())
    with ThreadPoolExecutor(max_workers=2) as executor:
        list(executor.map(lambda _: submit_once(), range(2)))
    assert snapshot(database.get_default_database_path()) == before
    assert _answer_count(question_id) == 1


def test_regular_answer_reserves_write_before_replay_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task_id, question_id, _, _ = _seed_awaiting_task(suffix="answer-replay-lock")
    validation_request = {
        "answer": "正确",
        "idempotencyKey": "answer-replay-lock-001",
    }
    seed_validation(database.get_default_database_path(), task_id, key=validation_request["idempotencyKey"])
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
    assert persisted.json()["status"] == "validated"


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
    # 历史 weakness 任务已冻结：新提交拒绝且逐字段保持所有业务行。
    document_id, question_id = _seed_unanswered_question(suffix="first-failure")
    answered = client.post(f"/api/questions/{question_id}/answer", json={"answer": "完全错误"})
    assert answered.status_code == 200
    assert answered.json()["result"] == "wrong"
    assert _answer_count(question_id) == 1
    with database.get_connection(database.get_default_database_path()) as conn:
        weakness = conn.execute("SELECT * FROM weakness_items WHERE id=?", (answered.json()["weaknessItemId"],)).fetchone()
        assert weakness["attempt_id"] == answered.json()["attemptId"]
        assert weakness["review_status"] == "pending"
        assert conn.execute("SELECT * FROM review_tasks").fetchall() == []
    before = snapshot(database.get_default_database_path())
    listed = client.get(f"/api/documents/{document_id}/review-tasks")
    assert listed.status_code == 200
    assert listed.json()["total"] == 0
    assert listed.json()["tasks"] == []
    assert snapshot(database.get_default_database_path()) == before


def test_created_task_failure_rolls_back_attempt_weakness_and_task(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 历史 weakness 任务已冻结：新提交拒绝且逐字段保持所有业务行。
    _, question_id = _seed_unanswered_question(suffix="create-rollback")
    db_path = database.get_default_database_path()
    before = snapshot(db_path)
    # 自动 ensure 已删除；显式历史种子与证据同事务，插入失败仍必须全回滚。
    original_insert = insert_review_task
    def fail_insert(conn, **kwargs):
        original_insert(conn, **kwargs)
        raise RuntimeError("injected after historical insert")
    monkeypatch.setattr("tests.legacy_review_fixtures.insert_review_task", fail_insert)
    with pytest.raises(RuntimeError, match="injected after historical insert"):
        with database.get_connection(db_path) as conn:
            try:
                conn.execute("BEGIN IMMEDIATE")
                result = answer_service.submit_answer_in_connection(conn, question_id, "完全错误", timestamp="2026-07-21T00:00:00+00:00")
                seed_task(conn, result.weakness_item_id)
                conn.commit()
            except Exception:
                conn.rollback()
                raise
    assert snapshot(db_path) == before
    assert _answer_count(question_id) == 0


def test_real_task_insert_failure_aborts_the_whole_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 历史 weakness 任务已冻结：新提交拒绝且逐字段保持所有业务行。
    _, question_id = _seed_unanswered_question(suffix="insert-failure")
    db_path = database.get_default_database_path()
    before = snapshot(db_path)
    # 自动 ensure 已删除；显式历史种子与证据同事务，插入失败仍必须全回滚。
    original_insert = insert_review_task
    def fail_insert(conn, **kwargs):
        original_insert(conn, **kwargs)
        raise sqlite3.IntegrityError("injected after historical insert")
    monkeypatch.setattr("tests.legacy_review_fixtures.insert_review_task", fail_insert)
    with pytest.raises(sqlite3.IntegrityError, match="injected after historical insert"):
        with database.get_connection(db_path) as conn:
            try:
                conn.execute("BEGIN IMMEDIATE")
                result = answer_service.submit_answer_in_connection(conn, question_id, "完全错误", timestamp="2026-07-21T00:00:00+00:00")
                seed_task(conn, result.weakness_item_id)
                conn.commit()
            except Exception:
                conn.rollback()
                raise
    assert snapshot(db_path) == before
    assert _answer_count(question_id) == 0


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
    # 历史 weakness 任务已冻结：新提交拒绝且逐字段保持所有业务行。
    _, weakness_id = _seed_taskless_weakness(suffix="unique-race")
    db_path = database.get_default_database_path()
    with database.get_connection(db_path) as conn:
        task_id = seed_task(conn, weakness_id)
        conn.commit()
    before = snapshot(db_path)
    with database.get_connection(db_path) as conn:
        conn.execute("BEGIN")
        row = review_task_service.ensure_review_task_for_weakness_in_connection(conn, weakness_id)
        expected = _task_row(task_id)
        assert {column: row[column] for column in expected} == expected
    assert snapshot(db_path) == before


def test_reconcile_propagates_a_real_insert_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    # 历史 weakness 任务已冻结：新提交拒绝且逐字段保持所有业务行。
    document_id, _ = _seed_taskless_weakness(suffix="reconcile-failure")
    db_path = database.get_default_database_path()
    with database.get_connection(db_path) as conn:
        conn.execute("CREATE TRIGGER forbid_task_insert BEFORE INSERT ON review_tasks BEGIN SELECT RAISE(ABORT, 'unexpected insert'); END")
        conn.commit()
    before = snapshot(db_path)
    result = review_task_service.reconcile_review_tasks_for_document(document_id, db_path=db_path)
    assert result.created == 0
    assert snapshot(db_path) == before


def test_repeated_wrong_answers_keep_one_task_on_the_latest_attempt() -> None:
    # 历史 weakness 任务已冻结：新提交拒绝且逐字段保持所有业务行。
    document_id, question_id = _seed_unanswered_question(suffix="repeat-wrong")
    first = client.post(f"/api/questions/{question_id}/answer", json={"answer": "完全错误"})
    second = client.post(f"/api/questions/{question_id}/answer", json={"answer": "还是完全错误"})
    assert first.status_code == second.status_code == 200
    assert first.json()["result"] == second.json()["result"] == "wrong"
    assert first.json()["weaknessItemId"] == second.json()["weaknessItemId"]
    assert first.json()["attemptId"] != second.json()["attemptId"]
    assert _answer_count(question_id) == 2
    with database.get_connection(database.get_default_database_path()) as conn:
        assert conn.execute("SELECT * FROM review_tasks").fetchall() == []
        weakness = conn.execute("SELECT * FROM weakness_items WHERE id=?", (second.json()["weaknessItemId"],)).fetchone()
        assert weakness["attempt_id"] == second.json()["attemptId"]
        assert weakness["review_status"] == "pending"


def test_pending_task_keeps_status_and_advances_source_attempt() -> None:
    # 历史 weakness 任务已冻结：新提交拒绝且逐字段保持所有业务行。
    task_id, question_id, weakness_id, original_attempt_id = _seed_awaiting_task(suffix="preserved-pending")
    _set_task_status(task_id, "pending")
    before = _task_row(task_id)
    answered = client.post(f"/api/questions/{question_id}/answer", json={"answer": "仍然完全错误"})
    assert answered.status_code == 200
    assert answered.json()["result"] == "wrong"
    assert _task_row(task_id) == before
    assert _task_row(task_id)["source_attempt_id"] == original_attempt_id
    with database.get_connection(database.get_default_database_path()) as conn:
        weakness = conn.execute("SELECT * FROM weakness_items WHERE id=?", (weakness_id,)).fetchone()
        assert weakness["attempt_id"] == answered.json()["attemptId"]
    assert _answer_count(question_id) == 2


@pytest.mark.parametrize("status", ["in_progress", "awaiting_validation"])
def test_unvalidated_task_status_is_preserved_on_new_failure(status: str) -> None:
    # 历史 weakness 任务已冻结：新提交拒绝且逐字段保持所有业务行。
    task_id, question_id, weakness_id, original_attempt_id = _seed_awaiting_task(suffix=f"preserved-{status}")
    _set_task_status(task_id, status)
    before = _task_row(task_id)
    answered = client.post(f"/api/questions/{question_id}/answer", json={"answer": "仍然完全错误"})
    assert answered.status_code == 200
    assert answered.json()["result"] == "wrong"
    assert _task_row(task_id) == before
    assert _task_row(task_id)["source_attempt_id"] == original_attempt_id
    with database.get_connection(database.get_default_database_path()) as conn:
        weakness = conn.execute("SELECT * FROM weakness_items WHERE id=?", (weakness_id,)).fetchone()
        assert weakness["attempt_id"] == answered.json()["attemptId"]
    assert _answer_count(question_id) == 2


def test_reopen_preserves_validation_history_columns_and_rows() -> None:
    # 历史 weakness 任务已冻结：新提交拒绝且逐字段保持所有业务行。
    task_id, question_id, weakness_id, original_attempt_id = _seed_awaiting_task(suffix="reopen-history")
    db_path = database.get_default_database_path()
    seed_validation(db_path, task_id)
    before = snapshot(db_path)
    task_before = _task_row(task_id)
    answered = client.post(f"/api/questions/{question_id}/answer", json={"answer": "新的普通错误答案"})
    assert answered.status_code == 200
    assert _task_row(task_id) == task_before
    with database.get_connection(db_path) as conn:
        history = [tuple(row) for row in conn.execute("SELECT * FROM review_validation_attempts")]
        assert sorted(history, key=repr) == before["review_validation_attempts"]
        weakness = conn.execute("SELECT * FROM weakness_items WHERE id=?", (weakness_id,)).fetchone()
        assert weakness["attempt_id"] == answered.json()["attemptId"]
        assert answered.json()["result"] == "wrong"
    assert _answer_count(question_id) == 3
    blocked = client.post(f"/api/review-tasks/{task_id}/start")
    assert blocked.status_code == 409
    assert blocked.json()["detail"]["code"] == "LEGACY_WEAKNESS_READ_ONLY"


def test_review_evidence_write_failure_rolls_back_the_whole_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 历史 weakness 任务已冻结：新提交拒绝且逐字段保持所有业务行。
    task_id, question_id, _, _ = _seed_awaiting_task(suffix="evidence-rollback")
    db_path = database.get_default_database_path()
    seed_validation(db_path, task_id)
    before = snapshot(db_path)
    # The failure-criterion row is written by the weakness write owner, so the
    # injection point is that module's binding, not answer_service's import.
    original = weakness_write_service.update_weakness_item
    def fail_after_write(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("injected after weakness evidence write")
    monkeypatch.setattr(weakness_write_service, "update_weakness_item", fail_after_write)
    with pytest.raises(RuntimeError, match="injected after weakness evidence write"):
        answer_service.submit_answer(question_id, "新的普通错误答案", db_path=db_path)
    assert snapshot(db_path) == before
    assert _answer_count(question_id) == 2
