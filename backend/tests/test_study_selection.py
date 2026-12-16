"""B03 #880: exam deadline vs two-week backlog selection over existing owners.

Covers the frozen plan's counterexamples: the same user selects a different
activity kind before an exam than after a two-week interruption, the daily cap
is reused, a two-week backlog is not cleared or faked complete, no basis stays
unknown without fabricated weights, unanswered/skipped does not advance
history, and a revoked background does not resurrect.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta, timezone
from functools import partial
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import (
    answer_service,
    fsrs_card_service,
    goal_intent_service,
    release_projection_service,
    study_selection_service,
)
from app.services.agent import memory_control
from app.storage import database, insert_question

NOW0 = datetime(2026, 2, 1, 9, tzinfo=UTC)
NOW1 = NOW0 + timedelta(days=14)
UNITS = ("weak", "stable", "extra1", "extra2", "extra3", "extra4", "extra5")
QUESTIONS = (
    ("q-weak-1", "weak", "弱项单元的水在标准大气压下的沸点是一百摄氏度"),
    ("q-weak-2", "weak", "弱项单元的高压锅内高气压会提高水的沸点"),
    ("q-stable-1", "stable", "已释放单元的水在标准大气压下的沸点是一百摄氏度"),
    ("q-stable-2", "stable", "已释放单元的高压锅内高气压会提高水的沸点"),
    ("q-extra1-1", "extra1", "备用单元在标准大气压下的纯水冰点是零摄氏度"),
)


@pytest.fixture()
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    with database.connection(path) as conn:
        conn.execute(
            """INSERT INTO documents
               (id, title, file_name, file_path, status,
                current_content_revision_id, created_at, updated_at)
               VALUES ('doc', '合成资料', 'doc.md', 'doc.md', 'ready', 'rev',
                       ?, ?)""",
            (NOW0.isoformat(), NOW0.isoformat()),
        )
        conn.executemany(
            """INSERT INTO learning_units
               (id, document_id, title, content_revision_id, status,
                created_at, updated_at)
               VALUES (?, 'doc', ?, 'rev', 'active', ?, ?)""",
            [
                (unit, f"合成单元-{unit}", NOW0.isoformat(), NOW0.isoformat())
                for unit in UNITS
            ],
        )
        for question_id, unit, proposition in QUESTIONS:
            insert_question(
                conn,
                id=question_id,
                learning_unit_id=unit,
                type="judgment",
                stem=f"命题：{proposition}。请只输入“正确”或“错误”。",
                answer="正确",
                explanation="",
                source_refs_json="[]",
                difficulty=None,
                created_at=NOW0.isoformat(),
            )
    return path


def _submit(
    db_path: Path, occurred_at: datetime, key: str, *, question: str, card=None
):
    submit_at = partial(
        answer_service.submit_answer_in_connection,
        timestamp=occurred_at.isoformat(),
    )
    with pytest.MonkeyPatch.context() as clock:
        clock.setattr(answer_service, "submit_answer_in_connection", submit_at)
        result = answer_service.submit_answer(
            question,
            "正确",
            idempotency_key=key,
            review_card_id=card,
            db_path=db_path,
        )
    assert result is not None
    assert result.result == "correct"
    return result


def _due_card(db_path: Path, unit_id: str, rated_at: datetime) -> str:
    card_id = f"release:{unit_id}"
    fsrs_card_service.create_card(
        unit_id, db_path=db_path, card_id=card_id, now=rated_at
    )
    fsrs_card_service.record_rating(card_id, 1, db_path=db_path, now=rated_at)
    return card_id


def _released_stable(db_path: Path, now: datetime) -> None:
    t0 = now - timedelta(days=8)
    _submit(db_path, t0, "stable-in", question="q-stable-1")
    _submit(
        db_path,
        t0 + timedelta(days=1),
        "stable-review",
        question="q-stable-2",
        card="release:stable",
    )
    fsrs_card_service.record_rating(
        "release:stable", 1, db_path=db_path, now=now - timedelta(days=2)
    )


def _set_due_at(db_path: Path, card_id: str, due_at: datetime) -> None:
    with database.connection(db_path) as conn:
        conn.execute(
            "UPDATE fsrs_cards SET due_at = ? WHERE id = ?",
            (due_at.isoformat(), card_id),
        )


def _retire_unit_revision(db_path: Path, unit_id: str) -> None:
    with database.connection(db_path) as conn:
        conn.execute(
            "UPDATE learning_units SET content_revision_id = 'rev-old' WHERE id = ?",
            (unit_id,),
        )


def _create_exam_goal(client: TestClient, deadline: str) -> str:
    response = client.post(
        "/api/goals",
        json={"name": "期末考试", "goalKind": "exam", "deadline": deadline},
    )
    assert response.status_code == 200, response.text
    return response.json()["id"]


def _dump(db_path: Path) -> list[str]:
    with database.readonly_connection(db_path) as conn:
        return list(conn.iterdump())


def _review_history(db_path: Path, card_id: str) -> list[dict]:
    with database.readonly_connection(db_path) as conn:
        return [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM fsrs_review_history WHERE card_id = ? ORDER BY id",
                (card_id,),
            )
        ]


def _assert_no_weight_keys(value: object) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            lowered = str(key).lower()
            for token in ("weight", "score", "percent", "priority", "mastery"):
                assert token not in lowered, (key, value)
            _assert_no_weight_keys(child)
    elif isinstance(value, list):
        for child in value:
            _assert_no_weight_keys(child)


def test_selection_differs_before_exam_and_after_two_week_interruption(db_path):
    api = TestClient(app)
    goal_id = _create_exam_goal(api, "2026-02-04")
    _released_stable(db_path, NOW0)
    _due_card(db_path, "weak", NOW0 - timedelta(days=2))
    before = _dump(db_path)

    exam = study_selection_service.read_study_selection(
        db_path=db_path, now=NOW0, goal_id=goal_id
    )
    interrupted = study_selection_service.read_study_selection(
        db_path=db_path, now=NOW1, goal_id=goal_id
    )

    assert _dump(db_path) == before
    assert exam["mode"] == "exam_sprint"
    assert exam["choice"] == "training"
    assert "exam_deadline_imminent" in exam["reason_codes"]
    assert exam["items"][0]["activity_kind"] == "training"
    assert "training_preferred" in exam["reason_codes"]

    assert interrupted["mode"] == "backlog_recovery"
    assert interrupted["choice"] == "retention"
    assert "interruption_backlog_recovery" in interrupted["reason_codes"]
    assert interrupted["basis"]["oldest_overdue_days"] >= 14
    assert interrupted["items"][0]["activity_kind"] == "retention"
    assert exam["choice"] != interrupted["choice"]
    _assert_no_weight_keys(exam)
    _assert_no_weight_keys(interrupted)


def test_selection_reuses_daily_limit_and_leaves_backlog_uncleared(
    db_path, monkeypatch
):
    monkeypatch.setattr(release_projection_service, "DAILY_REVIEW_LIMIT", 2)
    rated_at = NOW0 - timedelta(days=17)
    for unit in ("weak", "extra1", "extra2", "extra3", "extra4"):
        _due_card(db_path, unit, rated_at)
    before = _dump(db_path)

    selection = study_selection_service.read_study_selection(db_path=db_path, now=NOW0)

    assert selection["mode"] == "backlog_recovery"
    assert len(selection["items"]) == 2
    assert selection["basis"]["daily_review_limit"] == 2
    assert selection["basis"]["backlog_deferred"] is True
    assert selection["basis"]["deferred_reason"] == "daily_limit"
    assert "backlog_deferred_daily_limit" in selection["reason_codes"]
    assert _dump(db_path) == before
    with database.readonly_connection(db_path) as conn:
        attempts = conn.execute(
            "SELECT COUNT(*) AS n FROM release_review_attempts"
        ).fetchone()["n"]
    assert attempts == 0
    again = study_selection_service.read_study_selection(db_path=db_path, now=NOW0)
    assert [item["card_id"] for item in again["items"]] == [
        item["card_id"] for item in selection["items"]
    ]
    for unit in ("weak", "extra1", "extra2", "extra3", "extra4"):
        card = fsrs_card_service.get_card(f"release:{unit}", db_path=db_path)
        assert card is not None and card["due_at"] is not None


def test_selection_keeps_unknown_without_basis_and_fabricates_no_weights(db_path):
    empty = study_selection_service.read_study_selection(db_path=db_path, now=NOW0)
    assert empty["status"] == "unknown"
    assert empty["mode"] == "unknown"
    assert empty["choice"] is None
    assert "insufficient_basis" in empty["reason_codes"]
    assert "no_fabricated_exam_weights_or_score_prediction" in empty["limitations"]
    _assert_no_weight_keys(empty)

    api = TestClient(app)
    goal_id = _create_exam_goal(api, "2026-02-04")
    exam_without_due = study_selection_service.read_study_selection(
        db_path=db_path, now=NOW0, goal_id=goal_id
    )
    assert exam_without_due["choice"] is None
    assert "exam_deadline_imminent" in exam_without_due["reason_codes"]
    assert "no_due_candidates" in exam_without_due["reason_codes"]
    _assert_no_weight_keys(exam_without_due)


@pytest.mark.parametrize(
    ("action", "observation_kind"),
    [("skip", "skip"), ("unknown_declared", "unknown_declared")],
)
def test_declared_skip_or_unknown_does_not_advance_history(
    db_path, action, observation_kind
):
    now = datetime.now(UTC)
    _due_card(db_path, "weak", now - timedelta(days=2))
    api = TestClient(app)
    selection = api.get("/api/review/selection").json()
    assert selection["choice"] == "training"
    assert selection["items"][0]["card_id"] == "release:weak"

    card_before = fsrs_card_service.get_card("release:weak", db_path=db_path)
    history_before = _review_history(db_path, "release:weak")
    target = api.get("/api/review/today/release:weak").json()
    assert target["question"] is not None
    response = api.post(
        f"/api/questions/{target['question']['id']}/answer",
        json={
            "action": action,
            "reviewCardId": "release:weak",
            "expectedReviewDueAt": target["due_at"],
            "idempotencyKey": f"declared-{action}",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["result"] == "unknown"
    assert response.json()["observation"]["observationKind"] == observation_kind
    assert fsrs_card_service.get_card("release:weak", db_path=db_path) == card_before
    assert _review_history(db_path, "release:weak") == history_before
    with database.readonly_connection(db_path) as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) AS n FROM release_review_attempts WHERE card_id = ?",
                ("release:weak",),
            ).fetchone()["n"]
            == 0
        )
    after = api.get("/api/review/selection").json()
    assert any(item["card_id"] == "release:weak" for item in after["items"])
    assert after["basis"]["remaining_today"] == selection["basis"]["remaining_today"]
    assert after["choice"] == selection["choice"]


@pytest.mark.parametrize("inactive_status", ["archived", "paused", "completed"])
def test_inactive_goal_background_stops_driving_selection_and_does_not_resurrect(
    db_path, inactive_status
):
    api = TestClient(app)
    goal_id = _create_exam_goal(api, "2026-02-04")
    _due_card(db_path, "weak", NOW0 - timedelta(days=2))
    active = study_selection_service.read_study_selection(
        db_path=db_path, now=NOW0, goal_id=goal_id
    )
    assert active["mode"] == "exam_sprint"

    changed = api.post(
        f"/api/goals/{goal_id}/lifecycle", json={"status": inactive_status}
    )
    assert changed.status_code == 200, changed.text

    after = study_selection_service.read_study_selection(
        db_path=db_path, now=NOW0, goal_id=goal_id
    )
    assert after["mode"] != "exam_sprint"
    assert "exam_deadline_imminent" not in after["reason_codes"]
    assert "goal_background_inactive" in after["reason_codes"]
    assert after["basis"]["goal"]["lifecycle_status"] == inactive_status
    again = study_selection_service.read_study_selection(
        db_path=db_path, now=NOW0, goal_id=goal_id
    )
    assert again["mode"] == after["mode"]
    without_goal_id = study_selection_service.read_study_selection(
        db_path=db_path, now=NOW0
    )
    assert without_goal_id["mode"] != "exam_sprint"


def test_revoked_memory_background_is_not_resurrected_by_selection(db_path):
    memory_control.revoke_source(source_ref="weakness_items:weak-point", db_path=db_path)
    with database.readonly_connection(db_path) as conn:
        before = [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM memory_recall_controls ORDER BY rowid"
            )
        ]
    _due_card(db_path, "weak", NOW0 - timedelta(days=2))

    selection = study_selection_service.read_study_selection(db_path=db_path, now=NOW0)

    assert "weakness_items:weak-point" not in json.dumps(selection, ensure_ascii=False)
    with database.readonly_connection(db_path) as conn:
        after = [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM memory_recall_controls ORDER BY rowid"
            )
        ]
    assert after == before


def test_review_selection_endpoint_reads_real_owners(db_path):
    now = datetime.now(UTC)
    api = TestClient(app)
    goal_id = _create_exam_goal(
        api, (now.date() + timedelta(days=3)).isoformat()
    )
    _due_card(db_path, "weak", now - timedelta(days=2))

    response = api.get("/api/review/selection", params={"goalId": goal_id})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["read_only"] is True
    assert body["mode"] == "exam_sprint"
    assert body["choice"] == "training"
    assert body["basis"]["goal"]["goal_id"] == goal_id
    assert [item["card_id"] for item in body["items"]] == ["release:weak"]


def test_backlog_detection_reads_the_untruncated_due_set_behind_the_daily_limit(
    db_path,
):
    _released_stable(db_path, NOW0)
    _set_due_at(db_path, "release:stable", NOW0 - timedelta(days=15))
    for unit in ("weak", "extra1", "extra2", "extra3", "extra4"):
        _due_card(db_path, unit, NOW0 - timedelta(days=1))
        _set_due_at(db_path, f"release:{unit}", NOW0 - timedelta(hours=1))
    before = _dump(db_path)

    selection = study_selection_service.read_study_selection(db_path=db_path, now=NOW0)

    assert _dump(db_path) == before
    assert selection["basis"]["oldest_overdue_days"] == 15
    assert selection["mode"] == "backlog_recovery"
    assert "interruption_backlog_recovery" in selection["reason_codes"]
    assert len(selection["items"]) == release_projection_service.DAILY_REVIEW_LIMIT
    assert "release:stable" not in [item["card_id"] for item in selection["items"]]
    assert selection["basis"]["deferred_reason"] == "daily_limit"
    assert selection["basis"]["backlog_deferred"] is True
    assert "backlog_deferred_daily_limit" in selection["reason_codes"]
    _assert_no_weight_keys(selection)
    with database.readonly_connection(db_path) as conn:
        still_due = conn.execute(
            "SELECT COUNT(*) AS n FROM fsrs_cards WHERE due_at IS NOT NULL"
        ).fetchone()["n"]
    assert still_due == 6


def test_short_interruption_and_no_backlog_stay_steady_state(db_path):
    for unit in ("weak", "extra1", "extra2", "extra3", "extra4"):
        _due_card(db_path, unit, NOW0 - timedelta(days=1))
        _set_due_at(db_path, f"release:{unit}", NOW0 - timedelta(hours=1))
    _due_card(db_path, "stable", NOW0 - timedelta(days=1))
    _set_due_at(db_path, "release:stable", NOW0 - timedelta(days=13))

    short = study_selection_service.read_study_selection(db_path=db_path, now=NOW0)

    assert short["basis"]["oldest_overdue_days"] == 13
    assert short["mode"] == "steady_state"
    assert "interruption_backlog_recovery" not in short["reason_codes"]

    _set_due_at(db_path, "release:stable", NOW0 - timedelta(hours=1))
    none_due_long = study_selection_service.read_study_selection(
        db_path=db_path, now=NOW0
    )
    assert none_due_long["basis"]["oldest_overdue_days"] == 0
    assert none_due_long["mode"] == "steady_state"


@pytest.mark.parametrize(
    ("overdue_days", "expected_mode"),
    [(13, "steady_state"), (14, "backlog_recovery")],
)
def test_interruption_threshold_boundary(db_path, overdue_days, expected_mode):
    _due_card(db_path, "weak", NOW0 - timedelta(days=1))
    _set_due_at(db_path, "release:weak", NOW0 - timedelta(days=overdue_days))

    selection = study_selection_service.read_study_selection(db_path=db_path, now=NOW0)

    assert selection["basis"]["oldest_overdue_days"] == overdue_days
    assert selection["mode"] == expected_mode


@pytest.mark.parametrize(
    ("now", "due_at"),
    [
        (datetime(2026, 2, 15, 9, tzinfo=UTC), datetime(2026, 2, 1, 23, tzinfo=UTC)),
        (
            datetime(2026, 2, 15, 9, tzinfo=timezone(timedelta(hours=8))),
            datetime(2026, 2, 1, 23, tzinfo=timezone(timedelta(hours=8))),
        ),
    ],
)
def test_backlog_uses_local_calendar_days_not_whole_24h_elapsed(
    db_path, now, due_at
):
    _due_card(db_path, "weak", now - timedelta(days=20))
    _set_due_at(db_path, "release:weak", due_at)

    selection = study_selection_service.read_study_selection(db_path=db_path, now=now)

    assert selection["basis"]["oldest_overdue_days"] == 14
    assert selection["mode"] == "backlog_recovery"
    assert "interruption_backlog_recovery" in selection["reason_codes"]


def test_view_only_old_card_does_not_claim_backlog_recovery_without_due_items(db_path):
    api = TestClient(app)
    goal_id = _create_exam_goal(api, "2026-03-01")
    _due_card(db_path, "weak", NOW0 - timedelta(days=20))
    _set_due_at(db_path, "release:weak", NOW0 - timedelta(days=20))
    _retire_unit_revision(db_path, "weak")

    selection = study_selection_service.read_study_selection(
        db_path=db_path, now=NOW0, goal_id=goal_id
    )

    assert selection["basis"]["due_count"] == 0
    assert selection["basis"]["recoverable_count"] == 1
    assert selection["basis"]["oldest_overdue_days"] is None
    assert selection["mode"] == "steady_state"
    assert selection["choice"] is None
    assert "interruption_backlog_recovery" not in selection["reason_codes"]
    assert "no_due_candidates" in selection["reason_codes"]


def test_backlog_reads_only_the_answerable_due_set_behind_view_only_cards(db_path):
    api = TestClient(app)
    goal_id = _create_exam_goal(api, "2026-03-01")
    _due_card(db_path, "weak", NOW0 - timedelta(days=20))
    _set_due_at(db_path, "release:weak", NOW0 - timedelta(days=20))
    _retire_unit_revision(db_path, "weak")
    _due_card(db_path, "stable", NOW0 - timedelta(days=3))
    _set_due_at(db_path, "release:stable", NOW0 - timedelta(days=3))

    selection = study_selection_service.read_study_selection(
        db_path=db_path, now=NOW0, goal_id=goal_id
    )

    assert selection["basis"]["due_count"] == 1
    assert selection["basis"]["recoverable_count"] == 1
    assert selection["basis"]["oldest_overdue_days"] == 3
    assert selection["mode"] == "steady_state"
    assert selection["choice"] == "training"
    assert [item["card_id"] for item in selection["items"]] == ["release:stable"]
    assert "interruption_backlog_recovery" not in selection["reason_codes"]


def test_answerable_backlog_still_recovers_with_view_only_card_present(db_path):
    _due_card(db_path, "weak", NOW0 - timedelta(days=20))
    _set_due_at(db_path, "release:weak", NOW0 - timedelta(days=20))
    _retire_unit_revision(db_path, "weak")
    _due_card(db_path, "stable", NOW0 - timedelta(days=14))
    _set_due_at(db_path, "release:stable", NOW0 - timedelta(days=14))

    selection = study_selection_service.read_study_selection(db_path=db_path, now=NOW0)

    assert selection["basis"]["due_count"] == 1
    assert selection["basis"]["oldest_overdue_days"] == 14
    assert selection["mode"] == "backlog_recovery"
    assert selection["choice"] == "training"
    assert "interruption_backlog_recovery" in selection["reason_codes"]


def test_missing_goal_id_returns_404_instead_of_a_known_choice(db_path):
    api = TestClient(app)
    _due_card(db_path, "weak", NOW0 - timedelta(days=2))

    response = api.get("/api/review/selection", params={"goalId": "goal_missing"})

    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"
    assert "choice" not in response.json()
    with pytest.raises(goal_intent_service.GoalError) as raised:
        study_selection_service.read_study_selection(
            db_path=db_path, now=NOW0, goal_id="goal_missing"
        )
    assert raised.value.status == 404


def test_selection_without_goal_id_uses_due_basis_only(db_path):
    _due_card(db_path, "weak", NOW0 - timedelta(days=2))

    selection = study_selection_service.read_study_selection(db_path=db_path, now=NOW0)

    assert selection["status"] == "known"
    assert selection["mode"] == "steady_state"
    assert selection["choice"] == "training"
    assert selection["basis"]["goal"] is None


@pytest.mark.parametrize(
    ("now", "deadline", "expected_days", "expected_mode"),
    [
        (
            datetime(2026, 2, 1, 7, tzinfo=timezone(timedelta(hours=8))),
            "2026-02-08",
            7,
            "exam_sprint",
        ),
        (
            datetime(2026, 2, 1, 7, tzinfo=timezone(timedelta(hours=8))),
            "2026-02-09",
            8,
            "steady_state",
        ),
        (
            datetime(2026, 2, 1, 23, tzinfo=timezone(timedelta(hours=-5))),
            "2026-02-08",
            7,
            "exam_sprint",
        ),
        (
            datetime(2026, 2, 1, 7, tzinfo=timezone(timedelta(hours=8))),
            "2026-02-01",
            0,
            "exam_sprint",
        ),
        (
            datetime(2026, 2, 1, 7, tzinfo=timezone(timedelta(hours=8))),
            "2026-01-31",
            -1,
            "steady_state",
        ),
    ],
)
def test_deadline_days_use_the_local_calendar_day(
    db_path, now, deadline, expected_days, expected_mode
):
    api = TestClient(app)
    goal_id = _create_exam_goal(api, deadline)

    selection = study_selection_service.read_study_selection(
        db_path=db_path, now=now, goal_id=goal_id
    )

    assert selection["basis"]["goal"]["days_to_deadline"] == expected_days
    assert selection["mode"] == expected_mode
    assert ("exam_deadline_imminent" in selection["reason_codes"]) is (
        expected_mode == "exam_sprint"
    )


def test_expired_deadline_and_backlog_are_distinct_modes(db_path):
    api = TestClient(app)
    goal_id = _create_exam_goal(api, "2026-01-31")
    _due_card(db_path, "weak", NOW0 - timedelta(days=1))
    _set_due_at(db_path, "release:weak", NOW0 - timedelta(hours=1))

    expired = study_selection_service.read_study_selection(
        db_path=db_path, now=NOW0, goal_id=goal_id
    )

    assert expired["basis"]["goal"]["days_to_deadline"] == -1
    assert expired["mode"] == "steady_state"
    assert "exam_deadline_imminent" not in expired["reason_codes"]

    _set_due_at(db_path, "release:weak", NOW0 - timedelta(days=14))
    backlog = study_selection_service.read_study_selection(
        db_path=db_path, now=NOW0, goal_id=goal_id
    )
    assert backlog["mode"] == "backlog_recovery"
    assert "exam_deadline_imminent" not in backlog["reason_codes"]
