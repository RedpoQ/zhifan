"""Dispatch rules: six refusal branches, replay semantics, applied writes.

The sixth refusal branch is the one the dispatcher cannot decide: the handler
raises after the domain service has been entered. What the dispatcher still
owns is the bookkeeping around it - no applied row, the grant already spent -
and that is what a retry meets.
"""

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
from app.services.agent.runtime_adapter import RunState
from app.services.agent.tools import (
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


FAILURE_MESSAGE = "the domain service failed halfway"


def _catalog(calls: list[dict], failure: list[str]) -> ToolCatalog:
    catalog = ToolCatalog()

    def handler(context: ToolContext, arguments: dict) -> ToolResult:
        calls.append(dict(arguments))
        if failure:
            # The domain service the handler wraps blew up after being entered.
            # Whether anything was written is the domain's business, not the
            # dispatcher's, so the exception travels untouched.
            raise RuntimeError(failure[0])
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
    """A running run plus the real dispatcher over an in-memory store.

    ``make_handler_fail()`` turns the registered handler into one that raises
    after it has been called; ``make_handler_succeed()`` restores it, so a retry
    can be observed on the same harness.
    """

    def __init__(
        self,
        *,
        revision: int | None = 3,
        with_reader: bool = True,
        catalog: ToolCatalog | None = None,
        selected_tools: tuple[str, ...] | None = None,
    ) -> None:
        self.calls: list[dict] = []
        self.failure: list[str] = []
        self.clock = MutableClock()
        self.store = __import__(
            "app.services.agent.memory_store", fromlist=["MemoryAgentStore"]
        ).MemoryAgentStore()
        self.catalog = catalog or _catalog(self.calls, self.failure)
        self.selected_tools = selected_tools if selected_tools is not None else (TOOL,)
        self.runs = RunService(
            self.store,
            clock=self.clock,
            id_factory=CounterIds("run"),
            tool_catalog=self.catalog,
        )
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
            selected_tools=self.selected_tools,
        )
        self.runs.start_run(record.id, adapter=runtime)
        return record.id

    def make_handler_fail(self, message: str = FAILURE_MESSAGE) -> None:
        self.failure.clear()
        self.failure.append(message)

    def make_handler_succeed(self) -> None:
        self.failure.clear()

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

    with pytest.raises(RunNotActive) as excinfo:
        harness.dispatcher.dispatch(run_id=harness.run_id, tool_name=TOOL, command=command)
    assert harness.calls == []
    # A run stopped by an application restart was not cancelled by the user.
    assert excinfo.value.code == "RUN_INTERRUPTED"
    assert excinfo.value.detail["state"] == "interrupted"


# ---------------------------------------------------------------------------
# Branch 2: the tool must be registered and available
# ---------------------------------------------------------------------------


def test_unavailable_write_tool_refuses_instead_of_pretending() -> None:
    harness = Harness(
        catalog=build_default_catalog(), selected_tools=("note.link",)
    )
    command = harness.command()

    with pytest.raises(ToolNotAllowed) as excinfo:
        harness.dispatcher.dispatch(
            run_id=harness.run_id, tool_name="note.link", command=command
        )

    assert excinfo.value.code == "tool_not_allowed"
    assert excinfo.value.detail["reason"] == "dependency_not_ready"
    assert excinfo.value.detail["dependsOn"] == "W4-04"


def test_unknown_tool_is_refused() -> None:
    harness = Harness()
    with pytest.raises(ToolNotAllowed) as excinfo:
        harness.dispatcher.dispatch(
            run_id=harness.run_id, tool_name="shell.exec", command=harness.command()
        )
    assert excinfo.value.code == "tool_not_allowed"
    assert excinfo.value.detail["reason"] == "unknown_tool"
    assert excinfo.value.code != excinfo.value.detail["reason"]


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


def test_stale_revision_does_not_spend_the_grant() -> None:
    """The pure-read revision check runs before the one-shot grant is spent.

    A refused write did not happen, so the user's confirmation must survive it:
    once the target catches up the same grant applies the same command.
    """

    harness = Harness(revision=7)
    command = _with_grant(harness, harness.command())

    with pytest.raises(RevisionConflict) as excinfo:
        harness.dispatcher.dispatch(
            run_id=harness.run_id, tool_name=TOOL, command=command
        )
    assert excinfo.value.detail["reason"] == "stale"
    assert harness.calls == []

    # The target caught up: the confirmation the user already gave still applies.
    harness.runs_revision = 3
    applied = harness.dispatcher.dispatch(
        run_id=harness.run_id, tool_name=TOOL, command=command
    )
    assert applied.status == "applied"
    assert harness.calls == [{"title": "二分查找", "body": "正文"}]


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


# ---------------------------------------------------------------------------
# Step 6: the handler itself fails
# ---------------------------------------------------------------------------
#
# The five branches above are refusals the dispatcher decides itself, before a
# domain service is entered. A handler that raises is the one path it cannot
# decide: the domain service has already been called, and whether anything was
# written is the domain's business.
#
# What it does still own is the bookkeeping, and these three tests pin it in the
# order a retry meets it:
#
# * no ``applied`` row is written, but also nothing is rolled back;
# * the one-shot grant was consumed in step 4, before the call in step 6, so the
#   same grant cannot be spent again;
# * once a grant is spent the user has no way to authorise the same command
#   again - `confirm` only accepts a ``proposed`` row - so the run is stuck
#   unless the control layer mints a grant, and when it does the write applies
#   exactly once on the row that is already there.


def test_a_failing_handler_records_nothing() -> None:
    harness = Harness()
    harness.make_handler_fail()
    command = _with_grant(harness, harness.command())

    with pytest.raises(RuntimeError, match="failed halfway"):
        harness.dispatcher.dispatch(
            run_id=harness.run_id, tool_name=TOOL, command=command
        )

    assert len(harness.calls) == 1
    # Nothing claims the write happened, so a retry of the same key is not a
    # replay of a result that does not exist.
    assert harness.store.find_action(
        run_id=harness.run_id, idempotency_key="key-1"
    ) is None
    # The run is left exactly as it was: the dispatcher does not write run
    # state, and the failure is not announced as an event either. Visible
    # consequence: a failed dispatch is invisible to anything watching the
    # event stream - only the caller sees the exception.
    assert harness.runs.get_run(harness.run_id).state == RunState.RUNNING
    assert list(harness.store.events_for(harness.run_id)) == []


def test_a_retry_with_the_spent_grant_is_refused() -> None:
    harness = Harness()
    harness.make_handler_fail()
    command = _with_grant(harness, harness.command())

    with pytest.raises(RuntimeError, match="failed halfway"):
        harness.dispatcher.dispatch(
            run_id=harness.run_id, tool_name=TOOL, command=command
        )

    harness.make_handler_succeed()
    with pytest.raises(AuthorizationError) as excinfo:
        harness.dispatcher.dispatch(
            run_id=harness.run_id, tool_name=TOOL, command=command
        )

    # Step 4 consumed the grant before step 6 called the handler, so a failure
    # does not give it back. The handler is not entered a second time.
    assert excinfo.value.detail["reason"] == "consumed"
    assert len(harness.calls) == 1


def test_a_confirmed_action_that_failed_cannot_be_reconfirmed() -> None:
    """The recovery path is not ``confirm`` again; there is no user-facing one.

    `confirm` only accepts a ``proposed`` row, and a failed dispatch leaves the
    row ``confirmed`` without rolling it back. Re-proposing the same command
    resolves to that same row (the key is the action identity) and records no
    second proposal. So the only way to retry is a grant minted outside the
    confirmation flow, and that retry reuses the confirmed row and applies the
    write exactly once.

    This pins existing behaviour, not a fix: if a recovery flow is added, this
    test must fail and be rewritten deliberately.
    """

    from dataclasses import replace

    harness = Harness()
    harness.make_handler_fail()
    command = harness.command()
    proposal = harness.dispatcher.propose(
        run_id=harness.run_id, tool_name=TOOL, command=command
    )
    confirmation = harness.dispatcher.confirm(proposal.id)
    confirmed = replace(command, authorization_ref=str(confirmation["authorizationRef"]))

    with pytest.raises(RuntimeError, match="failed halfway"):
        harness.dispatcher.dispatch(
            run_id=harness.run_id, tool_name=TOOL, command=confirmed
        )

    # Not rolled back, not applied: the row keeps saying "the user agreed".
    stored = harness.dispatcher.get_action(proposal.id)
    assert stored.status == "confirmed"
    assert stored.resource_ids == ()
    assert stored.revisions == {}

    with pytest.raises(InvalidTransition) as excinfo:
        harness.dispatcher.confirm(proposal.id)
    assert excinfo.value.code == "STALE_CONTEXT"
    assert excinfo.value.detail["reason"] == "not_proposed"

    replayed = harness.dispatcher.propose(
        run_id=harness.run_id, tool_name=TOOL, command=command
    )
    assert replayed.id == proposal.id
    assert replayed.status == "confirmed"
    # No second card was announced for the same key.
    proposals = [
        event
        for event in harness.store.events_for(harness.run_id)
        if str(event.type) == "tool_proposed"
    ]
    assert len(proposals) == 1

    with pytest.raises(IdempotencyConflict):
        harness.dispatcher.propose(
            run_id=harness.run_id,
            tool_name=TOOL,
            command=replace(command, payload={"title": "另一份内容"}),
        )

    # A grant from the control layer - not from `confirm` - is the only retry
    # path, and it applies once on the existing row.
    harness.make_handler_succeed()
    retry = replace(command, authorization_ref=harness.grant(command))
    result = harness.dispatcher.dispatch(
        run_id=harness.run_id, tool_name=TOOL, command=retry
    )

    assert result.status == "applied"
    assert result.action_id == proposal.id
    assert result.revisions == {"note-1": 4}
    assert len(harness.calls) == 2
    assert harness.dispatcher.get_action(proposal.id).status == "applied"


# ---------------------------------------------------------------------------
# Step 7 has two shapes: only a tool that declares it can join the dispatch
# transaction runs inside one. Everything else keeps its own connection, because
# a SQLite write transaction held while the handler opens its own connection
# makes that handler wait on the lock this thread holds ("database is locked"
# after the busy timeout). These two tests pin that boundary against the real
# SQLite store, which is where the difference is observable.
# ---------------------------------------------------------------------------


def _sqlite_harness(db_path, catalog: ToolCatalog, *, selected: tuple[str, ...]):
    """A running run plus the real dispatcher over the durable store."""

    from app.services.agent.conversation_service import ConversationService
    from app.services.agent.fake_runtime import FakeRuntime
    from app.services.agent_store_sqlite import build_store
    from app.storage import init_database
    from tests.agent_support import make_services

    init_database(db_path)
    store = build_store(db_path)
    ConversationService(store).create(conversation_id="conv-sqlite", title="笔记")
    services, resolved_store, clock = make_services(
        store=store, db_path=db_path, catalog=catalog
    )
    runtime = FakeRuntime(mode="hang")
    record = services.runs.create_run(
        conversation_id="conv-sqlite",
        user_input="写一条笔记",
        runtime_kind=runtime.kind,
        config=default_profile().snapshot(),
        selected_tools=selected,
    )
    services.runs.start_run(record.id, adapter=runtime)
    return services, resolved_store, clock, record.id


@pytest.mark.parametrize("second_decision", ["confirm", "reject"])
def test_only_one_concurrent_decision_commits_to_the_sqlite_store(tmp_path, second_decision):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from app.storage.database import readonly_connection

    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    services, store, _, run_id = _sqlite_harness(
        db_path, build_default_catalog(), selected=("note.create",)
    )
    proposal = services.dispatcher.propose(
        run_id=run_id,
        tool_name="note.create",
        command=WriteCommand(command_id="call", idempotency_key="key", payload={}),
    )
    gate = Barrier(2)

    def decide(decision):
        gate.wait(timeout=5)
        try:
            getattr(services.dispatcher, decision)(
                proposal.id, run_id=run_id, conversation_id="conv-sqlite",
            )
        except InvalidTransition:
            return None
        return decision

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(decide, "confirm")
        second = pool.submit(decide, second_decision)
        winners = [decision for decision in (first.result(), second.result()) if decision]

    assert len(winners) == 1
    record = store.get_action(proposal.id)
    assert record is not None
    assert record.status == {"confirm": "confirmed", "reject": "rejected"}[winners[0]]
    with readonly_connection(db_path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM agent_authorizations WHERE run_id = ?", (run_id,)
        ).fetchone()[0] == (1 if winners[0] == "confirm" else 0)


def _granted(services, run_id: str, tool: str, command: WriteCommand) -> WriteCommand:
    from dataclasses import replace

    from app.services.agent.action_dispatcher import fingerprint_of

    grant = services.authorizations.issue(
        run_id=run_id,
        action_category=tool,
        scope={
            "runId": run_id,
            "tool": tool,
            "fingerprint": fingerprint_of(tool, command),
        },
    )
    return replace(command, authorization_ref=grant.ref)


def test_a_handler_that_opens_its_own_connection_is_not_run_under_the_write_lock(
    tmp_path,
) -> None:
    """``note.create`` must keep its own transaction, even when dispatched.

    The handler calls ``note_service.create_note``, which opens its own writable
    connection. If the dispatch held ``BEGIN IMMEDIATE`` across that call, the
    handler would block on the lock the dispatching thread is holding and fail
    with ``database is locked`` after the busy timeout. The atomic shape is
    therefore opt-in per tool, and this is the regression that keeps it opt-in.
    """

    from pathlib import Path

    from app.services import note_service
    from app.services.agent.tools import build_default_catalog

    db_path = Path(tmp_path) / "data" / "index" / "zhifan.sqlite3"
    services, store, _, run_id = _sqlite_harness(
        db_path, build_default_catalog(), selected=("note.create",)
    )
    command = WriteCommand(
        command_id="cmd-note",
        idempotency_key=f"{run_id}:call_1",
        payload={"title": "二分查找", "body": "先画出 left / right 指针。"},
    )

    result = services.dispatcher.dispatch(
        run_id=run_id,
        tool_name="note.create",
        command=_granted(services, run_id, "note.create", command),
    )

    assert result.status == "applied", "the write must not deadlock on its own lock"
    note_id = result.resource_ids[0]
    assert note_service.get_note(note_id, db_path=db_path)["title"] == "二分查找"
    receipt = store.find_action(run_id=run_id, idempotency_key=command.idempotency_key)
    assert receipt is not None and receipt.status == "applied"
    assert receipt.resource_ids == (note_id,)


@pytest.mark.parametrize("joins", [True, False])
def test_the_dispatch_connection_is_handed_only_to_a_declaring_tool(
    tmp_path, joins: bool
) -> None:
    """The declared capability decides the shape, nothing about the tool's name.

    A ``True`` tool receives the open transaction (so its row can commit with
    its receipt); the default ``False`` receives ``None`` and finds no lock held
    around it.
    """

    from pathlib import Path

    seen: dict[str, object] = {}

    def handler(context: ToolContext, arguments: dict) -> ToolResult:
        seen["connection"] = context.connection
        return ToolResult(resource_ids=("res-1",), revisions={"res-1": 1})

    catalog = ToolCatalog()
    catalog.register(
        ToolSpec(
            name="test.spy",
            group=ToolGroup.NOTE,
            risk=ToolRisk.WRITE,
            description="test-only write",
            input_schema={"type": "object", "additionalProperties": True},
            handler=handler,
            requires_grant=False,
            joins_dispatch_transaction=joins,
        )
    )
    db_path = Path(tmp_path) / "data" / "index" / "zhifan.sqlite3"
    services, _, _, run_id = _sqlite_harness(db_path, catalog, selected=("test.spy",))
    command = WriteCommand(command_id="cmd-1", idempotency_key="key-1")

    result = services.dispatcher.dispatch(
        run_id=run_id,
        tool_name="test.spy",
        # Every WRITE tool except ``artifact.create`` takes the guarded default
        # and needs a grant; this test is only about which connection it sees.
        command=_granted(services, run_id, "test.spy", command),
    )

    assert result.status == "applied"
    assert (seen["connection"] is not None) is joins
