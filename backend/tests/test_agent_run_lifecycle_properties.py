"""Model-based property tests for the agent run lifecycle.

Instead of enumerating a handful of scenarios, each seed generates operation
sequences over the public ``RunService`` API and drives a controllable runtime.
The test checks the same invariants against the in-memory and SQLite stores:
legal transitions only, one terminal event, no writes after terminal, and a
completed run whose assistant message was committed with its terminal state.
"""

from __future__ import annotations

import random
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest
from app.services.agent.agent_store import AgentStore
from app.services.agent.memory_store import MemoryAgentStore
from app.services.agent.run_service import RunService
from app.services.agent.runtime_adapter import (
    ACTIVE_RUN_STATES,
    FINISH_REASON_TO_STATE,
    RUN_STATE_ORDER,
    TERMINAL_RUN_STATES,
    EventType,
    FinishReason,
    RunHandle,
    RunState,
    RuntimeCallbacks,
    RuntimeEventDraft,
    RuntimeOutcome,
    RuntimeStartRequest,
)
from app.services.agent_store_sqlite import build_store
from app.storage.database import init_database

from tests.agent_support import MutableClock, default_profile, make_services

COMMANDS = (
    "start",
    "emit_text",
    "finish_completed",
    "finish_failed",
    "finish_cancelled",
    "cancel",
    "request_confirmation",
    "resume_confirmation",
    "expire_confirmation",
    "shutdown",
    "reconcile",
)
VALID_BY_STATE = {
    RunState.QUEUED: ("start", "cancel", "expire_confirmation", "shutdown", "reconcile"),
    RunState.RUNNING: (
        "emit_text",
        "finish_completed",
        "finish_failed",
        "finish_cancelled",
        "cancel",
        "request_confirmation",
        "expire_confirmation",
        "shutdown",
        "reconcile",
    ),
    RunState.AWAITING_CONFIRMATION: (
        "emit_text",
        "finish_completed",
        "finish_failed",
        "finish_cancelled",
        "cancel",
        "resume_confirmation",
        "expire_confirmation",
        "shutdown",
        "reconcile",
    ),
}
FINISH_STATES = {
    "finish_completed": RunState.COMPLETED,
    "finish_failed": RunState.FAILED,
    "finish_cancelled": RunState.CANCELLED,
}
STATE_CHART = Path(__file__).resolve().parents[2] / "docs" / "architecture" / "AGENT_RUN_LIFECYCLE.md"


class ControllableRuntime:
    kind = "controlled"

    def __init__(self) -> None:
        self.callbacks: RuntimeCallbacks | None = None
        self.start_count = 0
        self.cancel_count = 0
        self.close_count = 0

    def start(self, request: RuntimeStartRequest, callbacks: RuntimeCallbacks) -> RunHandle:
        self.start_count += 1
        self.callbacks = callbacks
        return RunHandle(run_id=request.run_id, kind=self.kind)

    def emit_text(self, text: str = "片段") -> None:
        if self.callbacks is not None:
            self.callbacks.on_event(RuntimeEventDraft(EventType.TEXT_DELTA, {"text": text}))

    def finish(self, outcome: RuntimeOutcome) -> None:
        if self.callbacks is not None:
            self.callbacks.on_finished(outcome)

    def cancel(self, handle: RunHandle, *, reason: str) -> None:
        self.cancel_count += 1

    def close(self, handle: RunHandle, *, timeout_seconds: float) -> None:
        self.close_count += 1

    def is_alive(self, handle: RunHandle) -> bool:
        return self.callbacks is not None and self.close_count == 0


def next_state(current: RunState, command: str) -> RunState:
    if command == "start":
        return RunState.RUNNING if current == RunState.QUEUED else current
    if command == "request_confirmation":
        return RunState.AWAITING_CONFIRMATION if current == RunState.RUNNING else current
    if command == "resume_confirmation":
        return RunState.RUNNING if current == RunState.AWAITING_CONFIRMATION else current
    if command == "cancel":
        return RunState.CANCELLED if current in ACTIVE_RUN_STATES else current
    if command in {"expire_confirmation", "shutdown", "reconcile"}:
        return RunState.INTERRUPTED if current in ACTIVE_RUN_STATES else current
    if command in FINISH_STATES:
        if current in {RunState.RUNNING, RunState.AWAITING_CONFIRMATION}:
            return FINISH_STATES[command]
        return current
    return current


def apply_command(
    services,
    run_id: str,
    runtime: ControllableRuntime,
    store: AgentStore,
    clock: MutableClock,
    command: str,
) -> None:
    if command == "start":
        services.runs.start_run(run_id, adapter=runtime)
    elif command == "emit_text":
        runtime.emit_text()
    elif command == "finish_completed":
        runtime.finish(
            RuntimeOutcome(finish_reason=FinishReason.COMPLETED, final_response="完成")
        )
    elif command == "finish_failed":
        runtime.finish(
            RuntimeOutcome(
                finish_reason=FinishReason.ERROR,
                error_code="PROVIDER_UNAVAILABLE",
                error_message="boom",
            )
        )
    elif command == "finish_cancelled":
        runtime.finish(RuntimeOutcome(finish_reason=FinishReason.CANCELLED))
    elif command == "cancel":
        services.runs.cancel(run_id, reason="user")
    elif command == "request_confirmation":
        services.runs.request_confirmation(run_id)
    elif command == "resume_confirmation":
        services.runs.resume_after_confirmation(run_id)
    elif command == "expire_confirmation":
        services.runs.expire_confirmation_wait(run_id)
    elif command == "shutdown":
        services.runs.shutdown(reason="test-shutdown")
    elif command == "reconcile":
        RunService(store, clock=clock).reconcile_after_restart()


def assert_trace_invariants(
    store: AgentStore,
    run_id: str,
    conversation_id: str,
    previous: RunState,
    expected: RunState,
    previous_event_count: int | None,
) -> int:
    record = store.get_run(run_id)
    assert record is not None
    state = RunState(record.state)
    assert state == expected
    if state != previous:
        assert state in RUN_STATE_ORDER[previous]
    if previous in TERMINAL_RUN_STATES:
        assert state == previous
    events = list(store.list_events(run_id, after_seq=0, limit=1000))
    assert [event.seq for event in events] == list(range(1, len(events) + 1))
    terminal_events = [event for event in events if event.type == EventType.TERMINAL]
    if state in TERMINAL_RUN_STATES:
        assert len(terminal_events) == 1
        assert events[-1].type == EventType.TERMINAL
        assert record.finish_reason in {reason.value for reason in FinishReason}
        assert FINISH_REASON_TO_STATE[FinishReason(str(record.finish_reason))] == state
    else:
        assert terminal_events == []
    if previous_event_count is not None and previous in TERMINAL_RUN_STATES:
        assert len(events) == previous_event_count

    messages = list(store.list_messages(conversation_id))
    run_messages = [
        message
        for message in messages
        if any(ref.get("runId") == run_id for ref in message.refs)
    ]
    assert len(run_messages) <= 1
    if state in ACTIVE_RUN_STATES:
        assert run_messages == []
    if state == RunState.COMPLETED:
        assert len(run_messages) == 1
        assert run_messages[0].role == "assistant"
        assert run_messages[0].content.strip()
    if state in TERMINAL_RUN_STATES and run_messages:
        assert any(
            ref.get("kind") == "agent_run" and ref.get("state") == str(state)
            for ref in run_messages[0].refs
        )
    return len(events)


@pytest.fixture(params=["memory", "sqlite"])
def store_for_kind(request: pytest.FixtureRequest, tmp_path: Path) -> AgentStore:
    if request.param == "memory":
        return MemoryAgentStore()
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(db_path)
    return build_store(db_path)


def _check_trace(
    services,
    store: AgentStore,
    clock: MutableClock,
    title: str,
    steps: int,
    next_command,
    visited: set[RunState],
    transitions: set[tuple[RunState, RunState]],
) -> ControllableRuntime:
    conversation = services.conversations.create(title=title)
    runtime = ControllableRuntime()
    run = services.runs.create_run(
        conversation_id=conversation.id,
        user_input="解释一下主动回忆",
        runtime_kind=runtime.kind,
        config=default_profile().snapshot(),
    )
    expected = RunState.QUEUED
    event_count: int | None = None
    for step in range(steps):
        previous = expected
        command = next_command(expected, step)
        apply_command(services, run.id, runtime, store, clock, command)
        expected = next_state(expected, command)
        visited.add(expected)
        if previous != expected:
            transitions.add((previous, expected))
        event_count = assert_trace_invariants(
            store, run.id, conversation.id, previous, expected, event_count
        )
        assert runtime.start_count <= 1
    services.runs.shutdown(reason="trace-cleanup")
    return runtime


def test_random_run_lifecycle_sequences_preserve_invariants(
    store_for_kind: AgentStore,
) -> None:
    services, store, clock = make_services(
        store=store_for_kind, profile=default_profile()
    )
    visited: set[RunState] = {RunState.QUEUED}
    transitions: set[tuple[RunState, RunState]] = set()
    directed = (
        ("start", "finish_completed", "finish_failed", "cancel"),
        ("start", "finish_failed"),
        ("start", "emit_text", "finish_cancelled"),
        ("start", "request_confirmation", "resume_confirmation", "finish_completed"),
        ("cancel",),
        ("start", "cancel"),
        ("start", "request_confirmation", "expire_confirmation"),
        ("start", "shutdown"),
        ("start", "reconcile", "start", "finish_completed"),
    )
    for index, sequence in enumerate(directed):
        _check_trace(
            services,
            store,
            clock,
            f"directed-{index}",
            len(sequence),
            lambda _state, step, snapshot=sequence: snapshot[step],
            visited,
            transitions,
        )
    for seed in range(16):
        rng = random.Random(seed)

        def choose(state: RunState, _step: int) -> str:
            if state in VALID_BY_STATE and rng.random() < 0.8:
                return rng.choice(VALID_BY_STATE[state])
            return rng.choice(COMMANDS)

        _check_trace(
            services,
            store,
            clock,
            f"random-{seed}",
            10,
            choose,
            visited,
            transitions,
        )
    assert visited == set(RunState)
    assert {
        (RunState.RUNNING, RunState.COMPLETED),
        (RunState.RUNNING, RunState.FAILED),
        (RunState.RUNNING, RunState.CANCELLED),
        (RunState.RUNNING, RunState.INTERRUPTED),
        (RunState.QUEUED, RunState.RUNNING),
        (RunState.RUNNING, RunState.AWAITING_CONFIRMATION),
        (RunState.AWAITING_CONFIRMATION, RunState.RUNNING),
    } <= transitions


def _documented_edges(text: str) -> set[tuple[str, str]]:
    edges: set[tuple[str, str]] = set()
    for match in re.finditer(r"^\s*(\w+)\s*-->\s*(\w+)", text, re.MULTILINE):
        if match.group(1) != "[*]":
            edges.add((match.group(1), match.group(2)))
    return edges


def test_run_lifecycle_statechart_matches_runtime_contract() -> None:
    text = STATE_CHART.read_text(encoding="utf-8")
    expected_edges = {
        (str(source), str(target))
        for source, targets in RUN_STATE_ORDER.items()
        for target in targets
    }
    assert _documented_edges(text) == expected_edges
    for state in RunState:
        assert f"`{state.value}`" in text
    rows = dict(re.findall(r"^\| `([^`]+)` \| `([^`]+)` \|$", text, re.MULTILINE))
    assert rows == {reason.value: state.value for reason, state in FINISH_REASON_TO_STATE.items()}
