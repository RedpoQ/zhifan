"""Submissions on interactive cards: verdict, weakness evidence, review schedule.

Three things are under test and they must not be confused with each other:

* the **observation** is always written (``app_observed``), even for a card that
  is bound to nothing;
* a **weakness item** is written only through ``answer_service`` - on a failed
  criterion, or as its own hint-dependency evidence class when a hint was used.
  A choice answer or an unbound card never claims one;
* the **review follow-up** is a ``review_sessions`` + ``review_schedules`` pair.
  The retired weakness-backed ``review_tasks`` queue is not touched at all.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.model_support import JudgmentStubModel, use_stub_model

from app.api import artifacts as artifacts_api
from app.api import review_sessions as review_sessions_api
from app.services import artifact_service, review_session_service
from app.services.answer_service import (
    HINT_DEPENDENCY_ERROR_REASON,
    HINT_DEPENDENCY_MISSING_POINT,
)
from app.services.learning_unit_service import (
    generate_learning_units_for_document,
    save_learning_units,
)
from app.services.question_service import (
    generate_questions_for_learning_unit,
    save_questions,
)
from app.storage import (
    database,
    init_database,
    insert_chunks,
    insert_document,
)
from app.storage.repositories import (
    list_answer_attempts,
    list_weakness_items,
)


@pytest.fixture(autouse=True)
def _stub_model(monkeypatch: pytest.MonkeyPatch) -> None:
    use_stub_model(monkeypatch, JudgmentStubModel())


@pytest.fixture()
def client_and_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    init_database(db_path)
    monkeypatch.setattr(artifact_service, "default_db_path", lambda: db_path)
    app = FastAPI()
    app.include_router(artifacts_api.router, prefix="/api")
    return TestClient(app), db_path


def _seed_question(db_path: Path) -> str:
    """Seed document → learning unit → question, and return the question id."""
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    document_id = "doc-001"
    with database.get_connection(db_path) as conn:
        insert_document(
            conn,
            id=document_id,
            title="测试文档",
            file_name="test.pdf",
            file_path="/tmp/test.pdf",
            page_count=1,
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
    questions = generate_questions_for_learning_unit(units[0].id, db_path=db_path)
    save_questions(questions, db_path=db_path)
    return questions[0].id


def _standard_answer(db_path: Path, question_id: str) -> str:
    with database.get_connection(db_path) as conn:
        row = conn.execute("SELECT answer FROM questions WHERE id = ?;", (question_id,)).fetchone()
    return str(row["answer"])


def _create_card(
    db_path: Path,
    *,
    practice_question_id: str | None = None,
    title: str = "二分查找诊断卡",
) -> str:
    view = artifact_service.create_artifact(
        kind="openui",
        title=title,
        document=[
            {"id": "q1", "component": "shortAnswer", "props": {"prompt": "解释边界"}},
            {"id": "q2", "component": "shortAnswer", "props": {"prompt": "解释另一处边界"}},
        ],
        raw="[]",
        sources=[],
        catalog_version=1,
        schema_version=1,
        practice_question_id=practice_question_id,
        db_path=db_path,
    )
    return view["artifactId"]


def _count(db_path: Path, sql: str, params: tuple[object, ...] = ()) -> int:
    with database.get_connection(db_path) as conn:
        return int(conn.execute(sql, params).fetchone()[0])


def _schedules(db_path: Path) -> list[dict[str, object]]:
    with database.get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT id, session_id, scope_kind, due_at, state FROM review_schedules;"
        ).fetchall()
    return [dict(row) for row in rows]


# ---------------------------------------------------------------------------
# Bound card: a failed criterion
# ---------------------------------------------------------------------------


def test_wrong_answer_on_a_bound_card_records_weakness_and_review_schedule(
    client_and_db,
) -> None:
    client, db_path = client_and_db
    question_id = _seed_question(db_path)
    artifact_id = _create_card(db_path, practice_question_id=question_id)

    response = client.post(
        f"/api/artifacts/{artifact_id}/submissions",
        json={
            "revision": 1,
            "componentId": "q1",
            "answer": {"kind": "short-answer", "text": "完全不相关的回答"},
            "hintUsed": False,
        },
    )
    assert response.status_code == 200
    body = response.json()
    feedback = body["feedback"]

    assert feedback["judgement"]["source"] == "app_judged"
    assert feedback["judgement"]["result"] == "wrong"
    assert feedback["blindSpot"]["kind"] == "wrong_answer"
    assert feedback["blindSpot"]["recorded"] is True
    weakness_item_id = feedback["blindSpot"]["weaknessItemId"]
    assert weakness_item_id

    weakness = _weakness_rows(db_path)
    assert [row["id"] for row in weakness] == [weakness_item_id]
    assert weakness[0]["review_status"] == "pending"

    # The retirement of the weakness queue means no review task row exists.
    assert _count(db_path, "SELECT COUNT(*) FROM review_tasks;") == 0

    assert feedback["review"]["dueAt"] is None, "no interval is invented"
    assert feedback["review"]["scopeKind"] == "concept"
    assert feedback["review"]["scheduleId"]
    assert _count(db_path, "SELECT COUNT(*) FROM review_sessions;") == 1
    schedules = _schedules(db_path)
    assert len(schedules) == 1
    assert schedules[0]["scope_kind"] == "concept"
    assert schedules[0]["due_at"] is None

    # The response is the learner's own words, app-observed, with the hint fact.
    with database.get_connection(db_path) as conn:
        stored = conn.execute(
            "SELECT body, source_type, hint_used, observation_id FROM review_session_responses;"
        ).fetchall()
    assert len(stored) == 1
    assert stored[0]["body"] == "完全不相关的回答"
    assert stored[0]["source_type"] == "app_observed"
    assert stored[0]["hint_used"] == 0
    assert stored[0]["observation_id"] == body["observation"]["id"]


def test_a_retried_submission_replays_instead_of_creating_a_second_session(
    client_and_db,
) -> None:
    client, db_path = client_and_db
    question_id = _seed_question(db_path)
    artifact_id = _create_card(db_path, practice_question_id=question_id)
    payload = {
        "revision": 1,
        "componentId": "q1",
        "answer": {"kind": "short-answer", "text": "完全不相关的回答"},
    }

    first = client.post(f"/api/artifacts/{artifact_id}/submissions", json=payload)
    second = client.post(f"/api/artifacts/{artifact_id}/submissions", json=payload)

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["status"] == "already_applied"
    assert (
        second.json()["feedback"]["review"]["sessionId"]
        == first.json()["feedback"]["review"]["sessionId"]
    )
    assert (
        second.json()["feedback"]["blindSpot"]["weaknessItemId"]
        == first.json()["feedback"]["blindSpot"]["weaknessItemId"]
    )

    assert _count(db_path, "SELECT COUNT(*) FROM review_sessions;") == 1
    assert _count(db_path, "SELECT COUNT(*) FROM review_schedules;") == 1
    assert _count(db_path, "SELECT COUNT(*) FROM review_session_responses;") == 1
    assert _count(db_path, "SELECT COUNT(*) FROM weakness_items;") == 1
    assert _count(db_path, "SELECT COUNT(*) FROM answer_attempts;") == 1


# ---------------------------------------------------------------------------
# Bound card: hint dependency is its own evidence class
# ---------------------------------------------------------------------------


def test_correct_answer_with_a_hint_records_a_hint_dependency_weakness(
    client_and_db,
) -> None:
    client, db_path = client_and_db
    question_id = _seed_question(db_path)
    artifact_id = _create_card(db_path, practice_question_id=question_id)

    response = client.post(
        f"/api/artifacts/{artifact_id}/submissions",
        json={
            "revision": 1,
            "componentId": "q1",
            "answer": {"kind": "short-answer", "text": _standard_answer(db_path, question_id)},
            "hintUsed": True,
        },
    )
    assert response.status_code == 200
    feedback = response.json()["feedback"]

    # The performance fact stays what the criterion produced: correct.
    assert feedback["judgement"]["result"] == "correct"
    attempts = _attempt_rows(db_path, question_id)
    assert len(attempts) == 1
    assert attempts[0]["result"] == "correct", "a used hint is never reported as wrong"

    # The weakness says exactly what happened, and nothing more.
    assert feedback["blindSpot"]["kind"] == "hint_dependency"
    assert feedback["blindSpot"]["recorded"] is True
    weakness = _weakness_rows(db_path)
    assert len(weakness) == 1
    assert weakness[0]["missing_point"] == HINT_DEPENDENCY_MISSING_POINT
    assert weakness[0]["error_reason"] == HINT_DEPENDENCY_ERROR_REASON
    assert weakness[0]["review_status"] == "pending"
    assert weakness[0]["id"] == feedback["blindSpot"]["weaknessItemId"]

    # A follow-up check is scheduled for the same concept scope.
    assert feedback["review"]["scheduleId"]
    assert _count(db_path, "SELECT COUNT(*) FROM review_tasks;") == 0


def test_a_hint_never_overwrites_a_failed_criterion_weakness(client_and_db) -> None:
    client, db_path = client_and_db
    question_id = _seed_question(db_path)
    artifact_id = _create_card(db_path, practice_question_id=question_id)

    response = client.post(
        f"/api/artifacts/{artifact_id}/submissions",
        json={
            "revision": 1,
            "componentId": "q1",
            "answer": {"kind": "short-answer", "text": "完全不相关的回答"},
            "hintUsed": True,
        },
    )
    feedback = response.json()["feedback"]

    assert feedback["judgement"]["result"] == "wrong"
    assert feedback["blindSpot"]["kind"] == "wrong_answer"
    weakness = _weakness_rows(db_path)
    assert len(weakness) == 1
    assert weakness[0]["missing_point"] != HINT_DEPENDENCY_MISSING_POINT


# ---------------------------------------------------------------------------
# Unbound / unjudgeable cards: observation + review follow-up, no invention
# ---------------------------------------------------------------------------


def test_an_unbound_card_records_observation_and_schedule_but_no_weakness(
    client_and_db,
) -> None:
    client, db_path = client_and_db
    artifact_id = _create_card(db_path, practice_question_id=None)

    response = client.post(
        f"/api/artifacts/{artifact_id}/submissions",
        json={
            "revision": 1,
            "componentId": "q1",
            "answer": {"kind": "short-answer", "text": "自己写的解释"},
            "hintUsed": False,
        },
    )
    assert response.status_code == 200
    feedback = response.json()["feedback"]

    assert feedback["judgement"]["source"] == "not_judged"
    assert feedback["judgement"]["reason"] == "artifact_not_bound_to_question"
    assert feedback["blindSpot"]["kind"] == "diagnosis_pending"
    assert feedback["blindSpot"]["recorded"] is False
    assert "artifact_not_bound_to_question" in feedback["notes"]
    assert _count(db_path, "SELECT COUNT(*) FROM weakness_items;") == 0
    assert _count(db_path, "SELECT COUNT(*) FROM answer_attempts;") == 0

    schedules = _schedules(db_path)
    assert len(schedules) == 1
    assert schedules[0]["due_at"] is None
    assert feedback["review"]["scheduleId"] == schedules[0]["id"]
    scope = feedback["review"]["scope"]
    assert scope["conceptId"] == f"openui:{artifact_id}"


def test_a_bare_option_index_is_not_judged(client_and_db) -> None:
    """An index alone names nothing the server rendered - and no invention."""
    client, db_path = client_and_db
    question_id = _seed_question(db_path)
    artifact_id = _choice_card(db_path, question_id, ["正确", "错误"])

    response = client.post(
        f"/api/artifacts/{artifact_id}/submissions",
        json={
            "revision": 1,
            "componentId": "q1",
            "answer": {"kind": "choice", "optionIndex": 0},
            "hintUsed": False,
        },
    )
    assert response.status_code == 200
    feedback = response.json()["feedback"]

    assert feedback["judgement"]["source"] == "not_judged"
    assert feedback["judgement"]["reason"] == "choice_selection_not_verified"
    assert _count(db_path, "SELECT COUNT(*) FROM weakness_items;") == 0
    assert _count(db_path, "SELECT COUNT(*) FROM answer_attempts;") == 0


def _choice_card(db_path: Path, question_id: str, options: list[str]) -> str:
    view = artifact_service.create_artifact(
        kind="openui",
        title="判定卡",
        document=[{"id": "q1", "component": "choice", "props": {"prompt": "选一个", "options": options}}],
        raw="[]",
        sources=[],
        catalog_version=1,
        schema_version=1,
        practice_question_id=question_id,
        db_path=db_path,
    )
    return view["artifactId"]


def _correct_keys(db_path: Path, question_id: str) -> list[str]:
    with database.get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT correct_answers_json FROM questions WHERE id = ?;", (question_id,)
        ).fetchone()
    return [str(key) for key in json.loads(row["correct_answers_json"] or "[]")]


def test_a_choice_answer_is_judged_through_the_verified_option_binding(client_and_db) -> None:
    """A binary judgment question is a closed option set: keys, not text.

    The card is created for the question, so the option binding is the question's
    own ``true``/``false`` options. The submission names keys; nothing maps an
    index or a client-authored string onto the stored answer.
    """
    client, db_path = client_and_db
    question_id = _seed_question(db_path)
    standard = _standard_answer(db_path, question_id)
    other = "错误" if standard == "正确" else "正确"
    correct_key = _correct_keys(db_path, question_id)[0]
    wrong_key = next(key for key in ("true", "false") if key != correct_key)
    artifact_id = _choice_card(db_path, question_id, [standard, other])

    wrong = client.post(
        f"/api/artifacts/{artifact_id}/submissions",
        json={
            "revision": 1,
            "componentId": "q1",
            "answer": {"kind": "choice", "selectedOptionKeys": [wrong_key]},
            "hintUsed": False,
        },
    ).json()["feedback"]

    assert wrong["judgement"]["source"] == "app_judged"
    assert wrong["judgement"]["result"] == "wrong"
    assert wrong["blindSpot"]["kind"] == "wrong_answer"
    assert wrong["blindSpot"]["recorded"] is True
    assert _count(db_path, "SELECT COUNT(*) FROM weakness_items;") == 1

    correct_card = _choice_card(db_path, question_id, [standard, other])
    right = client.post(
        f"/api/artifacts/{correct_card}/submissions",
        json={
            "revision": 1,
            "componentId": "q1",
            "answer": {"kind": "choice", "selectedOptionKeys": [correct_key]},
            "hintUsed": False,
        },
    ).json()["feedback"]

    assert right["judgement"]["result"] == "correct"
    assert right["blindSpot"] is None


def test_a_bare_option_index_with_a_hint_still_records_hint_evidence(client_and_db) -> None:
    """No comparable text, but the hint is a real fact: record it honestly.

    The verdict stays unknown - nothing was measured - and the weakness names the
    hint dependency only. Nothing maps the index back to a stored answer.
    """
    client, db_path = client_and_db
    question_id = _seed_question(db_path)
    artifact_id = _choice_card(db_path, question_id, ["正确", "错误"])

    response = client.post(
        f"/api/artifacts/{artifact_id}/submissions",
        json={
            "revision": 1,
            "componentId": "q1",
            "answer": {"kind": "choice", "optionIndex": 1},
            "hintUsed": True,
        },
    )
    assert response.status_code == 200
    feedback = response.json()["feedback"]

    assert feedback["judgement"]["source"] == "not_judged"
    assert feedback["judgement"]["reason"] == "hint_evidence_only"
    assert feedback["judgement"]["attemptId"]
    assert "hint_evidence_recorded_without_judgement" in feedback["notes"]

    assert feedback["blindSpot"]["kind"] == "hint_dependency"
    assert feedback["blindSpot"]["recorded"] is True
    weakness = _weakness_rows(db_path)
    assert len(weakness) == 1
    assert weakness[0]["missing_point"] == HINT_DEPENDENCY_MISSING_POINT
    attempts = _attempt_rows(db_path, question_id)
    assert [row["result"] for row in attempts] == ["unknown"], "no verdict is invented"
    assert feedback["review"]["scheduleId"]


def test_a_hint_keeps_an_older_failure_weakness_intact(client_and_db) -> None:
    client, db_path = client_and_db
    question_id = _seed_question(db_path)
    wrong_card = _create_card(db_path, practice_question_id=question_id)

    failed = client.post(
        f"/api/artifacts/{wrong_card}/submissions",
        json={
            "revision": 1,
            "componentId": "q1",
            "answer": {"kind": "short-answer", "text": "完全不相关的回答"},
        },
    ).json()["feedback"]
    assert failed["blindSpot"]["kind"] == "wrong_answer"

    hinted_card = _create_card(db_path, practice_question_id=question_id)
    hinted = client.post(
        f"/api/artifacts/{hinted_card}/submissions",
        json={
            "revision": 1,
            "componentId": "q1",
            "answer": {"kind": "short-answer", "text": _standard_answer(db_path, question_id)},
            "hintUsed": True,
        },
    ).json()["feedback"]

    assert hinted["judgement"]["result"] == "correct"
    assert hinted["blindSpot"]["kind"] == "hint_dependency"
    assert hinted["blindSpot"]["recorded"] is True
    assert hinted["blindSpot"]["missingPoint"] == "", "the older failure text is not quoted"
    assert "hint_preserved_existing_failure_evidence" in hinted["notes"]

    weakness = _weakness_rows(db_path)
    assert len(weakness) == 1, "one row per question, no second weakness"
    assert weakness[0]["missing_point"] != HINT_DEPENDENCY_MISSING_POINT
    assert weakness[0]["missing_point"] == failed["blindSpot"]["missingPoint"]
    assert weakness[0]["review_status"] == "pending"


def test_an_unbound_card_with_a_hint_reports_the_gap_without_a_weakness(
    client_and_db,
) -> None:
    client, db_path = client_and_db
    artifact_id = _create_card(db_path, practice_question_id=None)

    response = client.post(
        f"/api/artifacts/{artifact_id}/submissions",
        json={
            "revision": 1,
            "componentId": "q1",
            "answer": {"kind": "short-answer", "text": "看了提示后的解释"},
            "hintUsed": True,
        },
    )
    feedback = response.json()["feedback"]

    assert feedback["blindSpot"]["kind"] == "hint_dependency"
    assert feedback["blindSpot"]["recorded"] is False
    assert _count(db_path, "SELECT COUNT(*) FROM weakness_items;") == 0
    assert feedback["review"]["scheduleId"]


# ---------------------------------------------------------------------------
# The review entry actually opens, and a failed follow-up can be retried
# ---------------------------------------------------------------------------


def test_the_review_session_from_a_submission_is_readable_through_its_api(
    client_and_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The frontend opens `{kind:'review', id: sessionId}`; the id must be real."""
    client, db_path = client_and_db
    monkeypatch.setattr(review_session_service, "default_db_path", lambda: db_path)
    app = FastAPI()
    app.include_router(artifacts_api.router, prefix="/api")
    app.include_router(review_sessions_api.router, prefix="/api")
    mounted = TestClient(app)

    question_id = _seed_question(db_path)
    artifact_id = _create_card(db_path, practice_question_id=question_id)
    feedback = mounted.post(
        f"/api/artifacts/{artifact_id}/submissions",
        json={
            "revision": 1,
            "componentId": "q1",
            "answer": {"kind": "short-answer", "text": "完全不相关的回答"},
        },
    ).json()["feedback"]

    session_id = feedback["review"]["sessionId"]
    opened = mounted.get(f"/api/review-sessions/{session_id}")

    assert opened.status_code == 200
    session = opened.json()
    assert session["scopeKind"] == "concept"
    assert session["state"] in {"active", "prepared"}
    assert session["mastery"] is None, "a review session never claims mastery"
    assert [item["body"] for item in session["records"]["responses"]] == ["完全不相关的回答"]


def test_one_card_revision_keeps_one_review_session_for_every_component(
    client_and_db,
) -> None:
    client, db_path = client_and_db
    artifact_id = _create_card(db_path, practice_question_id=None)

    first = client.post(
        f"/api/artifacts/{artifact_id}/submissions",
        json={
            "revision": 1,
            "componentId": "q1",
            "answer": {"kind": "short-answer", "text": "第一个组件"},
        },
    ).json()["feedback"]
    second = client.post(
        f"/api/artifacts/{artifact_id}/submissions",
        json={
            "revision": 1,
            "componentId": "q2",
            "answer": {"kind": "short-answer", "text": "第二个组件"},
        },
    ).json()["feedback"]

    assert first["review"]["sessionId"] == second["review"]["sessionId"]
    assert first["review"]["scheduleId"] != second["review"]["scheduleId"]
    assert _count(db_path, "SELECT COUNT(*) FROM review_sessions;") == 1
    assert _count(db_path, "SELECT COUNT(*) FROM review_session_responses;") == 2
    assert _count(db_path, "SELECT COUNT(*) FROM review_schedules;") == 2


def test_a_refused_review_followup_is_reported_and_recovers_on_retry(
    client_and_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, db_path = client_and_db
    artifact_id = _create_card(db_path, practice_question_id=None)
    payload = {
        "revision": 1,
        "componentId": "q1",
        "answer": {"kind": "short-answer", "text": "自己写的解释"},
    }

    real_schedule = review_session_service.schedule_next_check
    calls = {"count": 0}

    def flaky_schedule(*args, **kwargs):
        calls["count"] += 1
        if calls["count"] == 1:
            raise review_session_service.ReviewSessionError("REVISION_CONFLICT", "暂时写不进去", 409)
        return real_schedule(*args, **kwargs)

    monkeypatch.setattr(review_session_service, "schedule_next_check", flaky_schedule)

    degraded = client.post(f"/api/artifacts/{artifact_id}/submissions", json=payload)
    assert degraded.status_code == 200, "the observation must survive a follow-up refusal"
    assert degraded.json()["feedback"]["review"] is None
    assert any(
        note.startswith("review_followup_unavailable:")
        for note in degraded.json()["feedback"]["notes"]
    )
    assert _count(db_path, "SELECT COUNT(*) FROM review_schedules;") == 0

    recovered = client.post(f"/api/artifacts/{artifact_id}/submissions", json=payload)
    assert recovered.status_code == 200
    assert recovered.json()["feedback"]["review"]["scheduleId"]
    assert _count(db_path, "SELECT COUNT(*) FROM review_sessions;") == 1
    assert _count(db_path, "SELECT COUNT(*) FROM review_session_responses;") == 1
    assert _count(db_path, "SELECT COUNT(*) FROM review_schedules;") == 1


def test_a_stale_revision_is_still_refused(client_and_db) -> None:
    client, db_path = client_and_db
    artifact_id = _create_card(db_path, practice_question_id=None)

    response = client.post(
        f"/api/artifacts/{artifact_id}/submissions",
        json={
            "revision": 2,
            "componentId": "q1",
            "answer": {"kind": "short-answer", "text": "答案"},
        },
    )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "REVISION_CONFLICT"
    assert _count(db_path, "SELECT COUNT(*) FROM review_sessions;") == 0


def _weakness_rows(db_path: Path) -> list[dict[str, object]]:
    with database.get_connection(db_path) as conn:
        return [dict(row) for row in list_weakness_items(conn, "doc-001")]


def _attempt_rows(db_path: Path, question_id: str) -> list[dict[str, object]]:
    with database.get_connection(db_path) as conn:
        return [dict(row) for row in list_answer_attempts(conn, question_id)]
