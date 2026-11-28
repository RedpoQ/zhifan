from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import answer_service, fsrs_card_service
from app.services.release_projection_service import (
    CROSS_DAY_PASSES_ENV,
    AttemptFact,
    ReleasePolicy,
    derive_release,
)
from app.storage import database
from app.storage.repositories import insert_question

DAY_1 = datetime(2026, 1, 1, 12, tzinfo=UTC)
DAY_2 = datetime(2026, 1, 2, 12, tzinfo=UTC)
DAY_3 = datetime(2026, 1, 3, 12, tzinfo=UTC)
PASS_1 = AttemptFact(DAY_1, "correct")
PASS_2 = AttemptFact(DAY_2, "correct")
PASS_3 = AttemptFact(DAY_3, "correct")
HINTED_PASS = AttemptFact(DAY_2, "correct", hint_used=True)
WRONG = AttemptFact(DAY_3, "wrong", hint_used=True)
HINT_AFTER_WRONG = AttemptFact(DAY_3, "correct", hint_used=True)


@pytest.mark.parametrize(
    ("attempts", "required", "state", "streak", "cross_day", "blind_spot"),
    [
        ([], 1, "not_started", 0, 0, False),
        ([PASS_1], 1, "consolidating", 1, 0, False),
        ([PASS_1, PASS_1], 1, "consolidating", 2, 0, False),
        ([PASS_1, PASS_2], 1, "released", 2, 1, False),
        ([PASS_1, PASS_2, PASS_2], 2, "consolidating", 3, 1, False),
        ([PASS_1, PASS_2, PASS_3], 2, "released", 3, 2, False),
        ([HINTED_PASS], 1, "learning", 0, 0, False),
        ([PASS_1, HINTED_PASS, PASS_3], 1, "released", 2, 1, False),
        ([PASS_1, HINTED_PASS], 1, "consolidating", 1, 0, False),
        ([PASS_1, PASS_2, WRONG], 1, "learning", 0, 0, True),
        ([PASS_1, PASS_2, WRONG, PASS_3], 1, "consolidating", 1, 0, False),
        ([PASS_1, PASS_2, WRONG, HINT_AFTER_WRONG], 1, "learning", 0, 0, True),
        ([PASS_1, AttemptFact(DAY_2, "unknown")], 1, "consolidating", 1, 0, False),
    ],
)
def test_derive_release(attempts, required, state, streak, cross_day, blind_spot):
    projection = derive_release(
        "u1", attempts, has_fsrs_reviews=False, policy=ReleasePolicy(required)
    )

    assert projection.state == state
    assert projection.consecutive_independent_passes == streak
    assert projection.conditions.in_session_independent_pass is (streak > 0)
    assert projection.conditions.cross_day_independent_passes == cross_day
    assert projection.conditions.required_cross_day_independent_passes == required
    assert projection.is_blind_spot is blind_spot


def test_different_local_dates_on_same_utc_day_do_not_release():
    attempts = [
        PASS_1,
        AttemptFact(datetime.fromisoformat("2026-01-02T01:00:00+08:00"), "correct"),
    ]
    projection = derive_release("u1", attempts, has_fsrs_reviews=False, policy=ReleasePolicy())

    assert projection.state == "consolidating"
    assert projection.conditions.cross_day_independent_passes == 0


@pytest.fixture()
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    monkeypatch.delenv(CROSS_DAY_PASSES_ENV, raising=False)
    database.init_database(path)
    with database.connection(path) as conn:
        conn.executemany(
            """INSERT INTO documents
               (id, title, file_name, file_path, status, current_content_revision_id, created_at, updated_at)
               VALUES (?, '合成资料', 'doc.md', 'doc.md', 'ready', ?, ?, ?)""",
            [("doc", "rev-current", DAY_1.isoformat(), DAY_1.isoformat()),
             ("other-doc", "rev-other", DAY_1.isoformat(), DAY_1.isoformat())],
        )
        conn.executemany(
            """INSERT INTO learning_units
               (id, document_id, title, content_revision_id, status, created_at, updated_at)
               VALUES (?, ?, '合成单元', ?, ?, ?, ?)""",
            [
                (unit_id, document_id, revision, status, DAY_1.isoformat(), DAY_1.isoformat())
                for unit_id, document_id, revision, status in [
                    ("u1", "doc", "rev-current", "active"),
                    ("u2", "doc", "rev-current", "active"),
                    ("hidden", "doc", "rev-current", "hidden"),
                    ("merged", "doc", "rev-current", "merged"),
                    ("old", "doc", "rev-old", "active"),
                    ("other", "other-doc", "rev-other", "active"),
                ]
            ],
        )
        insert_question(
            conn,
            id="question",
            learning_unit_id="u1",
            type="judgment",
            stem="命题：水在标准大气压下的沸点是一百摄氏度。请只输入“正确”或“错误”。",
            answer="正确",
            explanation="",
            source_refs_json="[]",
            difficulty=None,
            created_at=DAY_1.isoformat(),
        )
    return path


def _submit(db_path: Path, occurred_at: datetime, key: str, *, wrong=False, hint=False):
    with database.connection(db_path) as conn:
        result = answer_service.submit_answer_in_connection(
            conn,
            "question",
            "错误" if wrong else "正确",
            timestamp=occurred_at.isoformat(),
            idempotency_key=key,
            hint_used=hint,
        )
    assert result is not None
    assert result.result == ("wrong" if wrong else "correct")
    return result


def _create_thread(api: TestClient, key: str, source: dict | None = None) -> str:
    response = api.post(
        "/api/study-threads",
        json={"idempotencyKey": key, "problemStatement": "复习合成资料", "sourceRef": source},
    )
    assert response.status_code == 201, response.text
    return response.json()["bundle"]["thread"]["id"]


def test_unit_and_project_release_agree_with_config_and_reads_preserve_facts(db_path, monkeypatch):
    api = TestClient(app)
    thread = _create_thread(api, "bound", {"documentId": "doc", "learningUnitId": "u2"})
    summary_url = f"/api/study-threads/{thread}/release-summary"
    unit_url = "/api/learning-units/u1/release"
    assert api.get(unit_url).json()["state"] == "not_started"
    assert api.get(summary_url).json() == {"released": 0, "total": 2}

    _submit(db_path, DAY_1, "failed", wrong=True)
    _submit(db_path, DAY_1, "recovered")
    hinted = _submit(db_path, DAY_2, "hinted", hint=True)
    assert hinted.weakness_evidence == "preserved_failed_criterion"
    projection = api.get(unit_url).json()
    assert projection["state"] == "consolidating"
    assert projection["consecutive_independent_passes"] == 1
    assert projection["conditions"]["cross_day_independent_passes"] == 0

    _submit(db_path, DAY_3, "independent")
    with database.readonly_connection(db_path) as conn:
        before = list(conn.iterdump())
    assert api.get(unit_url).json() == {
        "learning_unit_id": "u1",
        "state": "released",
        "consecutive_independent_passes": 2,
        "is_blind_spot": False,
        "conditions": {
            "in_session_independent_pass": True,
            "cross_day_independent_passes": 1,
            "required_cross_day_independent_passes": 1,
        },
    }
    assert api.get(summary_url).json() == {"released": 1, "total": 2}

    monkeypatch.setenv(CROSS_DAY_PASSES_ENV, "2")
    assert api.get(unit_url).json()["state"] == "consolidating"
    assert api.get(summary_url).json() == {"released": 0, "total": 2}
    with database.readonly_connection(db_path) as conn:
        assert list(conn.iterdump()) == before


def test_fsrs_ratings_without_attempts_cannot_release_unit(db_path):
    api = TestClient(app)
    unit_url = "/api/learning-units/u2/release"
    card = fsrs_card_service.create_card("u2", db_path=db_path, now=DAY_1)
    assert api.get(unit_url).json()["state"] == "not_started"

    fsrs_card_service.record_rating(card["id"], 4, db_path=db_path, now=DAY_1)
    fsrs_card_service.record_rating(card["id"], 4, db_path=db_path, now=DAY_2)
    projection = api.get(unit_url).json()
    assert projection["state"] == "learning"
    assert projection["consecutive_independent_passes"] == 0


def test_missing_thread_or_unit_and_thread_without_source(db_path):
    api = TestClient(app)
    thread = _create_thread(api, "unbound")
    assert api.get(f"/api/study-threads/{thread}/release-summary").json() == {"released": 0, "total": 0}
    assert api.get("/api/learning-units/missing/release").status_code == 404
    assert api.get("/api/study-threads/missing/release-summary").status_code == 404
