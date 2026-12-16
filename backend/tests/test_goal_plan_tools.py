"""V4 A16 goal tool wiring and the E4 proposal / revision / capability path.

The contract under test (``docs/architecture/DESKTOP_V1_CONTRACTS.md`` §9 and
issue #861):

* ``goal.create`` maps ``title``/``intent``/``targetDate``/``kind`` to the
  existing product-goal service and requires a confirmation grant;
* ``plan.propose`` persists only a proposal revision — nothing is accepted and
  no formal goal version, evidence or capability claim is produced;
* ``plan.apply`` accepts by proposal id, needs a grant, and repeats as the same
  accepted revision;
* the existing revision path supports rescheduling, pause and resume
  idempotently; finishing a task keeps the formal capability model untouched.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.goals import router as goals_router
from app.services import goal_intent_service, goal_progress_service
from app.services.agent.action_dispatcher import (
    IdempotencyConflict,
    WriteCommand,
    fingerprint_of,
)
from app.services.agent.authorization import AuthorizationError
from app.services.agent.fake_runtime import FakeRuntime
from app.services.agent.tools import (
    ToolContext,
    ToolNotAllowed,
    ToolRisk,
    build_default_catalog,
)
from app.storage import database
from tests.agent_support import default_profile, make_services

GOAL_CREATE = "goal.create"
PLAN_PROPOSE = "plan.propose"
PLAN_APPLY = "plan.apply"


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


@pytest.fixture()
def api(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[TestClient, Path]:
    data_dir = tmp_path / "data"
    path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    app = FastAPI()
    app.include_router(goals_router, prefix="/api")
    return TestClient(app), path


class Harness:
    """A running run with the real dispatcher over an isolated database."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.services, self.store, self.clock = make_services(db_path=db_path)
        runtime = FakeRuntime(mode="hang")
        record = self.services.runs.create_run(
            conversation_id="conv-goal-plan",
            user_input="帮我安排计划",
            runtime_kind=runtime.kind,
            config=default_profile().snapshot(),
            selected_tools=self.services.catalog.names(),
        )
        self.services.runs.start_run(record.id, adapter=runtime)
        self.run_id = record.id

    def command(
        self, *, key: str, command_id: str, payload: dict
    ) -> WriteCommand:
        return WriteCommand(
            command_id=command_id, idempotency_key=key, payload=payload
        )

    def granted(self, command: WriteCommand, *, tool: str) -> WriteCommand:
        grant = self.services.authorizations.issue(
            run_id=self.run_id,
            action_category=tool,
            scope={
                "runId": self.run_id,
                "tool": tool,
                "fingerprint": fingerprint_of(tool, command),
            },
        )
        return replace(command, authorization_ref=grant.ref)

    def dispatch(self, command: WriteCommand, *, tool: str):
        return self.services.dispatcher.dispatch(
            run_id=self.run_id, tool_name=tool, command=command
        )


def _goal_id(db_path: Path, **overrides) -> str:
    payload = {"name": "网络期中", "goal_kind": "exam"}
    payload.update(overrides)
    return str(goal_intent_service.create_goal(db_path=db_path, **payload)["id"])


def _goals(db_path: Path) -> list[dict]:
    with closing(database.get_connection(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute("SELECT * FROM goals")]


def _plan_revisions(db_path: Path) -> list[dict]:
    with closing(database.get_connection(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        return [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM plan_revisions ORDER BY created_at, id"
            )
        ]


def test_goal_create_is_a_confirmed_write_and_keeps_the_learner_words(
    db_path: Path,
) -> None:
    harness = Harness(db_path)
    command = harness.command(
        key="goal-key-1",
        command_id="call-1",
        payload={
            "title": "期末复习",
            "intent": "六周内独立完成网络期中题",
            "targetDate": "2026-12-31",
            "kind": "exam",
        },
    )

    with pytest.raises(AuthorizationError) as missing:
        harness.dispatch(command, tool=GOAL_CREATE)
    assert missing.value.code == "AUTHORIZATION_REQUIRED"
    assert _goals(db_path) == []

    granted = harness.granted(command, tool=GOAL_CREATE)
    applied = harness.dispatch(granted, tool=GOAL_CREATE)

    assert applied.status == "applied"
    assert len(applied.resource_ids) == 1
    goal_id = applied.resource_ids[0]
    assert dict(applied.revisions) == {goal_id: 1}

    detail = goal_intent_service.get_goal(goal_id, db_path=db_path)
    assert detail["intent"]["name"] == "期末复习"
    assert detail["intent"]["description"] == "六周内独立完成网络期中题"
    assert detail["intent"]["deadline"] == "2026-12-31"
    assert detail["intent"]["goalKind"] == "exam"
    assert detail["intent"]["versionNo"] == 1
    assert detail["lifecycleStatus"] == "active"
    assert detail["plan"] is None
    assert detail["strictModel"]["capabilityModel"] == "not_established"
    assert len(_goals(db_path)) == 1

    replay = harness.dispatch(granted, tool=GOAL_CREATE)
    assert replay.status == "already_applied"
    assert replay.resource_ids == applied.resource_ids
    assert dict(replay.revisions) == {goal_id: 1}
    assert len(_goals(db_path)) == 1


def test_goal_create_defaults_kind_and_refuses_a_blank_title(db_path: Path) -> None:
    harness = Harness(db_path)
    command = harness.command(
        key="goal-key-default",
        command_id="call-default",
        payload={"title": "自己写个小工具", "intent": "做一个查词工具"},
    )
    result = harness.dispatch(
        harness.granted(command, tool=GOAL_CREATE), tool=GOAL_CREATE
    )
    detail = goal_intent_service.get_goal(result.resource_ids[0], db_path=db_path)
    assert detail["intent"]["goalKind"] == "open_learning"
    assert detail["intent"]["deadline"] is None

    blank = harness.command(
        key="goal-key-blank",
        command_id="call-blank",
        payload={"title": "   ", "intent": "没有标题"},
    )
    with pytest.raises(ToolNotAllowed) as refusal:
        harness.dispatch(
            harness.granted(blank, tool=GOAL_CREATE), tool=GOAL_CREATE
        )
    assert refusal.value.detail["reason"] == "invalid_arguments"
    assert refusal.value.detail["field"] == "title"
    assert len(_goals(db_path)) == 1


def test_goal_tools_are_wired_with_their_declared_risk_and_transaction_mode() -> None:
    catalog = build_default_catalog()

    create = catalog.require(GOAL_CREATE)
    propose = catalog.require(PLAN_PROPOSE)
    apply = catalog.require(PLAN_APPLY)

    assert create.risk is ToolRisk.WRITE
    assert create.requires_grant is True
    assert create.joins_dispatch_transaction is False
    assert propose.risk is ToolRisk.PROPOSE
    assert propose.requires_grant is False
    assert propose.joins_dispatch_transaction is False
    assert apply.risk is ToolRisk.WRITE
    assert apply.requires_grant is True
    assert apply.joins_dispatch_transaction is False
    assert {create.name, propose.name, apply.name} == {
        GOAL_CREATE,
        PLAN_PROPOSE,
        PLAN_APPLY,
    }


def test_plan_propose_persists_only_a_proposal_and_replays_without_duplication(
    db_path: Path,
) -> None:
    goal_id = _goal_id(db_path)
    harness = Harness(db_path)
    command = harness.command(
        key="propose-key-1",
        command_id="call-propose-1",
        payload={
            "goalId": goal_id,
            "tasks": [
                {
                    "title": "听力摸底",
                    "dueOn": "2026-11-10",
                    "estimatedMinutes": 30,
                },
                {"title": "整理错题"},
            ],
        },
    )

    proposed = harness.dispatch(command, tool=PLAN_PROPOSE)

    assert proposed.status == "applied"
    assert len(proposed.resource_ids) == 1
    proposal_id = proposed.resource_ids[0]
    assert proposal_id.startswith("plan_revision_")
    assert dict(proposed.revisions) == {}

    detail = goal_intent_service.get_goal(goal_id, db_path=db_path)
    assert detail["plan"] is None
    assert [revision["status"] for revision in detail["planRevisions"]] == ["proposal"]
    assert detail["planRevisions"][0]["title"] == "网络期中"
    assert detail["strictModel"]["capabilityModel"] == "not_established"

    proposal_tasks = goal_intent_service.list_plan_tasks(
        proposal_id, db_path=db_path
    )["tasks"]
    assert proposal_tasks[0]["dueOn"] == "2026-11-10"
    assert proposal_tasks[0]["status"] == "todo"
    assert proposal_tasks[0]["estimatedMinutes"] == 30
    with pytest.raises(goal_intent_service.GoalError) as premature:
        goal_intent_service.update_plan_task(
            goal_id,
            proposal_tasks[0]["id"],
            db_path=db_path,
            status="done",
        )
    assert premature.value.code == "INVALID_PLAN_TRANSITION"

    replay = harness.dispatch(command, tool=PLAN_PROPOSE)
    assert replay.status == "already_applied"
    assert replay.resource_ids == (proposal_id,)
    assert dict(replay.revisions) == {}
    assert len(_plan_revisions(db_path)) == 1

    conflict_command = harness.command(
        key="propose-key-1",
        command_id="call-propose-1",
        payload={
            "goalId": goal_id,
            "tasks": [{"title": "换一个任务"}],
        },
    )
    with pytest.raises(IdempotencyConflict):
        harness.dispatch(conflict_command, tool=PLAN_PROPOSE)
    assert len(_plan_revisions(db_path)) == 1


def test_plan_apply_needs_a_grant_and_returns_the_same_revision_on_replay(
    db_path: Path,
) -> None:
    goal_id = _goal_id(db_path)
    harness = Harness(db_path)
    proposal = harness.dispatch(
        harness.command(
            key="propose-key-2",
            command_id="call-propose-2",
            payload={
                "goalId": goal_id,
                "title": "近期计划",
                "tasks": [{"title": "把计划读完并做一套题"}],
            },
        ),
        tool=PLAN_PROPOSE,
    )
    proposal_id = proposal.resource_ids[0]
    apply_command = harness.command(
        key="apply-key-1",
        command_id="call-apply-1",
        payload={"goalId": goal_id, "proposalId": proposal_id},
    )

    with pytest.raises(AuthorizationError) as missing:
        harness.dispatch(apply_command, tool=PLAN_APPLY)
    assert missing.value.code == "AUTHORIZATION_REQUIRED"
    assert goal_intent_service.get_goal(goal_id, db_path=db_path)["plan"] is None
    assert len(_plan_revisions(db_path)) == 1

    granted = harness.granted(apply_command, tool=PLAN_APPLY)
    applied = harness.dispatch(granted, tool=PLAN_APPLY)
    assert applied.status == "applied"
    assert len(applied.resource_ids) == 1
    revision_id = applied.resource_ids[0]
    assert revision_id != proposal_id
    assert dict(applied.revisions) == {goal_id: 1}

    detail = goal_intent_service.get_goal(goal_id, db_path=db_path)
    assert detail["plan"]["id"] == revision_id
    assert detail["plan"]["revisionNo"] == 1
    assert detail["plan"]["proposalRevisionId"] == proposal_id
    assert detail["plan"]["tasks"][0]["status"] == "todo"
    assert detail["strictModel"]["capabilityModel"] == "not_established"
    assert len(_plan_revisions(db_path)) == 2

    replay = harness.dispatch(granted, tool=PLAN_APPLY)
    assert replay.status == "already_applied"
    assert replay.resource_ids == (revision_id,)
    assert dict(replay.revisions) == {goal_id: 1}
    assert len(_plan_revisions(db_path)) == 2

    # Calling the tool again for the same proposal replays the domain answer as
    # the same accepted revision; no second revision is created.
    tool = build_default_catalog().require(PLAN_APPLY)
    assert tool.handler is not None
    repeated = tool.handler(
        ToolContext(db_path=db_path),
        {"goalId": goal_id, "proposalId": proposal_id},
    )
    assert repeated.payload["status"] == goal_intent_service.ALREADY_APPLIED
    assert repeated.resource_ids == (revision_id,)
    assert dict(repeated.revisions) == {goal_id: 1}
    assert len(_plan_revisions(db_path)) == 2


def test_e4_proposal_reschedule_pause_resume_and_formal_capability_state(
    api: tuple[TestClient, Path],
) -> None:
    client, db_path = api
    created = client.post(
        "/api/goals",
        json={
            "name": "网络期中",
            "goalKind": "exam",
            "deadline": "2026-12-20",
        },
    )
    assert created.status_code == 200, created.text
    goal_id = created.json()["id"]
    capability = client.post(
        f"/api/goals/{goal_id}/capabilities", json={"name": "TCP 状态机"}
    )
    assert capability.status_code == 200, capability.text

    proposed = client.post(
        f"/api/goals/{goal_id}/plans",
        json={
            "title": "六周计划",
            "tasks": [
                {
                    "title": "读第一章",
                    "dueOn": "2026-12-01",
                    "capabilityId": capability.json()["id"],
                },
                {"title": "做一套真题"},
            ],
        },
    )
    assert proposed.status_code == 200, proposed.text
    proposal = proposed.json()["proposal"]
    assert proposal["status"] == "proposal"
    assert proposed.json()["goal"]["plan"] is None
    proposal_task = proposal["tasks"][0]

    premature = client.post(
        f"/api/goals/{goal_id}/plan-tasks/{proposal_task['id']}",
        json={"status": "done"},
    )
    assert premature.status_code == 422
    assert premature.json()["detail"]["code"] == "INVALID_PLAN_TRANSITION"

    accepted = client.post(
        f"/api/goals/{goal_id}/plans/{proposal['id']}/accept"
    )
    assert accepted.status_code == 200, accepted.text
    revision = accepted.json()["revision"]
    assert revision["revisionNo"] == 1
    task_id = revision["tasks"][0]["id"]
    replay = client.post(f"/api/goals/{goal_id}/plans/{proposal['id']}/accept")
    assert replay.status_code == 200
    assert replay.json()["status"] == "already_applied"
    assert replay.json()["revision"]["id"] == revision["id"]
    detail = client.get(f"/api/goals/{goal_id}").json()
    assert len(detail["planRevisions"]) == 2

    rescheduled = client.post(
        f"/api/goals/{goal_id}/plan-tasks/{task_id}",
        json={"dueOn": "2026-12-05"},
    )
    repeated = client.post(
        f"/api/goals/{goal_id}/plan-tasks/{task_id}",
        json={"dueOn": "2026-12-05"},
    )
    assert rescheduled.status_code == 200, rescheduled.text
    assert rescheduled.json()["task"]["dueOn"] == "2026-12-05"
    assert rescheduled.json()["task"]["status"] == "todo"
    assert repeated.json()["task"]["dueOn"] == "2026-12-05"
    assert len(client.get(f"/api/goals/{goal_id}").json()["planRevisions"]) == 2
    goal_date = client.post(
        f"/api/goals/{goal_id}/intent", json={"deadline": "2026-12-25"}
    )
    goal_date_replay = client.post(
        f"/api/goals/{goal_id}/intent", json={"deadline": "2026-12-25"}
    )
    assert goal_date.json()["status"] == "applied"
    assert goal_date_replay.json()["status"] == "unchanged"
    assert len(goal_date_replay.json()["goal"]["intentVersions"]) == 2

    paused = client.post(
        f"/api/goals/{goal_id}/lifecycle",
        json={"status": "paused", "note": "出差"},
    )
    paused_replay = client.post(
        f"/api/goals/{goal_id}/lifecycle",
        json={"status": "paused", "note": "出差"},
    )
    assert paused.status_code == 200, paused.text
    assert paused.json()["status"] == "applied"
    assert paused.json()["goal"]["lifecycleStatus"] == "paused"
    assert paused_replay.json()["status"] == "unchanged"
    assert [
        event["eventKind"] for event in paused_replay.json()["goal"]["lifecycleEvents"]
    ] == ["created", "paused"]

    resumed = client.post(
        f"/api/goals/{goal_id}/lifecycle", json={"status": "active"}
    )
    resumed_replay = client.post(
        f"/api/goals/{goal_id}/lifecycle", json={"status": "active"}
    )
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["status"] == "applied"
    assert resumed.json()["goal"]["lifecycleStatus"] == "active"
    assert resumed_replay.json()["status"] == "unchanged"
    assert [
        event["eventKind"] for event in resumed_replay.json()["goal"]["lifecycleEvents"]
    ] == ["created", "paused", "resumed"]

    done = client.post(
        f"/api/goals/{goal_id}/plan-tasks/{task_id}",
        json={"status": "done"},
    )
    assert done.status_code == 200, done.text
    assert done.json()["task"]["status"] == "done"
    assert done.json()["task"]["completedAt"] is not None
    assert done.json()["goal"] == {
        "id": goal_id,
        "lifecycleStatus": "active",
        "statusChanged": False,
        "capabilityConcluded": False,
    }

    detail = client.get(f"/api/goals/{goal_id}").json()
    assert detail["lifecycleStatus"] == "active"
    assert detail["plan"]["revisionNo"] == 1
    assert detail["strictModel"] == {
        "goalVersionCount": 0,
        "capabilityModel": "not_established",
        "intentBinding": "not_bound",
    }
    progress = client.get(f"/api/goals/{goal_id}/progress").json()
    assert progress["combinedPercentage"] is None
    assert progress["progress"]["taskCompletion"]["byStatus"]["done"] == 1
    assert progress["progress"]["evidenceConclusion"]["status"] == "not_established"
    assert progress["progress"]["evidenceConclusion"]["combinedPercentage"] is None

    with closing(database.get_connection(db_path)) as conn:
        for table in (
            "goal_versions",
            "objective_versions",
            "answer_attempts",
            "learning_observations",
            "weakness_items",
        ):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
    assert goal_progress_service.read_goal_progress(
        goal_id, db_path=db_path
    )["progress"]["evidenceConclusion"]["status"] == "not_established"
