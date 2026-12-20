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

import hashlib
import json
import random
import shutil
import subprocess
import sys
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.review_sessions import router
from app.services import activity_service, goal_intent_service, note_service
from app.services import review_schedule_projection, review_session_service
from app.services.review_session_service import ReviewSessionError
from app.storage import database, init_database, insert_document, insert_learning_unit
from app.storage import migrations
from app.storage.review_session_repository import insert_response, insert_schedule
from app.storage.study_thread_repository import insert_challenge, insert_thread
from app.storage.migrations import m0006_review_sessions, m0009_review_feedback
from app.storage.migrations.m0006_review_sessions import SESSION_STATES, TABLES
from app.storage.migrations.m0009_review_feedback import TABLES as FEEDBACK_TABLES

DOCUMENT_ID = "doc-1"
UNIT_ID = "lu-1"
CONTENT_REVISION = "revision-1"
NOTE_ID = "note-1"


def _seed(db_path: Path) -> None:
    """Real rows for every scope kind: W4 notes, W1 sections, W5 goals."""
    note_service.create_note(
        db_path=db_path, note_id=NOTE_ID, title="复习笔记", body_markdown="正文"
    )
    timestamp = _now()
    with closing(database.get_connection(db_path)) as conn:
        insert_document(
            conn,
            id=DOCUMENT_ID,
            title="测试资料",
            file_name="a.pdf",
            file_path="/a.pdf",
            page_count=1,
            status="ready",
            created_at=timestamp,
            updated_at=timestamp,
        )
        conn.execute(
            "UPDATE documents SET current_content_revision_id = ? WHERE id = ?",
            (CONTENT_REVISION, DOCUMENT_ID),
        )
        insert_learning_unit(
            conn,
            id=UNIT_ID,
            document_id=DOCUMENT_ID,
            title="学习单元",
            summary="",
            key_points_json="[]",
            difficulties_json="[]",
            source_refs_json="[]",
            status="active",
            created_at=timestamp,
            updated_at=timestamp,
            content_revision_id=CONTENT_REVISION,
        )
        conn.commit()
    goal_intent_service.create_goal(
        db_path=db_path, goal_id="goal-1", name="目标", goal_kind="exam"
    )
    goal_intent_service.create_capability(
        "goal-1", db_path=db_path, name="能力维度"
    )
    goal_intent_service.create_phase("goal-1", db_path=db_path, name="阶段")


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "review.sqlite3"
    init_database(path)
    _seed(path)
    return path


@pytest.fixture()
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    data_dir = tmp_path / "api-data"
    path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    init_database(path)
    _seed(path)
    app = FastAPI()
    app.include_router(router, prefix="/api")
    return TestClient(app)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _create(db_path: Path, **kwargs) -> dict:
    payload = {
        "scope_kind": "note",
        "scope": {"noteId": NOTE_ID},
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


def _schedule_row(db_path: Path, schedule_id: str) -> tuple:
    with closing(database.get_readonly_connection(db_path)) as conn:
        row = conn.execute(
            "SELECT state, due_at, reason, evidence_json, revision "
            "FROM review_schedules WHERE id = ?",
            (schedule_id,),
        ).fetchone()
    return tuple(row)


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
    # Derived from the registry, not a hand-copied list: any step another Work
    # registers must appear here without editing this test.
    assert set(migrations.created_tables()) <= tables
    assert ledger_before == list(migrations.baseline_and_steps())
    assert "0006_review_sessions" in ledger_before

    # Running the same step again on an upgraded database must be a no-op, not
    # a duplicate table or a re-dated ledger row.
    with closing(database.get_connection(db_path)) as conn:
        columns = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(review_teaching_segments)")
        }
    assert "draft_ref" in columns
    assert set(FEEDBACK_TABLES) <= tables

    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        m0006_review_sessions.apply(conn)
        m0009_review_feedback.apply(conn)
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


def _capability_id(db_path: Path) -> str:
    goal = goal_intent_service.get_goal("goal-1", db_path=db_path)
    return goal["capabilities"][0]["id"]


def _phase_id(db_path: Path) -> str:
    goal = goal_intent_service.get_goal("goal-1", db_path=db_path)
    return goal["phases"][0]["id"]


def test_every_scope_kind_round_trips_against_real_rows(db_path: Path) -> None:
    capability_id = _capability_id(db_path)
    phase_id = _phase_id(db_path)
    cases = [
        ("concept", {"conceptId": "concept-1", "label": "二分查找", "goalId": "goal-1"}),
        (
            "note",
            {"noteId": NOTE_ID, "noteRevision": 1, "title": "笔记"},
        ),
        (
            "resource_section",
            {
                "documentId": DOCUMENT_ID,
                "unitId": UNIT_ID,
                "contentRevisionId": CONTENT_REVISION,
            },
        ),
        ("capability", {"capabilityId": capability_id, "goalId": "goal-1"}),
        ("phase", {"phaseId": phase_id, "goalId": "goal-1"}),
    ]

    for kind, scope in cases:
        created = _create(db_path, scope_kind=kind, scope=scope)
        stored = review_session_service.get_session(
            created["session"]["id"], db_path=db_path
        )
        assert stored["scopeKind"] == kind
        assert stored["scope"] == scope
        assert stored["state"] == "prepared"
        assert stored["revision"] == 1
        assert stored["startedAt"] is None
        assert stored["mastery"] is None


def test_note_scope_freezes_the_current_revision_when_omitted(db_path: Path) -> None:
    stored = review_session_service.get_session(
        _create(db_path)["session"]["id"], db_path=db_path
    )
    assert stored["scope"] == {"noteId": NOTE_ID, "noteRevision": 1}


def test_resource_section_scope_freezes_the_unit_revision(db_path: Path) -> None:
    created = _create(
        db_path,
        scope_kind="resource_section",
        scope={"documentId": DOCUMENT_ID, "unitId": UNIT_ID},
    )
    stored = review_session_service.get_session(
        created["session"]["id"], db_path=db_path
    )
    assert stored["scope"]["contentRevisionId"] == CONTENT_REVISION


def test_scope_rows_must_exist_and_belong_together(db_path: Path) -> None:
    cases = [
        ("note", {"noteId": "note-absent"}, "RESOURCE_NOT_FOUND", 404),
        (
            "resource_section",
            {"documentId": DOCUMENT_ID, "unitId": "lu-absent"},
            "RESOURCE_NOT_FOUND",
            404,
        ),
        ("capability", {"capabilityId": "cap-absent"}, "RESOURCE_NOT_FOUND", 404),
        ("phase", {"phaseId": "phase-absent"}, "RESOURCE_NOT_FOUND", 404),
        ("concept", {"conceptId": "concept-1", "goalId": "goal-absent"}, "RESOURCE_NOT_FOUND", 404),
    ]
    for kind, scope, code, status in cases:
        with pytest.raises(ReviewSessionError) as raised:
            _create(db_path, scope_kind=kind, scope=scope)
        assert (raised.value.code, raised.value.status) == (code, status)

    # A capability id with a foreign goal id is a scope error, not "not found".
    capability_id = _capability_id(db_path)
    goal_intent_service.create_goal(
        db_path=db_path, goal_id="goal-2", name="另一目标", goal_kind="exam"
    )
    with pytest.raises(ReviewSessionError) as foreign:
        _create(
            db_path,
            scope_kind="capability",
            scope={"capabilityId": capability_id, "goalId": "goal-2"},
        )
    assert foreign.value.code == "INVALID_REVIEW_SCOPE"

    # A stale section revision is a conflict, so the caller re-reads instead of
    # reviewing content the server no longer serves for that unit.
    with pytest.raises(ReviewSessionError) as stale:
        _create(
            db_path,
            scope_kind="resource_section",
            scope={
                "documentId": DOCUMENT_ID,
                "unitId": UNIT_ID,
                "contentRevisionId": "revision-old",
            },
        )
    assert (stale.value.code, stale.value.status) == ("REVISION_CONFLICT", 409)

    # A soft-deleted note is not reviewable.
    note_service.soft_delete_note(NOTE_ID, db_path=db_path, expected_revision=1)
    with pytest.raises(ReviewSessionError) as deleted:
        _create(db_path, scope={"noteId": NOTE_ID})
    assert deleted.value.code == "RESOURCE_NOT_FOUND"


@pytest.mark.parametrize(
    ("kind", "scope", "message"),
    [
        ("goal", {"goalId": "goal-1"}, "不支持的复习范围类型"),
        ("note", {}, "复习范围缺少必填字段"),
        ("note", {"noteId": "   "}, "复习范围缺少必填字段"),
        ("note", {"noteId": NOTE_ID, "unknown": "x"}, "未知字段"),
        ("concept", {"conceptId": "c-1", "label": {"nested": True}}, "必须是字符串或整数"),
        ("resource_section", {"documentId": DOCUMENT_ID}, "复习范围缺少必填字段"),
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
# Listing (#395): the state selection happens before the window, not after
# ---------------------------------------------------------------------------


def _stamp_created_at(db_path: Path, session_id: str, created_at: str) -> None:
    """Test arrangement for ordering: the domain writer always stamps "now".

    ``created_at`` only has second precision, so creating 20 sessions in a loop
    cannot produce a stable order. Writing the timestamp directly keeps the
    ordering assertion about the query, not about how fast the test runs.
    """
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "UPDATE review_sessions SET created_at = ? WHERE id = ?;",
            (created_at, session_id),
        )
        conn.commit()


def _closed_session(db_path: Path, *, state: str) -> str:
    session = _active(db_path)
    review_session_service.close_session(
        session["id"], db_path=db_path, expected_revision=session["revision"], state=state
    )
    return session["id"]


def test_state_selection_happens_before_the_limit(db_path: Path) -> None:
    """Older ``prepared``/``active`` sessions survive a wall of newer closed ones."""
    older_prepared = _create(db_path)["session"]
    older_active = _active(db_path)
    _stamp_created_at(db_path, older_prepared["id"], "2026-01-01T00:00:01+00:00")
    _stamp_created_at(db_path, older_active["id"], "2026-01-01T00:00:02+00:00")

    closed_ids: list[str] = []
    for index in range(20):
        session_id = _closed_session(
            db_path, state="completed" if index % 2 == 0 else "abandoned"
        )
        _stamp_created_at(db_path, session_id, f"2026-02-01T00:00:{index:02d}+00:00")
        closed_ids.append(session_id)

    # Unfiltered history keeps the documented order and is full of the newer
    # closed sessions - exactly the window that used to hide the older todos.
    unfiltered = review_session_service.list_sessions(db_path=db_path, limit=20)
    assert [row["id"] for row in unfiltered] == list(reversed(closed_ids))
    assert {row["id"] for row in unfiltered} == set(closed_ids)

    pending = review_session_service.list_sessions(
        db_path=db_path, states=("prepared", "active"), limit=20
    )
    assert [row["id"] for row in pending] == [older_active["id"], older_prepared["id"]]
    assert {row["state"] for row in pending} == {"prepared", "active"}

    # The limit trims the already-filtered set, never the raw table.
    capped = review_session_service.list_sessions(
        db_path=db_path, states=("prepared", "active"), limit=1
    )
    assert [row["id"] for row in capped] == [older_active["id"]]


def test_state_selection_keeps_the_documented_order_on_ties(db_path: Path) -> None:
    ids = [_create(db_path)["session"]["id"] for _ in range(3)]
    for session_id in ids:
        _stamp_created_at(db_path, session_id, "2026-03-01T00:00:00+00:00")

    listed = review_session_service.list_sessions(
        db_path=db_path, states=("prepared",), limit=3
    )
    assert [row["id"] for row in listed] == sorted(ids, reverse=True)


def test_listing_without_states_keeps_every_state_and_composes_with_scope(
    db_path: Path,
) -> None:
    prepared = _create(db_path)["session"]["id"]
    closed = _closed_session(db_path, state="completed")

    everything = review_session_service.list_sessions(db_path=db_path)
    assert {row["id"] for row in everything} == {prepared, closed}
    assert {row["state"] for row in everything} == {"prepared", "completed"}

    # ``scope_kind`` and the state selection compose; neither widens the other.
    scoped = review_session_service.list_sessions(
        db_path=db_path, scope_kind="note", states=("completed",)
    )
    assert [row["id"] for row in scoped] == [closed]


def test_listing_refuses_unknown_or_empty_states(db_path: Path) -> None:
    _create(db_path)

    with pytest.raises(ReviewSessionError) as unknown:
        review_session_service.list_sessions(db_path=db_path, states=("done",))
    assert (unknown.value.code, unknown.value.status) == ("INVALID_SESSION_STATE", 422)

    with pytest.raises(ReviewSessionError) as empty:
        review_session_service.list_sessions(db_path=db_path, states=())
    assert (empty.value.code, empty.value.status) == ("INVALID_SESSION_STATE", 422)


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


def test_response_self_assessment_requires_user_report_and_keeps_source_rules(db_path: Path) -> None:
    active = _active(db_path)
    with pytest.raises(ReviewSessionError) as conflict:
        review_session_service.record_response(
            active["id"], body="推断内容", self_assessment="partial",
            source_type="model_inference", db_path=db_path,
        )
    assert conflict.value.code == "INVALID_SELF_ASSESSMENT_SOURCE"
    with closing(database.get_readonly_connection(db_path)) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM review_session_responses"
        ).fetchone()[0] == 0

    self_report = review_session_service.record_response(
        active["id"], body="我的自评", self_assessment="partial",
        source_type="user_report", db_path=db_path,
    )["response"]
    inferred_answer = review_session_service.record_response(
        active["id"], body="不带自评的模型来源回答",
        source_type="model_inference", db_path=db_path,
    )["response"]
    assert self_report["selfAssessmentSource"] == "user_report"
    assert inferred_answer["selfAssessment"] is None
    assert inferred_answer["selfAssessmentSource"] is None


def test_response_source_projection_reads_the_stored_source_type(db_path: Path) -> None:
    active = _active(db_path)
    with closing(database.get_connection(db_path)) as conn:
        insert_response(
            conn,
            id="response-partial-model",
            session_id=active["id"],
            prompt_id=None,
            body="历史记录",
            self_assessment="partial",
            source_type="model_inference",
            hint_used=0,
            occurred_at=_now(),
            observation_id=None,
            dedupe_key="partial-model",
            request_fingerprint="f" * 64,
            created_at=_now(),
        )
        conn.commit()
    response = review_session_service.get_session(active["id"], db_path=db_path)[
        "records"
    ]["responses"][0]
    assert response["selfAssessmentSource"] == "model_inference"
    suggestion = review_session_service.suggest_next_check(active["id"], db_path=db_path)
    assert "self_reported_partial" not in suggestion["reasons"]
    assert "partial" not in suggestion["evidence"]["selfAssessments"]
    with closing(database.get_readonly_connection(db_path)) as conn:
        stored = conn.execute(
            "SELECT self_assessment, source_type FROM review_session_responses WHERE id = ?",
            ("response-partial-model",),
        ).fetchone()
    assert tuple(stored) == ("partial", "model_inference")


def test_historical_response_retry_returns_original_without_new_write(db_path: Path) -> None:
    session = _active(db_path)
    payload = {
        "sessionId": session["id"], "promptId": None, "body": "历史回答",
        "selfAssessment": "partial", "sourceType": "model_inference",
        "hintUsed": False, "occurredAt": None, "observationId": None,
    }
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    with closing(database.get_connection(db_path)) as conn:
        insert_response(
            conn, id="historic-replay", session_id=session["id"], prompt_id=None,
            body="历史回答", self_assessment="partial", source_type="model_inference",
            hint_used=0, occurred_at=_now(), observation_id=None, dedupe_key="historic-key",
            request_fingerprint=hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
            created_at=_now(),
        )
        conn.commit()
    replay = review_session_service.record_response(
        session["id"], body="历史回答", self_assessment="partial", source_type="model_inference",
        dedupe_key="historic-key", hint_used=False, db_path=db_path,
    )
    assert replay["status"] == "already_applied"
    assert replay["response"]["selfAssessmentSource"] == "model_inference"
    with pytest.raises(ReviewSessionError) as conflict:
        review_session_service.record_response(
            session["id"], body="变更回答", self_assessment="partial", source_type="model_inference",
            dedupe_key="historic-key", db_path=db_path,
        )
    assert conflict.value.code == "IDEMPOTENCY_CONFLICT"
    with closing(database.get_readonly_connection(db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM review_session_responses").fetchone()[0] == 1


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
        session["id"],
        reason="用户卡在递归基的直觉上。",
        draft_ref="draft:review-session-1",
        db_path=db_path,
    )
    assert opened["status"] == "applied"
    assert opened["segment"]["draftRef"] == "draft:review-session-1"

    inside = review_session_service.get_session(session["id"], db_path=db_path)
    assert inside["activityId"] == activity["id"]
    assert [item["id"] for item in inside["records"]["responses"]] == [response["id"]]
    assert [item["id"] for item in inside["records"]["prompts"]] == [prompt["id"]]

    closed = review_session_service.close_teaching_segment(
        session["id"], opened["segment"]["id"], db_path=db_path
    )
    assert closed["segment"]["state"] == "closed"
    assert closed["segment"]["draftRef"] == "draft:review-session-1"
    # The close response already points back at the same session/activity, so
    # the client resumes the review instead of opening a new one.
    assert closed["session"]["id"] == session["id"]
    assert closed["session"]["activityId"] == activity["id"]
    assert [item["id"] for item in closed["session"]["records"]["responses"]] == [
        response["id"]
    ]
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


def test_historical_schedule_retry_preserves_original_after_source_fix(
    db_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    active = _active(db_path)
    with closing(database.get_connection(db_path)) as conn:
        insert_response(
            conn, id="historical-inferred", session_id=active["id"], prompt_id=None,
            body="历史推断", self_assessment="partial", source_type="model_inference",
            hint_used=0, occurred_at=_now(), observation_id=None, dedupe_key="historic-response",
            request_fingerprint="f" * 64, created_at=_now(),
        )
        conn.commit()
    current_suggestion = review_session_service._suggestion

    def legacy_suggestion(session, conn, due_at):
        result = current_suggestion(session, conn, due_at)
        result["reasons"].insert(1, "self_reported_partial")
        result["evidence"]["selfAssessments"] = ["partial"]
        return result

    with monkeypatch.context() as legacy:
        legacy.setattr(review_session_service, "_suggestion", legacy_suggestion)
        first = review_session_service.schedule_next_check(
            active["id"], db_path=db_path, dedupe_key="historical-schedule"
        )
    replay = review_session_service.schedule_next_check(
        active["id"], db_path=db_path, dedupe_key="historical-schedule"
    )
    assert replay["status"] == "already_applied"
    assert replay["schedule"]["id"] == first["schedule"]["id"]
    assert replay["schedule"]["reason"] == first["schedule"]["reason"]
    assert "self_reported_partial" not in replay["suggestion"]["reasons"]
    with pytest.raises(ReviewSessionError) as conflict:
        review_session_service.schedule_next_check(
            active["id"], db_path=db_path, dedupe_key="historical-schedule",
            due_at="2026-11-16T12:00:00+00:00",
        )
    assert conflict.value.code == "IDEMPOTENCY_CONFLICT"
    other = _active(db_path)
    with pytest.raises(ReviewSessionError) as other_conflict:
        review_session_service.schedule_next_check(
            other["id"], db_path=db_path, dedupe_key="historical-schedule",
        )
    assert other_conflict.value.code == "IDEMPOTENCY_CONFLICT"
    # A new response changes the suggestion's evidence only. The client's request is
    # unchanged, so the retry replays the frozen row instead of 409ing on it.
    review_session_service.record_response(
        active["id"], db_path=db_path, body="新用户自评", self_assessment="understood",
        source_type="user_report",
    )
    retried = review_session_service.schedule_next_check(
        active["id"], db_path=db_path, dedupe_key="historical-schedule",
    )
    assert retried["status"] == "already_applied"
    assert retried["schedule"]["id"] == first["schedule"]["id"]
    assert retried["schedule"]["evidence"] == first["schedule"]["evidence"]
    with closing(database.get_readonly_connection(db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM review_schedules").fetchone()[0] == 1


def test_same_tier_user_report_with_same_dedupe_key_replays_and_keeps_one_schedule(
    db_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    active = _active(db_path)
    with closing(database.get_connection(db_path)) as conn:
        insert_response(
            conn, id="historical-inferred-same-tier", session_id=active["id"], prompt_id=None,
            body="历史推断", self_assessment="partial", source_type="model_inference",
            hint_used=0, occurred_at=_now(), observation_id=None, dedupe_key="historic-resp-same-tier",
            request_fingerprint="f" * 64, created_at=_now(),
        )
        conn.commit()
    current_suggestion = review_session_service._suggestion

    def legacy_suggestion(session, conn, due_at):
        result = current_suggestion(session, conn, due_at)
        result["reasons"].insert(1, "self_reported_partial")
        result["evidence"]["selfAssessments"] = ["partial"]
        return result

    with monkeypatch.context() as legacy:
        legacy.setattr(review_session_service, "_suggestion", legacy_suggestion)
        first = review_session_service.schedule_next_check(
            active["id"], db_path=db_path, dedupe_key="same-tier-schedule"
        )

    # A later response moves the derived suggestion, never the client's request:
    # the same key still answers with the schedule it froze the first time.
    review_session_service.record_response(
        active["id"], db_path=db_path, body="补充真实自评",
        self_assessment="partial", source_type="user_report",
    )
    replay = review_session_service.schedule_next_check(
        active["id"], db_path=db_path, dedupe_key="same-tier-schedule"
    )
    assert replay["status"] == "already_applied"
    assert replay["schedule"]["id"] == first["schedule"]["id"]

    with closing(database.get_readonly_connection(db_path)) as conn:
        rows = conn.execute("SELECT id, reason, evidence_json FROM review_schedules").fetchall()
        assert len(rows) == 1
        assert rows[0]["id"] == first["schedule"]["id"]
        assert rows[0]["reason"] == first["schedule"]["reason"]
        assert json.loads(rows[0]["evidence_json"]) == first["schedule"]["evidence"]


def test_historical_schedule_exact_replay_remains_already_applied_and_readonly(
    db_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    active = _active(db_path)
    with closing(database.get_connection(db_path)) as conn:
        insert_response(
            conn, id="historical-inferred-replay", session_id=active["id"], prompt_id=None,
            body="历史推断", self_assessment="unsure", source_type="model_inference",
            hint_used=0, occurred_at=_now(), observation_id=None, dedupe_key="historic-resp-replay",
            request_fingerprint="e" * 64, created_at=_now(),
        )
        conn.commit()
    current_suggestion = review_session_service._suggestion

    def legacy_suggestion(session, conn, due_at):
        result = current_suggestion(session, conn, due_at)
        result["reasons"].insert(1, "self_reported_unsure")
        result["evidence"]["selfAssessments"] = ["unsure"]
        return result

    with monkeypatch.context() as legacy:
        legacy.setattr(review_session_service, "_suggestion", legacy_suggestion)
        first = review_session_service.schedule_next_check(
            active["id"], db_path=db_path, dedupe_key="exact-replay-schedule"
        )

    replay = review_session_service.schedule_next_check(
        active["id"], db_path=db_path, dedupe_key="exact-replay-schedule"
    )
    assert replay["status"] == "already_applied"
    assert replay["schedule"]["id"] == first["schedule"]["id"]
    assert replay["schedule"]["reason"] == first["schedule"]["reason"]
    assert replay["schedule"]["evidence"] == first["schedule"]["evidence"]
    assert "self_reported_unsure" not in replay["suggestion"]["reasons"]
    with closing(database.get_readonly_connection(db_path)) as conn:
        row = conn.execute("SELECT reason, evidence_json FROM review_schedules WHERE id = ?", (first["schedule"]["id"],)).fetchone()
        assert row["reason"] == first["schedule"]["reason"]
        assert json.loads(row["evidence_json"]) == first["schedule"]["evidence"]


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


def test_api_exposes_the_today_check_projection(api: TestClient) -> None:
    """The desk reads one projection; the schedule itself stays the fact (#119)."""
    created = api.post(
        "/api/review-sessions",
        json={"scopeKind": "note", "scope": {"noteId": NOTE_ID}, "title": "复习"},
    ).json()["session"]
    api.post(
        f"/api/review-sessions/{created['id']}/activate",
        json={"expectedRevision": created["revision"]},
    )
    scheduled = api.post(
        f"/api/review-sessions/{created['id']}/schedules",
        json={"dueAt": "2020-01-01T00:00:00+00:00"},
    )
    assert scheduled.status_code == 200

    response = api.get("/api/review/today-checks")

    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert [
        (item["dueStatus"], item["state"], item["sourceStatus"], item["sessionState"])
        for item in items
    ] == [("due", "scheduled", "ready", "active")]
    assert items[0]["scheduleId"] == scheduled.json()["schedule"]["id"]
    # It is a read: the schedule is untouched, and nothing claims mastery.
    assert api.get("/api/review-schedules").json()["schedules"][0]["state"] == "scheduled"
    assert items[0]["mastery"] is None


def test_api_exposes_the_session_flow_and_maps_codes(api: TestClient) -> None:
    created = api.post(
        "/api/review-sessions",
        json={"scopeKind": "note", "scope": {"noteId": NOTE_ID}, "title": "复习"},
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
    assert response["selfAssessmentSource"] == "user_report"
    fetched = api.get(f"/api/review-sessions/{session['id']}")
    assert fetched.status_code == 200
    saved = fetched.json()["records"]["responses"][0]
    assert saved["selfAssessmentSource"] == response["sourceType"]

    rejected = api.post(
        f"/api/review-sessions/{session['id']}/responses",
        json={
            "body": "错误地把推断作为自评",
            "selfAssessment": "partial",
            "sourceType": "model_inference",
        },
    )
    assert rejected.status_code == 422
    assert rejected.json()["detail"]["code"] == "INVALID_SELF_ASSESSMENT_SOURCE"

    feedback = api.post(
        f"/api/review-sessions/{session['id']}/responses/{response['id']}/feedback",
        json={"body": "模型反馈", "verdict": "partial", "modelRef": "test-model"},
    )
    assert feedback.status_code == 200, feedback.text
    assert feedback.json()["feedback"]["sourceType"] == "model_inference"
    assert feedback.json()["feedback"]["mastery"] is None

    teaching = api.post(
        f"/api/review-sessions/{session['id']}/teaching-segments",
        json={"reason": "需要补学", "draftRef": "draft:api"},
    ).json()["segment"]
    assert teaching["draftRef"] == "draft:api"
    resumed = api.post(
        f"/api/review-sessions/{session['id']}/teaching-segments/{teaching['id']}/close",
        json={},
    ).json()
    assert resumed["session"]["id"] == session["id"]
    assert resumed["session"]["records"]["responses"][0]["feedbacks"][0]["verdict"] == "partial"

    closed = api.post(
        f"/api/review-sessions/{session['id']}/close",
        json={"expectedRevision": active["revision"]},
    ).json()
    assert closed["state"] == "completed"
    assert closed["mastery"] is None

    suggestion = api.get(f"/api/review-sessions/{session['id']}/next-suggestion")
    assert suggestion.status_code == 200
    assert suggestion.json()["dueAt"] is None

    schedule = api.post(
        f"/api/review-sessions/{session['id']}/schedules", json={}
    ).json()["schedule"]
    assert schedule["dueAt"] is None
    deferred = api.post(
        f"/api/review-schedules/{schedule['id']}/defer",
        json={"expectedRevision": schedule["revision"], "dueAt": "2026-11-20T09:00:00+00:00"},
    )
    assert deferred.status_code == 200, deferred.text
    assert deferred.json()["state"] == "deferred"
    ignored = api.post(
        f"/api/review-schedules/{schedule['id']}/ignore",
        json={"expectedRevision": deferred.json()["revision"]},
    )
    assert ignored.status_code == 200
    assert ignored.json()["state"] == "ignored"

    invalid = api.post(
        "/api/review-sessions",
        json={"scopeKind": "concept", "scope": {"label": "缺 id"}},
    )
    assert invalid.status_code == 422
    assert invalid.json()["detail"]["code"] == "INVALID_REVIEW_SCOPE"

    missing = api.get("/api/review-sessions/review-session-absent")
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"


def test_api_listing_selects_states_before_the_window(api: TestClient) -> None:
    pending = api.post(
        "/api/review-sessions",
        json={"scopeKind": "note", "scope": {"noteId": NOTE_ID}, "title": "待复习"},
    ).json()["session"]
    closed = api.post(
        "/api/review-sessions",
        json={"scopeKind": "note", "scope": {"noteId": NOTE_ID}, "title": "已结束"},
    ).json()["session"]
    active = api.post(
        f"/api/review-sessions/{closed['id']}/activate",
        json={"expectedRevision": closed["revision"]},
    ).json()
    ended = api.post(
        f"/api/review-sessions/{closed['id']}/close",
        json={"expectedRevision": active["revision"]},
    ).json()
    assert ended["state"] == "completed"

    # No selection keeps the legacy listing: every state, newest first.
    default_listing = api.get("/api/review-sessions")
    assert default_listing.status_code == 200
    assert {session["state"] for session in default_listing.json()["sessions"]} == {
        "prepared",
        "completed",
    }

    pending_listing = api.get(
        "/api/review-sessions", params={"states": "prepared,active"}
    )
    assert pending_listing.status_code == 200, pending_listing.text
    assert [session["id"] for session in pending_listing.json()["sessions"]] == [
        pending["id"]
    ]

    unknown = api.get("/api/review-sessions", params={"states": "prepared,done"})
    assert unknown.status_code == 422
    assert unknown.json()["detail"]["code"] == "INVALID_SESSION_STATE"

    blank = api.get("/api/review-sessions", params={"states": " , "})
    assert blank.status_code == 422
    assert blank.json()["detail"]["code"] == "INVALID_SESSION_STATE"

    # The documented window bounds are unchanged by the new parameter.
    assert api.get("/api/review-sessions", params={"limit": 0}).status_code == 422
    assert api.get("/api/review-sessions", params={"limit": 201}).status_code == 422


def test_ended_session_still_replays_stored_records_and_refuses_new_writes(
    api: TestClient,
) -> None:
    created = api.post(
        "/api/review-sessions",
        json={"scopeKind": "note", "scope": {"noteId": NOTE_ID}},
    ).json()["session"]
    route = f"/api/review-sessions/{created['id']}"
    active = api.post(
        f"{route}/activate", json={"expectedRevision": created["revision"]}
    ).json()

    prompt_request = {
        "interaction": "recall",
        "body": "复述要点。",
        "dedupeKey": "replay-prompt",
    }
    prompt = api.post(f"{route}/prompts", json=prompt_request).json()["prompt"]
    hint_request = {
        "body": "提示一",
        "promptId": prompt["id"],
        "dedupeKey": "replay-hint",
    }
    hint = api.post(f"{route}/hints", json=hint_request).json()["hint"]
    response_request = {
        "body": "我的回答",
        "promptId": prompt["id"],
        "dedupeKey": "replay-response",
    }
    response = api.post(f"{route}/responses", json=response_request).json()["response"]

    closed = api.post(
        f"{route}/close",
        json={"expectedRevision": active["revision"], "state": "completed"},
    )
    assert closed.status_code == 200, closed.text
    assert closed.json()["state"] == "completed"

    replays = (
        ("prompts", prompt_request, "prompt", prompt["id"], "fresh-prompt"),
        ("hints", hint_request, "hint", hint["id"], "fresh-hint"),
        ("responses", response_request, "response", response["id"], "fresh-response"),
    )
    for endpoint, payload, field, original_id, fresh_key in replays:
        replayed = api.post(f"{route}/{endpoint}", json=payload)
        assert replayed.status_code == 200, (endpoint, replayed.text)
        assert replayed.json()["status"] == "already_applied"
        assert replayed.json()[field]["id"] == original_id

        changed = api.post(
            f"{route}/{endpoint}",
            json={**payload, "body": payload["body"] + "（改）"},
        )
        assert changed.status_code == 409, (endpoint, changed.text)
        assert changed.json()["detail"]["code"] == "IDEMPOTENCY_CONFLICT"

        fresh = api.post(
            f"{route}/{endpoint}",
            json={
                **payload,
                "body": payload["body"] + "（新增）",
                "dedupeKey": fresh_key,
            },
        )
        assert fresh.status_code == 409, (endpoint, fresh.text)
        assert fresh.json()["detail"]["code"] == "INVALID_SESSION_TRANSITION"

    other = api.post(
        "/api/review-sessions",
        json={"scopeKind": "note", "scope": {"noteId": NOTE_ID}},
    ).json()["session"]
    other_route = f"/api/review-sessions/{other['id']}"
    other_active = api.post(
        f"{other_route}/activate", json={"expectedRevision": other["revision"]}
    ).json()
    other_prompt_id = api.post(
        f"{other_route}/prompts",
        json={
            "interaction": "recall",
            "body": "另一个会话的题目。",
            "dedupeKey": "replay-prompt-other",
        },
    ).json()["prompt"]["id"]
    assert other_active["state"] == "active"

    cross_session = (
        ("prompts", prompt_request),
        ("hints", {**hint_request, "promptId": other_prompt_id}),
        ("responses", {**response_request, "promptId": other_prompt_id}),
    )
    for endpoint, payload in cross_session:
        reused = api.post(f"{other_route}/{endpoint}", json=payload)
        assert reused.status_code == 409, (endpoint, reused.text)
        assert reused.json()["detail"]["code"] == "IDEMPOTENCY_CONFLICT"

    records = api.get(route).json()["records"]
    assert {key: len(records[key]) for key in ("prompts", "hints", "responses")} == {
        "prompts": 1,
        "hints": 1,
        "responses": 1,
    }
    other_records = api.get(other_route).json()["records"]
    assert len(other_records["prompts"]) == 1
    assert other_records["hints"] == []
    assert other_records["responses"] == []


def test_audit_self_assessment_sources_is_read_only_and_reports_conflicts(db_path: Path, tmp_path: Path) -> None:
    script = Path(__file__).parents[1] / "scripts" / "audit_self_assessment_sources.py"
    clean_db = tmp_path / "audit-clean.sqlite3"
    conflict_db = tmp_path / "audit-conflict.sqlite3"
    shutil.copy2(db_path, clean_db)
    shutil.copy2(db_path, conflict_db)

    def run(path: Path) -> tuple[subprocess.CompletedProcess[str], str]:
        before = hashlib.sha256(path.read_bytes()).hexdigest()
        result = subprocess.run(
            [sys.executable, str(script), "--db", str(path)],
            cwd=Path(__file__).parents[1],
            capture_output=True,
            text=True,
            check=False,
        )
        after = hashlib.sha256(path.read_bytes()).hexdigest()
        assert after == before
        return result, after

    clean, _ = run(clean_db)
    assert clean.returncode == 0, clean.stdout + clean.stderr
    assert "总数: 0; 有自评: 0" in clean.stdout

    with closing(database.get_connection(conflict_db)) as conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute(
            """INSERT INTO review_session_responses (
                 id, session_id, prompt_id, body, self_assessment, source_type,
                 hint_used, occurred_at, observation_id, dedupe_key,
                 request_fingerprint, created_at
               ) VALUES (?, ?, NULL, ?, ?, ?, 0, ?, NULL, ?, ?, ?)""",
            (
                "historical-secret-id-abcdef12", "orphan-session", "private body",
                "partial", "model_inference", _now(), "audit-key", "f" * 64, _now(),
            ),
        )
        conn.commit()
    conflict, _ = run(conflict_db)
    assert conflict.returncode == 2, conflict.stdout + conflict.stderr
    assert "自评来源冲突: 1" in conflict.stdout
    assert "abcdef12" in conflict.stdout
    assert "private body" not in conflict.stdout


def test_api_never_offers_a_write_endpoint_for_legacy_tasks(api: TestClient) -> None:
    listed = api.get("/api/review/legacy-tasks")
    assert listed.status_code == 200
    assert listed.json()["readOnly"] is True
    assert listed.json()["items"] == []

    written = api.post("/api/review/legacy-tasks/review-task-1", json={"status": "validated"})
    assert written.status_code in (404, 405)


# ---------------------------------------------------------------------------
# W6-04 hints are an observation condition, W6-05 feedback is separate
# ---------------------------------------------------------------------------


def test_hint_survives_a_later_correct_self_report(db_path: Path) -> None:
    session = _active(db_path)
    prompt = review_session_service.record_prompt(
        session["id"], interaction="recall", body="复述要点。", origin="user", db_path=db_path
    )["prompt"]
    hint = review_session_service.record_hint(
        session["id"], body="先想适用条件。", prompt_id=prompt["id"], level=1, db_path=db_path
    )["hint"]
    review_session_service.record_response(
        session["id"],
        body="答对了。",
        prompt_id=prompt["id"],
        self_assessment="understood",
        hint_used=True,
        db_path=db_path,
    )

    suggestion = review_session_service.suggest_next_check(session["id"], db_path=db_path)
    completed = review_session_service.close_session(
        session["id"], db_path=db_path, expected_revision=session["revision"]
    )

    assert suggestion["evidence"]["hintCount"] == 1
    assert "hint_was_used" in suggestion["reasons"]
    # A later correct self-report neither deletes nor hides the hint.
    assert [item["id"] for item in completed["records"]["hints"]] == [hint["id"]]
    assert completed["records"]["responses"][0]["hintUsed"] is True
    assert completed["records"]["responses"][0]["selfAssessmentSource"] == "user_report"


def test_model_feedback_is_stored_and_returned_apart_from_the_self_assessment(
    db_path: Path,
) -> None:
    session = _active(db_path)
    prompt = review_session_service.record_prompt(
        session["id"], interaction="explain", body="解释闭包。", origin="user", db_path=db_path
    )["prompt"]
    response = review_session_service.record_response(
        session["id"],
        body="闭包是函数加环境。",
        prompt_id=prompt["id"],
        self_assessment="partial",
        db_path=db_path,
    )["response"]

    model = review_session_service.record_feedback(
        response["id"],
        body="捕获的是变量本身，不是值。",
        verdict="partial",
        model_ref="test-model",
        db_path=db_path,
    )
    assert model["status"] == "applied"
    assert model["feedback"]["sourceType"] == "model_inference"
    assert model["feedback"]["mastery"] is None

    stored = review_session_service.get_session(session["id"], db_path=db_path)
    saved = stored["records"]["responses"][0]
    assert saved["body"] == "闭包是函数加环境。"
    assert saved["selfAssessment"] == "partial"
    assert saved["selfAssessmentSource"] == "user_report"
    assert saved["verification"] is None
    # The model statement is its own row, not folded into the self-assessment.
    assert [item["id"] for item in saved["feedbacks"]] == [model["feedback"]["id"]]
    assert saved["feedbacks"][0]["verdict"] == "partial"
    assert saved["feedbacks"][0]["modelRef"] == "test-model"


def test_feedback_is_attributed_idempotent_and_survives_completion(db_path: Path) -> None:
    session = _active(db_path)
    response = review_session_service.record_response(
        session["id"], body="我的回答", db_path=db_path
    )["response"]

    user_note = review_session_service.record_feedback(
        response["id"],
        body="自己补一句：这里还不稳。",
        source_type="user_report",
        db_path=db_path,
    )["feedback"]
    assert user_note["sourceType"] == "user_report"
    assert user_note["verdict"] is None

    payload = {
        "body": "迟到的模型反馈。",
        "verdict": "unknown",
        "db_path": db_path,
        "dedupe_key": "feedback-key-1",
    }
    first = review_session_service.record_feedback(response["id"], **payload)
    replay = review_session_service.record_feedback(response["id"], **payload)
    assert first["status"] == "applied"
    assert replay["status"] == "already_applied"
    assert replay["feedback"]["id"] == first["feedback"]["id"]

    with pytest.raises(ReviewSessionError) as conflict:
        review_session_service.record_feedback(
            response["id"], body="不同内容", db_path=db_path, dedupe_key="feedback-key-1"
        )
    assert conflict.value.code == "IDEMPOTENCY_CONFLICT"

    review_session_service.close_session(
        session["id"], db_path=db_path, expected_revision=session["revision"]
    )
    late = review_session_service.record_feedback(
        response["id"], body="活动结束后才返回的反馈。", db_path=db_path
    )
    assert late["status"] == "applied"
    stored = review_session_service.get_session(session["id"], db_path=db_path)
    assert len(stored["records"]["responses"][0]["feedbacks"]) == 3
    assert stored["records"]["responses"][0]["verification"] is None


def test_invalid_feedback_values_are_refused(db_path: Path) -> None:
    session = _active(db_path)
    response = review_session_service.record_response(
        session["id"], body="我的回答", db_path=db_path
    )["response"]

    with pytest.raises(ReviewSessionError) as bad_verdict:
        review_session_service.record_feedback(
            response["id"], body="反馈", verdict="mastered", db_path=db_path
        )
    assert bad_verdict.value.code == "INVALID_FEEDBACK_VERDICT"

    with pytest.raises(ReviewSessionError) as bad_source:
        review_session_service.record_feedback(
            response["id"], body="反馈", source_type="app_observed", db_path=db_path
        )
    assert bad_source.value.code == "INVALID_FEEDBACK_SOURCE"

    with pytest.raises(ReviewSessionError) as missing:
        review_session_service.record_feedback(
            "review-response-absent", body="反馈", db_path=db_path
        )
    assert (missing.value.code, missing.value.status) == ("RESOURCE_NOT_FOUND", 404)

    # A mismatched session id must not let feedback cross sessions.
    other = _active(db_path)
    with pytest.raises(ReviewSessionError) as wrong_session:
        review_session_service.record_feedback(
            response["id"], body="反馈", session_id=other["id"], db_path=db_path
        )
    assert (wrong_session.value.code, wrong_session.value.status) == (
        "RESOURCE_NOT_FOUND",
        404,
    )


# ---------------------------------------------------------------------------
# W6-07 manual scheduling
# ---------------------------------------------------------------------------


def test_schedule_can_be_deferred_and_ignored_without_a_mastery_claim(
    db_path: Path,
) -> None:
    session = _active(db_path)
    schedule = review_session_service.schedule_next_check(
        session["id"], db_path=db_path
    )["schedule"]
    assert schedule["dueAt"] is None
    assert schedule["reason"].split(",")[0] == "no_explicit_due_date"
    assert schedule["mastery"] is None

    deferred = review_session_service.defer_check(
        schedule["id"],
        db_path=db_path,
        expected_revision=schedule["revision"],
        due_at="2026-11-20T09:00:00+00:00",
    )
    assert deferred["state"] == "deferred"
    assert deferred["dueAt"] == "2026-11-20T09:00:00+00:00"
    assert deferred["reason"] == "user_deferred"

    ignored = review_session_service.ignore_check(
        schedule["id"], db_path=db_path, expected_revision=deferred["revision"]
    )
    assert ignored["state"] == "ignored"
    assert ignored["reason"] == "user_ignored"

    # Ignoring is reversible; a reviewed check is terminal and says nothing
    # beyond "a review happened".
    reopened = review_session_service.update_schedule(
        schedule["id"],
        db_path=db_path,
        state="scheduled",
        expected_revision=ignored["revision"],
    )
    reviewed = review_session_service.update_schedule(
        schedule["id"],
        db_path=db_path,
        state="reviewed",
        expected_revision=reopened["revision"],
    )
    assert reviewed["state"] == "reviewed"
    with pytest.raises(ReviewSessionError) as terminal:
        review_session_service.update_schedule(
            schedule["id"],
            db_path=db_path,
            state="scheduled",
            expected_revision=reviewed["revision"],
        )
    assert terminal.value.code == "INVALID_SCHEDULE_TRANSITION"
    assert "mastery" in reviewed and reviewed["mastery"] is None


def test_suggestion_with_an_explicit_date_is_still_manual(db_path: Path) -> None:
    session = _active(db_path)
    suggestion = review_session_service.suggest_next_check(
        session["id"], db_path=db_path, due_at="2026-11-12T09:00:00+00:00"
    )

    assert suggestion["dueAt"] == "2026-11-12T09:00:00+00:00"
    assert "explicit_due_at" in suggestion["reasons"]
    assert "no_explicit_due_date" not in suggestion["reasons"]
    assert suggestion["mastery"] is None
    assert "rate" not in json.dumps(suggestion).lower()


def test_list_schedules_selects_scheduled_state_before_the_window(db_path: Path) -> None:
    """A manually-scheduled, overdue check must not be pushed out of a small
    window by newer schedules already marked reviewed (#119 - same bug class
    as #395 already fixed for session listing)."""
    session = _active(db_path)
    due = review_session_service.schedule_next_check(
        session["id"], db_path=db_path, due_at="2026-01-01T09:00:00+00:00"
    )["schedule"]

    for _ in range(3):
        other_session = _active(db_path)
        other = review_session_service.schedule_next_check(
            other_session["id"], db_path=db_path
        )["schedule"]
        review_session_service.update_schedule(
            other["id"],
            db_path=db_path,
            state="reviewed",
            expected_revision=other["revision"],
        )

    selected = review_session_service.list_schedules(
        db_path=db_path, states=("scheduled",), limit=1
    )
    assert [item["id"] for item in selected] == [due["id"]]


# ---------------------------------------------------------------------------
# #119 today-desk projection of manual checks
# ---------------------------------------------------------------------------


def _scheduled(db_path: Path, **kwargs) -> dict:
    """One active session plus its manual check; returns the schedule."""
    session = _active(db_path)
    return review_session_service.schedule_next_check(
        session["id"], db_path=db_path, **kwargs
    )["schedule"]


def test_today_checks_reports_due_future_and_unknown_without_counting_zero(
    db_path: Path,
) -> None:
    at_nine = datetime(2026, 1, 2, 9, 0, tzinfo=UTC)
    # The boundary counts as due: scheduled exactly for this instant is not
    # "still in the future".
    boundary = _scheduled(db_path, due_at=at_nine.isoformat())
    later = _scheduled(db_path, due_at="2026-01-03T09:00:00+00:00")
    undated = _scheduled(db_path)

    payload = review_schedule_projection.read_today_checks(db_path=db_path, now=at_nine)

    assert [item["scheduleId"] for item in payload["items"]] == [
        boundary["id"],
        later["id"],
        undated["id"],
    ]
    assert [item["dueStatus"] for item in payload["items"]] == ["due", "future", "unknown"]
    # An undated check is reported as unknown, never dropped as "0 due".
    assert payload["items"][2]["dueAt"] is None
    assert all(item["state"] == "scheduled" for item in payload["items"])
    assert all(item["mastery"] is None for item in payload["items"])


def test_today_checks_compares_instants_not_due_date_text(db_path: Path) -> None:
    # 09:00+08:00 is 01:00Z: earlier than the reader's 02:00Z even though its
    # text sorts after it. A one-second difference still decides the boundary.
    earlier_offset = _scheduled(db_path, due_at="2026-01-02T09:00:00+08:00")
    one_second_later = _scheduled(db_path, due_at="2026-01-02T02:00:01+00:00")

    at_two = datetime(2026, 1, 2, 2, 0, tzinfo=UTC)
    payload = review_schedule_projection.read_today_checks(db_path=db_path, now=at_two)

    assert [(item["scheduleId"], item["dueStatus"]) for item in payload["items"]] == [
        (earlier_offset["id"], "due"),
        (one_second_later["id"], "future"),
    ]


def test_today_checks_leaves_deferred_ignored_and_reviewed_checks_out(
    db_path: Path,
) -> None:
    keep = _scheduled(db_path, due_at="2026-01-02T09:00:00+00:00")
    deferred = _scheduled(db_path, due_at="2026-01-02T09:00:00+00:00")
    ignored = _scheduled(db_path, due_at="2026-01-02T09:00:00+00:00")
    reviewed = _scheduled(db_path, due_at="2026-01-02T09:00:00+00:00")

    review_session_service.defer_check(
        deferred["id"], db_path=db_path, expected_revision=deferred["revision"]
    )
    review_session_service.ignore_check(
        ignored["id"], db_path=db_path, expected_revision=ignored["revision"]
    )
    review_session_service.update_schedule(
        reviewed["id"],
        db_path=db_path,
        state="reviewed",
        expected_revision=reviewed["revision"],
    )

    payload = review_schedule_projection.read_today_checks(
        db_path=db_path, now=datetime(2026, 1, 2, 9, 0, tzinfo=UTC)
    )

    # Three explicit decisions are the learner's, not the desk's to overrule.
    assert [item["scheduleId"] for item in payload["items"]] == [keep["id"]]


def test_today_checks_marks_a_check_without_a_session_as_an_unavailable_source(
    db_path: Path,
) -> None:
    scope = {"noteId": NOTE_ID}
    with closing(database.get_connection(db_path)) as conn:
        insert_schedule(
            conn,
            id="review-schedule-orphan",
            session_id=None,
            scope_kind="note",
            scope_json=json.dumps(scope),
            due_at="2026-01-02T09:00:00+00:00",
            state="scheduled",
            reason="explicit_due_at",
            evidence_json="{}",
            revision=1,
            dedupe_key="orphan-schedule",
            request_fingerprint="0" * 64,
            created_at=_now(),
            updated_at=_now(),
        )
        conn.commit()

    payload = review_schedule_projection.read_today_checks(
        db_path=db_path, now=datetime(2026, 1, 2, 9, 0, tzinfo=UTC)
    )

    assert len(payload["items"]) == 1
    item = payload["items"][0]
    # Listed (the check exists) but not offered as a resumable source.
    assert (item["dueStatus"], item["sourceStatus"]) == ("due", "missing")
    assert item["sessionId"] is None and item["threadId"] is None
    assert item["scope"] == scope


def test_today_checks_points_back_at_the_thread_that_owns_the_session(
    db_path: Path,
) -> None:
    own_session = _active(db_path)
    own_schedule = review_session_service.schedule_next_check(
        own_session["id"], db_path=db_path, due_at="2026-01-02T09:00:00+00:00"
    )["schedule"]

    # A check written from a thread challenge names the challenge's session, not
    # the thread's own; the desk still has to return to that thread.
    challenge_session = _active(db_path)
    prompt = review_session_service.record_prompt(
        challenge_session["id"],
        db_path=db_path,
        interaction="recall",
        origin="user",
        body="先说说你的思路",
    )["prompt"]
    challenge_schedule = review_session_service.schedule_next_check(
        challenge_session["id"], db_path=db_path, due_at="2026-01-02T09:00:00+00:00"
    )["schedule"]

    timestamp = _now()
    with closing(database.get_connection(db_path)) as conn:
        insert_thread(
            conn,
            id="thread-own",
            title="自有会话",
            problem_statement="自有会话",
            revision=1,
            source_json=None,
            note_id=None,
            conversation_id=None,
            checkpoint_summary=None,
            next_action=None,
            review_session_id=own_session["id"],
            created_at=timestamp,
            updated_at=timestamp,
        )
        insert_thread(
            conn,
            id="thread-challenge",
            title="挑战会话",
            problem_statement="挑战会话",
            revision=1,
            source_json=None,
            note_id=None,
            conversation_id=None,
            checkpoint_summary=None,
            next_action=None,
            created_at=timestamp,
            updated_at=timestamp,
        )
        insert_challenge(
            conn,
            id="challenge-1",
            thread_id="thread-challenge",
            review_session_id=challenge_session["id"],
            prompt_id=prompt["id"],
            sequence=1,
            mode="manual",
            target_source_json=None,
            state="prepared",
            created_at=timestamp,
            updated_at=timestamp,
        )
        conn.commit()

    payload = review_schedule_projection.read_today_checks(
        db_path=db_path, now=datetime(2026, 1, 2, 9, 0, tzinfo=UTC)
    )
    by_id = {item["scheduleId"]: item for item in payload["items"]}

    assert by_id[own_schedule["id"]]["threadId"] == "thread-own"
    assert by_id[challenge_schedule["id"]]["threadId"] == "thread-challenge"
    assert all(item["sourceStatus"] == "ready" for item in payload["items"])


def test_today_checks_folds_duplicate_scheduled_rows_for_same_session(
    db_path: Path,
) -> None:
    session_due = _active(db_path)
    earlier_due = review_session_service.schedule_next_check(
        session_due["id"], db_path=db_path, due_at="2026-01-02T09:00:00+08:00"
    )["schedule"]
    review_session_service.schedule_next_check(
        session_due["id"], db_path=db_path, due_at="2026-01-02T02:00:00+00:00"
    )
    review_session_service.schedule_next_check(
        session_due["id"], db_path=db_path, due_at="2026-01-05T09:00:00+00:00"
    )
    review_session_service.schedule_next_check(session_due["id"], db_path=db_path)

    session_future = _active(db_path)
    future_row = review_session_service.schedule_next_check(
        session_future["id"], db_path=db_path, due_at="2026-01-04T09:00:00+00:00"
    )["schedule"]
    review_session_service.schedule_next_check(session_future["id"], db_path=db_path)

    session_tie = _active(db_path)
    with closing(database.get_connection(db_path)) as conn:
        for row_id, rev, created in (
            ("sch-tie-old", 1, "2026-01-01T08:00:00+00:00"),
            ("sch-tie-rev", 3, "2026-01-01T07:00:00+00:00"),
            ("sch-tie-new", 2, "2026-01-01T09:00:00+00:00"),
        ):
            insert_schedule(
                conn,
                id=row_id,
                session_id=session_tie["id"],
                scope_kind="note",
                scope_json=json.dumps({"noteId": NOTE_ID}),
                due_at="2026-01-02T03:00:00+00:00",
                state="scheduled",
                reason="explicit_due_at",
                evidence_json="{}",
                revision=rev,
                dedupe_key=row_id,
                request_fingerprint="1" * 64,
                created_at=created,
                updated_at=created,
            )
        for orphan_id, due_at in (
            ("sch-orphan-1", "2026-01-02T03:30:00+00:00"),
            ("sch-orphan-2", "2026-01-02T03:45:00+00:00"),
        ):
            insert_schedule(
                conn,
                id=orphan_id,
                session_id=None,
                scope_kind="note",
                scope_json=json.dumps({"noteId": NOTE_ID}),
                due_at=due_at,
                state="scheduled",
                reason="explicit_due_at",
                evidence_json="{}",
                revision=1,
                dedupe_key=orphan_id,
                request_fingerprint="2" * 64,
                created_at=_now(),
                updated_at=_now(),
            )
        conn.commit()

    payload = review_schedule_projection.read_today_checks(
        db_path=db_path, now=datetime(2026, 1, 2, 9, 0, tzinfo=UTC)
    )

    assert [
        (item["scheduleId"], item["sessionId"], item["dueStatus"])
        for item in payload["items"]
    ] == [
        (earlier_due["id"], session_due["id"], "due"),
        ("sch-tie-rev", session_tie["id"], "due"),
        ("sch-orphan-1", None, "due"),
        ("sch-orphan-2", None, "due"),
        (future_row["id"], session_future["id"], "future"),
    ]


def test_today_checks_folds_before_applying_limit(db_path: Path) -> None:
    session_a = _active(db_path)
    first_a = review_session_service.schedule_next_check(
        session_a["id"], db_path=db_path, due_at="2026-01-02T08:00:00+00:00"
    )["schedule"]
    review_session_service.schedule_next_check(
        session_a["id"], db_path=db_path, due_at="2026-01-02T08:01:00+00:00"
    )
    review_session_service.schedule_next_check(
        session_a["id"], db_path=db_path, due_at="2026-01-02T08:02:00+00:00"
    )
    session_b = _active(db_path)
    only_b = review_session_service.schedule_next_check(
        session_b["id"], db_path=db_path, due_at="2026-01-02T09:00:00+00:00"
    )["schedule"]

    payload = review_schedule_projection.read_today_checks(
        db_path=db_path,
        now=datetime(2026, 1, 2, 10, 0, tzinfo=UTC),
        limit=2,
    )

    assert [(item["scheduleId"], item["sessionId"]) for item in payload["items"]] == [
        (first_a["id"], session_a["id"]),
        (only_b["id"], session_b["id"]),
    ]


def test_a_teaching_segment_can_only_be_closed_through_its_own_session(db_path: Path) -> None:
    """D-14: the close route must not reach another session's segment."""
    owner = _active(db_path)
    other = _create(db_path, title="另一个会话")["session"]
    segment = review_session_service.open_teaching_segment(
        owner["id"], db_path=db_path, reason="讲一下这条笔记"
    )["segment"]

    with pytest.raises(ReviewSessionError) as refused:
        review_session_service.close_teaching_segment(
            other["id"], segment["id"], db_path=db_path
        )
    assert (refused.value.code, refused.value.status) == ("RESOURCE_NOT_FOUND", 404)
    with closing(database.get_readonly_connection(db_path)) as conn:
        row = conn.execute(
            "SELECT state, ended_at, updated_at FROM review_teaching_segments WHERE id = ?",
            (segment["id"],),
        ).fetchone()
    assert (row["state"], row["ended_at"]) == ("open", None)


def test_a_reviewed_schedule_cannot_be_rewritten(db_path: Path) -> None:
    """D-16: the terminal state is terminal, including a same-state rewrite."""
    session = _active(db_path)
    created = review_session_service.schedule_next_check(
        session["id"], db_path=db_path, due_at="2026-11-20T09:00:00+00:00"
    )["schedule"]
    reviewed = review_session_service.update_schedule(
        created["id"],
        db_path=db_path,
        state="reviewed",
        expected_revision=created["revision"],
    )
    before = _schedule_row(db_path, created["id"])

    with pytest.raises(ReviewSessionError) as refused:
        review_session_service.update_schedule(
            created["id"],
            db_path=db_path,
            state="reviewed",
            expected_revision=reviewed["revision"],
            due_at="2027-01-01T09:00:00+00:00",
            reason="重新排期",
        )
    assert (refused.value.code, refused.value.status) == ("INVALID_SCHEDULE_TRANSITION", 409)
    assert _schedule_row(db_path, created["id"]) == before


def test_a_blank_schedule_reason_is_refused_with_a_code(db_path: Path) -> None:
    """D-16: a blank reason is a validation error, not an uncaught sqlite one."""
    session = _active(db_path)
    created = review_session_service.schedule_next_check(
        session["id"], db_path=db_path
    )["schedule"]
    before = _schedule_row(db_path, created["id"])

    with pytest.raises(ReviewSessionError) as refused:
        review_session_service.update_schedule(
            created["id"],
            db_path=db_path,
            state="deferred",
            expected_revision=created["revision"],
            reason="   ",
        )
    assert refused.value.status == 422
    assert _schedule_row(db_path, created["id"]) == before


def test_a_retried_schedule_request_is_the_same_request_after_the_session_moved(
    db_path: Path,
) -> None:
    """D-17: the idempotency key covers what the client sent, not what it derived."""
    session = _active(db_path)
    first = review_session_service.schedule_next_check(
        session["id"], db_path=db_path, dedupe_key="retry-after-move"
    )
    # The session moves on between the first attempt and the retry: one more
    # unanswered prompt changes the suggestion, never the client's request.
    review_session_service.record_prompt(
        session["id"], db_path=db_path, interaction="recall",
        body="再说一次这条笔记讲了什么", origin="user",
    )

    replay = review_session_service.schedule_next_check(
        session["id"], db_path=db_path, dedupe_key="retry-after-move"
    )

    assert replay["status"] == "already_applied"
    assert replay["schedule"]["id"] == first["schedule"]["id"]
    assert replay["schedule"] == first["schedule"]


def test_generic_response_reserves_artifact_receipt_namespace(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi import HTTPException
    from app.api import review_sessions as route

    monkeypatch.setattr(route, "_call", lambda *a, **kw: pytest.fail("reserved key reached a writer"))
    request = route.ResponseRequest(body="fixture", dedupeKey="openui-response:fixture")
    with pytest.raises(HTTPException) as refused:
        route.record_response("fixture", request)
    assert refused.value.status_code == 422 and refused.value.detail["code"] == "INVALID_RESPONSE"



PROPERTY_SEED = 20261211

REFUSAL_SEED = PROPERTY_SEED + 1


def _fail(property_name: str, case: object, *, seed: int = PROPERTY_SEED) -> None:
    """Raise with the seed that reproduces *case*, not the module default."""

    raise AssertionError(
        f"property {property_name} violated · seed={seed} · case={case!r}"
    )


def _seed_state_sessions(db_path: Path, rng, count: int) -> list[str]:
    """Sessions in every state, with timestamps that collide on purpose.

    The first four sessions walk the real lifecycle once per state, so the
    session table is reached the same way the app reaches it; the rest are
    random draws. Only ``created_at`` is written directly, because the domain
    writer always stamps "now" and the ordering needs stable collisions.
    """

    ids = []
    for index in range(count):
        state = (
            SESSION_STATES[index]
            if index < len(SESSION_STATES)
            else rng.choice(SESSION_STATES)
        )
        if state == "prepared":
            session_id = _create(db_path)["session"]["id"]
        elif state == "active":
            session_id = _active(db_path)["id"]
        else:
            session_id = _closed_session(db_path, state=state)
        _stamp_created_at(db_path, session_id, f"2026-04-01T00:00:{rng.randint(0, 3):02d}+00:00")
        ids.append(session_id)
    return ids


def _reference_order(db_path: Path) -> list[dict]:
    """Every session, newest first, ties broken by id - computed in Python."""

    with closing(database.get_readonly_connection(db_path)) as conn:
        rows = [dict(row) for row in conn.execute("SELECT * FROM review_sessions;")]
    return sorted(rows, key=lambda row: (row["created_at"], row["id"]), reverse=True)


def test_a_state_selection_equals_filtering_the_full_listing(db_path: Path) -> None:
    """Filtered pages are a filter of the whole table, never a slice of it."""

    rng = random.Random(PROPERTY_SEED)
    _seed_state_sessions(db_path, rng, count=14)
    ordered = _reference_order(db_path)

    full = review_session_service.list_sessions(db_path=db_path, limit=200)
    if [row["id"] for row in full] != [row["id"] for row in ordered]:
        _fail("the listing is every session, newest first", {"ordered": ordered, "full": full})

    rescued = 0
    for draw in range(20):
        states = tuple(rng.sample(SESSION_STATES, rng.randint(1, len(SESSION_STATES))))
        limit = rng.randint(1, 6)
        expected = [row["id"] for row in ordered if row["state"] in set(states)][:limit]
        actual = [
            row["id"]
            for row in review_session_service.list_sessions(
                db_path=db_path, states=states, limit=limit
            )
        ]
        if actual != expected:
            _fail(
                "filter first, then truncate",
                {"draw": draw, "states": states, "limit": limit,
                 "expected": expected, "actual": actual},
            )
        unfiltered = [row["id"] for row in ordered][:limit]
        rescued += len(set(expected) - set(unfiltered))

        legacy = [
            row["id"]
            for row in review_session_service.list_sessions(db_path=db_path, limit=limit)
        ]
        if legacy != [row["id"] for row in ordered][:limit]:
            _fail(
                "no selection means every state",
                {"draw": draw, "limit": limit, "legacy": legacy},
            )

    if not rescued:
        raise AssertionError(
            f"property domain is vacuous · seed={PROPERTY_SEED} · no row was rescued"
        )


def test_a_state_selection_refuses_a_selection_it_cannot_apply(db_path: Path) -> None:
    """Unknown or empty selections are refused, never widened to every state."""

    rng = random.Random(REFUSAL_SEED)
    _seed_state_sessions(db_path, rng, count=2)
    unknown = tuple(rng.sample(("done", "validated", "", "PREPARED", "all"), rng.randint(1, 3)))
    for states in (unknown, ()):
        with pytest.raises(ReviewSessionError) as raised:
            review_session_service.list_sessions(db_path=db_path, states=states)
        if (raised.value.code, raised.value.status) != ("INVALID_SESSION_STATE", 422):
            _fail(
                "an unappliable selection is refused",
                {"states": states, "error": raised.value},
                seed=REFUSAL_SEED,
            )
