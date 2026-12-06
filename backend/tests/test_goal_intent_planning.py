"""Goal intent, lifecycle and planning domain rules (W5-01/02/03).

These tests exercise real SQLite: the point of the slice is that intent versions
are immutable, plans keep history, and "task done" is not "goal done" — all of
which are enforced by storage triggers and service decisions together, so
mocking the database would test nothing.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app.services import activity_service, goal_intent_service as goals
from app.storage import database
from app.storage import migrations
from app.storage.goal_intent_repository import insert_goal


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


def _create(db_path: Path, **overrides):
    payload = {"name": "两套听力", "goal_kind": "exam"}
    payload.update(overrides)
    return goals.create_goal(db_path=db_path, **payload)


def _proposal(db_path: Path, goal_id: str, **overrides):
    payload = {
        "title": "近期计划",
        "summary": "先摸底再练",
        "tasks": [
            {"title": "听力摸底", "estimatedMinutes": 30},
            {"title": "整理错题"},
        ],
    }
    payload.update(overrides)
    return goals.propose_plan(goal_id, db_path=db_path, **payload)


def _accept(db_path: Path, goal_id: str):
    proposal = _proposal(db_path, goal_id)
    accepted = goals.accept_plan(
        goal_id, db_path=db_path, proposal_revision_id=proposal["proposal"]["id"]
    )
    return proposal, accepted


# ---------------------------------------------------------------------------
# A13: no material, no deadline, no task required
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("goal_kind", ["exam", "project", "open_learning"])
def test_create_goal_with_only_a_name_and_a_kind(db_path: Path, goal_kind: str) -> None:
    created = _create(db_path, goal_kind=goal_kind, name=f"{goal_kind} 目标")

    assert created["id"].startswith("goal_")
    assert created["intentStatus"] == "current"
    assert created["intent"]["goalKind"] == goal_kind
    assert created["intent"]["versionNo"] == 1
    # Open learning is not forced to invent a deadline, budget or criteria.
    assert created["intent"]["deadline"] is None
    assert created["intent"]["weeklyBudgetMinutes"] is None
    assert created["intent"]["completionCriteria"] is None
    assert created["lifecycleStatus"] == "active"
    assert created["capabilities"] == []
    assert created["phases"] == []
    assert created["plan"] is None
    assert created["strictModel"] == {
        "goalVersionCount": 0,
        "capabilityModel": "not_established",
        "intentBinding": "not_bound",
    }

    # Nothing in the strict model or in the material tables was fabricated.
    with closing(database.get_connection(db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM goal_versions").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM objectives").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM goals").fetchone()[0] == 1


def test_create_goal_validates_its_minimum_fields(db_path: Path) -> None:
    with pytest.raises(goals.GoalError) as blank:
        goals.create_goal(db_path=db_path, name="   ", goal_kind="exam")
    assert (blank.value.code, blank.value.status) == ("INVALID_GOAL_INPUT", 422)

    with pytest.raises(goals.GoalError) as kind:
        goals.create_goal(db_path=db_path, name="目标", goal_kind="mastery")
    assert kind.value.code == "INVALID_GOAL_KIND"

    with pytest.raises(goals.GoalError) as day:
        goals.create_goal(db_path=db_path, name="目标", goal_kind="exam", deadline="2026-02-30")
    assert day.value.code == "INVALID_GOAL_INPUT"

    with pytest.raises(goals.GoalError):
        goals.create_goal(
            db_path=db_path, name="目标", goal_kind="project", weekly_budget_minutes=0
        )


def test_deadline_is_stored_as_a_local_calendar_date(db_path: Path) -> None:
    created = _create(db_path, goal_kind="exam", deadline="2026-03-01")

    assert created["intent"]["deadline"] == "2026-03-01"


# ---------------------------------------------------------------------------
# Intent versions are immutable and append-only
# ---------------------------------------------------------------------------


def test_update_appends_a_new_intent_version_and_keeps_the_goal_id(db_path: Path) -> None:
    created = _create(db_path, deadline="2026-03-01")
    goal_id = created["id"]

    updated = goals.update_goal(
        goal_id, db_path=db_path, deadline="2026-04-01", short_name="听力"
    )

    assert updated["status"] == "applied"
    assert updated["goal"]["id"] == goal_id
    assert updated["goal"]["intentStatus"] == "current"
    assert updated["goal"]["intent"]["versionNo"] == 2
    assert updated["goal"]["intent"]["deadline"] == "2026-04-01"
    assert updated["goal"]["intent"]["shortName"] == "听力"
    # The old version is still there, unchanged, newest first.
    versions = updated["goal"]["intentVersions"]
    assert [version["versionNo"] for version in versions] == [2, 1]
    assert versions[1]["deadline"] == "2026-03-01"
    assert versions[1]["shortName"] is None

    unchanged = goals.update_goal(goal_id, db_path=db_path, deadline="2026-04-01")
    assert unchanged["status"] == "unchanged"
    assert [v["versionNo"] for v in unchanged["goal"]["intentVersions"]] == [2, 1]


def test_update_rejects_a_stale_expected_version(db_path: Path) -> None:
    created = _create(db_path)

    with pytest.raises(goals.GoalError) as stale:
        goals.update_goal(created["id"], db_path=db_path, name="改名", expected_version_no=2)
    assert (stale.value.code, stale.value.status) == ("REVISION_CONFLICT", 409)


def test_clearing_an_optional_field_appends_a_version_too(db_path: Path) -> None:
    created = _create(db_path, deadline="2026-03-01")

    cleared = goals.update_goal(created["id"], db_path=db_path, deadline=None)

    assert cleared["goal"]["intent"]["versionNo"] == 2
    assert cleared["goal"]["intent"]["deadline"] is None


def test_intent_versions_are_immutable_at_the_database_level(db_path: Path) -> None:
    created = _create(db_path)
    version_id = created["intent"]["id"]

    with closing(database.get_connection(db_path)) as conn:
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            conn.execute(
                "UPDATE goal_intent_versions SET name = '改过' WHERE id = ?", (version_id,)
            )
        conn.rollback()
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            conn.execute("DELETE FROM goal_intent_versions WHERE id = ?", (version_id,))
        conn.rollback()
        # Version numbers cannot be skipped either.
        with pytest.raises(sqlite3.IntegrityError, match="next one"):
            conn.execute(
                """
                INSERT INTO goal_intent_versions (
                  id, goal_id, version_no, name, short_name, description, goal_kind,
                  deadline, weekly_budget_minutes, completion_criteria, source,
                  migration_version, created_at
                ) VALUES ('leap', ?, 4, '跳号', NULL, '', 'exam', NULL, NULL, NULL,
                          'user', NULL, 't');
                """,
                (created["id"],),
            )
        conn.rollback()


# ---------------------------------------------------------------------------
# Lifecycle events
# ---------------------------------------------------------------------------


def test_lifecycle_is_an_event_stream_with_allowed_transitions(db_path: Path) -> None:
    created = _create(db_path)
    goal_id = created["id"]

    paused = goals.change_lifecycle(goal_id, db_path=db_path, target_status="paused", note="出差")
    assert paused["status"] == "applied"
    assert paused["goal"]["lifecycleStatus"] == "paused"

    repeat = goals.change_lifecycle(goal_id, db_path=db_path, target_status="paused")
    assert repeat["status"] == "unchanged"
    assert len(repeat["goal"]["lifecycleEvents"]) == 2

    resumed = goals.change_lifecycle(goal_id, db_path=db_path, target_status="active")
    completed = goals.change_lifecycle(goal_id, db_path=db_path, target_status="completed")
    archived = goals.change_lifecycle(goal_id, db_path=db_path, target_status="archived")

    assert [event["eventKind"] for event in archived["goal"]["lifecycleEvents"]] == [
        "created",
        "paused",
        "resumed",
        "completed",
        "archived",
    ]
    assert [event["fromStatus"] for event in archived["goal"]["lifecycleEvents"]] == [
        None,
        "active",
        "paused",
        "active",
        "completed",
    ]
    assert resumed["goal"]["lifecycleStatus"] == "active"
    assert completed["goal"]["lifecycleStatus"] == "completed"

    with pytest.raises(goals.GoalError) as terminal:
        goals.change_lifecycle(goal_id, db_path=db_path, target_status="active")
    assert terminal.value.code == "INVALID_LIFECYCLE_TRANSITION"

    with pytest.raises(goals.GoalError) as stale:
        goals.change_lifecycle(
            goal_id, db_path=db_path, target_status="archived", expected_status="active"
        )
    assert stale.value.code == "REVISION_CONFLICT"


def test_archiving_keeps_activities_and_plans(db_path: Path) -> None:
    created = _create(db_path)
    goal_id = created["id"]
    activity = activity_service.start_activity(
        activity_kind="practice",
        db_path=db_path,
        title="练听力",
        goal_ids=[goal_id],
    )
    _proposal_and_accept = _accept(db_path, goal_id)

    archived = goals.change_lifecycle(goal_id, db_path=db_path, target_status="archived")
    assert archived["goal"]["lifecycleStatus"] == "archived"
    # The plan revision, its tasks and the activity all still exist.
    assert archived["goal"]["plan"] is not None
    assert len(archived["goal"]["plan"]["tasks"]) == 2
    assert len(archived["goal"]["planRevisions"]) == 2
    activity_service.get_activity(activity["id"], db_path=db_path)

    with pytest.raises(goals.GoalError) as frozen:
        _proposal(db_path, goal_id)
    assert frozen.value.code == "GOAL_ARCHIVED"

    with closing(database.get_connection(db_path)) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM activity_goals WHERE goal_id = ?", (goal_id,)
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM goals WHERE id = ?", (goal_id,)
        ).fetchone()[0] == 1


def test_legacy_goal_without_an_intent_version_is_reported_as_missing(db_path: Path) -> None:
    with closing(database.get_connection(db_path)) as conn:
        insert_goal(conn, id="goal_legacy", created_at="2025-01-01T00:00:00+00:00")
        conn.commit()

    detail = goals.get_goal("goal_legacy", db_path=db_path)

    assert detail["intentStatus"] == "missing"
    assert detail["intent"] is None
    assert detail["lifecycleStatus"] == "unspecified"

    with pytest.raises(goals.GoalError) as blocked:
        goals.update_goal("goal_legacy", db_path=db_path, name="新名字")
    assert blocked.value.code == "MIGRATION_REQUIRED"

    # The first lifecycle change records the origin event explicitly.
    activated = goals.change_lifecycle("goal_legacy", db_path=db_path, target_status="paused")
    assert [event["eventKind"] for event in activated["goal"]["lifecycleEvents"]] == [
        "created",
        "paused",
    ]


# ---------------------------------------------------------------------------
# Plans: proposal, acceptance, history
# ---------------------------------------------------------------------------


def test_a_proposal_changes_nothing_until_it_is_accepted(db_path: Path) -> None:
    created = _create(db_path)
    goal_id = created["id"]

    proposal = _proposal(db_path, goal_id)

    assert proposal["status"] == "applied"
    assert proposal["proposal"]["status"] == "proposal"
    assert proposal["proposal"]["revisionNo"] is None
    assert [task["status"] for task in proposal["proposal"]["tasks"]] == ["todo", "todo"]
    assert proposal["goal"]["plan"] is None
    assert len(proposal["goal"]["planRevisions"]) == 1


def test_accepting_a_proposal_creates_a_new_revision_and_copies_tasks(db_path: Path) -> None:
    created = _create(db_path)
    goal_id = created["id"]
    proposal, accepted = _accept(db_path, goal_id)

    assert accepted["status"] == "applied"
    revision = accepted["revision"]
    assert revision["status"] == "accepted"
    assert revision["revisionNo"] == 1
    assert revision["proposalRevisionId"] == proposal["proposal"]["id"]
    assert len(revision["tasks"]) == 2
    assert {task["id"] for task in revision["tasks"]}.isdisjoint(
        {task["id"] for task in proposal["proposal"]["tasks"]}
    )
    assert accepted["goal"]["plan"]["id"] == revision["id"]
    # Both the proposal and the accepted revision stay readable.
    assert [item["status"] for item in accepted["goal"]["planRevisions"]] == [
        "accepted",
        "proposal",
    ]

    replay = goals.accept_plan(
        goal_id, db_path=db_path, proposal_revision_id=proposal["proposal"]["id"]
    )
    assert replay["status"] == "already_applied"
    assert replay["revision"]["id"] == revision["id"]

    with pytest.raises(goals.GoalError) as again:
        goals.accept_plan(goal_id, db_path=db_path, proposal_revision_id=revision["id"])
    assert again.value.code == "INVALID_PLAN_TRANSITION"


def test_an_adjusted_plan_adds_a_revision_and_keeps_the_old_task_statuses(db_path: Path) -> None:
    created = _create(db_path)
    goal_id = created["id"]
    initial, accepted = _accept(db_path, goal_id)
    first_task = accepted["revision"]["tasks"][0]
    goals.update_plan_task(goal_id, first_task["id"], db_path=db_path, status="done")

    second = _proposal(db_path, goal_id, title="调整后的计划", tasks=[{"title": "改为每天 20 分钟"}])
    adopted = goals.accept_plan(
        goal_id, db_path=db_path, proposal_revision_id=second["proposal"]["id"]
    )

    assert adopted["revision"]["revisionNo"] == 2
    revisions = adopted["goal"]["planRevisions"]
    assert [item["revisionNo"] for item in revisions if item["revisionNo"]] == [2, 1]
    # Revision 1 keeps the task that was already finished.
    assert adopted["goal"]["plan"]["revisionNo"] == 2
    assert adopted["goal"]["plan"]["tasks"][0]["status"] == "todo"
    history = goals.list_plan_tasks(accepted["revision"]["id"], db_path=db_path)
    assert history["tasks"][0]["status"] == "done"


def test_plan_tasks_must_reference_objects_of_the_same_goal(db_path: Path) -> None:
    first = _create(db_path)
    second = _create(db_path, name="另一个目标", goal_kind="project")
    phase = goals.create_phase(second["id"], db_path=db_path, name="第一阶段")

    with pytest.raises(goals.GoalError) as foreign:
        _proposal(db_path, first["id"], tasks=[{"title": "借用", "phaseId": phase["id"]}])
    assert foreign.value.code == "RESOURCE_NOT_FOUND"

    own_phase = goals.create_phase(first["id"], db_path=db_path, name="第一阶段")
    capability = goals.create_capability(first["id"], db_path=db_path, name="听力定位")
    proposal = _proposal(
        db_path,
        first["id"],
        tasks=[
            {
                "title": "听写练习",
                "phaseId": own_phase["id"],
                "capabilityId": capability["id"],
            }
        ],
    )
    assert proposal["proposal"]["tasks"][0]["phaseId"] == own_phase["id"]


def test_proposal_tasks_cannot_move_before_acceptance(db_path: Path) -> None:
    created = _create(db_path)
    proposal = _proposal(db_path, created["id"])

    with pytest.raises(goals.GoalError) as premature:
        goals.update_plan_task(
            created["id"], proposal["proposal"]["tasks"][0]["id"], db_path=db_path, status="done"
        )
    assert premature.value.code == "INVALID_PLAN_TRANSITION"


# ---------------------------------------------------------------------------
# Task state machine; done != goal done
# ---------------------------------------------------------------------------


def test_task_status_machine(db_path: Path) -> None:
    created = _create(db_path)
    _proposal, accepted = _accept(db_path, created["id"])
    task_id = accepted["revision"]["tasks"][0]["id"]

    started = goals.update_plan_task(created["id"], task_id, db_path=db_path, status="in_progress")
    assert started["task"]["status"] == "in_progress"
    assert started["task"]["completedAt"] is None

    finished = goals.update_plan_task(created["id"], task_id, db_path=db_path, status="done")
    assert finished["task"]["status"] == "done"
    assert finished["task"]["completedAt"] is not None

    with pytest.raises(goals.GoalError) as reopen:
        goals.update_plan_task(created["id"], task_id, db_path=db_path, status="todo")
    assert reopen.value.code == "INVALID_PLAN_TRANSITION"

    skipped_task = accepted["revision"]["tasks"][1]["id"]
    goals.update_plan_task(created["id"], skipped_task, db_path=db_path, status="skipped")
    reopened = goals.update_plan_task(created["id"], skipped_task, db_path=db_path, status="todo")
    assert reopened["task"]["status"] == "todo"

    with pytest.raises(goals.GoalError) as stale:
        goals.update_plan_task(
            created["id"], skipped_task, db_path=db_path, status="done",
            expected_status="in_progress",
        )
    assert stale.value.code == "REVISION_CONFLICT"

    same = goals.update_plan_task(created["id"], skipped_task, db_path=db_path, status="todo")
    assert same["status"] == "unchanged"


def test_task_done_does_not_complete_the_goal_or_conclude_a_capability(db_path: Path) -> None:
    created = _create(db_path)
    goal_id = created["id"]
    capability = goals.create_capability(goal_id, db_path=db_path, name="听力定位")
    proposal = _proposal(
        db_path,
        goal_id,
        tasks=[{"title": "听力练习", "capabilityId": capability["id"]}],
    )
    accepted = goals.accept_plan(
        goal_id, db_path=db_path, proposal_revision_id=proposal["proposal"]["id"]
    )
    task_id = accepted["revision"]["tasks"][0]["id"]

    done = goals.update_plan_task(goal_id, task_id, db_path=db_path, status="done")

    assert done["task"]["status"] == "done"
    assert done["goal"] == {
        "id": goal_id,
        "lifecycleStatus": "active",
        "statusChanged": False,
        "capabilityConcluded": False,
    }
    detail = goals.get_goal(goal_id, db_path=db_path)
    assert detail["lifecycleStatus"] == "active"
    assert [event["eventKind"] for event in detail["lifecycleEvents"]] == ["created"]
    assert [item["id"] for item in detail["capabilities"]] == [capability["id"]]
    # No evidence row and no sealed Objective magically appears.
    assert detail["strictModel"]["capabilityModel"] == "not_established"
    with closing(database.get_connection(db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM learning_observations").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM objective_versions").fetchone()[0] == 0


def test_task_details_can_be_edited_without_touching_status(db_path: Path) -> None:
    created = _create(db_path)
    _proposal, accepted = _accept(db_path, created["id"])
    task_id = accepted["revision"]["tasks"][0]["id"]

    edited = goals.update_plan_task(
        created["id"],
        task_id,
        db_path=db_path,
        title="听力精听",
        due_on="2026-03-02",
        estimated_minutes=45,
    )

    assert edited["task"]["title"] == "听力精听"
    assert edited["task"]["dueOn"] == "2026-03-02"
    assert edited["task"]["estimatedMinutes"] == 45
    assert edited["task"]["status"] == "todo"
    assert edited["status"] == "unchanged"


def test_plan_tasks_cannot_be_deleted(db_path: Path) -> None:
    created = _create(db_path)
    _proposal, accepted = _accept(db_path, created["id"])

    with closing(database.get_connection(db_path)) as conn:
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute(
                "DELETE FROM plan_tasks WHERE id = ?", (accepted["revision"]["tasks"][0]["id"],)
            )
        conn.rollback()


# ---------------------------------------------------------------------------
# Reads and migration behaviour
# ---------------------------------------------------------------------------


def test_list_goals_weights_every_goal_equally(db_path: Path) -> None:
    empty = _create(db_path, name="开放式目标", goal_kind="open_learning")
    _accept(db_path, _create(db_path, name="考试目标", goal_kind="exam")["id"])

    listed = goals.list_goals(db_path=db_path)

    assert listed["total"] == 2
    names = {goal["name"] for goal in listed["goals"]}
    assert names == {"开放式目标", "考试目标"}
    empty_summary = next(goal for goal in listed["goals"] if goal["id"] == empty["id"])
    assert empty_summary["planRevisionNo"] is None
    assert empty_summary["deadline"] is None

    active_only = goals.list_goals(db_path=db_path, lifecycle_status="archived")
    assert active_only == {"goals": [], "total": 0}


def test_reading_goal_data_never_migrates_or_creates_the_database(tmp_path: Path) -> None:
    missing = tmp_path / "absent.sqlite3"

    with pytest.raises(sqlite3.OperationalError):
        goals.list_goals(db_path=missing)
    assert not missing.exists()


def test_repeated_init_keeps_goal_data_and_a_single_ledger_row(db_path: Path) -> None:
    created = _create(db_path, deadline="2026-03-01")
    _accept(db_path, created["id"])

    database.init_database(db_path)
    database.init_database(db_path)

    with closing(database.get_connection(db_path)) as conn:
        versions = [
            row[0]
            for row in conn.execute(
                "SELECT version FROM schema_migrations ORDER BY version"
            ).fetchall()
        ]
        assert versions == list(migrations.baseline_and_steps())
        assert conn.execute("SELECT COUNT(*) FROM goal_intent_versions").fetchone()[0] == 1

    detail = goals.get_goal(created["id"], db_path=db_path)
    assert detail["intent"]["deadline"] == "2026-03-01"
    assert detail["plan"]["revisionNo"] == 1
