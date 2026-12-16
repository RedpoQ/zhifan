"""Timed self-test backend contract (Issue #872).

The suite drives the real Application service and public API against isolated
SQLite files: fixed question snapshot, server-derived timer continuity, safe
pre-submit delivery, doubt/skip/unanswered counting and idempotent submission.
No model is called and no real user data is touched.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.self_tests import router
from app.services import self_test_service as service
from app.services.self_test_service import SelfTestError
from app.storage import database
from app.storage.repositories import insert_question

DAY1 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
EXCERPT = "液体的沸点随外界气压的降低而降低。"
CONTENT = EXCERPT + "标准大气压下水约在一百摄氏度沸腾。"
SOURCE_REF = {"page": 1, "excerpt": CONTENT, "chunkId": "chunk-1"}
JUDGMENT_STEMS = {
    "q1": "命题：纯水在标准大气压下的沸点是一百摄氏度。请只输入“正确”或“错误”。",
    "q2": "命题：高原上水的沸点与海平面相比是更高的。请只输入“正确”或“错误”。",
    "q3": "命题：液体沸点与外界气压完全无关。请只输入“正确”或“错误”。",
    "q4": "命题：增加外界气压会提高液体的沸点。请只输入“正确”或“错误”。",
}
JUDGMENT_ANSWERS = {"q1": "正确", "q2": "错误", "q3": "错误", "q4": "正确"}
JUDGMENT_EXPLANATIONS = {
    "q1": "标准大气压下水约在一百摄氏度沸腾。",
    "q2": "低气压会降低水的沸点。",
    "q3": "沸点由外界气压决定，并非无关。",
    "q4": "气压升高时沸点随之升高。",
}


def _question_row(
    conn: sqlite3.Connection,
    *,
    question_id: str,
    stem: str,
    answer: str,
    explanation: str,
    question_type: str = "judgment",
) -> None:
    insert_question(
        conn,
        id=question_id,
        learning_unit_id="u1",
        type=question_type,
        stem=stem,
        answer=answer,
        explanation=explanation,
        source_refs_json=json.dumps([SOURCE_REF], ensure_ascii=False),
        difficulty=None,
        created_at=DAY1.isoformat(),
    )


@pytest.fixture()
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    with database.connection(path) as conn:
        conn.execute(
            """INSERT INTO documents
               (id, title, file_name, file_path, status, current_content_revision_id,
                created_at, updated_at)
               VALUES ('doc', '合成资料', 'doc.md', 'doc.md', 'ready', 'rev-1', ?, ?)""",
            (DAY1.isoformat(), DAY1.isoformat()),
        )
        conn.execute(
            """INSERT INTO chunks (id, document_id, page_start, page_end, content, created_at)
               VALUES ('chunk-1', 'doc', 1, 1, ?, ?)""",
            (CONTENT, DAY1.isoformat()),
        )
        conn.execute(
            """INSERT INTO learning_units
               (id, document_id, title, summary, key_points_json, difficulties_json,
                source_refs_json, content_revision_id, status, created_at, updated_at)
               VALUES ('u1', 'doc', '沸点与气压', '比较不同气压下的沸点',
                       '["气压会改变液体沸点"]', '["迁移到新场景"]', ?, 'rev-1', 'active', ?, ?)""",
            (json.dumps([SOURCE_REF], ensure_ascii=False), DAY1.isoformat(), DAY1.isoformat()),
        )
        for question_id in ("q1", "q2", "q3", "q4"):
            _question_row(
                conn,
                question_id=question_id,
                stem=JUDGMENT_STEMS[question_id],
                answer=JUDGMENT_ANSWERS[question_id],
                explanation=JUDGMENT_EXPLANATIONS[question_id],
            )
        # A concept-recall prompt has no locally judgeable criterion and must not
        # enter the timed self-test snapshot.
        _question_row(
            conn,
            question_id="q5",
            stem="请用自己的话解释沸点与外界气压的关系。",
            answer="外界气压降低时液体沸点降低。",
            explanation="沸点随气压变化。",
            question_type="concept_recall",
        )
    return path


@pytest.fixture()
def api(db_path: Path) -> TestClient:
    assert db_path.exists()
    application = FastAPI()
    application.include_router(router, prefix="/api")
    return TestClient(application)


def _count(db_path: Path, table: str) -> int:
    with closing(database.get_readonly_connection(db_path)) as conn:
        return int(conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])


COUNTED_TABLES = (
    "self_tests",
    "self_test_items",
    "answer_attempts",
    "answer_attempt_idempotency",
    "weakness_items",
    "fsrs_cards",
    "fsrs_review_history",
    "release_review_attempts",
    "answer_attempt_reviews",
)


def _snapshot_counts(db_path: Path) -> dict[str, int]:
    return {table: _count(db_path, table) for table in COUNTED_TABLES}


def _create(
    db_path: Path,
    *,
    now: datetime = DAY1,
    idempotency_key: str | None = "create-1",
) -> dict[str, Any]:
    return service.create_self_test(
        scope_kind="document",
        scope_id="doc",
        db_path=db_path,
        duration_seconds=300,
        idempotency_key=idempotency_key,
        now=now,
    )


def _all_keys(value: Any) -> set[str]:
    keys: set[str] = set()
    if isinstance(value, dict):
        for key, nested in value.items():
            keys.add(str(key))
            keys |= _all_keys(nested)
    elif isinstance(value, list):
        for entry in value:
            keys |= _all_keys(entry)
    return keys


def test_create_snapshots_fixed_scope_and_hides_answers(db_path: Path) -> None:
    created = _create(db_path)
    assert [item["questionId"] for item in created["items"]] == ["q1", "q2", "q3", "q4"]
    assert created["status"] == "prepared"
    assert created["startedAt"] is None
    assert created["deadlineAt"] is None
    assert created["remainingSeconds"] is None

    # Adding a new judgeable question after creation must not change the snapshot.
    with database.connection(db_path) as conn:
        _question_row(
            conn,
            question_id="q6",
            stem="命题：水在真空中的沸点低于常温。请只输入“正确”或“错误”。",
            answer="正确",
            explanation="真空下气压极低，沸点很低。",
        )
    reread = service.read_self_test(created["id"], db_path=db_path, now=DAY1 + timedelta(seconds=1))
    assert [item["questionId"] for item in reread["items"]] == ["q1", "q2", "q3", "q4"]

    keys = _all_keys(reread)
    assert keys.isdisjoint({
        "answer", "correctAnswers", "correct_answers_json", "explanation",
        "evaluation", "evaluation_json", "result", "missingPoints", "feedback",
    })
    for item in reread["items"]:
        assert item["stem"]
        assert item["options"] == []
        assert item["draftAnswer"] == ""
        assert item["markedDoubt"] is False
        assert item["skipped"] is False
    serialized = json.dumps(reread, ensure_ascii=False)
    for explanation in JUDGMENT_EXPLANATIONS.values():
        assert explanation not in serialized

    # Same creation key + same request replays the committed snapshot.
    replay = _create(db_path)
    assert replay["id"] == created["id"]
    assert replay["replayed"] is True
    assert _count(db_path, "self_tests") == 1
    assert _count(db_path, "self_test_items") == 4

    with pytest.raises(SelfTestError) as changed:
        service.create_self_test(
            scope_kind="document",
            scope_id="doc",
            db_path=db_path,
            duration_seconds=600,
            idempotency_key="create-1",
            now=DAY1,
        )
    assert changed.value.code == "IDEMPOTENCY_CONFLICT"


def test_start_reopen_continues_server_timer_and_cannot_be_reset(db_path: Path) -> None:
    created = _create(db_path)
    started = service.start_self_test(created["id"], db_path=db_path, now=DAY1)
    assert started["status"] == "active"
    assert started["startedAt"] == DAY1.isoformat(timespec="seconds")
    assert started["deadlineAt"] == (DAY1 + timedelta(seconds=300)).isoformat(timespec="seconds")
    assert started["remainingSeconds"] == 300
    started_revision = started["revision"]

    later = DAY1 + timedelta(seconds=110)
    reopened = service.read_self_test(created["id"], db_path=db_path, now=later)
    assert reopened["startedAt"] == started["startedAt"]
    assert reopened["deadlineAt"] == started["deadlineAt"]
    assert reopened["remainingSeconds"] == 190
    assert reopened["expired"] is False

    # Starting again after closing/reopening the page is a read, never a reset.
    restarted = service.start_self_test(created["id"], db_path=db_path, now=later)
    assert restarted["startedAt"] == started["startedAt"]
    assert restarted["deadlineAt"] == started["deadlineAt"]
    assert restarted["remainingSeconds"] == 190
    assert restarted["revision"] == started_revision

    expired = service.read_self_test(
        created["id"], db_path=db_path, now=DAY1 + timedelta(seconds=301)
    )
    assert expired["remainingSeconds"] == 0
    assert expired["expired"] is True

    # A direct client/DB attempt to move the persisted timer is refused.
    for column, value in (
        ("started_at", (DAY1 + timedelta(seconds=500)).isoformat(timespec="seconds")),
        ("deadline_at", (DAY1 + timedelta(seconds=999)).isoformat(timespec="seconds")),
    ):
        with pytest.raises(sqlite3.IntegrityError, match="timer is fixed"):
            with database.connection(db_path) as conn:
                conn.execute(
                    f"UPDATE self_tests SET {column} = ?, updated_at = ? WHERE id = ?",
                    (value, value, created["id"]),
                )


def test_doubt_skip_unanswered_and_idempotent_submit(db_path: Path) -> None:
    created = _create(db_path)
    test_id = created["id"]
    service.start_self_test(test_id, db_path=db_path, now=DAY1)
    items = {item["questionId"]: item["id"] for item in created["items"]}

    # q1 answered correctly and marked doubtful; q2 answered wrong;
    # q3 explicitly skipped; q4 left unanswered.
    service.update_self_test_item(
        test_id, items["q1"], db_path=db_path,
        answer="正确", marked_doubt=True, now=DAY1 + timedelta(seconds=10),
    )
    service.update_self_test_item(
        test_id, items["q2"], db_path=db_path,
        answer="正确", now=DAY1 + timedelta(seconds=20),
    )
    service.update_self_test_item(
        test_id, items["q3"], db_path=db_path,
        skipped=True, now=DAY1 + timedelta(seconds=30),
    )
    before_submit = _snapshot_counts(db_path)
    assert before_submit["answer_attempts"] == 0
    assert before_submit["weakness_items"] == 0

    submitted = service.submit_self_test(
        test_id, db_path=db_path, idempotency_key="submit-1",
        now=DAY1 + timedelta(seconds=120),
    )
    assert submitted["status"] == "submitted"
    assert submitted["replayed"] is False
    assert submitted["expired"] is False
    feedback = submitted["feedback"]
    assert feedback["schedulingAdvanced"] is False
    assert feedback["formalEvidenceWritten"] is False
    assert feedback["counts"] == {
        "total": 4,
        "answered": 2,
        "skipped": 1,
        "unanswered": 1,
        "markedDoubt": 1,
        "correct": 1,
        "partial": 0,
        "wrong": 1,
        "unknown": 0,
    }
    by_question = {item["questionId"]: item for item in feedback["items"]}
    assert by_question["q1"]["status"] == "answered"
    assert by_question["q1"]["result"] == "correct"
    assert by_question["q1"]["markedDoubt"] is True
    assert by_question["q1"]["explanation"] == JUDGMENT_EXPLANATIONS["q1"]
    assert by_question["q2"]["result"] == "wrong"
    assert by_question["q2"]["missingPoints"]
    assert by_question["q3"]["status"] == "skipped"
    assert by_question["q3"]["result"] == "unknown"
    assert by_question["q4"]["status"] == "unanswered"
    assert by_question["q4"]["result"] is None
    assert by_question["q4"]["attemptId"] is None

    after_submit = _snapshot_counts(db_path)
    # 2 answered + 1 skipped Attempt; unanswered writes none.
    assert after_submit["answer_attempts"] == before_submit["answer_attempts"] + 3
    assert after_submit["answer_attempt_idempotency"] == before_submit["answer_attempt_idempotency"] + 3
    # Self-test boundary: no Weakness, FSRS rating or release-review row.
    for table in (
        "weakness_items", "fsrs_cards", "fsrs_review_history", "release_review_attempts",
    ):
        assert after_submit[table] == before_submit[table] == 0

    replay = service.submit_self_test(
        test_id, db_path=db_path, idempotency_key="submit-1",
        now=DAY1 + timedelta(seconds=180),
    )
    assert replay["replayed"] is True
    assert replay["feedback"]["counts"] == feedback["counts"]
    assert _snapshot_counts(db_path) == after_submit

    with pytest.raises(SelfTestError) as conflict:
        service.submit_self_test(
            test_id, db_path=db_path, idempotency_key="submit-2",
            now=DAY1 + timedelta(seconds=190),
        )
    assert conflict.value.code == "SELF_TEST_ALREADY_SUBMITTED"
    assert conflict.value.status == 409
    assert _snapshot_counts(db_path) == after_submit

    with pytest.raises(SelfTestError) as locked:
        service.update_self_test_item(
            test_id, items["q4"], db_path=db_path, answer="正确",
            now=DAY1 + timedelta(seconds=200),
        )
    assert locked.value.code == "SELF_TEST_ITEM_LOCKED"
    assert _snapshot_counts(db_path) == after_submit


def test_expired_self_test_freezes_drafts_but_submits_saved_answers(db_path: Path) -> None:
    created = _create(db_path)
    test_id = created["id"]
    service.start_self_test(test_id, db_path=db_path, now=DAY1)
    items = {item["questionId"]: item["id"] for item in created["items"]}
    service.update_self_test_item(
        test_id, items["q1"], db_path=db_path,
        answer="正确", now=DAY1 + timedelta(seconds=30),
    )
    after_deadline = DAY1 + timedelta(seconds=301)
    with pytest.raises(SelfTestError) as expired:
        service.update_self_test_item(
            test_id, items["q2"], db_path=db_path,
            answer="正确", now=after_deadline,
        )
    assert expired.value.code == "SELF_TEST_EXPIRED"
    assert expired.value.status == 409

    submitted = service.submit_self_test(
        test_id, db_path=db_path, idempotency_key="late-submit", now=after_deadline,
    )
    assert submitted["expired"] is True
    assert submitted["remainingSeconds"] == 0
    assert submitted["feedback"]["counts"]["correct"] == 1
    assert submitted["feedback"]["counts"]["unanswered"] == 3
    assert _count(db_path, "answer_attempts") == 1


def test_item_validation_and_question_snapshot_guard(db_path: Path) -> None:
    created = _create(db_path)
    test_id = created["id"]
    item_id = created["items"][0]["id"]

    with pytest.raises(SelfTestError) as not_started:
        service.update_self_test_item(test_id, item_id, db_path=db_path, answer="正确", now=DAY1)
    assert not_started.value.code == "SELF_TEST_NOT_STARTED"

    service.start_self_test(test_id, db_path=db_path, now=DAY1)
    with pytest.raises(SelfTestError) as conflict:
        service.update_self_test_item(
            test_id, item_id, db_path=db_path, answer="正确", skipped=True, now=DAY1,
        )
    assert conflict.value.code == "INVALID_SELF_TEST_ITEM"
    assert conflict.value.status == 422

    # If the Question definition/answer changes after snapshot creation, the
    # stored answer reference mismatch refuses the whole submission.
    with database.connection(db_path) as conn:
        conn.execute("UPDATE questions SET answer = ? WHERE id = ?", ("错误", "q1"))
    before = _snapshot_counts(db_path)
    with pytest.raises(SelfTestError) as changed:
        service.submit_self_test(
            test_id, db_path=db_path, idempotency_key="submit-1", now=DAY1 + timedelta(seconds=5),
        )
    assert changed.value.code == "SELF_TEST_QUESTION_CHANGED"
    assert _snapshot_counts(db_path) == before
    assert service.read_self_test(test_id, db_path=db_path, now=DAY1)["status"] == "active"


def test_api_pre_submit_has_no_answer_leak_and_submit_replays(api: TestClient, db_path: Path) -> None:
    created = api.post(
        "/api/self-tests",
        json={
            "scopeKind": "document",
            "scopeId": "doc",
            "durationSeconds": 300,
            "idempotencyKey": "api-create-1",
        },
    )
    assert created.status_code == 200, created.text
    body = created.json()
    test_id = body["id"]
    assert [item["questionId"] for item in body["items"]] == ["q1", "q2", "q3", "q4"]
    assert _all_keys(body).isdisjoint({
        "answer", "correctAnswers", "explanation", "evaluation", "result",
        "missingPoints", "feedback",
    })
    assert JUDGMENT_EXPLANATIONS["q1"] not in created.text

    started = api.post(f"/api/self-tests/{test_id}/start")
    assert started.status_code == 200, started.text
    reopened = api.get(f"/api/self-tests/{test_id}")
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["startedAt"] == started.json()["startedAt"]
    assert reopened.json()["deadlineAt"] == started.json()["deadlineAt"]
    # Remaining time is derived from the persisted deadline and the server clock,
    # never from a client-supplied counter: it stays inside the 300s duration and
    # matches deadline - serverNow to within the second of truncation.
    reopened_body = reopened.json()
    deadline_delta = int((
        datetime.fromisoformat(reopened_body["deadlineAt"])
        - datetime.fromisoformat(reopened_body["serverNow"])
    ).total_seconds())
    assert 0 < reopened_body["remainingSeconds"] <= 300
    assert deadline_delta == 299 or deadline_delta == 300
    assert reopened_body["remainingSeconds"] in (deadline_delta, deadline_delta - 1)

    item_id = body["items"][0]["id"]
    saved = api.put(
        f"/api/self-tests/{test_id}/items/{item_id}",
        json={"answer": "正确", "markedDoubt": True},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["items"][0]["draftAnswer"] == "正确"
    assert saved.json()["items"][0]["markedDoubt"] is True
    assert JUDGMENT_EXPLANATIONS["q1"] not in saved.text

    skipped_id = body["items"][2]["id"]
    skipped = api.put(
        f"/api/self-tests/{test_id}/items/{skipped_id}",
        json={"skipped": True},
    )
    assert skipped.status_code == 200, skipped.text
    assert skipped.json()["counts"]["skipped"] == 1

    submitted = api.post(
        f"/api/self-tests/{test_id}/submit", json={"idempotencyKey": "api-submit-1"}
    )
    assert submitted.status_code == 200, submitted.text
    payload = submitted.json()
    assert payload["replayed"] is False
    assert payload["feedback"]["counts"]["correct"] == 1
    assert payload["feedback"]["counts"]["wrong"] == 0
    assert payload["feedback"]["counts"]["skipped"] == 1
    assert payload["feedback"]["counts"]["unanswered"] == 2
    assert JUDGMENT_EXPLANATIONS["q1"] in submitted.text

    replayed = api.post(
        f"/api/self-tests/{test_id}/submit", json={"idempotencyKey": "api-submit-1"}
    )
    assert replayed.status_code == 200, replayed.text
    assert replayed.json()["replayed"] is True
    assert replayed.json()["feedback"]["counts"] == payload["feedback"]["counts"]

    conflict = api.post(
        f"/api/self-tests/{test_id}/submit", json={"idempotencyKey": "api-submit-2"}
    )
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["code"] == "SELF_TEST_ALREADY_SUBMITTED"

    locked = api.put(
        f"/api/self-tests/{test_id}/items/{item_id}", json={"answer": "错误"}
    )
    assert locked.status_code == 409
    assert locked.json()["detail"]["code"] == "SELF_TEST_ITEM_LOCKED"

    reopened_after = api.get(f"/api/self-tests/{test_id}")
    assert reopened_after.status_code == 200
    assert reopened_after.json()["status"] == "submitted"
    assert reopened_after.json()["feedback"]["counts"]["skipped"] == 1


def test_payload_only_draft_is_submitted_as_an_answer(api: TestClient, db_path: Path) -> None:
    created = api.post(
        "/api/self-tests",
        json={
            "scopeKind": "document",
            "scopeId": "doc",
            "durationSeconds": 300,
            "idempotencyKey": "payload-create",
        },
    )
    assert created.status_code == 200, created.text
    body = created.json()
    test_id = body["id"]
    started = api.post(f"/api/self-tests/{test_id}/start")
    assert started.status_code == 200, started.text

    payload_item = body["items"][0]["id"]
    saved = api.put(
        f"/api/self-tests/{test_id}/items/{payload_item}",
        json={"answerPayload": {"text": "正确"}},
    )
    assert saved.status_code == 200, saved.text
    saved_item = saved.json()["items"][0]
    assert saved_item["draftAnswer"] == ""
    assert saved_item["draftAnswerPayload"] == {"text": "正确"}
    assert saved.json()["counts"]["answered"] == 1

    # The Answer owner reads the answer text from answerPayload["text"], so a
    # draft saved with only that payload is submitted (action=answer) instead of
    # being silently counted unanswered and dropped.
    submitted = api.post(
        f"/api/self-tests/{test_id}/submit", json={"idempotencyKey": "payload-submit"}
    )
    assert submitted.status_code == 200, submitted.text
    feedback = submitted.json()["feedback"]
    assert feedback["counts"]["answered"] == 1
    assert feedback["counts"]["correct"] == 1
    assert feedback["counts"]["unanswered"] == 3
    first = feedback["items"][0]
    assert first["status"] == "answered"
    assert first["result"] == "correct"
    assert first["attemptId"]
    assert feedback["schedulingAdvanced"] is False
    assert feedback["formalEvidenceWritten"] is False
    assert _count(db_path, "answer_attempts") == 1
    for table in (
        "weakness_items", "fsrs_cards", "fsrs_review_history", "release_review_attempts",
    ):
        assert _count(db_path, table) == 0


def test_payload_draft_without_answer_text_is_refused_not_dropped(
    api: TestClient, db_path: Path
) -> None:
    created = api.post(
        "/api/self-tests",
        json={
            "scopeKind": "document",
            "scopeId": "doc",
            "durationSeconds": 300,
            "idempotencyKey": "payload-bad-create",
        },
    )
    assert created.status_code == 200, created.text
    body = created.json()
    test_id = body["id"]
    started = api.post(f"/api/self-tests/{test_id}/start")
    assert started.status_code == 200, started.text

    item_id = body["items"][0]["id"]
    saved = api.put(
        f"/api/self-tests/{test_id}/items/{item_id}",
        json={"answerPayload": {"optionIndex": 0}},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["counts"]["answered"] == 1

    # A saved payload that carries no answer text cannot be judged: submit
    # refuses it explicitly (422 from the Answer owner mapped to 409) and rolls
    # the whole submission back with the draft intact.
    before = _snapshot_counts(db_path)
    refused = api.post(
        f"/api/self-tests/{test_id}/submit", json={"idempotencyKey": "payload-bad-submit"}
    )
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "SELF_TEST_QUESTION_UNAVAILABLE"
    assert _snapshot_counts(db_path) == before
    reread = api.get(f"/api/self-tests/{test_id}")
    assert reread.status_code == 200
    assert reread.json()["status"] == "active"
    assert reread.json()["items"][0]["draftAnswerPayload"] == {"optionIndex": 0}


def test_self_test_errors_map_to_documented_statuses(api: TestClient, db_path: Path) -> None:
    missing = api.get("/api/self-tests/missing")
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "SELF_TEST_NOT_FOUND"

    invalid = api.post(
        "/api/self-tests",
        json={"scopeKind": "document", "scopeId": "doc", "durationSeconds": 1},
    )
    assert invalid.status_code == 422
    assert invalid.json()["detail"]["code"] == "INVALID_SELF_TEST_REQUEST"

    empty_scope = api.post(
        "/api/self-tests",
        json={"scopeKind": "learning_unit", "scopeId": "missing-unit"},
    )
    assert empty_scope.status_code == 404
    assert empty_scope.json()["detail"]["code"] == "SELF_TEST_SCOPE_NOT_FOUND"

    created = _create(db_path, idempotency_key="raw-create")
    not_started = api.post(
        f"/api/self-tests/{created['id']}/submit", json={"idempotencyKey": "submit-early"}
    )
    assert not_started.status_code == 409
    assert not_started.json()["detail"]["code"] == "SELF_TEST_NOT_STARTED"
