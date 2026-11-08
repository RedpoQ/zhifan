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

from contextlib import closing
from pathlib import Path

import pytest

from app.services import activity_service, goal_intent_service as goals
from app.services import goal_progress_service as progress
from app.services.external_learning_service import record_external_learning_report
from app.storage import database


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
    goals.update_plan_task(task_id, db_path=db_path, status="done")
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
