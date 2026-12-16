"""A08 open-output review: self-assessment stays separate and never schedules.

The scenarios are the ones the frozen plan names for this slice: a material-free
retelling that records a learner self-assessment, a model key-point commentary
stored beside it, a skipped prompt, and a withdrawn session. Each one is checked
against history and against the owners that would have to move (Answer Attempts,
Weakness, FSRS, release history and manual schedules) if anything claimed more.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import (
    evidence_interpretation_service,
    review_session_service,
    study_thread_challenge,
    study_thread_challenge_feedback,
)
from app.services.study_thread_common import StudyThreadError
from app.storage import database, init_database, insert_document, insert_learning_unit
from app.storage.repositories import insert_question


def _isolated_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data_dir = tmp_path / "data"
    path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    path.parent.mkdir(parents=True, exist_ok=True)
    init_database(path)
    return path


@pytest.fixture()
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    return _isolated_database(tmp_path, monkeypatch)


@pytest.fixture()
def api(db_path: Path) -> TestClient:
    assert db_path.exists()
    return TestClient(app)


def _counts(db_path: Path) -> dict[str, int]:
    tables = (
        "answer_attempts",
        "weakness_items",
        "fsrs_cards",
        "fsrs_review_history",
        "release_review_attempts",
        "review_schedules",
        "review_session_responses",
        "review_response_feedback",
        "learning_observations",
        "review_tasks",
    )
    with database.readonly_connection(db_path) as conn:
        return {
            table: int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            for table in tables
        }


def _start_open_challenge(api: TestClient, *, key: str = "open-1") -> tuple[str, str]:
    created = api.post(
        "/api/study-threads",
        json={
            "idempotencyKey": f"create-{key}",
            "problemStatement": "不看资料，复核哈希冲突处理方式的取舍。",
        },
    )
    assert created.status_code in (200, 201), created.text
    thread = created.json()["bundle"]["thread"]
    started = api.post(
        f"/api/study-threads/{thread['id']}/challenges",
        json={
            "idempotencyKey": f"start-{key}",
            "expectedThreadRevision": thread["revision"],
            "mode": "manual",
            "promptBody": "不看资料，用自己的话复述链地址法与开放寻址的取舍。",
        },
    )
    assert started.status_code == 200, started.text
    challenge = started.json()["challenge"]
    assert challenge["state"] == "active"
    assert challenge["practiceQuestionId"] is None
    return thread["id"], challenge["promptId"]


def test_material_free_open_output_keeps_self_assessment_and_model_feedback_apart(
    api: TestClient, db_path: Path
) -> None:
    thread_id, prompt_id = _start_open_challenge(api)
    before = _counts(db_path)

    submitted = api.post(
        f"/api/study-threads/{thread_id}/challenges/{prompt_id}/submit",
        json={
            "idempotencyKey": "submit-open-1",
            "answerText": "链地址法用链表接冲突，开放寻址在表内探测；"
            "装载因子高时开放寻址更敏感。",
            "selfAssessment": "understood",
        },
    )
    assert submitted.status_code == 200, submitted.text
    submission = submitted.json()["submission"]
    response = submission["response"]
    assert response["selfAssessment"] == "understood"
    assert response["selfAssessmentSource"] == "user_report"
    assert response["verification"] is None
    assert submission["formalJudgement"]["source"] == "not_judged"

    feedback = study_thread_challenge_feedback.record_challenge_feedback(
        thread_id,
        prompt_id,
        db_path=db_path,
        comment=lambda **_: (
            "要点反馈：提到了冲突与装载因子，未说明探测序列。",
            "stub-model",
        ),
    )
    assert feedback["status"] == "applied"
    assert feedback["feedback"]["sourceType"] == "model_inference"
    assert feedback["feedback"]["verdict"] is None
    assert feedback["feedback"]["modelRef"] == "stub-model"

    after = _counts(db_path)
    for table in (
        "answer_attempts",
        "weakness_items",
        "fsrs_cards",
        "fsrs_review_history",
        "release_review_attempts",
        "review_schedules",
    ):
        assert after[table] == before[table], table
    assert after["review_session_responses"] == before["review_session_responses"] + 1
    assert after["review_response_feedback"] == before["review_response_feedback"] + 1
    assert evidence_interpretation_service.read_evidence_ledger(db_path=db_path) == []

    bundle = api.get(f"/api/study-threads/{thread_id}").json()
    saved = bundle["latestSubmission"]
    assert saved["responseId"] == response["id"]
    assert saved["response"]["selfAssessment"] == "understood"
    assert saved["response"]["selfAssessmentSource"] == "user_report"
    model_feedback = [
        item for item in saved["feedbacks"] if item["sourceType"] == "model_inference"
    ]
    assert len(model_feedback) == 1
    assert model_feedback[0]["body"].startswith("要点反馈")

    replay = api.post(
        f"/api/study-threads/{thread_id}/challenges/{prompt_id}/submit",
        json={
            "idempotencyKey": "submit-open-1",
            "answerText": "链地址法用链表接冲突，开放寻址在表内探测；"
            "装载因子高时开放寻址更敏感。",
            "selfAssessment": "understood",
        },
    )
    assert replay.status_code == 200, replay.text
    assert replay.json()["status"] == "already_applied"
    assert _counts(db_path) == after

    conflict = api.post(
        f"/api/study-threads/{thread_id}/challenges/{prompt_id}/submit",
        json={
            "idempotencyKey": "submit-open-1",
            "answerText": "链地址法用链表接冲突，开放寻址在表内探测；"
            "装载因子高时开放寻址更敏感。",
            "selfAssessment": "unsure",
        },
    )
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["code"] == "IDEMPOTENCY_CONFLICT"
    assert _counts(db_path) == after


def test_open_output_self_assessment_value_is_validated(db_path: Path) -> None:
    API = TestClient(app)
    response = API.post(
        "/api/study-threads",
        json={"idempotencyKey": "create-invalid", "problemStatement": "校验自评档位。"},
    )
    assert response.status_code in (200, 201), response.text
    thread_id = response.json()["bundle"]["thread"]["id"]
    started = API.post(
        f"/api/study-threads/{thread_id}/challenges",
        json={
            "idempotencyKey": "start-invalid",
            "expectedThreadRevision": 1,
            "mode": "manual",
            "promptBody": "复述一个要点。",
        },
    )
    assert started.status_code == 200, started.text
    prompt_id = started.json()["challenge"]["promptId"]

    invalid_http = API.post(
        f"/api/study-threads/{thread_id}/challenges/{prompt_id}/submit",
        json={
            "idempotencyKey": "submit-invalid",
            "answerText": "回答",
            "selfAssessment": "mastered",
        },
    )
    assert invalid_http.status_code == 422
    assert invalid_http.json()["detail"]["code"] == "INVALID_SELF_ASSESSMENT"

    with pytest.raises(StudyThreadError) as excinfo:
        study_thread_challenge.submit_challenge(
            thread_id,
            prompt_id,
            db_path=db_path,
            idempotency_key="submit-invalid-direct",
            answer_text="回答",
            self_assessment="mastered",
        )
    assert excinfo.value.code == "INVALID_SELF_ASSESSMENT"


def test_review_session_records_confirm_not_yet_skip_and_withdraw_without_side_effects(
    api: TestClient, db_path: Path
) -> None:
    before = _counts(db_path)
    created = api.post(
        "/api/review-sessions",
        json={
            "scopeKind": "concept",
            "scope": {"conceptId": "concept-open-1", "label": "不看资料复述"},
            "title": "开放成果复习",
        },
    )
    assert created.status_code == 200, created.text
    session = created.json()["session"]
    activated = api.post(
        f"/api/review-sessions/{session['id']}/activate",
        json={"expectedRevision": session["revision"]},
    )
    assert activated.status_code == 200

    prompt = api.post(
        f"/api/review-sessions/{session['id']}/prompts",
        json={"interaction": "explain", "body": "不看资料复述哈希冲突处理。"},
    )
    assert prompt.status_code == 200, prompt.text
    prompt_id = prompt.json()["prompt"]["id"]
    saved = api.post(
        f"/api/review-sessions/{session['id']}/responses",
        json={
            "body": "链地址法用链表，开放寻址探测表内空位。",
            "promptId": prompt_id,
            "selfAssessment": "unsure",
        },
    )
    assert saved.status_code == 200, saved.text
    response = saved.json()["response"]
    assert response["selfAssessment"] == "unsure"
    assert response["selfAssessmentSource"] == "user_report"
    assert response["verification"] is None

    feedback = api.post(
        f"/api/review-sessions/{session['id']}/responses/{response['id']}/feedback",
        json={
            "body": "AI 要点：说到了两种策略，未说明装载因子的影响。",
            "modelRef": "stub-model",
        },
    )
    assert feedback.status_code == 200, feedback.text
    assert feedback.json()["feedback"]["sourceType"] == "model_inference"
    assert feedback.json()["feedback"]["verdict"] is None

    second = api.post(
        f"/api/review-sessions/{session['id']}/prompts",
        json={"interaction": "apply", "body": "推导一个会退化成长链的情况。"},
    )
    assert second.status_code == 200, second.text

    readback = api.get(f"/api/review-sessions/{session['id']}").json()
    assert readback["state"] == "active"
    records = readback["records"]
    assert records["responses"][0]["selfAssessment"] == "unsure"
    assert records["responses"][0]["selfAssessmentSource"] == "user_report"
    assert records["responses"][0]["feedbacks"][0]["sourceType"] == "model_inference"
    assert records["responses"][0]["feedbacks"][0]["body"].startswith("AI 要点")

    suggestion = api.get(f"/api/review-sessions/{session['id']}/next-suggestion").json()
    assert "unanswered_prompt" in suggestion["reasons"]
    assert "self_reported_unsure" in suggestion["reasons"]
    assert suggestion["evidence"]["unansweredPromptCount"] == 1
    assert suggestion["mastery"] is None
    assert suggestion["capabilityConclusion"] is None
    assert api.get("/api/review-schedules").json()["schedules"] == []

    after_record = _counts(db_path)
    assert after_record["review_session_responses"] == (
        before["review_session_responses"] + 1
    )
    assert after_record["review_response_feedback"] == (
        before["review_response_feedback"] + 1
    )
    for table in (
        "answer_attempts",
        "weakness_items",
        "fsrs_cards",
        "fsrs_review_history",
        "release_review_attempts",
        "review_schedules",
    ):
        assert after_record[table] == before[table], table
    assert evidence_interpretation_service.read_evidence_ledger(db_path=db_path) == []

    withdrawn = api.post(
        f"/api/review-sessions/{session['id']}/close",
        json={"expectedRevision": readback["revision"], "state": "abandoned"},
    )
    assert withdrawn.status_code == 200, withdrawn.text
    assert withdrawn.json()["state"] == "abandoned"
    closed = api.get(f"/api/review-sessions/{session['id']}").json()
    assert closed["state"] == "abandoned"
    assert closed["records"]["responses"][0]["body"].startswith("链地址法")
    stored_feedback = closed["records"]["responses"][0]["feedbacks"][0]
    assert stored_feedback["sourceType"] == "model_inference"
    refused = api.post(
        f"/api/review-sessions/{session['id']}/responses",
        json={"body": "撤回后再写入", "promptId": prompt_id},
    )
    assert refused.status_code == 409
    assert _counts(db_path) == after_record
    after_withdraw = api.get(
        f"/api/review-sessions/{session['id']}/next-suggestion"
    ).json()
    assert "session_state_abandoned" in after_withdraw["reasons"]
    assert api.get("/api/review-schedules").json()["schedules"] == []


def _seed_question(db_path: Path, *, suffix: str) -> str:
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    document_id = f"doc-{suffix}"
    unit_id = f"unit-{suffix}"
    question_id = f"question-{suffix}"
    with database.get_connection(db_path) as conn:
        insert_document(
            conn,
            id=document_id,
            title="跳过边界资料",
            file_name="skip.pdf",
            file_path="/tmp/skip.pdf",
            page_count=1,
            status="ready",
            created_at=timestamp,
            updated_at=timestamp,
        )
        insert_learning_unit(
            conn,
            id=unit_id,
            document_id=document_id,
            title="跳过边界单元",
            summary="",
            key_points_json="[]",
            difficulties_json="[]",
            source_refs_json='[{"page":1,"excerpt":"原文","chunkId":"chunk-skip"}]',
            status="active",
            created_at=timestamp,
            updated_at=timestamp,
        )
        insert_question(
            conn,
            id=question_id,
            learning_unit_id=unit_id,
            type="judgment",
            interaction_mode="text",
            stem="命题：真实流程概念需要结合适用条件理解。请只输入“正确”或“错误”。",
            answer="正确",
            explanation="",
            source_refs_json='[{"page":1,"excerpt":"原文","chunkId":"chunk-skip"}]',
            difficulty="basic",
            created_at=timestamp,
        )
        conn.commit()
    return question_id


def test_skip_and_declared_not_knowing_stay_unknown_and_never_advance_review(
    api: TestClient, db_path: Path
) -> None:
    before = _counts(db_path)
    skipped_question = _seed_question(db_path, suffix="skip")
    declared_question = _seed_question(db_path, suffix="declared")

    skipped = api.post(
        f"/api/questions/{skipped_question}/answer",
        json={"action": "skip", "idempotencyKey": "skip-key"},
    )
    assert skipped.status_code == 200, skipped.text
    assert skipped.json()["result"] == "unknown"
    assert skipped.json()["observation"]["observationKind"] == "skip"

    declared = api.post(
        f"/api/questions/{declared_question}/answer",
        json={"action": "unknown_declared", "idempotencyKey": "declared-key"},
    )
    assert declared.status_code == 200, declared.text
    assert declared.json()["result"] == "unknown"
    assert declared.json()["observation"]["observationKind"] == "unknown_declared"

    after = _counts(db_path)
    assert after["answer_attempts"] == before["answer_attempts"] + 2
    for table in (
        "weakness_items",
        "fsrs_cards",
        "fsrs_review_history",
        "release_review_attempts",
        "review_schedules",
        "learning_observations",
        "review_tasks",
    ):
        assert after[table] == before[table], table
    ledger = evidence_interpretation_service.read_evidence_ledger(db_path=db_path)
    assert all(item["contribution"] != "supporting" for item in ledger)
    # 跳过/未知声明既不是错误（counter），也不是待判（unjudgeable）：合同要求
    # 非表现类解读固定 excluded，且不进入任何正式证据。
    assert [item["observationStatus"] for item in ledger] == ["skip", "unknown_declared"]
    assert [item["contribution"] for item in ledger] == ["excluded", "excluded"]
    assert [item["criterionResult"] for item in ledger] == ["unjudgeable", "unjudgeable"]
    assert review_session_service.list_sessions(db_path=db_path) == []
