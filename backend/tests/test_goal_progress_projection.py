"""Read-only goal progress projection and weekly budget conflicts (W5-07).

The rules under test are the ones a single "progress %" would destroy:

* four components come back separately and the payload says there is no combined
  percentage;
* a self report is echoed as a claim (`user_report` / `not_verified`) with no
  mastery number;
* finishing a task does not complete the goal;
* every read path is read-only (the database bytes do not change);
* a budget conflict names the numbers and suggests changes without moving a
  deadline.
"""
from __future__ import annotations

import json
from contextlib import closing
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.goals import router
from app.services import activity_service, goal_intent_service as goals
from app.services import goal_objective_service as objectives
from app.services import goal_progress_service as progress
from app.services.external_learning_service import record_external_learning_report
from app.storage import database
from tests.test_evidence_interpretation import frozen_event, typed_objective
from tests.test_goal_objective_model import candidate, db  # noqa: F401 - shared fixture


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


def _goal(db_path: Path, **overrides) -> dict:
    payload = {"name": "两套听力", "goal_kind": "exam", "deadline": "2026-03-01"}
    payload.update(overrides)
    return goals.create_goal(db_path=db_path, **payload)


def _plan_with_done_task(db_path: Path, goal_id: str) -> dict:
    proposal = goals.propose_plan(
        goal_id,
        db_path=db_path,
        title="近期计划",
        tasks=[{"title": "听力摸底", "estimatedMinutes": 30}, {"title": "整理错题"}],
    )
    accepted = goals.accept_plan(
        goal_id, db_path=db_path, proposal_revision_id=proposal["proposal"]["id"]
    )
    task_id = accepted["revision"]["tasks"][0]["id"]
    goals.update_plan_task(goal_id, task_id, db_path=db_path, status="done")
    return accepted


def _seed(db_path: Path) -> dict:
    goal = _goal(db_path, weekly_budget_minutes=90)
    activity = activity_service.start_activity(
        activity_kind="practice",
        db_path=db_path,
        title="练听力",
        goal_ids=[goal["id"]],
    )
    activity_service.record_observation(
        activity_id=activity["id"],
        resource={"kind": "note", "id": "note-1"},
        source_type="user_report",
        method="self_report",
        dedupe_key="obs-1",
        db_path=db_path,
    )
    record_external_learning_report(
        raw_text="昨天两套听力各约 65%",
        dedupe_key="report-1",
        db_path=db_path,
        activity_id=activity["id"],
        reported_at="2026-11-05T20:00:00+00:00",
    )
    _plan_with_done_task(db_path, goal["id"])
    return goal


def test_the_four_progress_components_stay_separate(db_path: Path) -> None:
    goal = _seed(db_path)

    projection = progress.read_goal_progress(goal["id"], db_path=db_path)

    assert projection["projectionVersion"] == progress.PROJECTION_VERSION
    assert projection["readOnly"] is True
    assert projection["combinedPercentage"] is None
    assert projection["components"] == list(progress.PROGRESS_COMPONENTS)
    assert set(projection["progress"]) == {
        "activityCompletion",
        "taskCompletion",
        "selfReport",
        "evidenceConclusion",
    }
    assert {
        component["kind"] for component in projection["progress"].values()
    } == set(progress.PROGRESS_COMPONENTS)
    assert all(
        component["combinedWithOthers"] is False
        for component in projection["progress"].values()
    )

    activity = projection["progress"]["activityCompletion"]
    assert activity["activities"] == 1
    assert activity["byKind"] == {"practice": 1}
    assert activity["observations"] == 1
    assert activity["recordedMinutes"] is None  # unknown, not 0

    task = projection["progress"]["taskCompletion"]
    assert task["planRevisionNo"] == 1
    assert task["tasks"] == 2
    assert task["byStatus"] == {"done": 1, "todo": 1}

    evidence = projection["progress"]["evidenceConclusion"]
    assert evidence["status"] == "not_established"
    assert evidence["combinedPercentage"] is None


def test_self_report_is_a_claim_not_a_mastery_rate(db_path: Path) -> None:
    goal = _seed(db_path)

    self_report = progress.read_goal_progress(goal["id"], db_path=db_path)["progress"][
        "selfReport"
    ]

    assert self_report["records"] == 1
    assert self_report["sourceType"] == "user_report"
    assert self_report["verification"] == "not_verified"
    assert self_report["reportedPercentages"] == [65.0]
    claim = self_report["recentClaims"][0]
    assert claim["accuracyPercent"] == 65
    assert claim["verification"] == "not_verified"
    assert claim["masteryPercent"] is None
    # The parsed claim never leaks into the evidence component.
    evidence = progress.read_goal_progress(goal["id"], db_path=db_path)["progress"][
        "evidenceConclusion"
    ]
    assert evidence["status"] == "not_established"


def test_task_done_does_not_complete_the_goal(db_path: Path) -> None:
    goal = _seed(db_path)

    projection = progress.read_goal_progress(goal["id"], db_path=db_path)

    assert projection["goal"]["lifecycleStatus"] == "active"
    assert projection["progress"]["taskCompletion"]["byStatus"]["done"] == 1
    detail = goals.get_goal(goal["id"], db_path=db_path)
    assert detail["lifecycleStatus"] == "active"
    assert [event["eventKind"] for event in detail["lifecycleEvents"]] == ["created"]


@pytest.mark.parametrize(
    "read",
    [
        lambda db_path, goal_id: progress.read_goal_progress(goal_id, db_path=db_path),
        lambda db_path, goal_id: progress.read_goal_progress_overview(db_path=db_path),
        lambda db_path, goal_id: progress.read_budget_conflicts(
            db_path=db_path, available_weekly_minutes=100
        ),
    ],
)
def test_read_paths_never_write_the_database(db_path: Path, read) -> None:
    goal = _seed(db_path)
    before = db_path.read_bytes()

    read(db_path, goal["id"])

    assert db_path.read_bytes() == before


def test_unknown_goal_is_a_not_found_error(db_path: Path) -> None:
    with pytest.raises(goals.GoalError) as error:
        progress.read_goal_progress("goal-missing", db_path=db_path)

    assert (error.value.code, error.value.status) == ("RESOURCE_NOT_FOUND", 404)


def test_overview_reports_every_goal_with_the_same_four_columns(db_path: Path) -> None:
    _seed(db_path)
    _goal(db_path, name="写作练习", goal_kind="project")
    # A report that no activity/goal links to is still counted in the overview.
    record_external_learning_report(
        raw_text="昨晚听力 20分钟", dedupe_key="report-2", db_path=db_path
    )

    overview = progress.read_goal_progress_overview(db_path=db_path)

    assert overview["readOnly"] is True
    assert overview["combinedPercentage"] is None
    assert overview["total"] == 2
    assert overview["externalRecords"] == {"total": 2, "linked": 1, "unlinked": 1}
    entry = next(item for item in overview["goals"] if item["selfReport"]["records"] == 1)
    assert entry["taskCompletion"]["done"] == 1
    assert entry["evidenceConclusion"]["status"] == "not_established"


# ---------------------------------------------------------------------------
# Budget conflicts
# ---------------------------------------------------------------------------


def test_budget_conflict_names_the_numbers_and_keeps_deadlines(db_path: Path) -> None:
    first = _goal(db_path, name="两套听力", weekly_budget_minutes=90, deadline="2026-03-01")
    second = _goal(
        db_path,
        name="写作练习",
        goal_kind="project",
        weekly_budget_minutes=60,
        deadline="2026-04-01",
    )

    result = progress.read_budget_conflicts(db_path=db_path, available_weekly_minutes=120)

    assert result["status"] == "conflict"
    assert result["committedWeeklyMinutes"] == 150
    assert result["availableWeeklyMinutes"] == 120
    assert result["headroomMinutes"] == -30
    assert result["deadlinesUnchanged"] is True
    conflict = result["conflicts"][0]
    assert conflict["code"] == "weekly_budget_exceeds_available_time"
    assert conflict["overageMinutes"] == 30
    assert conflict["goalIds"] == [first["id"], second["id"]]
    assert "150" in conflict["detail"] and "120" in conflict["detail"]

    reduce_suggestions = [
        suggestion
        for suggestion in result["suggestions"]
        if suggestion["code"] == "reduce_weekly_budget"
    ]
    assert [item["goalId"] for item in reduce_suggestions] == [first["id"], second["id"]]
    assert reduce_suggestions[0]["fromMinutes"] == 90
    assert reduce_suggestions[0]["toMinutes"] == 72
    assert reduce_suggestions[0]["reductionMinutes"] == 18
    assert reduce_suggestions[0]["deadlineUnchanged"] == "2026-03-01"
    assert any(item["code"] == "raise_available_time" for item in result["suggestions"])

    # Nothing moved: same intent version, same deadline, same lifecycle.
    detail = goals.get_goal(first["id"], db_path=db_path)
    assert detail["intent"]["versionNo"] == 1
    assert detail["intent"]["weeklyBudgetMinutes"] == 90
    assert detail["intent"]["deadline"] == "2026-03-01"
    assert detail["lifecycleStatus"] == "active"


def test_no_conflict_keeps_the_headroom(db_path: Path) -> None:
    _goal(db_path, weekly_budget_minutes=90)

    result = progress.read_budget_conflicts(db_path=db_path, available_weekly_minutes=200)

    assert result["status"] == "no_conflict"
    assert result["headroomMinutes"] == 110
    assert result["conflicts"] == []
    assert result["suggestions"] == []


def test_unknown_available_time_is_not_treated_as_zero(db_path: Path) -> None:
    _goal(db_path, weekly_budget_minutes=90)

    result = progress.read_budget_conflicts(db_path=db_path)

    assert result["status"] == "unknown_available_time"
    assert result["availableWeeklyMinutes"] is None
    assert result["committedWeeklyMinutes"] == 90
    assert result["conflicts"] == []
    assert "90" in result["suggestions"][0]


def test_archived_and_unbudgeted_goals_are_reported_separately(db_path: Path) -> None:
    _goal(db_path, name="有预算", weekly_budget_minutes=90)
    _goal(db_path, name="无预算", goal_kind="open_learning")
    archived = _goal(db_path, name="已归档", weekly_budget_minutes=60)
    goals.change_lifecycle(archived["id"], db_path=db_path, target_status="archived")

    result = progress.read_budget_conflicts(db_path=db_path, available_weekly_minutes=100)

    assert result["status"] == "no_conflict"
    assert result["committedWeeklyMinutes"] == 90
    assert [goal["name"] for goal in result["unbudgetedGoals"]] == ["无预算"]
    assert "已归档" not in [goal["name"] for goal in result["goals"]]


def test_invalid_available_time_is_refused(db_path: Path) -> None:
    with pytest.raises(goals.GoalError) as error:
        progress.read_budget_conflicts(db_path=db_path, available_weekly_minutes=0)

    assert error.value.code == "INVALID_BUDGET_INPUT"


def test_goal_without_budget_reports_no_budgeted_goals(db_path: Path) -> None:
    _goal(db_path, goal_kind="open_learning")

    result = progress.read_budget_conflicts(db_path=db_path, available_weekly_minutes=100)

    assert result["status"] == "no_budgeted_goals"
    assert result["budgetedGoals"] == []
    assert result["suggestions"]


def test_progress_reread_does_not_change_the_goal_or_the_ledger(db_path: Path) -> None:
    goal = _seed(db_path)

    progress.read_goal_progress(goal["id"], db_path=db_path)
    progress.read_goal_progress_overview(db_path=db_path)

    with closing(database.get_connection(db_path)) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM goal_intent_versions WHERE goal_id = ?", (goal["id"],)
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM plan_revisions"
        ).fetchone()[0] == 2


# ---------------------------------------------------------------------------
# Explicit evidence linking (#392)
#
# A goal may stay evidence-free forever. Linking an already sealed, material
# ObjectiveVersion to it is an explicit user action: the progress column then
# reads that exact version and its Attempts back. Nothing is guessed, no version
# is rewritten, and a refused link leaves no partial row behind.
# ---------------------------------------------------------------------------


@pytest.fixture()
def goals_api(db, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """The real goals router over the seeding fixture's database."""
    monkeypatch.setattr(database, "get_default_database_path", lambda: db)
    api_app = FastAPI()
    api_app.include_router(router, prefix="/api")
    return TestClient(api_app)


def _create_goal(client: TestClient, **overrides) -> dict:
    body = {"name": "提取练习", "goalKind": "exam"}
    body.update(overrides)
    response = client.post("/api/goals", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def _strict_counts(db_path: Path) -> dict[str, int]:
    with closing(database.get_connection(db_path)) as conn:
        return {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("goal_versions", "goal_objective_bindings")
        }


def _link(client: TestClient, goal_id: str, version_ids, document_ids):
    return client.post(
        f"/api/goals/{goal_id}/evidence-links",
        json={"objectiveVersionIds": list(version_ids), "documentIds": list(document_ids)},
    )


def test_a_linked_sealed_version_is_read_back_with_its_attempt(db, goals_api: TestClient) -> None:
    event = frozen_event(db)
    objective_version_id = event["objective"]["id"]
    attempt_id = event["attempt"]["id"]
    goal = _create_goal(goals_api)

    linked = _link(goals_api, goal["id"], [objective_version_id], ["d1"])

    assert linked.status_code == 200, linked.text
    body = linked.json()
    assert body["status"] == "applied"
    assert [binding["objective_version_id"] for binding in body["goalVersion"]["objectiveBindings"]] == [
        objective_version_id
    ]
    assert body["goal"]["strictModel"]["goalVersionCount"] == 1

    projection = goals_api.get(f"/api/goals/{goal['id']}/progress")
    assert projection.status_code == 200, projection.text
    evidence = projection.json()["progress"]["evidenceConclusion"]
    assert evidence["status"] == "sealed_model_present"
    assert evidence["goalVersionId"] == body["goalVersion"]["id"]
    assert evidence["goalVersionNo"] == 1
    assert evidence["objectiveProfiles"], "the linked version has a profile"
    profile = evidence["objectiveProfiles"][0]
    assert profile["objectiveVersionId"] == objective_version_id
    assert profile["status"] == "bounded_profile"
    assert profile["supported"] is True
    assert profile["coverageStatus"] == "observed"
    # The goal column reads the exact Attempt, not a count that could be anyone's.
    assert profile["supportingAttemptIds"] == [attempt_id]
    assert evidence["combinedPercentage"] is None


def test_a_goal_without_a_bound_version_stays_evidence_insufficient(db, goals_api: TestClient) -> None:
    frozen_event(db)  # a sealed, supported version exists — just not linked.
    goal = _create_goal(goals_api)

    evidence = goals_api.get(f"/api/goals/{goal['id']}/progress").json()["progress"][
        "evidenceConclusion"
    ]

    assert evidence["status"] == "not_established"
    assert evidence["limitations"] == ["no_sealed_goal_version"]
    assert evidence["objectiveProfiles"] == []
    assert _strict_counts(db) == {"goal_versions": 0, "goal_objective_bindings": 0}


def test_linking_refuses_material_outside_the_declared_scope_without_partial_writes(
    db, goals_api: TestClient
) -> None:
    outside = typed_objective(db, candidate("d2-u1"))
    goal = _create_goal(goals_api)

    refused = _link(goals_api, goal["id"], [outside["id"]], ["d1"])

    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["code"] == "EVIDENCE_SCOPE_MISMATCH"
    assert _strict_counts(db) == {"goal_versions": 0, "goal_objective_bindings": 0}
    assert goals_api.get(f"/api/goals/{goal['id']}/progress").json()["progress"][
        "evidenceConclusion"
    ]["status"] == "not_established"


def test_linking_refuses_a_stale_material_version_without_partial_writes(
    db, goals_api: TestClient
) -> None:
    event = frozen_event(db)
    goal = _create_goal(goals_api)
    with closing(database.get_connection(db)) as conn, conn:
        conn.execute("UPDATE documents SET current_content_revision_id = 'r9' WHERE id = 'd1'")

    refused = _link(goals_api, goal["id"], [event["objective"]["id"]], ["d1"])

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "OBJECTIVE_VERSION_STALE"
    assert _strict_counts(db) == {"goal_versions": 0, "goal_objective_bindings": 0}


def test_linking_refuses_an_unknown_version_without_partial_writes(db, goals_api: TestClient) -> None:
    goal = _create_goal(goals_api)

    refused = _link(goals_api, goal["id"], ["objective_version_missing"], ["d1"])

    assert refused.status_code == 404, refused.text
    assert refused.json()["detail"]["code"] == "OBJECTIVE_VERSION_NOT_FOUND"
    assert _strict_counts(db) == {"goal_versions": 0, "goal_objective_bindings": 0}


def test_linking_accepts_a_material_free_version_by_its_own_identity(db, goals_api: TestClient) -> None:
    """#719: no document to be stale or outside, so the version is the edge identity."""
    free = objectives.create_objective_version(
        objectives.prepare_objective(
            action_text="回忆并写出", content_text="函数定义的三个必要条件",
            criterion={"required": ["三个必要条件"]}, sources=(),
        ),
        db_path=db,
    )
    goal = _create_goal(goals_api)

    linked = _link(goals_api, goal["id"], [free["id"]], [])

    assert linked.status_code == 200, linked.text
    body = linked.json()
    assert body["status"] == "applied"
    assert json.loads(body["goalVersion"]["scope_json"]) == {"documentIds": []}
    assert [binding["objective_version_id"] for binding in
            body["goalVersion"]["objectiveBindings"]] == [free["id"]]
    assert _strict_counts(db) == {"goal_versions": 1, "goal_objective_bindings": 1}
    evidence = goals_api.get(f"/api/goals/{goal['id']}/progress").json()["progress"][
        "evidenceConclusion"
    ]
    assert evidence["status"] == "sealed_model_present"
    assert [profile["objectiveVersionId"] for profile in evidence["objectiveProfiles"]] == [
        free["id"],
    ]


def test_evidence_candidates_list_a_material_free_version_as_linkable(db, goals_api: TestClient) -> None:
    free = objectives.create_objective_version(
        objectives.prepare_objective(
            action_text="回忆并写出", content_text="函数定义的三个必要条件",
            criterion={"required": ["三个必要条件"]}, sources=(),
        ),
        db_path=db,
    )

    listing = goals_api.get("/api/goals/evidence-candidates").json()
    listed = next(
        item for item in listing["candidates"] if item["objectiveVersionId"] == free["id"]
    )

    assert listed["documentIds"] == []
    assert listed["documentTitles"] == []
    assert listed["learningUnitCount"] == 0
    assert listed["freshness"] == "not_applicable"
    assert listed["linkable"] is True


def test_linking_twice_with_the_same_versions_keeps_one_version(db, goals_api: TestClient) -> None:
    event = frozen_event(db)
    objective_version_id = event["objective"]["id"]
    goal = _create_goal(goals_api)

    first = _link(goals_api, goal["id"], [objective_version_id], ["d1"])
    second = _link(goals_api, goal["id"], [objective_version_id], ["d1"])

    assert first.status_code == second.status_code == 200
    assert first.json()["status"] == "applied"
    assert second.json()["status"] == "unchanged"
    assert second.json()["goalVersion"]["id"] == first.json()["goalVersion"]["id"]
    assert _strict_counts(db) == {"goal_versions": 1, "goal_objective_bindings": 1}

    # Editing the intent afterwards appends an intent version; the sealed evidence
    # version keeps its bytes.
    edited = goals_api.post(f"/api/goals/{goal['id']}/intent", json={"deadline": "2026-05-01"})
    assert edited.status_code == 200, edited.text
    reread = goals_api.get(f"/api/goals/{goal['id']}/progress").json()["progress"][
        "evidenceConclusion"
    ]
    assert reread["goalVersionId"] == first.json()["goalVersion"]["id"]
    assert reread["goalVersionNo"] == 1


def test_linking_an_empty_or_malformed_body_writes_nothing(db, goals_api: TestClient) -> None:
    goal = _create_goal(goals_api)

    empty = _link(goals_api, goal["id"], [], ["d1"])
    blank_scope = _link(goals_api, goal["id"], ["objective_version_missing"], [" "])

    assert empty.status_code == 422, empty.text
    assert blank_scope.status_code == 422, blank_scope.text
    assert _strict_counts(db) == {"goal_versions": 0, "goal_objective_bindings": 0}

    # An empty scope is a nameable scope (#719), so an unknown version reaches its
    # own 404 instead of being answered with the scope error.
    unknown = _link(goals_api, goal["id"], ["objective_version_missing"], [])
    assert unknown.status_code == 404, unknown.text
    assert unknown.json()["detail"]["code"] == "OBJECTIVE_VERSION_NOT_FOUND"
    assert _strict_counts(db) == {"goal_versions": 0, "goal_objective_bindings": 0}
