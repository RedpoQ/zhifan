"""Dispatch rules: five refusal branches, replay semantics, applied writes."""

from __future__ import annotations

import pytest

from app.services.agent.action_dispatcher import (
    ActionDispatcher,
    IdempotencyConflict,
    RevisionConflict,
    WriteCommand,
    WriteTarget,
)
from app.services.agent.authorization import AuthorizationError
from app.services.agent.run_service import (
    InvalidTransition,
    RunNotActive,
    RunService,
)
from app.services.agent.tool_catalog import (
    ToolCatalog,
    ToolContext,
    ToolGroup,
    ToolNotAllowed,
    ToolResult,
    ToolRisk,
    ToolSpec,
    build_default_catalog,
)
from tests.agent_support import CounterIds, MutableClock, default_profile

TOOL = "test.write"


def _catalog(calls: list[dict]) -> ToolCatalog:
    catalog = ToolCatalog()

    def handler(context: ToolContext, arguments: dict) -> ToolResult:
        calls.append(dict(arguments))
        return ToolResult(
            payload={"saved": True},
            resource_ids=("note-1",),
            revisions={"note-1": 4},
        )

    catalog.register(
        ToolSpec(
            name=TOOL,
            group=ToolGroup.NOTE,
            risk=ToolRisk.WRITE,
            description="test-only write",
            input_schema={"type": "object", "additionalProperties": True},
            handler=handler,
            requires_grant=True,
        )
    )
    return catalog


class Harness:
    def __init__(self, *, revision: int | None = 3, with_reader: bool = True) -> None:
        self.calls: list[dict] = []
        self.clock = MutableClock()
        self.store = __import__(
            "app.services.agent.memory_store", fromlist=["MemoryAgentStore"]
        ).MemoryAgentStore()
        self.catalog = _catalog(self.calls)
        self.runs = RunService(self.store, clock=self.clock, id_factory=CounterIds("run"))
        self.authorizations = __import__(
            "app.services.agent.authorization", fromlist=["AuthorizationService"]
        ).AuthorizationService(self.store, clock=self.clock)
        self.runs_revision = revision
        self.dispatcher = ActionDispatcher(
            store=self.store,
            runs=self.runs,
            authorizations=self.authorizations,
            catalog=self.catalog,
            context=ToolContext(db_path="unused.sqlite3"),
            clock=self.clock,
            id_factory=CounterIds("act"),
            revision_reader=(
                (lambda ctx, resource_id: self.runs_revision) if with_reader else None
            ),
        )
        self.run_id = self._running_run()

    def _running_run(self) -> str:
        from app.services.agent.fake_runtime import FakeRuntime

        runtime = FakeRuntime(mode="hang")
        record = self.runs.create_run(
            conversation_id="conv-1",
            user_input="写一个笔记",
            runtime_kind=runtime.kind,
            config=default_profile().snapshot(),
        )
        self.runs.start_run(record.id, adapter=runtime)
        return record.id

    def command(self, *, key: str = "key-1", payload: dict | None = None) -> WriteCommand:
        return WriteCommand(
            command_id="cmd-1",
            idempotency_key=key,
            payload={"title": "二分查找", "body": "正文"} if payload is None else payload,
            target=WriteTarget(resource_id="note-1", expected_revision=3),
        )

    def grant(self, command: WriteCommand) -> str:
        from app.services.agent.action_dispatcher import fingerprint_of

        grant = self.authorizations.issue(
            run_id=self.run_id,
            action_category=TOOL,
            scope={
                "runId": self.run_id,
                "tool": TOOL,
                "fingerprint": fingerprint_of(TOOL, command),
            },
        )
        return grant.ref


def _with_grant(harness: Harness, command: WriteCommand) -> WriteCommand:
    from dataclasses import replace

    return replace(command, authorization_ref=harness.grant(command))


# ---------------------------------------------------------------------------
# Branch 1: run must be active
# ---------------------------------------------------------------------------


def test_cancelled_run_refuses_writes() -> None:
    harness = Harness()
    command = _with_grant(harness, harness.command())
    harness.runs.cancel(harness.run_id, reason="user")

    with pytest.raises(RunNotActive) as excinfo:
        harness.dispatcher.dispatch(run_id=harness.run_id, tool_name=TOOL, command=command)

    assert excinfo.value.code == "RUN_CANCELLED"
    assert harness.calls == []


def test_interrupted_run_refuses_writes() -> None:
    harness = Harness()
    command = _with_grant(harness, harness.command())
    harness.runs.reconcile_after_restart()

    with pytest.raises(RunNotActive):
        harness.dispatcher.dispatch(run_id=harness.run_id, tool_name=TOOL, command=command)
    assert harness.calls == []


# ---------------------------------------------------------------------------
# Branch 2: the tool must be registered and available
# ---------------------------------------------------------------------------


def test_unavailable_write_tool_refuses_instead_of_pretending() -> None:
    harness = Harness()
    harness.catalog = build_default_catalog()
    harness.dispatcher = ActionDispatcher(
        store=harness.store,
        runs=harness.runs,
        authorizations=harness.authorizations,
        catalog=harness.catalog,
        context=ToolContext(db_path="unused.sqlite3"),
        clock=harness.clock,
    )
    command = harness.command()

    with pytest.raises(ToolNotAllowed) as excinfo:
        # ``note.link`` is the write tool this batch deliberately leaves off
        # (contracts §7.4: the body is the only writer of links).
        harness.dispatcher.dispatch(
            run_id=harness.run_id, tool_name="note.link", command=command
        )

    assert excinfo.value.code == "MODEL_CAPABILITY_UNSUPPORTED"
    assert excinfo.value.detail["reason"] == "dependency_not_ready"
    assert excinfo.value.detail["dependsOn"] == "W4-04"


def test_unknown_tool_is_refused() -> None:
    harness = Harness()
    with pytest.raises(ToolNotAllowed) as excinfo:
        harness.dispatcher.dispatch(
            run_id=harness.run_id, tool_name="shell.exec", command=harness.command()
        )
    assert excinfo.value.detail["reason"] == "tool_not_allowed"


# ---------------------------------------------------------------------------
# Branch 3: idempotency replay vs conflict
# ---------------------------------------------------------------------------


def test_same_key_and_input_replays_the_recorded_result() -> None:
    harness = Harness()
    command = _with_grant(harness, harness.command())

    first = harness.dispatcher.dispatch(
        run_id=harness.run_id, tool_name=TOOL, command=command
    )
    # A replay must not need a fresh grant and must not call the handler again.
    replay = harness.dispatcher.dispatch(
        run_id=harness.run_id, tool_name=TOOL, command=harness.command()
    )

    assert first.status == "applied"
    assert replay.status == "already_applied"
    assert replay.action_id == first.action_id
    assert replay.resource_ids == ("note-1",)
    assert replay.revisions == {"note-1": 4}
    assert len(harness.calls) == 1


def test_same_key_with_different_input_is_a_conflict() -> None:
    harness = Harness()
    command = _with_grant(harness, harness.command())
    harness.dispatcher.dispatch(run_id=harness.run_id, tool_name=TOOL, command=command)

    with pytest.raises(IdempotencyConflict) as excinfo:
        harness.dispatcher.dispatch(
            run_id=harness.run_id,
            tool_name=TOOL,
            command=harness.command(payload={"title": "别的", "body": "改了"}),
        )

    assert excinfo.value.code == "IDEMPOTENCY_CONFLICT"
    assert len(harness.calls) == 1


# ---------------------------------------------------------------------------
# Branch 4: authorization
# ---------------------------------------------------------------------------


def test_missing_grant_refuses_the_write() -> None:
    harness = Harness()
    with pytest.raises(AuthorizationError) as excinfo:
        harness.dispatcher.dispatch(
            run_id=harness.run_id, tool_name=TOOL, command=harness.command()
        )
    assert excinfo.value.detail["reason"] == "missing"
    assert harness.calls == []


def test_grant_for_another_command_refuses_the_write() -> None:
    harness = Harness()
    other = _with_grant(harness, harness.command(key="key-other"))
    # Same key binding but the payload differs, so the fingerprint no longer
    # matches the confirmed proposal.
    from dataclasses import replace

    forged = replace(
        harness.command(payload={"title": "偷换", "body": "内容"}),
        authorization_ref=other.authorization_ref,
    )

    with pytest.raises(AuthorizationError) as excinfo:
        harness.dispatcher.dispatch(
            run_id=harness.run_id, tool_name=TOOL, command=forged
        )
    assert excinfo.value.detail["reason"] == "scope_mismatch"
    assert harness.calls == []


def test_second_dispatch_needs_a_second_confirmation() -> None:
    harness = Harness()
    command = _with_grant(harness, harness.command())
    harness.dispatcher.dispatch(run_id=harness.run_id, tool_name=TOOL, command=command)

    with pytest.raises(AuthorizationError) as excinfo:
        harness.dispatcher.dispatch(
            run_id=harness.run_id,
            tool_name=TOOL,
            command=harness.command(key="key-2"),
        )
    assert excinfo.value.detail["reason"] == "missing"


# ---------------------------------------------------------------------------
# Branch 5: expected revision
# ---------------------------------------------------------------------------


def test_stale_expected_revision_is_refused() -> None:
    harness = Harness(revision=7)
    command = _with_grant(harness, harness.command())

    with pytest.raises(RevisionConflict) as excinfo:
        harness.dispatcher.dispatch(
            run_id=harness.run_id, tool_name=TOOL, command=command
        )

    assert excinfo.value.code == "REVISION_CONFLICT"
    assert excinfo.value.detail["currentRevision"] == 7
    assert harness.calls == []


def test_missing_revision_reader_is_refused_not_assumed() -> None:
    harness = Harness(with_reader=False)
    command = _with_grant(harness, harness.command())

    with pytest.raises(RevisionConflict) as excinfo:
        harness.dispatcher.dispatch(
            run_id=harness.run_id, tool_name=TOOL, command=command
        )
    assert excinfo.value.detail["reason"] == "revision_reader_missing"


# ---------------------------------------------------------------------------
# Proposal lifecycle
# ---------------------------------------------------------------------------


def test_proposal_confirm_grant_then_dispatch() -> None:
    harness = Harness()
    command = harness.command()

    proposal = harness.dispatcher.propose(
        run_id=harness.run_id, tool_name=TOOL, command=command
    )
    assert proposal.status == "proposed"

    confirmation = harness.dispatcher.confirm(proposal.id)
    assert confirmation["actionId"] == proposal.id
    assert confirmation["scope"]["fingerprint"] == proposal.fingerprint

    from dataclasses import replace

    applied = harness.dispatcher.dispatch(
        run_id=harness.run_id,
        tool_name=TOOL,
        command=replace(command, authorization_ref=str(confirmation["authorizationRef"])),
    )
    assert applied.status == "applied"
    # The proposal row is the action row: proposed -> confirmed -> applied, so
    # one command never leaves two competing records behind.
    stored = harness.dispatcher.get_action(proposal.id)
    assert applied.action_id == proposal.id
    assert stored.status == "applied"
    assert stored.resource_ids == ("note-1",)
    assert stored.revisions == {"note-1": 4}


def test_rejected_proposal_cannot_be_confirmed() -> None:
    harness = Harness()
    proposal = harness.dispatcher.propose(
        run_id=harness.run_id, tool_name=TOOL, command=harness.command()
    )

    rejected = harness.dispatcher.reject(proposal.id)
    assert rejected.status == "rejected"

    with pytest.raises(InvalidTransition):
        harness.dispatcher.confirm(proposal.id)


def test_confirm_is_refused_after_the_run_finishes() -> None:
    harness = Harness()
    proposal = harness.dispatcher.propose(
        run_id=harness.run_id, tool_name=TOOL, command=harness.command()
    )
    harness.runs.cancel(harness.run_id, reason="user")

    with pytest.raises(RunNotActive):
        harness.dispatcher.confirm(proposal.id)
