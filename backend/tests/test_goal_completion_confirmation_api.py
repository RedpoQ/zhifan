"""HTTP contract of ``POST /api/goals/{goal_id}/completion-confirmation``.

ADR 2026-11-08 plan A: the endpoint appends a confirmation of the *current*
intent version, so ``reconfirm_required`` is resolvable. What these tests hold
down:

* the request is a replay, not a retry of ``change_lifecycle``: an identical
  body answers ``already_confirmed`` with the first row, even when the
  ``expectedConfirmationNo`` it carries has already been consumed;
* ``expectedIntentVersionNo`` is mandatory (422 before any write), a stale value
  is a 409 and a non-``completed`` goal is a 422 — none of them writes a row;
* the additive endpoint leaves ``completed → completed = UNCHANGED`` alone, and
  the response carries the confirmation row plus the full goal detail.

Every database here lives under ``tmp_path``; nothing touches ``data/``.
"""
from __future__ import annotations

import threading
from contextlib import closing
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.goals import router
from app.storage import database

TABLE = "goal_completion_confirmations"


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


def _create(client: TestClient, **overrides) -> dict:
    body = {"name": "两套听力", "goalKind": "exam"}
    body.update(overrides)
    response = client.post("/api/goals", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def _rows(db_path: Path, goal_id: str) -> list[tuple]:
    with closing(database.get_connection(db_path)) as conn:
        return [
            tuple(row)
            for row in conn.execute(
                f"SELECT * FROM {TABLE} WHERE goal_id = ? ORDER BY confirmation_no",
                (goal_id,),
            )
        ]


def _confirm(client: TestClient, goal_id: str, **body):
    return client.post(f"/api/goals/{goal_id}/completion-confirmation", json=body)


def _completed_goal_with_edited_criteria(
    client: TestClient,
) -> tuple[str, int]:
    """A completed goal whose criteria changed: derived state is reconfirm_required."""
    created = _create(client)
    goal_id = created["id"]
    assert client.post(
        f"/api/goals/{goal_id}/lifecycle", json={"status": "completed"}
    ).status_code == 200
    edited = client.post(
        f"/api/goals/{goal_id}/intent", json={"completionCriteria": "能独立讲清 20 个章节"}
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["goal"]["completionConfirmation"]["status"] == "reconfirm_required"
    return goal_id, edited.json()["goal"]["intent"]["versionNo"]


def test_confirming_the_current_version_reports_applied_and_confirmed(
    api: tuple[TestClient, Path],
) -> None:
    client, db_path = api
    goal_id, version_no = _completed_goal_with_edited_criteria(client)

    response = _confirm(
        client, goal_id, expectedIntentVersionNo=version_no, expectedConfirmationNo=1
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "applied"
    assert body["confirmation"]["confirmationNo"] == 2
    assert body["confirmation"]["goalId"] == goal_id
    assert set(body["confirmation"]) == {
        "id",
        "goalId",
        "confirmationNo",
        "intentVersionId",
        "confirmedAt",
        "createdAt",
    }
    assert body["confirmation"]["intentVersionId"] == body["goal"]["intent"]["id"]
    # ``goal`` is the same detail projection the GET returns, already updated.
    detail = client.get(f"/api/goals/{goal_id}").json()
    assert body["goal"] == detail
    assert detail["completionConfirmation"] == {
        "intentVersionId": body["confirmation"]["intentVersionId"],
        "confirmedAt": body["confirmation"]["confirmedAt"],
        "status": "confirmed",
    }
    assert [row[2] for row in _rows(db_path, goal_id)] == [1, 2]


def test_a_lost_response_is_retried_verbatim_as_already_confirmed(
    api: tuple[TestClient, Path],
) -> None:
    """③ the retry still carries the confirmation number the first call consumed."""
    client, db_path = api
    goal_id, version_no = _completed_goal_with_edited_criteria(client)
    body = {"expectedIntentVersionNo": version_no, "expectedConfirmationNo": 1}

    first = _confirm(client, goal_id, **body)
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "applied"
    rows_after_first = _rows(db_path, goal_id)

    # The client never saw the response and resends exactly the same body.
    retry = _confirm(client, goal_id, **body)

    assert retry.status_code == 200, retry.text
    assert retry.json()["status"] == "already_confirmed", (
        "identity is decided before the confirmation-number precondition"
    )
    assert retry.json()["confirmation"] == first.json()["confirmation"]
    assert _rows(db_path, goal_id) == rows_after_first


def test_omitting_the_expected_version_is_a_422_and_writes_nothing(
    api: tuple[TestClient, Path],
) -> None:
    """⑨ the server never picks a version the user did not look at."""
    client, db_path = api
    goal_id, _version_no = _completed_goal_with_edited_criteria(client)
    before = _rows(db_path, goal_id)

    for body in ({}, {"expectedIntentVersionNo": None}):
        response = _confirm(client, goal_id, **body)
        assert response.status_code == 422, response.text
        assert response.json()["detail"]["code"] == "INVALID_COMPLETION_CONFIRMATION"

    assert _rows(db_path, goal_id) == before
    detail = client.get(f"/api/goals/{goal_id}").json()
    assert detail["completionConfirmation"]["status"] == "reconfirm_required"


def test_confirming_a_goal_that_is_not_completed_is_refused(
    api: tuple[TestClient, Path],
) -> None:
    """④ only a finished goal can confirm its completion criteria."""
    client, db_path = api
    created = _create(client)
    goal_id = created["id"]
    before = _rows(db_path, goal_id)

    response = _confirm(
        client, goal_id, expectedIntentVersionNo=created["intent"]["versionNo"]
    )

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "INVALID_LIFECYCLE_TRANSITION"
    assert _rows(db_path, goal_id) == before
    assert client.get(f"/api/goals/{goal_id}").json()["lifecycleStatus"] == "active"


def test_a_superseded_version_is_a_409(api: tuple[TestClient, Path]) -> None:
    """⑤ the client read version 2, another caller wrote version 3."""
    client, db_path = api
    goal_id, version_no = _completed_goal_with_edited_criteria(client)
    newer = client.post(
        f"/api/goals/{goal_id}/intent", json={"completionCriteria": "第三版条件"}
    )
    assert newer.status_code == 200, newer.text
    before = _rows(db_path, goal_id)

    response = _confirm(client, goal_id, expectedIntentVersionNo=version_no)

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "REVISION_CONFLICT"
    assert _rows(db_path, goal_id) == before
    assert client.get(f"/api/goals/{goal_id}").json()["completionConfirmation"][
        "status"
    ] == "reconfirm_required"


def test_a_goal_without_any_intent_version_is_a_422(
    api: tuple[TestClient, Path],
) -> None:
    """⑪ a strict-model-only goal gets no invented intent version."""
    client, db_path = api
    with closing(database.get_connection(db_path)) as conn:
        conn.execute(
            "INSERT INTO goals (id, created_at) VALUES (?, ?);",
            ("goal_strict_only", "2026-11-07T00:00:00+00:00"),
        )
        conn.commit()
    assert client.post(
        "/api/goals/goal_strict_only/lifecycle", json={"status": "completed"}
    ).status_code == 200

    response = _confirm(client, "goal_strict_only", expectedIntentVersionNo=1)

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "INVALID_LIFECYCLE_TRANSITION"
    assert _rows(db_path, "goal_strict_only") == []
    with closing(database.get_connection(db_path)) as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM goal_intent_versions WHERE goal_id = ?;",
                ("goal_strict_only",),
            ).fetchone()[0]
            == 0
        )


def test_an_unknown_goal_is_a_404(api: tuple[TestClient, Path]) -> None:
    client, db_path = api

    response = _confirm(client, "goal_absent", expectedIntentVersionNo=1)

    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"
    assert _rows(db_path, "goal_absent") == []


def test_an_unknown_goal_without_a_version_is_a_404(api: tuple[TestClient, Path]) -> None:
    """ADR §4 step 1 wins over body validation: 404, never 422 for a missing goal."""
    client, db_path = api

    response = client.post("/api/goals/goal_absent/completion-confirmation", json={})

    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"
    assert _rows(db_path, "goal_absent") == []


def test_completing_twice_stays_unchanged_and_writes_no_confirmation(
    api: tuple[TestClient, Path],
) -> None:
    """⑧ the existing ``completed → completed = UNCHANGED`` promise is untouched."""
    client, db_path = api
    created = _create(client)
    goal_id = created["id"]
    first = client.post(f"/api/goals/{goal_id}/lifecycle", json={"status": "completed"})
    assert first.status_code == 200, first.text
    before = _rows(db_path, goal_id)

    repeated = client.post(f"/api/goals/{goal_id}/lifecycle", json={"status": "completed"})

    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["status"] == "unchanged"
    assert repeated.json()["goal"]["completionConfirmation"]["status"] == "confirmed"
    assert _rows(db_path, goal_id) == before
    assert len(before) == 1


def test_two_concurrent_requests_both_answer_200_and_write_one_row(
    api: tuple[TestClient, Path],
) -> None:
    """⑥ over HTTP: one ``applied``, one ``already_confirmed``, no 409."""
    client, db_path = api
    goal_id, version_no = _completed_goal_with_edited_criteria(client)
    body = {"expectedIntentVersionNo": version_no}
    start = threading.Barrier(2)
    responses: dict[str, "object"] = {}
    failures: list[BaseException] = []

    def worker(name: str) -> None:
        # Each request gets its own client; the database serializes the writers.
        own = TestClient(client.app)
        try:
            start.wait(timeout=10)
            responses[name] = own.post(
                f"/api/goals/{goal_id}/completion-confirmation", json=body
            )
        except BaseException as exc:  # noqa: BLE001 - reported as a test failure
            failures.append(exc)

    threads = [
        threading.Thread(target=worker, args=(name,)) for name in ("first", "second")
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert failures == [], f"neither request may fail: {failures}"
    assert {response.status_code for response in responses.values()} == {200}
    assert sorted(response.json()["status"] for response in responses.values()) == sorted(
        ["applied", "already_confirmed"]
    ), "a 409 could also leave exactly one row, so the statuses are asserted"
    rows = _rows(db_path, goal_id)
    assert [row[2] for row in rows] == [1, 2]
