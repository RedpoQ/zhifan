from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.models.answer_submission import submission_fingerprint
from app.services import answer_service, fsrs_card_service, release_projection_service
from app.services.answer_service import ReleaseReviewCardError
from app.services.release_projection_service import (
    AttemptFact,
    derive_release,
    read_today_reviews,
)
from app.storage import (
    database,
    insert_answer_attempt,
    insert_answer_attempt_idempotency,
    insert_question,
)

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
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            [
                (unit_id, document_id, f"合成单元-{unit_id}", revision, status,
                 DAY_1.isoformat(), DAY_1.isoformat())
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


@pytest.mark.parametrize(
    ("ids", "code"),
    [(None, "RELEASE_IDS_REQUIRED"), ("", "RELEASE_IDS_REQUIRED"),
     (" , \t, ,", "RELEASE_IDS_REQUIRED"), (",".join(["u1"] * 51), "RELEASE_BATCH_TOO_LARGE")],
    ids=["omitted", "empty", "blank", "51_nonblank_before_deduplication"],
)
def test_batch_release_rejects_invalid_ids(db_path, ids, code):
    response = TestClient(app).get(
        "/api/learning-units/release", params={} if ids is None else {"ids": ids}
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == code


@pytest.mark.parametrize(
    ("ids", "expected_ids"),
    [
        ("u1", ["u1"]),
        (" u1, u1, , u2 ", ["u1", "u2"]),
        (",".join(["u1", *(f"unknown-{i}" for i in range(49))]), ["u1"]),
        ("u1,missing,hidden,merged,old", ["u1", "hidden", "merged", "old"]),
        ("unknown-1,unknown-2", []),
    ],
    ids=["one", "trim_and_dedupe", "50", "missing_hidden_and_history", "all_missing"],
)
def test_batch_release_matches_single_reads(db_path, ids, expected_ids):
    _submit(db_path, DAY_1, "batch-initial")
    _submit(db_path, DAY_2, "batch-variant", question="variant", card="release:u1")
    api = TestClient(app)
    before = _dump(db_path)
    response = api.get("/api/learning-units/release", params={"ids": ids})
    assert response.status_code == 200
    assert response.json() == {
        unit_id: api.get(f"/api/learning-units/{unit_id}/release").json()
        for unit_id in expected_ids
    }
    assert _dump(db_path) == before


def test_release_requires_a_full_day_even_when_the_review_crosses_midnight(db_path):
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

    _submit(db_path, start + timedelta(minutes=3), "early-review", question="variant", card="release:u1")
    projection = api.get(unit_url).json()
    assert projection["state"] == "consolidating"
    assert projection["conditions"]["cross_day_independent_passes"] == 0
    assert len(fsrs_card_service.list_reviews("release:u1", db_path=db_path)) == 2

    _submit(db_path, start + timedelta(days=1), "after-a-day", question="another", card="release:u1")
    projection = api.get(unit_url).json()
    assert projection["state"] == "released"
    assert projection["conditions"]["cross_day_independent_passes"] == 1
    assert len(fsrs_card_service.list_reviews("release:u1", db_path=db_path)) == 3

    _submit(db_path, start + timedelta(days=1, minutes=4), "wrong-repeat", question="another", card="release:u1", wrong=True)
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
    deferred_queue = api.get(url).json()
    assert deferred_queue["items"] == []
    assert deferred_queue["remaining_today"] == 0
    assert deferred_queue["deferred_reason"] == "daily_limit"
    old_recovery = [
        item for item in deferred_queue["recoverable"]
        if item["learning_unit_id"] == "old"
    ]
    assert len(old_recovery) == 1
    assert old_recovery[0]["reason"] == "SOURCE_NOT_READABLE"
    assert old_recovery[0]["can_read"] is False
    assert old_recovery[0]["content_revision_id"] == "rev-old"
    assert old_recovery[0]["document_id"] == "doc"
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


def _due_card(db_path, card_id="due-card", unit_id="u1"):
    card = fsrs_card_service.create_card(unit_id, db_path=db_path, card_id=card_id, now=DAY_1)
    fsrs_card_service.record_rating(card["id"], 3, db_path=db_path, now=DAY_1)
    return card


def _dump(db_path):
    with database.readonly_connection(db_path) as conn:
        return list(conn.iterdump())


def _card_due(db_path, card_id="release:u1"):
    return datetime.fromisoformat(str(fsrs_card_service.get_card(card_id, db_path=db_path)["due_at"]))


def _review_history(db_path, card_id="release:u1"):
    with database.readonly_connection(db_path) as conn:
        return [
            dict(row) for row in conn.execute(
                "SELECT * FROM fsrs_review_history WHERE card_id = ? ORDER BY reviewed_at, id",
                (card_id,),
            )
        ]


def _queued_card_ids(db_path, now):
    return [item.card_id for item in read_today_reviews(db_path=db_path, now=now).items]


def test_released_unit_returns_on_every_fsrs_due_date(db_path):
    """跨日答对后 released 只降频：卡仍按 FSRS 的下一次到期回到每日队列。

    The old contract dropped a released card from the queue for good, so the
    memory curve stopped at the first cross-day pass and the Unit could never be
    revisited on day 7 or day 30. The card must come back when FSRS says it is
    due, with an interval that grows each cycle.
    """
    _submit(db_path, DAY_1, "in-session")
    _submit(db_path, DAY_2, "cross-day", question="variant", card="release:u1")
    api = TestClient(app)
    assert api.get("/api/learning-units/u1/release").json()["state"] == "released"

    intervals = []
    for index, question in enumerate(("another", "duplicate", "variant")):
        due = _card_due(db_path)
        assert "release:u1" not in _queued_card_ids(db_path, due - timedelta(minutes=1))
        assert "release:u1" in _queued_card_ids(db_path, due + timedelta(minutes=1))
        reviewed = len(_review_history(db_path))
        answered_at = due + timedelta(minutes=1)
        _submit(db_path, answered_at, f"cycle-{index}", question=question, card="release:u1")
        next_due = _card_due(db_path)
        intervals.append(next_due - answered_at)
        assert len(_review_history(db_path)) == reviewed + 1
        assert next_due > answered_at
        assert api.get("/api/learning-units/u1/release").json()["state"] == "released"

    assert intervals[0] < intervals[1] < intervals[2], intervals
    assert intervals[2] >= timedelta(days=30), intervals


def test_a_released_card_ranks_after_every_card_that_still_needs_a_pass(db_path):
    """released 只降频：它排在所有还需要跨日通过的目标之后，但仍在队列里。"""
    _submit(db_path, DAY_1, "in-session")
    _submit(db_path, DAY_2, "cross-day", question="variant", card="release:u1")
    card = fsrs_card_service.get_card("release:u1", db_path=db_path)
    target = fsrs_card_service.review_target(card)

    def projection(release, *, hints=False):
        return release_projection_service._UnitProjection(release, has_hint_history=hints)

    released = projection(derive_release("u1", [PASS_1, PASS_2], has_fsrs_reviews=True))
    released_priority = release_projection_service._target_priority(target, None, released)
    assert released_priority is not None
    for other in (
        projection(derive_release("u1", [PASS_1], has_fsrs_reviews=True)),
        projection(derive_release("u1", [PASS_1, PASS_2, WRONG], has_fsrs_reviews=True)),
        projection(derive_release("u1", [HINTED_PASS], has_fsrs_reviews=True), hints=True),
        projection(derive_release("u1", [], has_fsrs_reviews=True)),
    ):
        assert released_priority > release_projection_service._target_priority(
            target, None, other
        )


def test_today_reviews_rank_blind_hint_and_near_release_before_ordinary_due_cards(db_path, monkeypatch):
    with database.connection(db_path) as conn:
        conn.executemany(
            """INSERT INTO learning_units
               (id, document_id, title, content_revision_id, status, created_at, updated_at)
               VALUES (?, 'doc', ?, 'rev-current', 'active', ?, ?)""",
            [
                (unit_id, f"合成单元-{unit_id}", DAY_1.isoformat(), DAY_1.isoformat())
                for unit_id in ("release-a", "release-b", "ordinary-a", "ordinary-b")
            ],
        )
        for question_id, unit_id in [
            ("release-a-question", "release-a"),
            ("release-b-question", "release-b"),
            ("ordinary-b-question", "ordinary-b"),
        ]:
            insert_question(
                conn,
                id=question_id,
                learning_unit_id=unit_id,
                type="judgment",
                stem="命题：水在标准大气压下的沸点是一百摄氏度。请只输入“正确”或“错误”。",
                answer="正确",
                explanation="",
                source_refs_json="[]",
                difficulty=None,
                created_at=DAY_1.isoformat(),
            )

    _submit(db_path, DAY_1, "blind", wrong=True)
    _submit(db_path, DAY_1, "hinted", question="other-question", hint=True)
    _submit(db_path, DAY_1, "release-a", question="release-a-question")
    _submit(db_path, DAY_1, "release-b", question="release-b-question")
    for unit_id in ("ordinary-a", "ordinary-b"):
        _due_card(db_path, card_id=f"release:{unit_id}", unit_id=unit_id)

    due_by_unit = {
        "u2": DAY_1.replace(hour=1),
        "u1": DAY_1.replace(hour=2),
        "release-a": DAY_1,
        "release-b": DAY_1,
        "ordinary-a": DAY_1 - timedelta(days=30),
        "ordinary-b": DAY_1 - timedelta(days=30),
    }
    with database.connection(db_path) as conn:
        conn.executemany(
            "UPDATE fsrs_cards SET due_at = ? WHERE id = ?",
            [(due.isoformat(), f"release:{unit_id}") for unit_id, due in due_by_unit.items()],
        )

    monkeypatch.setattr(
        release_projection_service, "read_today_reviews", partial(read_today_reviews, now=DAY_2)
    )
    api = TestClient(app)
    before = _dump(db_path)
    response = api.get("/api/review/today")
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {
        "items", "remaining_today", "deferred_reason", "recoverable", "needs_review",
        "identity",
    }
    assert body["identity"]["stamp"].startswith("sha256:")
    assert body["identity"]["scope"] == {
        "limit": 5,
        "capacity": 5,
        "reviewedCount": 0,
        "eligibleDue": 6,
        "recoverableConsumed": 0,
        "reported": 5,
    }
    assert body["recoverable"] == []
    assert body["needs_review"] == []
    assert [item["card_id"] for item in body["items"]] == [
        "release:u2",
        "release:u1",
        "release:release-a",
        "release:release-b",
        "release:ordinary-a",
    ]
    assert all(
        set(item) == {
            "card_id", "target_kind", "learning_unit_id", "objective_version_id",
            "unit_title", "due_at", "coverage", "material_state",
        }
        for item in body["items"]
    )
    assert all(item["target_kind"] == "unit" and item["coverage"] is None for item in body["items"])
    assert body["remaining_today"] == 5
    assert body["deferred_reason"] == "daily_limit"

    limited = api.get("/api/review/today?limit=2").json()
    assert [item["card_id"] for item in limited["items"]] == ["release:u2", "release:u1"]
    assert limited["remaining_today"] == 2
    assert limited["deferred_reason"] == "daily_limit"
    assert api.get("/api/review/today/release:ordinary-b").status_code == 404
    refused = api.post(
        "/api/questions/ordinary-b-question/answer",
        json={
            "answer": "正确",
            "reviewCardId": "release:ordinary-b",
            "expectedReviewDueAt": due_by_unit["ordinary-b"].isoformat(),
            "idempotencyKey": "outside-daily-queue",
        },
    )
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "REVIEW_CARD_MISMATCH"
    assert _dump(db_path) == before


def test_due_card_target_is_read_only_and_prefers_unseen_judgeable_question(db_path):
    _due_card(db_path)
    api = TestClient(app)
    before = _dump(db_path)

    target = api.get("/api/review/today/due-card")
    assert target.status_code == 200, target.text
    body = target.json()
    assert set(body) == {
        "card_id", "target_kind", "learning_unit_id", "objective_version_id", "unit_title",
        "due_at", "question", "selection_reason", "no_question_reason", "preparation",
        "material_state", "availability", "recovery",
    }
    assert body["material_state"] == "current"
    assert body["availability"] == "answerable"
    assert body["recovery"] is None
    assert body["preparation"] == {
        "variant": {"available": True, "unavailable_reason": None, "message": None},
        "recall": {"available": True, "unavailable_reason": None, "message": None},
    }
    assert body["target_kind"] == "unit" and body["objective_version_id"] is None
    assert set(body["question"]) == {
        "id", "learning_unit_id", "type", "interaction_mode",
        "stem", "options", "difficulty",
    }
    assert body["card_id"] == "due-card"
    assert body["learning_unit_id"] == "u1"
    assert body["unit_title"] == "合成单元-u1"
    assert body["due_at"]
    assert body["selection_reason"] == "unseen"
    assert body["no_question_reason"] is None
    assert body["question"]["id"] == "another"
    assert body["question"]["interaction_mode"] == "text"
    assert "answer" not in body["question"]
    assert "explanation" not in body["question"]
    assert _dump(db_path) == before

    _submit(db_path, DAY_1, "seen", question="another")
    retry_target = api.get("/api/review/today/due-card").json()
    assert retry_target["question"]["id"] == "duplicate"
    assert retry_target["selection_reason"] == "unseen"
    assert api.get("/api/review/today/missing-card").status_code == 404


def test_due_card_target_falls_back_to_retry_then_redo_without_claiming_new_context(db_path):
    card = _due_card(db_path)
    for key, question in [
        ("seen-1", "question"),
        ("seen-2", "variant"),
        ("seen-3", "another"),
        ("seen-4", "duplicate"),
    ]:
        _submit(db_path, DAY_1, key, question=question, wrong=(question == "duplicate"))
    api = TestClient(app)

    retry = api.get("/api/review/today/due-card").json()
    assert retry["question"]["id"] == "duplicate"
    assert retry["selection_reason"] == "retry"

    _submit(db_path, DAY_1, "recovered", question="duplicate")
    redo = api.get("/api/review/today/due-card").json()
    assert redo["question"] is not None
    assert redo["selection_reason"] == "redo"
    assert [item["card_id"] for item in api.get("/api/review/today").json()["items"]] == [
        "due-card",
    ]
    with database.readonly_connection(db_path) as conn:
        assert conn.execute(
            "SELECT review_count FROM fsrs_cards WHERE id = ?", (card["id"],)
        ).fetchone()["review_count"] == 1


def test_due_card_target_reports_no_question_without_writing_or_consuming_the_card(db_path):
    with database.connection(db_path) as conn:
        conn.execute(
            """INSERT INTO learning_units
               (id, document_id, title, content_revision_id, status, created_at, updated_at)
               VALUES ('empty-unit', 'doc', '没有题目', 'rev-current', 'active', ?, ?)""",
            (DAY_1.isoformat(), DAY_1.isoformat()),
        )
    card = _due_card(db_path, card_id="empty-card", unit_id="empty-unit")
    api = TestClient(app)
    before = _dump(db_path)

    target = api.get("/api/review/today/empty-card")
    assert target.status_code == 200, target.text
    assert target.json()["question"] is None
    assert target.json()["selection_reason"] is None
    assert target.json()["no_question_reason"] == "no_question"
    assert _dump(db_path) == before
    assert any(
        item["card_id"] == "empty-card"
        for item in api.get("/api/review/today").json()["items"]
    )
    assert fsrs_card_service.get_card(card["id"], db_path=db_path)["review_count"] == 1


def test_expected_due_at_guard_replays_and_rejects_future_quota_and_stale_contexts(db_path, monkeypatch):
    _due_card(db_path)
    api = TestClient(app)
    target = api.get("/api/review/today/due-card").json()
    url = f"/api/questions/{target['question']['id']}/answer"
    body = {
        "answer": "正确",
        "reviewCardId": "due-card",
        "expectedReviewDueAt": target["due_at"],
        "idempotencyKey": "due-submit",
    }
    before = _dump(db_path)

    # A future card must not be answerable through the new entry.
    with pytest.raises(ReleaseReviewCardError):
        answer_service.submit_answer(
            target["question"]["id"], "正确", db_path=db_path,
            review_card_id="due-card", expected_review_due_at=target["due_at"],
            idempotency_key="future", now=DAY_1 - timedelta(days=1),
        )
    assert _dump(db_path) == before

    first = api.post(url, json=body)
    assert first.status_code == 200, first.text
    with database.readonly_connection(db_path) as conn:
        after_first = list(conn.iterdump())

    # Replay wins over the now-stale queue and card due_at. Changing the
    # expected context on the same key is a different submission, not a retry.
    monkeypatch.setattr(release_projection_service, "DAILY_REVIEW_LIMIT", 0)
    replay = api.post(url, json=body)
    assert replay.status_code == 200, replay.text
    assert replay.json()["attemptId"] == first.json()["attemptId"]
    changed = api.post(url, json={**body, "expectedReviewDueAt": "过期时间"})
    assert changed.status_code == 409
    assert changed.json()["detail"]["code"] == "IDEMPOTENCY_CONFLICT"
    assert _dump(db_path) == after_first

    over_quota = api.post(url, json={**body, "idempotencyKey": "over-quota"})
    assert over_quota.status_code == 409
    assert over_quota.json()["detail"]["code"] == "REVIEW_CARD_MISMATCH"
    assert _dump(db_path) == after_first


def test_released_but_physically_due_card_is_answerable_without_losing_the_declaration_path(db_path):
    """released 卡仍可作答；声明跳过时既不写复习历史也不改下次到期。"""
    card = _due_card(db_path)
    _submit(db_path, DAY_1, "initial", question="another")
    _submit(db_path, DAY_3, "cross-day", question="variant", card="release:u1")
    api = TestClient(app)
    assert api.get("/api/learning-units/u1/release").json()["state"] == "released"
    due_at = fsrs_card_service.get_card(card["id"], db_path=db_path)["due_at"]
    history = _review_history(db_path, card["id"])

    skipped = api.post(
        "/api/questions/another/answer",
        json={
            "action": "skip", "reviewCardId": card["id"],
            "expectedReviewDueAt": due_at, "idempotencyKey": "released-skip",
        },
    )
    assert skipped.status_code == 200, skipped.text
    assert skipped.json()["result"] == "unknown"
    assert _review_history(db_path, card["id"]) == history
    assert fsrs_card_service.get_card(card["id"], db_path=db_path)["due_at"] == due_at

    answered = api.post(
        "/api/questions/another/answer",
        json={
            "answer": "正确", "reviewCardId": card["id"],
            "expectedReviewDueAt": due_at, "idempotencyKey": "released-answer",
        },
    )
    assert answered.status_code == 200, answered.text
    rated = _review_history(db_path, card["id"])
    assert len(rated) == len(history) + 1
    assert datetime.fromisoformat(
        str(fsrs_card_service.get_card(card["id"], db_path=db_path)["due_at"])
    ) > datetime.fromisoformat(due_at)
    assert api.get("/api/learning-units/u1/release").json()["state"] == "released"


def test_declaring_not_knowing_on_a_due_card_writes_no_fsrs_history(db_path):
    """一条声明只记录事实：不写复习历史、不改下次到期、不占今日额度。"""
    card = _due_card(db_path)
    api = TestClient(app)
    target = api.get("/api/review/today/due-card").json()
    history = _review_history(db_path, card["id"])

    declared = api.post(
        f"/api/questions/{target['question']['id']}/answer",
        json={
            "action": "unknown_declared", "reviewCardId": card["id"],
            "expectedReviewDueAt": target["due_at"], "idempotencyKey": "declared",
        },
    )
    assert declared.status_code == 200, declared.text
    assert declared.json()["result"] == "unknown"
    assert declared.json()["observation"]["observationKind"] == "unknown_declared"
    assert _review_history(db_path, card["id"]) == history
    assert fsrs_card_service.get_card(card["id"], db_path=db_path)["due_at"] == target["due_at"]
    assert api.get("/api/review/today").json()["remaining_today"] == 1


def test_new_entry_skip_does_not_consume_fsrs_or_daily_quota(db_path):
    card = _due_card(db_path)
    api = TestClient(app)
    target = api.get("/api/review/today/due-card").json()
    before = _dump(db_path)

    skipped = api.post(
        f"/api/questions/{target['question']['id']}/answer",
        json={
            "action": "skip", "reviewCardId": "due-card",
            "expectedReviewDueAt": target["due_at"], "idempotencyKey": "skip",
        },
    )
    assert skipped.status_code == 200, skipped.text
    assert skipped.json()["result"] == "unknown"
    with database.readonly_connection(db_path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) AS n FROM release_review_attempts WHERE card_id = ?", (card["id"],)
        ).fetchone()["n"] == 0
    assert api.get("/api/review/today").json()["remaining_today"] == 1
    assert len(_dump(db_path)) > len(before)


def test_new_entry_hint_replay_recomputes_fingerprint_with_review_context(db_path):
    _due_card(db_path)
    api = TestClient(app)
    target = api.get("/api/review/today/due-card").json()
    question_id = target["question"]["id"]
    kwargs = {
        "review_card_id": "due-card",
        "expected_review_due_at": target["due_at"],
        "idempotency_key": "hint",
        "hint_used": True,
        "db_path": db_path,
    }

    first = answer_service.submit_answer(question_id, "正确", **kwargs)
    assert first is not None
    assert first.weakness_evidence == "hint_dependency"
    with database.readonly_connection(db_path) as conn:
        before = list(conn.iterdump())

    replay = answer_service.submit_answer(question_id, "正确", **kwargs)
    assert replay is not None
    assert replay.replayed is True
    assert replay.attempt_id == first.attempt_id
    assert replay.weakness_evidence == "hint_dependency"
    assert _dump(db_path) == before


def test_release_hint_reads_keep_unknown_legacy_fingerprint_and_same_submission_merge(db_path):
    merged = _submit(db_path, DAY_1, "merged", hint=True)
    raw = {"answer": "正确", "answerPayload": {}, "action": "answer"}
    with database.connection(db_path) as conn:
        for attempt_id, context, fingerprint in [
            ("legacy-fingerprint", {"rawSubmission": raw}, submission_fingerprint("正确", {})),
            ("missing-fingerprint", {"rawSubmission": raw}, None),
            (
                "omitted-fingerprint",
                {"rawSubmission": raw},
                submission_fingerprint("正确", {}, hint_used=None),
            ),
            (
                "unproven-identity",
                {"rawSubmission": raw, "hintUsed": False},
                submission_fingerprint("错误", {}),
            ),
            ("known-false", {"rawSubmission": raw, "hintUsed": False}, None),
        ]:
            insert_answer_attempt(
                conn,
                id=attempt_id,
                question_id="question",
                user_answer="正确",
                result="correct",
                missing_points_json="[]",
                error_reason="",
                source_refs_json="[]",
                created_at=DAY_2.isoformat(),
                observation_context_json=json.dumps(context),
            )
            if fingerprint is not None:
                insert_answer_attempt_idempotency(
                    conn,
                    question_id="question",
                    idempotency_key=attempt_id,
                    request_fingerprint=fingerprint,
                    attempt_id=attempt_id,
                    created_at=DAY_2.isoformat(),
                )
        conn.commit()

    with database.readonly_connection(db_path) as conn:
        facts = release_projection_service._attempt_facts(conn, ("u1",))["u1"]
    hints = {fact.attempt_id: fact.hint_used for fact in facts}
    assert hints[merged.attempt_id] is True
    assert hints["legacy-fingerprint"] is False
    assert hints["missing-fingerprint"] is None
    assert hints["omitted-fingerprint"] is None
    assert hints["unproven-identity"] is None
    assert hints["known-false"] is False
    assert len(facts) == len(hints)


def _seed_cross_day_attempts(db_path, context, fingerprint):
    fsrs_card_service.create_card("u1", db_path=db_path, card_id="release:u1", now=DAY_1)
    with database.connection(db_path) as conn:
        for attempt_id, question_id, when in [
            ("day-1", "question", DAY_1),
            ("day-2", "variant", DAY_2),
        ]:
            insert_answer_attempt(
                conn,
                id=attempt_id,
                question_id=question_id,
                user_answer="正确",
                result="correct",
                missing_points_json="[]",
                error_reason="",
                source_refs_json="[]",
                created_at=when.isoformat(),
                observation_context_json=json.dumps(context),
            )
            if fingerprint is not None:
                insert_answer_attempt_idempotency(
                    conn,
                    question_id=question_id,
                    idempotency_key=attempt_id,
                    request_fingerprint=fingerprint,
                    attempt_id=attempt_id,
                    created_at=when.isoformat(),
                )
        conn.execute(
            """INSERT INTO release_review_attempts
               (attempt_id, card_id, counts_toward_daily_limit)
               VALUES ('day-2', 'release:u1', 1)"""
        )
        conn.commit()


@pytest.mark.parametrize(
    ("context", "fingerprint"),
    [
        ({"rawSubmission": {"answer": "正确", "answerPayload": {}, "action": "answer"}}, None),
        (
            {"rawSubmission": {"answer": "正确", "answerPayload": {}, "action": "answer"}},
            submission_fingerprint("正确", {}, hint_used=None),
        ),
        (
            {"rawSubmission": {"answer": "正确", "answerPayload": {}, "action": "answer"},
             "hintUsed": False},
            submission_fingerprint("错误", {}),
        ),
    ],
    ids=["missing-fingerprint", "omitted-fingerprint", "unproven-identity"],
)
def test_unknown_hint_answer_is_not_an_independent_pass_or_release(
    db_path, context, fingerprint
):
    _seed_cross_day_attempts(db_path, context, fingerprint)

    release = release_projection_service.read_unit_release("u1", db_path=db_path)

    assert release.consecutive_independent_passes == 0
    assert release.conditions.in_session_independent_pass is False
    assert release.conditions.cross_day_independent_passes == 0
    assert release.state == "learning"


@pytest.mark.parametrize(
    ("context", "fingerprint"),
    [
        (
            {"rawSubmission": {"answer": "正确", "answerPayload": {}, "action": "answer"}},
            submission_fingerprint("正确", {}),
        ),
        (
            {"rawSubmission": {"answer": "正确", "answerPayload": {}, "action": "answer"},
             "hintUsed": False},
            None,
        ),
    ],
    ids=["legacy-fingerprint", "explicit-false"],
)
def test_recorded_not_hinted_answers_still_count_and_release(db_path, context, fingerprint):
    _seed_cross_day_attempts(db_path, context, fingerprint)

    release = release_projection_service.read_unit_release("u1", db_path=db_path)

    assert release.consecutive_independent_passes == 2
    assert release.conditions.in_session_independent_pass is True
    assert release.conditions.cross_day_independent_passes == 1
    assert release.state == "released"
