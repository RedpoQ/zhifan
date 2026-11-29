from __future__ import annotations

from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import answer_service, fsrs_card_service, release_projection_service
from app.services.release_projection_service import (
    AttemptFact,
    derive_release,
    read_today_reviews,
)
from app.storage import database
from app.storage.repositories import insert_question

DAY_1 = datetime(2026, 1, 1, 12, tzinfo=UTC)
DAY_2 = datetime(2026, 1, 2, 12, tzinfo=UTC)
DAY_3 = datetime(2026, 1, 3, 12, tzinfo=UTC)
PASS_1 = AttemptFact(DAY_1, "correct", question_id="initial", stem="first context")
PASS_2 = AttemptFact(DAY_2, "correct", question_id="variant", stem="new context", review=True)
HINTED_PASS = AttemptFact(
    DAY_2, "correct", hint_used=True, question_id="variant", stem="new context", review=True
)
WRONG = AttemptFact(DAY_3, "wrong", hint_used=True)
HINT_AFTER_WRONG = AttemptFact(DAY_3, "correct", hint_used=True)


@pytest.mark.parametrize(
    ("attempts", "state", "streak", "cross_day", "blind_spot"),
    [
        ([], "not_started", 0, 0, False),
        ([PASS_1], "consolidating", 1, 0, False),
        ([PASS_1, PASS_1], "consolidating", 1, 0, False),
        ([PASS_1, PASS_2], "released", 2, 1, False),
        ([PASS_1, PASS_2, PASS_2], "released", 2, 1, False),
        ([HINTED_PASS], "learning", 0, 0, False),
        ([PASS_1, HINTED_PASS], "consolidating", 1, 0, False),
        ([PASS_1, PASS_2, WRONG], "learning", 0, 0, True),
        ([PASS_1, PASS_2, WRONG, AttemptFact(DAY_3, "correct")], "consolidating", 1, 0, False),
        ([PASS_1, PASS_2, WRONG, HINT_AFTER_WRONG], "learning", 0, 0, True),
        ([PASS_1, AttemptFact(DAY_2, "unknown")], "consolidating", 1, 0, False),
    ],
    ids=[
        "no_attempts", "in_session_pass_consolidates", "same_window_counts_once",
        "one_cross_day_review_releases", "same_day_review_does_not_repeat", "hint_alone",
        "hinted_review_does_not_count", "wrong_clears_progress", "recovery_consolidates",
        "hint_cannot_clear_blind_spot", "unjudged_does_not_count",
    ],
)
def test_derive_release(attempts, state, streak, cross_day, blind_spot):
    projection = derive_release("u1", attempts, has_fsrs_reviews=False)

    assert projection.state == state
    assert projection.consecutive_independent_passes == streak
    assert projection.conditions.in_session_independent_pass is (streak > 0)
    assert projection.conditions.cross_day_independent_passes == cross_day
    assert projection.conditions.required_cross_day_independent_passes == 1
    assert projection.is_blind_spot is blind_spot


def test_different_local_dates_on_same_utc_day_do_not_release():
    attempts = [
        PASS_1,
        AttemptFact(
            datetime.fromisoformat("2026-01-02T01:00:00+08:00"), "correct",
            question_id="variant", stem="new context", review=True,
        ),
    ]
    projection = derive_release("u1", attempts, has_fsrs_reviews=False)

    assert projection.state == "consolidating"
    assert projection.conditions.cross_day_independent_passes == 0


@pytest.fixture()
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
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
        for question_id, unit_id, proposition in [
            ("question", "u1", "水在标准大气压下的沸点是一百摄氏度"),
            ("variant", "u1", "把开口烧杯搬到高原后，低气压会降低水的沸点"),
            ("another", "u1", "高压锅内的高气压会提高水的沸点"),
            ("duplicate", "u1", "水在标准大气压下的沸点是一百摄氏度"),
            ("other-question", "u2", "在标准大气压下，纯水的冰点是零摄氏度"),
        ]:
            insert_question(
                conn,
                id=question_id,
                learning_unit_id=unit_id,
                type="judgment",
                stem=f"命题：{proposition}。请只输入“正确”或“错误”。",
                answer="正确",
                explanation="",
                source_refs_json="[]",
                difficulty=None,
                created_at=DAY_1.isoformat(),
            )
    return path


def _submit(db_path, occurred_at, key, *, question="question", card=None, wrong=False, hint=False):
    submit_at = partial(answer_service.submit_answer_in_connection, timestamp=occurred_at.isoformat())
    with pytest.MonkeyPatch.context() as clock:
        clock.setattr(answer_service, "submit_answer_in_connection", submit_at)
        result = answer_service.submit_answer(
            question,
            "错误" if wrong else "正确",
            idempotency_key=key,
            hint_used=hint,
            review_card_id=card,
            db_path=db_path,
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


def test_unit_and_project_release_agree_and_reads_preserve_facts(db_path):
    api = TestClient(app)
    thread = _create_thread(api, "bound", {"documentId": "doc", "learningUnitId": "u2"})
    summary_url = f"/api/study-threads/{thread}/release-summary"
    unit_url = "/api/learning-units/u1/release"
    assert api.get(unit_url).json()["state"] == "not_started"
    assert api.get(summary_url).json() == {"released": 0, "total": 2}

    _submit(db_path, DAY_1, "failed", wrong=True)
    _submit(db_path, DAY_1, "recovered")
    hinted = _submit(db_path, DAY_2, "hinted", card="release:u1", hint=True)
    assert hinted.weakness_evidence == "preserved_failed_criterion"
    projection = api.get(unit_url).json()
    assert projection["state"] == "consolidating"
    assert projection["consecutive_independent_passes"] == 1
    assert projection["conditions"]["cross_day_independent_passes"] == 0

    _submit(db_path, DAY_3, "independent", question="variant", card="release:u1")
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


def test_three_minute_window_across_midnight_does_not_count_twice(db_path):
    api = TestClient(app)
    unit_url = "/api/learning-units/u1/release"
    start = DAY_2.replace(hour=0) - timedelta(minutes=1)
    _submit(db_path, start, "in-session")
    _submit(db_path, start + timedelta(minutes=2), "too-soon", question="variant", card="release:u1")
    projection = api.get(unit_url).json()
    assert projection["state"] == "consolidating"
    assert projection["conditions"]["cross_day_independent_passes"] == 0
    assert projection["consecutive_independent_passes"] == 1
    assert len(fsrs_card_service.list_reviews("release:u1", db_path=db_path)) == 1

    _submit(db_path, start + timedelta(minutes=3), "on-boundary", question="variant", card="release:u1")
    _submit(db_path, start + timedelta(minutes=7), "same-day", question="another", card="release:u1")
    projection = api.get(unit_url).json()
    assert projection["state"] == "released"
    assert projection["conditions"]["cross_day_independent_passes"] == 1
    assert len(fsrs_card_service.list_reviews("release:u1", db_path=db_path)) == 3

    _submit(db_path, start + timedelta(minutes=8), "wrong-repeat", question="another", card="release:u1", wrong=True)
    projection = api.get(unit_url).json()
    assert projection["state"] == "learning"
    assert projection["conditions"]["cross_day_independent_passes"] == 0
    assert projection["consecutive_independent_passes"] == 0
    assert projection["is_blind_spot"] is True


@pytest.mark.parametrize("card,question", [(None, "variant"), ("release:u1", "question"), ("release:u1", "duplicate")])
def test_cross_day_pass_needs_formal_review_and_changed_question(db_path, card, question):
    _submit(db_path, DAY_1, "in-session")
    _submit(db_path, DAY_2, "insufficient", question=question, card=card)
    projection = TestClient(app).get("/api/learning-units/u1/release").json()
    assert projection["state"] == "consolidating"
    assert projection["conditions"]["cross_day_independent_passes"] == 0


def test_today_due_order_capacity_rollover_and_read_only(db_path, monkeypatch):
    now = DAY_2
    _submit(db_path, DAY_1 - timedelta(days=10), "first")
    _submit(db_path, DAY_1 - timedelta(days=9), "second", question="other-question")
    for unit_id in ("old", "hidden", "merged", "other"):
        card = fsrs_card_service.create_card(unit_id, db_path=db_path, now=DAY_1)
        rated_at = now if unit_id == "other" else DAY_1 - timedelta(days=20)
        fsrs_card_service.record_rating(card["id"], 1, db_path=db_path, now=rated_at)
    duplicate = fsrs_card_service.create_card("u1", db_path=db_path, now=DAY_1)
    fsrs_card_service.record_rating(duplicate["id"], 3, db_path=db_path, now=DAY_1)

    monkeypatch.setattr(release_projection_service, "read_today_reviews", partial(read_today_reviews, now=now))
    api = TestClient(app)
    url = "/api/review/today?limit=1"
    with database.readonly_connection(db_path) as conn:
        before = list(conn.iterdump())
    assert [item["card_id"] for item in api.get("/api/review/today").json()["items"]] == ["release:u1", "release:u2"]
    batch = api.get(url).json()
    assert [item["card_id"] for item in batch["items"]] == ["release:u1"]
    assert batch["deferred_reason"] == "daily_limit"
    assert batch["remaining_today"] == 1
    with database.readonly_connection(db_path) as conn:
        assert list(conn.iterdump()) == before
    deferred = fsrs_card_service.get_card("release:u2", db_path=db_path)

    _submit(db_path, now, "done", question="variant", card="release:u1")
    assert api.get(url).json() == {"items": [], "remaining_today": 0, "deferred_reason": "daily_limit"}
    remaining = api.get("/api/review/today").json()
    assert [item["card_id"] for item in remaining["items"]] == ["release:u2"]
    assert remaining["remaining_today"] == 1
    assert remaining["deferred_reason"] is None
    tomorrow = read_today_reviews(db_path=db_path, now=DAY_3, limit=1)
    assert [item.card_id for item in tomorrow.items] == ["release:u2"]
    assert fsrs_card_service.get_card("release:u2", db_path=db_path) == deferred


def test_question_api_schedules_wrong_and_hinted_attempts_and_replays_atomically(db_path):
    api = TestClient(app)
    wrong = api.post("/api/questions/question/answer", json={"answer": "错误", "idempotencyKey": "wrong"})
    assert wrong.status_code == 200, wrong.text
    assert wrong.json()["result"] == "wrong"
    assert [r["rating"] for r in fsrs_card_service.list_reviews("release:u1", db_path=db_path)] == [1]
    hinted = api.post("/api/questions/other-question/answer", json={"answer": "正确", "hintUsed": True})
    assert hinted.status_code == 200, hinted.text
    assert hinted.json()["result"] == "correct"
    assert [r["rating"] for r in fsrs_card_service.list_reviews("release:u2", db_path=db_path)] == [2]
    assert api.get("/api/learning-units/u2/release").json()["state"] == "learning"

    url = "/api/questions/variant/answer"
    review = {"answer": "正确", "reviewCardId": "release:u1", "idempotencyKey": "review"}
    submitted = api.post(url, json=review)
    assert submitted.status_code == 200, submitted.text
    assert api.post(url, json=review).json()["attemptId"] == submitted.json()["attemptId"]
    with database.readonly_connection(db_path) as conn:
        link = conn.execute(
            "SELECT card_id FROM release_review_attempts WHERE attempt_id = ?", (submitted.json()["attemptId"],)
        ).fetchone()
        assert link["card_id"] == "release:u1"
        before = list(conn.iterdump())
    assert api.post(url, json={**review, "reviewCardId": "release:u2"}).json()["detail"]["code"] == "IDEMPOTENCY_CONFLICT"
    mismatch = api.post(url, json={**review, "reviewCardId": "release:u2", "idempotencyKey": "new"})
    assert mismatch.status_code == 409
    assert mismatch.json()["detail"]["code"] == "REVIEW_CARD_MISMATCH"
    with database.readonly_connection(db_path) as conn:
        assert list(conn.iterdump()) == before
    assert api.get("/api/study-threads/missing/release-summary").status_code == 404
