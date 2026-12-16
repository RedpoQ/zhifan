"""A12 lightweight drafts and works: local revisions, step hint, self-reported attempts.

The draft body and its append-only revisions stay with the Note owner. A draft
attempt is recorded in the existing manual Review-session owner with
``source_type = user_report`` and an explicit ``hint_used`` flag, so it is not a
formal Answer Attempt, WeaknessItem, Evidence observation or FSRS scheduling
fact. Nothing here calls a model or writes outside local SQLite.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import evidence_interpretation_service
from app.storage import database, init_database

DRAFT_BODY = (
    "第一步：设 $x>0$\n\n"
    "第二步：展开 $(x+1)^2 = x^2 + 2x + 1$\n\n"
    "第三步：比较系数"
)
UPDATED_BODY = f"{DRAFT_BODY}\n\n第四步：代入 $x=1$ 验算。"

FORMAL_TABLES = (
    "answer_attempts",
    "answer_attempt_idempotency",
    "weakness_items",
    "fsrs_cards",
    "fsrs_review_history",
    "release_review_attempts",
    "review_schedules",
    "learning_observations",
    "learning_activities",
    "review_tasks",
    "review_validation_attempts",
    "conversations",
    "messages",
    "agent_runs",
    "provider_calls",
)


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
        *FORMAL_TABLES,
        "notes",
        "note_revisions",
        "review_sessions",
        "review_session_prompts",
        "review_session_hints",
        "review_session_responses",
    )
    with database.readonly_connection(db_path) as conn:
        return {
            table: int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            for table in tables
        }


def _note_revision_body(db_path: Path, note_id: str, revision: int) -> str:
    with database.readonly_connection(db_path) as conn:
        row = conn.execute(
            "SELECT body_markdown FROM note_revisions WHERE note_id = ? AND revision = ?",
            (note_id, revision),
        ).fetchone()
    assert row is not None
    return str(row[0])


def test_draft_revisions_and_self_reported_attempt_never_write_formal_facts(
    api: TestClient, db_path: Path
) -> None:
    before = _counts(db_path)
    assert evidence_interpretation_service.read_evidence_ledger(db_path=db_path) == []

    created = api.post(
        "/api/notes",
        json={
            "title": "分步推导草稿",
            "bodyMarkdown": DRAFT_BODY,
            "idempotencyKey": "draft-create-1",
            "noteId": "note-draft-a12",
        },
    )
    assert created.status_code == 200, created.text
    note = created.json()["note"]
    assert note["revision"] == 1
    assert note["bodyMarkdown"] == DRAFT_BODY

    saved = api.put(
        "/api/notes/note-draft-a12",
        json={
            "expectedRevision": 1,
            "idempotencyKey": "draft-save-2",
            "bodyMarkdown": UPDATED_BODY,
        },
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["note"]["revision"] == 2
    assert saved.json()["note"]["bodyMarkdown"] == UPDATED_BODY
    assert _note_revision_body(db_path, "note-draft-a12", 1) == DRAFT_BODY
    assert _note_revision_body(db_path, "note-draft-a12", 2) == UPDATED_BODY
    after_draft_save = _counts(db_path)
    for table in (*FORMAL_TABLES, "review_sessions", "review_session_responses"):
        assert after_draft_save[table] == before[table], table

    session_created = api.post(
        "/api/review-sessions",
        json={
            "scopeKind": "note",
            "scope": {"noteId": "note-draft-a12", "noteRevision": 2},
            "title": "草稿与作品尝试",
            "idempotencyKey": "draft-attempt-session-1",
        },
    )
    assert session_created.status_code == 200, session_created.text
    session = session_created.json()["session"]
    assert session["records"]["responses"] == []

    activated = api.post(
        f"/api/review-sessions/{session['id']}/activate",
        json={"expectedRevision": session["revision"]},
    )
    assert activated.status_code == 200, activated.text

    saved_attempt = api.post(
        f"/api/review-sessions/{session['id']}/responses",
        json={
            "body": "我自己的推导：先展开再比较常数项。",
            "sourceType": "user_report",
            "hintUsed": True,
            "dedupeKey": "draft-attempt-response-1",
        },
    )
    assert saved_attempt.status_code == 200, saved_attempt.text
    response = saved_attempt.json()["response"]
    assert response["sourceType"] == "user_report"
    assert response["hintUsed"] is True
    assert response["verification"] is None
    assert response["selfAssessment"] is None
    assert response["feedbacks"] == []

    readback = api.get(f"/api/review-sessions/{session['id']}").json()
    assert readback["state"] == "active"
    assert readback["mastery"] is None
    assert readback["capabilityConclusion"] is None
    assert readback["records"]["responses"][0]["id"] == response["id"]
    assert readback["records"]["responses"][0]["body"] == "我自己的推导：先展开再比较常数项。"
    assert readback["records"]["responses"][0]["hintUsed"] is True
    assert readback["records"]["responses"][0]["sourceType"] == "user_report"

    after_attempt = _counts(db_path)
    for table in FORMAL_TABLES:
        assert after_attempt[table] == before[table], table
    assert after_attempt["review_session_responses"] == (
        before["review_session_responses"] + 1
    )
    assert api.get("/api/review-schedules").json()["schedules"] == []
    assert evidence_interpretation_service.read_evidence_ledger(db_path=db_path) == []

    replay = api.post(
        f"/api/review-sessions/{session['id']}/responses",
        json={
            "body": "我自己的推导：先展开再比较常数项。",
            "sourceType": "user_report",
            "hintUsed": True,
            "dedupeKey": "draft-attempt-response-1",
        },
    )
    assert replay.status_code == 200, replay.text
    assert replay.json()["status"] == "already_applied"
    assert _counts(db_path) == after_attempt

    conflict = api.post(
        f"/api/review-sessions/{session['id']}/responses",
        json={
            "body": "换了内容的同一记录",
            "sourceType": "user_report",
            "hintUsed": False,
            "dedupeKey": "draft-attempt-response-1",
        },
    )
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["code"] == "IDEMPOTENCY_CONFLICT"
    assert _counts(db_path) == after_attempt


def test_independent_attempt_is_distinct_from_hint_assisted_one(
    api: TestClient, db_path: Path
) -> None:
    created = api.post(
        "/api/notes",
        json={
            "title": "独立尝试草稿",
            "bodyMarkdown": DRAFT_BODY,
            "idempotencyKey": "draft-create-independent",
            "noteId": "note-draft-independent",
        },
    )
    assert created.status_code == 200, created.text

    session = api.post(
        "/api/review-sessions",
        json={
            "scopeKind": "note",
            "scope": {"noteId": "note-draft-independent", "noteRevision": 1},
            "title": "草稿与作品尝试",
        },
    ).json()["session"]
    activated = api.post(
        f"/api/review-sessions/{session['id']}/activate",
        json={"expectedRevision": session["revision"]},
    )
    assert activated.status_code == 200, activated.text

    independent = api.post(
        f"/api/review-sessions/{session['id']}/responses",
        json={
            "body": "没有看提示写出的完整一步。",
            "sourceType": "user_report",
            "hintUsed": False,
            "dedupeKey": "independent-response",
        },
    )
    assert independent.status_code == 200, independent.text
    response = independent.json()["response"]
    assert response["sourceType"] == "user_report"
    assert response["hintUsed"] is False
    assert response["verification"] is None

    # No formal Answer Attempt / Evidence / FSRS side effects for either attempt kind.
    counts = _counts(db_path)
    for table in (
        "answer_attempts",
        "weakness_items",
        "fsrs_cards",
        "fsrs_review_history",
        "release_review_attempts",
        "review_schedules",
        "learning_observations",
    ):
        assert counts[table] == 0, table
    assert evidence_interpretation_service.read_evidence_ledger(db_path=db_path) == []


def test_draft_attempt_closes_so_it_never_poses_as_an_in_progress_review(
    api: TestClient,
) -> None:
    """保存自述尝试后用既有「完成」语义收尾，不占今日复习窗口，历史仍可查。"""

    created_note = api.post(
        "/api/notes",
        json={
            "title": "收尾自述尝试草稿",
            "bodyMarkdown": DRAFT_BODY,
            "idempotencyKey": "draft-close-create",
            "noteId": "note-a12-close",
        },
    )
    assert created_note.status_code == 200, created_note.text

    real = api.post(
        "/api/review-sessions",
        json={
            "scopeKind": "note",
            "scope": {"noteId": "note-a12-close", "noteRevision": 1},
            "title": "正式复习",
        },
    ).json()["session"]
    activated_real = api.post(
        f"/api/review-sessions/{real['id']}/activate",
        json={"expectedRevision": real["revision"]},
    )
    assert activated_real.status_code == 200, activated_real.text

    attempt = api.post(
        "/api/review-sessions",
        json={
            "scopeKind": "note",
            "scope": {"noteId": "note-a12-close", "noteRevision": 1},
            "title": "草稿与作品尝试",
            "idempotencyKey": "draft-attempt-close-session",
        },
    ).json()["session"]
    activated = api.post(
        f"/api/review-sessions/{attempt['id']}/activate",
        json={"expectedRevision": attempt["revision"]},
    )
    assert activated.status_code == 200, activated.text
    activated_session = activated.json()

    recorded = api.post(
        f"/api/review-sessions/{attempt['id']}/responses",
        json={
            "body": "自述尝试：先展开再比较常数项。",
            "sourceType": "user_report",
            "hintUsed": False,
            "dedupeKey": "draft-attempt-close-response",
        },
    )
    assert recorded.status_code == 200, recorded.text

    closed = api.post(
        f"/api/review-sessions/{attempt['id']}/close",
        json={"expectedRevision": activated_session["revision"], "state": "completed"},
    )
    assert closed.status_code == 200, closed.text
    assert closed.json()["state"] == "completed"

    # 今日复习窗口（只问 prepared/active）里只剩真实待复习会话。
    active_window = api.get(
        "/api/review-sessions",
        params={"scopeKind": "note", "states": "prepared,active", "limit": 20},
    ).json()["sessions"]
    assert [session["id"] for session in active_window] == [real["id"]]

    # 关闭的尝试仍保留自述回答可查，且不写正式判定。
    readback = api.get(f"/api/review-sessions/{attempt['id']}").json()
    assert readback["state"] == "completed"
    assert readback["records"]["responses"][0]["body"] == "自述尝试：先展开再比较常数项。"
    assert readback["records"]["responses"][0]["sourceType"] == "user_report"
    assert readback["mastery"] is None
    assert api.get("/api/review-schedules").json()["schedules"] == []
