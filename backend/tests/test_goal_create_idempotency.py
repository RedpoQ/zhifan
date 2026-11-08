"""Idempotent goal creation: one request identifier, one goal.

The contract (compatible response shape, no schema change, no new table):

1. same request id + same intent        → the same goal (same ``id``, same
   ``createdAt``);
2. same request id + different intent   → ``IDEMPOTENCY_CONFLICT``, HTTP 409;
3. different request ids                → two goals with the same name are
   still allowed (the pre-existing behavior keeps working);
4. a lost response may be retried       → the second call writes nothing;
5. the replayed body                    → equals a fresh ``GET /api/goals/{id}``.

``POST /api/goals`` keeps returning the bare ``GoalDetail`` the UI already
reads. ``goalId`` is the only addition to the request body, it is optional, and
a request without it behaves exactly as before this change.

The decision lives in ``goal_intent_service.create_goal`` *inside* the same
``BEGIN IMMEDIATE`` transaction as the insert; this layer only validates and maps
``GoalError`` to an HTTP status.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.goals import router
from app.storage import database

GOAL_ID = "goal_client_harness_1"

BASE_REQUEST = {
    "name": "两套听力",
    "goalKind": "exam",
    "shortName": "听力",
    "description": "练习真题",
    "deadline": "2026-03-01",
    "weeklyBudgetMinutes": 300,
    "completionCriteria": "两套真题都能过",
}

#: The frozen ``GoalDetail`` keys the create response has always carried. Asserted
#: as a lower bound so "no ``{status, goal}`` wrapper" is provable without
#: forbidding future additive fields.
GOAL_DETAIL_KEYS = {
    "id",
    "createdAt",
    "intentStatus",
    "intent",
    "intentVersions",
    "lifecycleStatus",
    "lifecycleEvents",
    "capabilities",
    "phases",
    "planRevisions",
    "plan",
    "strictModel",
}


@pytest.fixture()
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, Path]:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    database.init_database(db_path)
    api_app = FastAPI()
    api_app.include_router(router, prefix="/api")
    return TestClient(api_app), db_path


def _request(**overrides: object) -> dict:
    body = {"goalId": GOAL_ID, **BASE_REQUEST}
    body.update(overrides)
    return body


def _create(client: TestClient, body: dict) -> dict:
    response = client.post("/api/goals", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def _count(db_path: Path, sql: str, params: tuple = ()) -> int:
    with closing(sqlite3.connect(db_path)) as conn:
        return int(conn.execute(sql, params).fetchone()[0])


def _rows(db_path: Path, sql: str, params: tuple = ()) -> list[tuple]:
    with closing(sqlite3.connect(db_path)) as conn:
        return list(conn.execute(sql, params).fetchall())


# ---------------------------------------------------------------------------
# 1. Same request id + same intent → the same goal
# ---------------------------------------------------------------------------


def test_the_same_request_id_and_intent_returns_the_same_goal(
    api: tuple[TestClient, Path],
) -> None:
    client, _db_path = api

    first = _create(client, _request())
    second = _create(client, _request())

    assert first["id"] == GOAL_ID == second["id"]
    assert second["createdAt"] == first["createdAt"]
    # Same goal, same projection: a replay is indistinguishable from the original.
    assert second == first


def test_matching_intent_is_decided_on_normalized_fields(
    api: tuple[TestClient, Path],
) -> None:
    """Whitespace around the same words is the same intent, not a conflict."""
    client, _db_path = api

    first = _create(client, _request())
    replay = _create(
        client,
        _request(name="  两套听力  ", shortName=" 听力 ", completionCriteria=" 两套真题都能过 "),
    )

    assert replay["id"] == first["id"]
    assert replay["createdAt"] == first["createdAt"]
    assert replay["intent"]["versionNo"] == 1


# ---------------------------------------------------------------------------
# 2. Same request id + different intent → explicit conflict
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "changed",
    [
        {"name": "两套阅读"},
        {"goalKind": "project"},
        {"deadline": "2026-04-01"},
        {"weeklyBudgetMinutes": 200},
        {"shortName": "口语"},
        {"description": "换一份材料"},
        {"completionCriteria": "一套真题"},
    ],
)
def test_the_same_request_id_with_a_different_intent_is_a_conflict(
    api: tuple[TestClient, Path], changed: dict
) -> None:
    client, db_path = api
    first = _create(client, _request())

    conflict = client.post("/api/goals", json=_request(**changed))

    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["detail"]["code"] == "IDEMPOTENCY_CONFLICT"
    assert conflict.json()["detail"]["message"]

    # The rejected call wrote nothing: one goal, one intent version, unchanged.
    assert _count(db_path, "SELECT COUNT(*) FROM goals") == 1
    assert _count(db_path, "SELECT COUNT(*) FROM goal_intent_versions") == 1
    fetched = client.get(f"/api/goals/{GOAL_ID}").json()
    assert fetched["createdAt"] == first["createdAt"]
    assert fetched["intentVersions"] == first["intentVersions"]


def test_a_conflict_does_not_resurrect_or_recreate_the_goal(
    api: tuple[TestClient, Path],
) -> None:
    client, db_path = api
    first = _create(client, _request())

    assert client.post("/api/goals", json=_request(name="另一个名字")).status_code == 409
    # The original request still replays cleanly afterwards.
    assert _create(client, _request()) == first
    assert _count(db_path, "SELECT COUNT(*) FROM goals") == 1


# ---------------------------------------------------------------------------
# 3. Different request ids may still create two goals with the same name
# ---------------------------------------------------------------------------


def test_different_request_ids_may_create_two_goals_with_the_same_name(
    api: tuple[TestClient, Path],
) -> None:
    client, db_path = api

    first = _create(client, _request(goalId="goal_client_a"))
    second = _create(client, _request(goalId="goal_client_b"))

    assert first["id"] == "goal_client_a"
    assert second["id"] == "goal_client_b"
    assert first["id"] != second["id"]
    assert _count(db_path, "SELECT COUNT(*) FROM goals") == 2

    listed = client.get("/api/goals").json()
    assert listed["total"] == 2
    assert [goal["name"] for goal in listed["goals"]] == ["两套听力", "两套听力"]


def test_a_create_without_a_request_id_keeps_the_old_behavior(
    api: tuple[TestClient, Path],
) -> None:
    """Requests that do not send ``goalId`` are not idempotent — and never were."""
    client, db_path = api
    body = {"name": "两套听力", "goalKind": "exam"}

    first = _create(client, body)
    second = _create(client, body)

    assert first["id"] != second["id"]
    assert first["id"].startswith("goal_") and second["id"].startswith("goal_")
    assert _count(db_path, "SELECT COUNT(*) FROM goals") == 2


# ---------------------------------------------------------------------------
# 4. A lost response may be retried without writing twice
# ---------------------------------------------------------------------------


def test_a_replayed_create_does_not_write_again(
    api: tuple[TestClient, Path],
) -> None:
    client, db_path = api

    first = _create(client, _request())  # response "lost" on the way back
    second = _create(client, _request())

    assert second["createdAt"] == first["createdAt"]
    assert _count(db_path, "SELECT COUNT(*) FROM goals WHERE id = ?", (GOAL_ID,)) == 1
    assert (
        _count(
            db_path,
            "SELECT COUNT(*) FROM goal_intent_versions WHERE goal_id = ?",
            (GOAL_ID,),
        )
        == 1
    )
    assert (
        _count(
            db_path,
            "SELECT COUNT(*) FROM goal_lifecycle_events WHERE goal_id = ?",
            (GOAL_ID,),
        )
        == 1
    )
    created_at = _rows(db_path, "SELECT created_at FROM goals WHERE id = ?", (GOAL_ID,))
    assert created_at == [(first["createdAt"],)]


# ---------------------------------------------------------------------------
# 5. Replay identity, version and createdAt agree with a fresh read
# ---------------------------------------------------------------------------


def test_a_replay_matches_a_fresh_read(api: tuple[TestClient, Path]) -> None:
    client, _db_path = api

    first = _create(client, _request())
    replay = _create(client, _request())
    fetched = client.get(f"/api/goals/{GOAL_ID}")

    assert fetched.status_code == 200
    assert fetched.json() == replay == first
    assert fetched.json()["createdAt"] == first["createdAt"]
    assert fetched.json()["intent"]["versionNo"] == 1
    assert [v["versionNo"] for v in fetched.json()["intentVersions"]] == [1]
    assert fetched.json()["lifecycleStatus"] == "active"


def test_the_response_keeps_the_bare_goal_detail_shape(
    api: tuple[TestClient, Path],
) -> None:
    """No ``{status, goal}`` wrapper: the UI keeps reading ``GoalDetail`` raw."""
    client, _db_path = api

    created = _create(client, _request())

    assert "status" not in created
    assert GOAL_DETAIL_KEYS <= set(created)
    assert created["intent"]["name"] == "两套听力"
    assert created["intent"]["goalKind"] == "exam"


def test_a_replay_after_an_intent_edit_returns_the_same_goal(
    api: tuple[TestClient, Path],
) -> None:
    """Version 1 is the immutable create intent, so the replay still matches.

    The replay answers with the goal as it is now — it does not resurrect the
    original intent, and it never appends a second version.
    """
    client, db_path = api
    created = _create(client, _request())

    edited = client.post(
        f"/api/goals/{GOAL_ID}/intent",
        json={"deadline": "2026-05-01"},
    )
    assert edited.status_code == 200, edited.text

    replay = _create(client, _request())

    assert replay["id"] == created["id"]
    assert replay["createdAt"] == created["createdAt"]
    assert replay["intent"]["versionNo"] == 2
    assert replay["intent"]["deadline"] == "2026-05-01"
    assert [v["versionNo"] for v in replay["intentVersions"]] == [2, 1]
    assert replay["intentVersions"][1]["deadline"] == "2026-03-01"
    assert (
        _count(
            db_path,
            "SELECT COUNT(*) FROM goal_intent_versions WHERE goal_id = ?",
            (GOAL_ID,),
        )
        == 2
    )
