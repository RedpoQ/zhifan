"""Per-run tool policy snapshots fail closed and remain frozen."""

from __future__ import annotations

from dataclasses import FrozenInstanceError, replace

import pytest

from app.services.agent.action_dispatcher import ActionDispatcher, WriteCommand
from app.services.agent.authorization import AuthorizationError, AuthorizationService
from app.services.agent.fake_runtime import FakeRuntime
from app.services.agent.learning_context import MaterialContext
from app.services.agent.memory_store import MemoryAgentStore
from app.services.agent.policy_snapshot import (
    THREAD_PRACTICE_TOOL,
    UNIT_READ_TOOL,
    ToolPolicyReason,
    create_tool_policy_snapshot,
)
from app.services.agent.run_service import RunNotActive, RunService
from app.services.agent.tools import (
    ToolCatalog,
    ToolContext,
    ToolGroup,
    ToolNotAllowed,
    ToolResult,
    ToolRisk,
    ToolSpec,
)
from tests.agent_support import CounterIds, MutableClock, default_profile


def _spec(name: str, handler) -> ToolSpec:
    return ToolSpec(
        name=name,
        group=ToolGroup.NOTE,
        risk=ToolRisk.WRITE,
        description="test tool",
        input_schema={"type": "object"},
        handler=handler,
        requires_grant=True,
    )


class Harness:
    def __init__(
        self,
        *,
        with_policy_catalog: bool = True,
        selected_tools: tuple[str, ...] = ("test.write",),
    ) -> None:
        self.calls = 0
        self.clock = MutableClock()

        def handler(context: ToolContext, arguments: dict) -> ToolResult:
            self.calls += 1
            return ToolResult(payload={"ok": True})

        self.handler = handler
        self.catalog = ToolCatalog(
            [
                _spec("test.write", handler),
                replace(
                    _spec("test.other", handler),
                    risk=ToolRisk.READ,
                    requires_grant=False,
                ),
            ]
        )
        self.store = MemoryAgentStore()
        self.runs = RunService(
            self.store,
            clock=self.clock,
            id_factory=CounterIds("run"),
            tool_catalog=self.catalog if with_policy_catalog else None,
        )
        self.authorizations = AuthorizationService(self.store, clock=self.clock)
        self.dispatcher = ActionDispatcher(
            store=self.store,
            runs=self.runs,
            authorizations=self.authorizations,
            catalog=self.catalog,
            context=ToolContext(db_path="unused.sqlite3"),
            clock=self.clock,
            id_factory=CounterIds("act"),
        )
        runtime = FakeRuntime(mode="hang")
        record = self.runs.create_run(
            conversation_id="conv-policy",
            user_input="test",
            runtime_kind=runtime.kind,
            config=default_profile().snapshot(),
            selected_tools=selected_tools,
        )
        self.run_id = record.id
        self.runtime = runtime
        self.runs.start_run(record.id, adapter=runtime)

    def dispatch(self, tool_name: str = "test.write"):
        return self.dispatcher.dispatch(
            run_id=self.run_id,
            tool_name=tool_name,
            command=WriteCommand(
                command_id="cmd-1",
                idempotency_key="key-1",
                payload={"value": 1},
            ),
        )


def test_dsh_policy_is_scoped_and_round_trips_without_widening() -> None:
    material = MaterialContext(
        document_id="doc-a", learning_unit_id="unit-a", content_revision_id="rev-a",
        document_title="Document A", unit_title="Unit A", excerpt="excerpt",
        char_count=7, truncated=False, unit_status="RESOLVED", fingerprint="fp",
    )
    catalog = ToolCatalog([
        replace(_spec("test.write", lambda *_: ToolResult()), name=UNIT_READ_TOOL,
               risk=ToolRisk.READ, requires_grant=False),
        replace(_spec("test.other", lambda *_: ToolResult()), risk=ToolRisk.READ,
               requires_grant=False),
        _spec("test.write", lambda *_: ToolResult()),
    ])
    snapshot = create_tool_policy_snapshot(
        catalog,
        selected_tools=catalog.names(),
        source="test",
        runtime_kind="dsh",
        authorized_material=material,
    )
    restored = type(snapshot).from_wire(snapshot.to_wire())

    assert snapshot.allowed_tools == frozenset({UNIT_READ_TOOL})
    assert snapshot.decision_for("test.other").reason is ToolPolicyReason.OUTSIDE_READ_SCOPE
    assert snapshot.decision_for("test.write").reason is ToolPolicyReason.NOT_SELECTED
    assert restored.allowed_tools == snapshot.allowed_tools
    assert restored.authorized_material == material
    assert restored.decision_for(
        UNIT_READ_TOOL, arguments={"documentId": "doc-b", "unitId": "unit-b"},
    ).reason is ToolPolicyReason.OUTSIDE_READ_SCOPE


def test_thread_practice_scope_round_trips_and_rejects_model_supplied_identity() -> None:
    catalog = ToolCatalog([
        replace(
            _spec(THREAD_PRACTICE_TOOL, lambda *_: ToolResult()),
            risk=ToolRisk.READ,
            requires_grant=False,
        ),
    ])
    snapshot = create_tool_policy_snapshot(
        catalog,
        selected_tools=(THREAD_PRACTICE_TOOL,),
        source="test",
        runtime_kind="dsh",
        authorized_thread_id=" thread-a ",
        authorized_thread_revision=3,
    )
    restored = type(snapshot).from_wire(snapshot.to_wire())

    assert snapshot.allowed_tools == frozenset({THREAD_PRACTICE_TOOL})
    assert restored.authorized_thread_id == "thread-a"
    assert restored.authorized_thread_revision == 3
    assert restored.decision_for(THREAD_PRACTICE_TOOL, arguments={}).allowed is True
    assert restored.decision_for(
        THREAD_PRACTICE_TOOL, arguments={"threadId": "thread-b"},
    ).reason is ToolPolicyReason.OUTSIDE_READ_SCOPE

    unscoped = create_tool_policy_snapshot(
        catalog,
        selected_tools=(THREAD_PRACTICE_TOOL,),
        source="test",
        runtime_kind="dsh",
    )
    assert unscoped.allowed_tools == frozenset()
    assert unscoped.decision_for(THREAD_PRACTICE_TOOL).reason is ToolPolicyReason.OUTSIDE_READ_SCOPE


def test_snapshot_records_allowed_rejected_and_unknown_tools() -> None:
    catalog = ToolCatalog(
        [
            _spec("selected", lambda *_: ToolResult()),
            _spec("unselected", lambda *_: ToolResult()),
            replace(
                _spec("unavailable", lambda *_: ToolResult()),
                unavailable_reason="not ready",
            ),
        ]
    )

    snapshot = create_tool_policy_snapshot(
        catalog, selected_tools=("selected", "missing"), source="test"
    )

    assert snapshot.allowed_tools == frozenset({"selected"})
    assert snapshot.decision_for("selected").reason is ToolPolicyReason.ALLOWED
    assert snapshot.decision_for("unselected").reason is ToolPolicyReason.NOT_SELECTED
    assert snapshot.decision_for("unavailable").reason is ToolPolicyReason.UNAVAILABLE
    assert snapshot.decision_for("missing").reason is ToolPolicyReason.UNKNOWN_TOOL
    with pytest.raises(FrozenInstanceError):
        snapshot.source = "changed"  # type: ignore[misc]


def test_run_policy_defaults_to_all_available_tools_when_selection_is_omitted() -> None:
    harness = Harness()
    runtime = FakeRuntime(mode="hang")
    record = harness.runs.create_run(
        conversation_id="conv-policy-default",
        user_input="test",
        runtime_kind=runtime.kind,
        config=default_profile().snapshot(),
    )
    policy = harness.runs.tool_policy_for(record.id)

    assert policy is not None
    assert policy.allowed_tools == frozenset({"test.write", "test.other"})
    assert record.config["toolPolicy"] == {
        "source": "run_creation",
        "decisions": [
            {
                "tool": "test.other",
                "allowed": True,
                "reason": "allowed",
                "depends_on": None,
            },
            {
                "tool": "test.write",
                "allowed": True,
                "reason": "allowed",
                "depends_on": None,
            },
        ],
    }


def test_policy_is_in_config_before_the_single_exclusive_insert() -> None:
    class CapturingStore(MemoryAgentStore):
        inserted_config: dict[str, object] | None = None
        exclusive_insert_calls = 0

        def insert_run_exclusive(self, record, **kwargs):
            self.exclusive_insert_calls += 1
            self.inserted_config = dict(record.config)
            return super().insert_run_exclusive(record, **kwargs)

    catalog = ToolCatalog([_spec("test.write", lambda *_: ToolResult())])
    store = CapturingStore()
    runs = RunService(
        store,
        clock=MutableClock(),
        id_factory=CounterIds("captured"),
        tool_catalog=catalog,
    )

    record = runs.create_run(
        conversation_id="conv-captured",
        user_input="test",
        runtime_kind="fake",
        config=default_profile().snapshot(),
        selected_tools=("test.write",),
    )

    assert store.exclusive_insert_calls == 1
    assert store.inserted_config is not None
    assert store.inserted_config["toolPolicy"] == record.config["toolPolicy"]


def test_dispatch_without_snapshot_is_refused_before_handler() -> None:
    harness = Harness(with_policy_catalog=False)

    with pytest.raises(ToolNotAllowed) as excinfo:
        harness.dispatch()

    assert excinfo.value.code == "tool_not_allowed"
    assert excinfo.value.detail["reason"] == ToolPolicyReason.MISSING_SNAPSHOT.value
    assert harness.calls == 0


def test_policy_change_after_run_creation_does_not_change_that_run() -> None:
    selection = {"test.write"}
    harness = Harness(selected_tools=tuple(selection))
    run_a_policy = harness.runs.tool_policy_for(harness.run_id)
    assert run_a_policy is not None
    assert run_a_policy.allowed_tools == frozenset(selection)

    selection.clear()
    second = harness.runs.create_run(
        conversation_id="conv-policy-b",
        user_input="test after policy change",
        runtime_kind="fake",
        config=default_profile().snapshot(),
        selected_tools=tuple(selection),
    )
    run_b_policy = harness.runs.tool_policy_for(second.id)
    assert run_b_policy is not None
    assert run_b_policy.allowed_tools == frozenset()
    assert run_a_policy.allowed_tools - run_b_policy.allowed_tools == frozenset(
        {"test.write"}
    )

    proposal = harness.dispatcher.propose(
        run_id=harness.run_id,
        tool_name="test.write",
        command=WriteCommand(
            command_id="cmd-policy-a",
            idempotency_key="key-policy-a",
            payload={"value": 1},
        ),
    )
    assert proposal.status == "proposed"


def test_settled_runs_release_each_policy_snapshot() -> None:
    harness = Harness()
    run_ids = [harness.run_id]

    for index in range(1, 6):
        runtime = FakeRuntime(mode="hang")
        record = harness.runs.create_run(
            conversation_id=f"conv-policy-{index}",
            user_input="test",
            runtime_kind=runtime.kind,
            config=default_profile().snapshot(),
            selected_tools=("test.write",),
        )
        harness.runs.start_run(record.id, adapter=runtime)
        run_ids.append(record.id)

    for run_id in run_ids:
        assert harness.runs.tool_policy_for(run_id) is not None
        harness.runs.cancel(run_id)
        assert harness.runs.tool_policy_for(run_id) is None


def test_restart_reconciliation_marks_runs_without_snapshots_interrupted() -> None:
    harness = Harness()
    restarted = RunService(
        harness.store,
        clock=harness.clock,
        tool_catalog=harness.catalog,
    )

    recovered = restarted.reconcile_after_restart()

    assert len(recovered) == 1
    record = recovered[0]
    assert record.id == harness.run_id
    assert record.state == "interrupted"
    assert record.error_code == "RUN_INTERRUPTED"
    assert "restarted" in (record.error_message or "")
    dispatcher = ActionDispatcher(
        store=harness.store,
        runs=restarted,
        authorizations=harness.authorizations,
        catalog=harness.catalog,
        context=ToolContext(db_path="unused.sqlite3"),
        clock=harness.clock,
    )
    with pytest.raises(RunNotActive) as excinfo:
        dispatcher.dispatch(
            run_id=record.id,
            tool_name="test.write",
            command=WriteCommand(
                command_id="restart-command",
                idempotency_key="restart-key",
                payload={},
            ),
        )
    # The run was stopped by an application restart; reporting RUN_CANCELLED here
    # would blame the user for something they did not do.
    assert excinfo.value.code == "RUN_INTERRUPTED"


def test_policy_denial_never_calls_handler() -> None:
    harness = Harness()
    # The run snapshot is frozen at creation; this catalog-known tool was not
    # selected for this run.
    refusal = None
    try:
        harness.dispatch("test.other")
    except ToolNotAllowed as exc:
        refusal = exc

    assert harness.calls == 0
    assert refusal is not None
    assert refusal.code == "tool_not_allowed"
    assert refusal.detail["reason"] == ToolPolicyReason.NOT_SELECTED.value
