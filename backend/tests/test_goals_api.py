"""HTTP shape of the goal/planning API.

`app/api/goals.py` must stay thin: validate, call the application layer, map the
frozen error codes. It may not import `app.storage` (gate G10), which is why it
resolves the database path through `goal_intent_service.default_db_path()`.

Router registration in `app/api/router.py` belongs to W0, so these tests mount
the router on a local app instead of going through `app.main:app`.
"""
from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.goals import router
from app.storage import database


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


def test_create_an_open_learning_goal_without_material_or_deadline(
    api: tuple[TestClient, Path],
) -> None:
    client, db_path = api

    created = _create(client, name="自己写一个小工具", goalKind="open_learning")

    assert created["intent"]["goalKind"] == "open_learning"
    assert created["intent"]["deadline"] is None
    assert created["lifecycleStatus"] == "active"
    assert created["plan"] is None

    fetched = client.get(f"/api/goals/{created['id']}")
    assert fetched.status_code == 200
    assert fetched.json() == created

    listed = client.get("/api/goals")
    assert listed.status_code == 200
    assert listed.json()["total"] == 1

    with closing(database.get_connection(db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM goal_versions").fetchone()[0] == 0


def test_updating_a_semantic_field_appends_an_intent_version(
    api: tuple[TestClient, Path],
) -> None:
    client, _db_path = api
    created = _create(client, deadline="2026-03-01")

    updated = client.post(
        f"/api/goals/{created['id']}/intent",
        json={"deadline": "2026-04-01", "shortName": "听力"},
    )

    assert updated.status_code == 200, updated.text
    assert updated.json()["status"] == "applied"
    assert updated.json()["goal"]["intent"]["versionNo"] == 2
    assert updated.json()["goal"]["intentVersions"][1]["deadline"] == "2026-03-01"

    # Omitted fields keep their value; an explicit null clears an optional one.
    cleared = client.post(f"/api/goals/{created['id']}/intent", json={"deadline": None})
    assert cleared.json()["goal"]["intent"]["deadline"] is None
    assert cleared.json()["goal"]["intent"]["shortName"] == "听力"


def test_stale_expected_version_is_a_409(api: tuple[TestClient, Path]) -> None:
    client, _db_path = api
    created = _create(client)

    response = client.post(
        f"/api/goals/{created['id']}/intent",
        json={"name": "改名", "expectedVersionNo": 9},
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "REVISION_CONFLICT"


def test_lifecycle_pause_and_resume(api: tuple[TestClient, Path]) -> None:
    client, _db_path = api
    created = _create(client)

    paused = client.post(
        f"/api/goals/{created['id']}/lifecycle", json={"status": "paused", "note": "出差"}
    )
    resumed = client.post(
        f"/api/goals/{created['id']}/lifecycle", json={"status": "active"}
    )

    assert paused.status_code == 200, paused.text
    assert paused.json()["goal"]["lifecycleStatus"] == "paused"
    assert resumed.json()["goal"]["lifecycleStatus"] == "active"
    assert [event["eventKind"] for event in resumed.json()["goal"]["lifecycleEvents"]] == [
        "created",
        "paused",
        "resumed",
    ]


def test_invalid_lifecycle_transition_is_a_domain_error(api: tuple[TestClient, Path]) -> None:
    client, _db_path = api
    created = _create(client)

    response = client.post(
        f"/api/goals/{created['id']}/lifecycle", json={"status": "archived"}
    )
    backwards = client.post(
        f"/api/goals/{created['id']}/lifecycle", json={"status": "active"}
    )

    assert response.status_code == 200
    assert backwards.status_code == 422
    assert backwards.json()["detail"]["code"] == "INVALID_LIFECYCLE_TRANSITION"


def test_plan_proposal_acceptance_and_task_completion(api: tuple[TestClient, Path]) -> None:
    client, _db_path = api
    created = _create(client)
    goal_id = created["id"]

    proposed = client.post(
        f"/api/goals/{goal_id}/plans",
        json={
            "title": "近期计划",
            "tasks": [{"title": "听力摸底", "estimatedMinutes": 30}, {"title": "整理错题"}],
        },
    )
    assert proposed.status_code == 200, proposed.text
    proposal = proposed.json()["proposal"]
    assert proposal["status"] == "proposal"
    assert proposed.json()["goal"]["plan"] is None

    accepted = client.post(f"/api/goals/{goal_id}/plans/{proposal['id']}/accept")
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["revision"]["revisionNo"] == 1

    task_id = accepted.json()["revision"]["tasks"][0]["id"]
    done = client.post(f"/api/goals/{goal_id}/plan-tasks/{task_id}", json={"status": "done"})

    assert done.status_code == 200, done.text
    assert done.json()["task"]["status"] == "done"
    assert done.json()["goal"]["lifecycleStatus"] == "active"
    assert done.json()["goal"]["statusChanged"] is False

    detail = client.get(f"/api/goals/{goal_id}").json()
    assert detail["lifecycleStatus"] == "active"
    assert detail["plan"]["revisionNo"] == 1


def test_capability_and_phase_round_trip(api: tuple[TestClient, Path]) -> None:
    client, _db_path = api
    created = _create(client, goalKind="project")

    capability = client.post(
        f"/api/goals/{created['id']}/capabilities", json={"name": "检索定位"}
    )
    phase = client.post(
        f"/api/goals/{created['id']}/phases",
        json={"name": "第一阶段", "startOn": "2026-03-01", "endOn": "2026-03-31"},
    )

    assert capability.status_code == 200, capability.text
    assert capability.json()["name"] == "检索定位"
    assert phase.status_code == 200, phase.text
    assert phase.json()["status"] == "planned"

    detail = client.get(f"/api/goals/{created['id']}").json()
    assert [item["name"] for item in detail["capabilities"]] == ["检索定位"]
    assert [item["name"] for item in detail["phases"]] == ["第一阶段"]


def test_unknown_goal_returns_the_contract_error_code(api: tuple[TestClient, Path]) -> None:
    client, _db_path = api

    response = client.get("/api/goals/goal-missing")

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"


def test_a_task_of_another_goal_is_not_addressable_through_this_goal(
    api: tuple[TestClient, Path],
) -> None:
    client, db_path = api
    first = _create(client)
    second = _create(client, name="另一个目标")
    proposal = client.post(
        f"/api/goals/{first['id']}/plans",
        json={"title": "计划", "tasks": [{"title": "任务"}]},
    ).json()["proposal"]
    revision = client.post(f"/api/goals/{first['id']}/plans/{proposal['id']}/accept").json()[
        "revision"
    ]
    task_id = revision["tasks"][0]["id"]
    before = _plan_task_row(db_path, task_id)

    response = client.post(
        f"/api/goals/{second['id']}/plan-tasks/{task_id}", json={"status": "done"}
    )

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"
    # The refusal is the whole answer: the write it described never happened.
    assert _plan_task_row(db_path, task_id) == before


def _plan_task_row(db_path: Path, task_id: str) -> dict:
    with closing(database.get_connection(db_path)) as conn:
        return dict(conn.execute("SELECT * FROM plan_tasks WHERE id = ?", (task_id,)).fetchone())


def test_reads_do_not_write_the_database(api: tuple[TestClient, Path]) -> None:
    client, db_path = api
    created = _create(client)
    before = db_path.read_bytes()

    assert client.get("/api/goals").status_code == 200
    assert client.get(f"/api/goals/{created['id']}").status_code == 200

    assert db_path.read_bytes() == before


# ---------------------------------------------------------------------------
# W5-06/W5-07: external-learning reports and read-only progress
# ---------------------------------------------------------------------------


def test_parsing_a_report_is_a_preview_without_a_write(api: tuple[TestClient, Path]) -> None:
    client, db_path = api
    before = db_path.read_bytes()

    response = client.post(
        "/api/external-learning-reports/parse",
        json={"rawText": "两套听力各约 65%", "referenceDate": "2026-11-05"},
    )

    assert response.status_code == 200, response.text
    parsed = response.json()
    assert parsed["quantities"][0] == {"value": 2, "unit": "套", "span": "两套"}
    assert parsed["accuracyPercent"] == 65
    assert parsed["topics"] == ["听力"]
    assert parsed["sourceType"] == "user_report"
    assert parsed["verification"] == "not_verified"
    assert db_path.read_bytes() == before


def test_recording_a_report_keeps_the_words_and_replays_safely(
    api: tuple[TestClient, Path],
) -> None:
    client, _db_path = api
    body = {
        "rawText": "昨天两套听力各约 65%，练了30分钟",
        "dedupeKey": "report-1",
        "reportedAt": "2026-11-05T20:00:00+00:00",
    }

    first = client.post("/api/external-learning-reports", json=body)
    replay = client.post("/api/external-learning-reports", json=body)

    assert first.status_code == 200, first.text
    payload = first.json()
    assert payload["status"] == "applied"
    assert payload["record"]["rawText"] == body["rawText"]
    assert payload["record"]["sourceType"] == "user_report"
    assert payload["record"]["verification"] == "not_verified"
    assert payload["record"]["occurredOn"] == "2026-11-04"
    assert payload["parse"]["durationMinutes"] == 30
    assert payload["verification"] == "not_verified"
    assert payload["capabilityClaim"] is None
    assert replay.json()["status"] == "already_applied"
    assert replay.json()["record"]["id"] == payload["record"]["id"]


def test_progress_endpoint_returns_four_components_and_no_percentage(
    api: tuple[TestClient, Path],
) -> None:
    client, _db_path = api
    goal = _create(client, weeklyBudgetMinutes=90, deadline="2026-03-01")
    activities_app = FastAPI()
    from app.api.activities import router as activity_router

    activities_app.include_router(activity_router, prefix="/api")
    activities = TestClient(activities_app)
    activity = activities.post(
        "/api/activities",
        json={"activityKind": "practice", "goalIds": [goal["id"]]},
    ).json()
    report = client.post(
        "/api/external-learning-reports",
        json={
            "rawText": "两套听力各约 65%",
            "dedupeKey": "report-1",
            "activityId": activity["id"],
        },
    )
    assert report.status_code == 200, report.text

    proposal = client.post(
        f"/api/goals/{goal['id']}/plans",
        json={"title": "计划", "tasks": [{"title": "摸底"}, {"title": "复盘"}]},
    ).json()["proposal"]
    accepted = client.post(f"/api/goals/{goal['id']}/plans/{proposal['id']}/accept").json()
    task_id = accepted["revision"]["tasks"][0]["id"]
    client.post(f"/api/goals/{goal['id']}/plan-tasks/{task_id}", json={"status": "done"})

    response = client.get(f"/api/goals/{goal['id']}/progress")

    assert response.status_code == 200, response.text
    progress = response.json()
    assert progress["combinedPercentage"] is None
    assert set(progress["progress"]) == {
        "activityCompletion",
        "taskCompletion",
        "selfReport",
        "evidenceConclusion",
    }
    assert progress["progress"]["activityCompletion"]["activities"] == 1
    assert progress["progress"]["taskCompletion"]["byStatus"]["done"] == 1
    assert progress["progress"]["selfReport"]["reportedPercentages"] == [65.0]
    assert progress["progress"]["selfReport"]["verification"] == "not_verified"
    assert progress["progress"]["evidenceConclusion"]["status"] == "not_established"
    # The goal itself did not become "completed" because a task was ticked.
    assert client.get(f"/api/goals/{goal['id']}").json()["lifecycleStatus"] == "active"


def test_progress_overview_and_budget_conflicts(api: tuple[TestClient, Path]) -> None:
    client, db_path = api
    _create(client, name="听力", weeklyBudgetMinutes=90)
    _create(client, name="写作", goalKind="project", weeklyBudgetMinutes=60)
    before = db_path.read_bytes()

    overview = client.get("/api/goals/progress")
    conflict = client.get("/api/goals/budget-conflicts", params={"availableWeeklyMinutes": 120})
    no_time = client.get("/api/goals/budget-conflicts")

    assert overview.status_code == 200, overview.text
    assert overview.json()["total"] == 2
    assert overview.json()["combinedPercentage"] is None
    assert conflict.status_code == 200, conflict.text
    assert conflict.json()["status"] == "conflict"
    assert conflict.json()["conflicts"][0]["overageMinutes"] == 30
    assert conflict.json()["deadlinesUnchanged"] is True
    assert no_time.json()["status"] == "unknown_available_time"
    assert db_path.read_bytes() == before


def test_invalid_available_time_and_unknown_goal_progress(api: tuple[TestClient, Path]) -> None:
    client, _db_path = api

    invalid = client.get("/api/goals/budget-conflicts", params={"availableWeeklyMinutes": 0})
    missing = client.get("/api/goals/goal-missing/progress")

    assert invalid.status_code == 422
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"
