"""Review session domain: scope validation, lifecycle, records and follow-ups.

Contract: plan §5.5 / A18 / A19, DESKTOP_V1_CONTRACTS §2, ADR
``.logs/review-compat-adr.md`` §2.

These tests assert behaviour, not getters:

* a scope either matches its frozen shape or is refused with a code;
* the lifecycle only moves along the allowed edges, guarded by ``revision``;
* prompts, hints and responses are separate facts;
* ``completed`` never becomes mastery, and the legacy tables are untouched.
"""
from __future__ import annotations

import json
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.review_sessions import router
from app.services import activity_service, review_session_service
from app.services.review_session_service import ReviewSessionError
from app.storage import database, init_database
from app.storage.migrations import m0006_review_sessions
from app.storage.migrations.m0006_review_sessions import TABLES


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "review.sqlite3"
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


def _create(db_path: Path, **kwargs) -> dict:
    payload = {
        "scope_kind": "note",
        "scope": {"noteId": "note-1", "noteRevision": 3},
        "db_path": db_path,
        "title": "复习笔记",
    }
    payload.update(kwargs)
    return review_session_service.create_session(**payload)


def _active(db_path: Path) -> dict:
    created = _create(db_path)["session"]
    return review_session_service.activate_session(
        created["id"], db_path=db_path, expected_revision=created["revision"]
    )


def _legacy_row_counts(db_path: Path) -> dict[str, int]:
    with closing(database.get_connection(db_path)) as conn:
        return {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("review_tasks", "weakness_items", "answer_attempts")
        }


# ---------------------------------------------------------------------------
# Migration
# ---------------------------------------------------------------------------


def test_migration_adds_the_review_tables_and_is_rerunnable(db_path: Path) -> None:
    with closing(database.get_connection(db_path)) as conn:
        tables = {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        ledger_before = [
            row["version"]
            for row in conn.execute(
                "SELECT version FROM schema_migrations ORDER BY version"
            )
        ]
    assert set(TABLES) <= tables
    assert "0006_review_sessions" in ledger_before

    # Running the same step again on an upgraded database must be a no-op, not
    # a duplicate table or a re-dated ledger row.
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        m0006_review_sessions.apply(conn)
        conn.commit()

    init_database(db_path)

    with closing(database.get_connection(db_path)) as conn:
        ledger_after = [
            row["version"]
            for row in conn.execute(
                "SELECT version FROM schema_migrations ORDER BY version"
            )
        ]
    assert ledger_after == ledger_before


# ---------------------------------------------------------------------------
# Scope
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "scope"),
    [
        ("concept", {"conceptId": "concept-1", "label": "二分查找"}),
        ("note", {"noteId": "note-1", "noteRevision": 7, "title": "笔记"}),
        (
            "resource_section",
            {"documentId": "doc-1", "unitId": "unit-1", "contentRevisionId": "rev-1"},
        ),
        ("capability", {"capabilityId": "cap-1", "goalId": "goal-1"}),
        ("phase", {"phaseId": "phase-1", "goalId": "goal-1"}),
    ],
)
def test_every_scope_kind_round_trips_verbatim(
    db_path: Path, kind: str, scope: dict
) -> None:
    created = _create(db_path, scope_kind=kind, scope=scope)

    stored = review_session_service.get_session(created["session"]["id"], db_path=db_path)

    assert stored["scopeKind"] == kind
    assert stored["scope"] == scope
    assert stored["state"] == "prepared"
    assert stored["revision"] == 1
    assert stored["startedAt"] is None
    assert stored["mastery"] is None


@pytest.mark.parametrize(
    ("kind", "scope", "message"),
    [
        ("goal", {"goalId": "goal-1"}, "不支持的复习范围类型"),
        ("note", {}, "复习范围缺少必填字段"),
        ("note", {"noteId": "   "}, "复习范围缺少必填字段"),
        ("note", {"noteId": "note-1", "unknown": "x"}, "未知字段"),
        ("concept", {"conceptId": "c-1", "label": {"nested": True}}, "必须是字符串或整数"),
        ("resource_section", {"documentId": "doc-1"}, "复习范围缺少必填字段"),
        ("phase", "phase-1", "复习范围必须是一个对象"),
    ],
)
def test_invalid_scopes_are_refused_with_a_code(
    db_path: Path, kind: str, scope: object, message: str
) -> None:
    with pytest.raises(ReviewSessionError) as raised:
        _create(db_path, scope_kind=kind, scope=scope)

    assert raised.value.code == "INVALID_REVIEW_SCOPE"
    assert raised.value.status == 422
    assert message in str(raised.value)
    assert review_session_service.list_sessions(db_path=db_path) == []


# ---------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------


def test_lifecycle_moves_only_along_allowed_edges(db_path: Path) -> None:
    created = _create(db_path)["session"]
    assert created["state"] == "prepared"

    active = review_session_service.activate_session(
        created["id"], db_path=db_path, expected_revision=1
    )
    assert active["state"] == "active"
    assert active["revision"] == 2
    assert active["startedAt"] is not None

    with pytest.raises(ReviewSessionError) as raised:
        review_session_service.activate_session(
            created["id"], db_path=db_path, expected_revision=active["revision"]
        )
    assert raised.value.code == "INVALID_SESSION_TRANSITION"
    assert raised.value.status == 409

    completed = review_session_service.close_session(
        created["id"], db_path=db_path, expected_revision=active["revision"]
    )
    assert completed["state"] == "completed"
    assert completed["revision"] == 3
    assert completed["endedAt"] is not None

    for call in (
        lambda: review_session_service.close_session(
            created["id"], db_path=db_path, expected_revision=completed["revision"]
        ),
        lambda: review_session_service.activate_session(
            created["id"], db_path=db_path, expected_revision=completed["revision"]
        ),
    ):
        with pytest.raises(ReviewSessionError) as raised:
            call()
        assert raised.value.code == "INVALID_SESSION_TRANSITION"

    # A stale revision is a conflict, and the stored revision stays where it was.
    prepared = _create(db_path)["session"]
    with pytest.raises(ReviewSessionError) as conflict:
        review_session_service.activate_session(
            prepared["id"], db_path=db_path, expected_revision=99
        )
    assert conflict.value.code == "REVISION_CONFLICT"
    assert conflict.value.status == 409
    assert review_session_service.get_session(prepared["id"], db_path=db_path)["state"] == "prepared"


def test_unstarted_session_can_only_be_abandoned(db_path: Path) -> None:
    created = _create(db_path)["session"]

    with pytest.raises(ReviewSessionError) as raised:
        review_session_service.close_session(
            created["id"], db_path=db_path, expected_revision=1, state="completed"
        )
    assert raised.value.code == "INVALID_SESSION_TRANSITION"

    abandoned = review_session_service.close_session(
        created["id"], db_path=db_path, expected_revision=1, state="abandoned"
    )
    assert abandoned["state"] == "abandoned"
    assert abandoned["startedAt"] is None
    assert abandoned["endedAt"] is not None


def test_missing_session_is_a_not_found_error(db_path: Path) -> None:
    with pytest.raises(ReviewSessionError) as raised:
        review_session_service.get_session("review-session-absent", db_path=db_path)
    assert raised.value.code == "RESOURCE_NOT_FOUND"
    assert raised.value.status == 404


# ---------------------------------------------------------------------------
# Prompts, hints, responses
# ---------------------------------------------------------------------------


def test_prompts_hints_and_responses_are_recorded_separately(db_path: Path) -> None:
    session = _active(db_path)

    prompt = review_session_service.record_prompt(
        session["id"],
        interaction="recall",
        body="不看原文，说说二分查找的适用条件。",
        origin="user",
        db_path=db_path,
    )["prompt"]
    hint = review_session_service.record_hint(
        session["id"],
        body="先想数组是否有序。",
        prompt_id=prompt["id"],
        level=1,
        db_path=db_path,
    )["hint"]
    response = review_session_service.record_response(
        session["id"],
        body="需要有序数组，并且要能随机访问。",
        prompt_id=prompt["id"],
        self_assessment="partial",
        hint_used=True,
        db_path=db_path,
    )["response"]

    stored = review_session_service.get_session(session["id"], db_path=db_path)
    records = stored["records"]
    assert [item["body"] for item in records["prompts"]] == [
        "不看原文，说说二分查找的适用条件。"
    ]
    assert [item["body"] for item in records["hints"]] == ["先想数组是否有序。"]
    assert [item["body"] for item in records["responses"]] == [
        "需要有序数组，并且要能随机访问。"
    ]
    # A hint is its own fact: it never becomes part of the response text.
    assert records["hints"][0]["body"] not in records["responses"][0]["body"]
    assert hint["promptId"] == prompt["id"]
    assert response["hintUsed"] is True
    assert response["selfAssessment"] == "partial"
    assert response["verification"] is None
    assert response["capabilityConclusion"] is None


def test_prompt_sequence_and_prompt_scoped_hints(db_path: Path) -> None:
    session = _active(db_path)
    first = review_session_service.record_prompt(
        session["id"], interaction="explain", body="解释变量作用域。", origin="model", db_path=db_path
    )["prompt"]
    second = review_session_service.record_prompt(
        session["id"], interaction="apply", body="给一个闭包例子。", origin="model", db_path=db_path
    )["prompt"]
    assert (first["sequence"], second["sequence"]) == (1, 2)

    other = _active(db_path)
    with pytest.raises(ReviewSessionError) as raised:
        review_session_service.record_hint(
            other["id"], body="提示", prompt_id=first["id"], db_path=db_path
        )
    assert raised.value.code == "INVALID_PROMPT_REF"


def test_response_requires_an_active_session_and_valid_values(db_path: Path) -> None:
    prepared = _create(db_path)["session"]
    with pytest.raises(ReviewSessionError) as raised:
        review_session_service.record_response(
            prepared["id"], body="回答", db_path=db_path
        )
    assert raised.value.code == "INVALID_SESSION_TRANSITION"

    active = _active(db_path)
    with pytest.raises(ReviewSessionError) as bad_source:
        review_session_service.record_response(
            active["id"], body="回答", source_type="imported_artifact", db_path=db_path
        )
    assert bad_source.value.code == "INVALID_SOURCE_TYPE"

    with pytest.raises(ReviewSessionError) as bad_assessment:
        review_session_service.record_response(
            active["id"], body="回答", self_assessment="mastered", db_path=db_path
        )
    assert bad_assessment.value.code == "INVALID_SELF_ASSESSMENT"


def test_idempotent_records_return_the_original_row(db_path: Path) -> None:
    session = _active(db_path)
    payload = {
        "interaction": "code",
        "body": "写出一行 for 循环。",
        "origin": "user",
        "db_path": db_path,
        "dedupe_key": "prompt-key-1",
    }
    first = review_session_service.record_prompt(session["id"], **payload)
    replay = review_session_service.record_prompt(session["id"], **payload)
    assert first["status"] == "applied"
    assert replay["status"] == "already_applied"
    assert replay["prompt"]["id"] == first["prompt"]["id"]

    with pytest.raises(ReviewSessionError) as conflict:
        review_session_service.record_prompt(
            session["id"],
            interaction="code",
            body="换一段内容。",
            origin="user",
            db_path=db_path,
            dedupe_key="prompt-key-1",
        )
    assert conflict.value.code == "IDEMPOTENCY_CONFLICT"

    first_session = _create(db_path, idempotency_key="session-key-1")
    replay_session = _create(db_path, idempotency_key="session-key-1")
    assert first_session["status"] == "applied"
    assert replay_session["status"] == "already_applied"
    assert replay_session["session"]["id"] == first_session["session"]["id"]


# ---------------------------------------------------------------------------
# completed ≠ mastered, teaching segments keep the same session
# ---------------------------------------------------------------------------


def test_completed_session_is_not_mastery_and_touches_no_legacy_table(db_path: Path) -> None:
    legacy_before = _legacy_row_counts(db_path)
    activity = activity_service.start_activity(
        activity_kind="review", db_path=db_path, title="复习活动"
    )
    created = _create(db_path, activity_id=activity["id"])["session"]
    active = review_session_service.activate_session(
        created["id"], db_path=db_path, expected_revision=created["revision"]
    )
    review_session_service.record_prompt(
        active["id"], interaction="recall", body="复述要点。", origin="user", db_path=db_path
    )
    response = review_session_service.record_response(
        active["id"], body="我记得要点。", self_assessment="understood", db_path=db_path
    )["response"]

    completed = review_session_service.close_session(
        active["id"], db_path=db_path, expected_revision=active["revision"]
    )

    assert completed["state"] == "completed"
    assert completed["mastery"] is None
    assert completed["capabilityConclusion"] is None
    assert completed["records"]["responses"][0]["id"] == response["id"]
    assert completed["records"]["responses"][0]["verification"] is None
    # Serialized payload must not contain any mastery claim a UI could render.
    assert "mastered" not in json.dumps(completed)
    assert _legacy_row_counts(db_path) == legacy_before

    suggestion = review_session_service.suggest_next_check(completed["id"], db_path=db_path)
    assert suggestion["mastery"] is None
    assert suggestion["dueAt"] is None
    assert "no_explicit_due_date" in suggestion["reasons"]


def test_teaching_segment_keeps_session_activity_and_records(db_path: Path) -> None:
    activity = activity_service.start_activity(
        activity_kind="review", db_path=db_path, title="复习活动"
    )
    session = _active(db_path)
    # Link the same activity by creating a second session that carries it; the
    # teaching segment must not change the session's activity association.
    with closing(database.get_connection(db_path)) as conn:
        conn.execute(
            "UPDATE review_sessions SET activity_id = ? WHERE id = ?",
            (activity["id"], session["id"]),
        )
        conn.commit()

    prompt = review_session_service.record_prompt(
        session["id"], interaction="apply", body="写出递归基。", origin="user", db_path=db_path
    )["prompt"]
    response = review_session_service.record_response(
        session["id"], body="n === 0 时返回 1。", prompt_id=prompt["id"], db_path=db_path
    )["response"]

    opened = review_session_service.open_teaching_segment(
        session["id"], reason="用户卡在递归基的直觉上。", db_path=db_path
    )
    assert opened["status"] == "applied"

    inside = review_session_service.get_session(session["id"], db_path=db_path)
    assert inside["activityId"] == activity["id"]
    assert [item["id"] for item in inside["records"]["responses"]] == [response["id"]]
    assert [item["id"] for item in inside["records"]["prompts"]] == [prompt["id"]]

    closed = review_session_service.close_teaching_segment(
        opened["segment"]["id"], db_path=db_path
    )
    assert closed["segment"]["state"] == "closed"
    after = review_session_service.get_session(session["id"], db_path=db_path)
    assert after["state"] == "active"
    assert after["activityId"] == activity["id"]
    assert [item["id"] for item in after["records"]["responses"]] == [response["id"]]


def test_only_one_teaching_segment_is_open_per_session(db_path: Path) -> None:
    session = _active(db_path)
    first = review_session_service.open_teaching_segment(
        session["id"], reason="第一次", db_path=db_path
    )
    second = review_session_service.open_teaching_segment(
        session["id"], reason="第二次", db_path=db_path
    )
    assert second["status"] == "already_open"
    assert second["segment"]["id"] == first["segment"]["id"]


# ---------------------------------------------------------------------------
# Follow-up checks
# ---------------------------------------------------------------------------


def test_schedule_order_puts_unknown_due_dates_last(db_path: Path) -> None:
    session = _active(db_path)
    unknown = review_session_service.schedule_next_check(
        session["id"], db_path=db_path
    )["schedule"]
    dated = review_session_service.schedule_next_check(
        session["id"], db_path=db_path, due_at="2026-11-09T09:00:00+00:00"
    )["schedule"]

    listed = review_session_service.list_schedules(db_path=db_path)

    assert [item["id"] for item in listed] == [dated["id"], unknown["id"]]
    assert listed[-1]["dueAt"] is None
    assert listed[-1]["reason"].split(",")[0] == "no_explicit_due_date"

    deferred = review_session_service.update_schedule(
        unknown["id"],
        db_path=db_path,
        state="deferred",
        expected_revision=unknown["revision"],
        due_at="2026-11-15T09:00:00+00:00",
    )
    assert deferred["state"] == "deferred"
    assert deferred["dueAt"] == "2026-11-15T09:00:00+00:00"

    with pytest.raises(ReviewSessionError) as raised:
        review_session_service.update_schedule(
            unknown["id"],
            db_path=db_path,
            state="scheduled",
            expected_revision=99,
        )
    assert raised.value.code == "REVISION_CONFLICT"


# ---------------------------------------------------------------------------
# Thin API
# ---------------------------------------------------------------------------


def test_api_exposes_the_session_flow_and_maps_codes(api: TestClient) -> None:
    created = api.post(
        "/api/review-sessions",
        json={"scopeKind": "note", "scope": {"noteId": "note-9"}, "title": "复习"},
    )
    assert created.status_code == 200, created.text
    session = created.json()["session"]
    assert session["state"] == "prepared"

    activated = api.post(
        f"/api/review-sessions/{session['id']}/activate",
        json={"expectedRevision": session["revision"]},
    )
    assert activated.status_code == 200
    active = activated.json()
    assert active["state"] == "active"

    prompt = api.post(
        f"/api/review-sessions/{session['id']}/prompts",
        json={"interaction": "recall", "body": "复述要点。"},
    ).json()["prompt"]
    hint = api.post(
        f"/api/review-sessions/{session['id']}/hints",
        json={"body": "提示一", "promptId": prompt["id"]},
    )
    assert hint.status_code == 200
    response = api.post(
        f"/api/review-sessions/{session['id']}/responses",
        json={"body": "我的回答", "promptId": prompt["id"], "selfAssessment": "unsure"},
    ).json()["response"]
    assert response["verification"] is None

    closed = api.post(
        f"/api/review-sessions/{session['id']}/close",
        json={"expectedRevision": active["revision"]},
    ).json()
    assert closed["state"] == "completed"
    assert closed["mastery"] is None

    suggestion = api.get(f"/api/review-sessions/{session['id']}/next-suggestion")
    assert suggestion.status_code == 200
    assert suggestion.json()["dueAt"] is None

    invalid = api.post(
        "/api/review-sessions",
        json={"scopeKind": "concept", "scope": {"label": "缺 id"}},
    )
    assert invalid.status_code == 422
    assert invalid.json()["detail"]["code"] == "INVALID_REVIEW_SCOPE"

    missing = api.get("/api/review-sessions/review-session-absent")
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"


def test_api_never_offers_a_write_endpoint_for_legacy_tasks(api: TestClient) -> None:
    listed = api.get("/api/review/legacy-tasks")
    assert listed.status_code == 200
    assert listed.json()["readOnly"] is True
    assert listed.json()["items"] == []

    written = api.post("/api/review/legacy-tasks/review-task-1", json={"status": "validated"})
    assert written.status_code in (404, 405)
