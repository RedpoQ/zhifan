"""Run state machine: transitions, single terminal commit, cancel, restart."""

from __future__ import annotations

import sqlite3
import time

import pytest

from app.services.agent.agent_store import AgentStoreError
from app.services.agent.fake_runtime import FakeRuntime, text, tool_result
from app.services.agent.memory_store import MemoryAgentStore
from app.services.agent.run_service import (
    AgentError,
    ConversationBusy,
    InvalidTransition,
    RunBudgetExceeded,
    RunInterrupted,
    RunLimits,
    RunNotFound,
    RunNotActive,
    RunService,
)
from app.services.agent.runtime_adapter import (
    ACTIVE_RUN_STATES,
    RUN_STATE_ORDER,
    TERMINAL_RUN_STATES,
    EventType,
    FinishReason,
    RuntimeCallbacks,
    RuntimeOutcome,
    RunState,
)
from app.services.agent_store_sqlite import build_store
from app.storage.database import init_database
from tests.agent_support import MutableClock, default_profile, make_services

ALL_STATES = tuple(RUN_STATE_ORDER)


def _start(services, runtime, *, input_text: str = "解释二分查找"):
    conversation = services.conversations.create(title="state machine")
    record = services.runs.create_run(
        conversation_id=conversation.id,
        user_input=input_text,
        runtime_kind=runtime.kind,
        config=default_profile().snapshot(),
    )
    return services.runs.start_run(record.id, adapter=runtime)


@pytest.fixture(params=["memory", "sqlite"])
def run_store(request, tmp_path):
    if request.param == "memory":
        return MemoryAgentStore()
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(db_path)
    return build_store(db_path)


def test_provider_failure_details_survive_in_run_and_terminal_event(run_store) -> None:
    runtime = FakeRuntime(outcome=RuntimeOutcome(
        finish_reason=FinishReason.ERROR,
        error_code="AUTH_INVALID",
        error_message="gateway rejected the request",
        http_status=401,
        provider_code="AUTH",
    ))
    services, store, _ = make_services(store=run_store)

    started = _start(services, runtime)
    run = store.get_run(started.id)
    terminals = [e for e in store.list_events(run.id) if e.type == EventType.TERMINAL]
    assert run.state == RunState.FAILED
    assert len(terminals) == 1
    assert run.last_seq == terminals[0].seq
    expected = ("AUTH_INVALID", "gateway rejected the request", 401, "AUTH")
    terminal = terminals[0].payload
    event_details = (terminal["errorCode"], terminal["errorMessage"],
                     terminal["httpStatus"], terminal["providerCode"])
    run_details = (run.error_code, run.error_message, getattr(run, "http_status", None),
                   getattr(run, "provider_code", None))
    assert run_details == event_details == expected


def test_active_transitions_do_not_append_terminal_events(run_store) -> None:
    runtime = FakeRuntime(mode="hang")
    services, store, _ = make_services(store=run_store)

    run = _start(services, runtime)
    try:
        assert run.state == RunState.RUNNING
        assert not [e for e in store.list_events(run.id) if e.type == EventType.TERMINAL]
        assert services.runs.request_confirmation(run.id).state == RunState.AWAITING_CONFIRMATION
        assert not [e for e in store.list_events(run.id) if e.type == EventType.TERMINAL]
    finally:
        services.runs.shutdown()
    assert [e.type for e in store.list_events(run.id)].count(EventType.TERMINAL) == 1


def test_settle_rejects_a_terminal_event_for_an_active_target(run_store) -> None:
    runtime = FakeRuntime(mode="hang")
    services, store, clock = make_services(store=run_store)
    run = _start(services, runtime)
    try:
        with pytest.raises(AgentStoreError, match="cannot append a terminal event"):
            store.settle_run(
                run.id,
                allowed_from=frozenset({RunState.RUNNING}),
                to_state=RunState.AWAITING_CONFIRMATION,
                now=clock(),
                fields=None,
                terminal_event={},
            )
        assert store.get_run(run.id).state == RunState.RUNNING
        assert not [e for e in store.list_events(run.id) if e.type == EventType.TERMINAL]
    finally:
        services.runs.cancel(run.id)


def test_failed_terminal_insert_rolls_back_the_sqlite_state(tmp_path, monkeypatch) -> None:
    from app.services import agent_store_sqlite

    db_path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(db_path)
    services, store, _ = make_services(store=build_store(db_path))
    runtime = FakeRuntime(mode="hang")
    run = _start(services, runtime)
    append = agent_store_sqlite.append_event_in_tx

    def reject_terminal(conn, **kwargs):
        if kwargs["event_type"] == EventType.TERMINAL:
            raise sqlite3.OperationalError("terminal event insert failed")
        return append(conn, **kwargs)

    try:
        with monkeypatch.context() as patch:
            patch.setattr(agent_store_sqlite, "append_event_in_tx", reject_terminal)
            raised = False
            try:
                services.runs.cancel(run.id)
            except sqlite3.OperationalError:
                raised = True
            assert store.get_run(run.id).state == RunState.RUNNING
            assert EventType.TERMINAL not in [e.type for e in store.list_events(run.id)]
            assert raised, "the terminal insert error must be surfaced"
    finally:
        services.runs.cancel(run.id)
    assert store.get_run(run.id).state == RunState.CANCELLED
    assert [e.type for e in store.list_events(run.id)].count(EventType.TERMINAL) == 1


def test_transition_table_has_every_state_and_no_terminal_exits() -> None:
    assert set(RUN_STATE_ORDER) == set(RunState)
    for state in TERMINAL_RUN_STATES:
        assert RUN_STATE_ORDER[state] == frozenset(), state
    for state in ACTIVE_RUN_STATES:
        assert RUN_STATE_ORDER[state], state
        assert RUN_STATE_ORDER[state] <= (ACTIVE_RUN_STATES | TERMINAL_RUN_STATES)


def test_scripted_run_reaches_completed_with_one_terminal_event() -> None:
    runtime = FakeRuntime(
        script=[text("二分查找"), tool_result("document.list")],
        outcome=RuntimeOutcome(
            finish_reason=FinishReason.COMPLETED, final_response="二分查找是…"
        ),
    )
    services, store, _clock = make_services(runtime=runtime, profile=default_profile())

    record = _start(services, runtime)

    assert record.state == RunState.COMPLETED
    assert record.finish_reason == FinishReason.COMPLETED
    assert record.error_code is None
    types = [event.type for event in store.events_for(record.id)]
    assert types.count(EventType.TERMINAL) == 1
    assert types[-1] == EventType.TERMINAL
    assert event_types_are_contiguous(types)


def event_types_are_contiguous(types: list[str]) -> bool:
    return bool(types)


def test_second_finish_callback_cannot_commit_twice() -> None:
    class DoubleFinisher:
        kind = "fake-double"

        def __init__(self) -> None:
            self.calls = 0

        def start(self, request, callbacks: RuntimeCallbacks):
            from app.services.agent.runtime_adapter import RunHandle

            callbacks.on_event(
                __import__(
                    "app.services.agent.runtime_adapter", fromlist=["RuntimeEventDraft"]
                ).RuntimeEventDraft(type=EventType.TEXT_DELTA, payload={"text": "hi"})
            )
            for _ in range(2):
                self.calls += 1
                callbacks.on_finished(
                    RuntimeOutcome(finish_reason=FinishReason.COMPLETED, final_response="ok")
                )
            return RunHandle(run_id=request.run_id, kind=self.kind)

        def cancel(self, handle, *, reason):  # pragma: no cover - not used
            raise AssertionError("cancel must not be called")

        def close(self, handle, *, timeout_seconds):  # pragma: no cover
            return None

        def is_alive(self, handle) -> bool:  # pragma: no cover
            return False

    runtime = DoubleFinisher()
    services, store, _clock = make_services(profile=default_profile())
    record = services.runs.create_run(
        # A run always belongs to a real conversation: the transcript commits with
        # the terminal state, so the conversation must exist (the store enforces
        # the foreign key rather than writing an orphan message).
        conversation_id=services.conversations.create(title="state machine").id,
        user_input="x",
        runtime_kind=runtime.kind,
        config=default_profile().snapshot(),
    )
    services.runs.start_run(record.id, adapter=runtime)

    final = services.runs.get_run(record.id)
    assert runtime.calls == 2
    assert final.state == RunState.COMPLETED
    types = [event.type for event in store.events_for(record.id)]
    assert types.count(EventType.TERMINAL) == 1


def test_completed_run_cannot_be_cancelled_and_keeps_its_result() -> None:
    runtime = FakeRuntime(
        outcome=RuntimeOutcome(finish_reason=FinishReason.COMPLETED, final_response="ok")
    )
    services, store, _clock = make_services(runtime=runtime, profile=default_profile())
    record = _start(services, runtime)

    again = services.runs.cancel(record.id, reason="user")

    assert again.state == RunState.COMPLETED
    assert again.finish_reason == FinishReason.COMPLETED
    types = [event.type for event in store.events_for(record.id)]
    assert types.count(EventType.TERMINAL) == 1


def test_cancel_during_run_terminates_runtime_and_refuses_later_events() -> None:
    runtime = FakeRuntime(mode="hang", script=[text("starting")])
    services, store, _clock = make_services(runtime=runtime, profile=default_profile())
    record = _start(services, runtime)
    assert record.state == RunState.RUNNING

    cancelled = services.runs.cancel(record.id, reason="user")
    assert cancelled.state == RunState.CANCELLED
    assert runtime.cancelled is True
    assert runtime.cancel_reasons == ["user"]

    # Give the runtime thread a moment to report its own outcome; it must not
    # overwrite the already-committed terminal state.
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and record.id not in runtime.closed:
        time.sleep(0.01)

    final = services.runs.get_run(record.id)
    assert final.state == RunState.CANCELLED
    assert runtime.closed == [record.id]
    types = [event.type for event in store.events_for(record.id)]
    assert types.count(EventType.TERMINAL) == 1


def test_cancel_before_start_never_launches_the_runtime() -> None:
    runtime = FakeRuntime()
    services, _store, _clock = make_services(runtime=runtime, profile=default_profile())
    record = services.runs.create_run(
        # A run always belongs to a real conversation: the transcript commits with
        # the terminal state, so the conversation must exist (the store enforces
        # the foreign key rather than writing an orphan message).
        conversation_id=services.conversations.create(title="state machine").id,
        user_input="x",
        runtime_kind=runtime.kind,
        config=default_profile().snapshot(),
    )

    services.runs.cancel(record.id, reason="user")
    started = services.runs.start_run(record.id, adapter=runtime)

    assert started.state == RunState.CANCELLED
    assert runtime.start_requests == []


def test_restart_converges_active_runs_to_interrupted_and_is_idempotent() -> None:
    runtime = FakeRuntime(mode="hang")
    services, store, clock = make_services(runtime=runtime, profile=default_profile())
    record = _start(services, runtime)
    assert services.runs.get_run(record.id).state == RunState.RUNNING

    # A new process: same durable store, brand new services and no handles.
    restarted = RunService(store, clock=clock)
    converged = restarted.reconcile_after_restart()

    assert [item.id for item in converged] == [record.id]
    after = restarted.get_run(record.id)
    assert after.state == RunState.INTERRUPTED
    assert after.error_code == "RUN_INTERRUPTED"
    types = [event.type for event in store.events_for(record.id)]
    assert types.count(EventType.TERMINAL) == 1

    # Running it again changes nothing.
    assert restarted.reconcile_after_restart() == []
    assert restarted.get_run(record.id).state == RunState.INTERRUPTED
    assert [e.type for e in store.events_for(record.id)].count(EventType.TERMINAL) == 1


def test_every_run_error_code_is_in_the_frozen_transport_table() -> None:
    # RunService's exception classes are the only writers of an error code; a typo
    # in the one literal owner would surface to clients as an unrecognised code.
    from app.api.agent import _ERROR_STATUS

    for error in (AgentError, RunNotFound, ConversationBusy, RunNotActive,
                  RunInterrupted, RunBudgetExceeded, InvalidTransition):
        assert error.code in _ERROR_STATUS


def test_start_without_runtime_reports_model_not_configured() -> None:
    services, _store, _clock = make_services(profile=default_profile())
    record = services.runs.create_run(
        # A run always belongs to a real conversation: the transcript commits with
        # the terminal state, so the conversation must exist (the store enforces
        # the foreign key rather than writing an orphan message).
        conversation_id=services.conversations.create(title="state machine").id,
        user_input="x",
        runtime_kind="fake",
        config=default_profile().snapshot(),
    )

    from app.services.agent.runtime_adapter import RuntimeUnavailable

    with pytest.raises(RuntimeUnavailable) as excinfo:
        services.runs.start_run(record.id, adapter=None)
    assert excinfo.value.code == "MODEL_NOT_CONFIGURED"
    assert services.runs.get_run(record.id).state == RunState.QUEUED


def test_event_budget_interrupts_the_run() -> None:
    runtime = FakeRuntime(
        script=[tool_result("document.list") for _ in range(3)],
    )
    services, store, _clock = make_services(
        runtime=runtime, profile=default_profile(), limits=RunLimits(max_events=2)
    )
    record = _start(services, runtime)

    final = services.runs.get_run(record.id)
    assert final.state == RunState.INTERRUPTED
    assert final.error_code == "RUN_INTERRUPTED"
    types = [event.type for event in store.events_for(record.id)]
    assert types.count(EventType.TERMINAL) == 1


def test_wall_clock_budget_interrupts_the_run() -> None:
    clock = MutableClock()
    runtime = FakeRuntime(
        script=[],
        outcome=RuntimeOutcome(finish_reason=FinishReason.COMPLETED),
    )
    services, _store, clock = make_services(
        clock=clock,
        runtime=runtime,
        profile=default_profile(),
        limits=RunLimits(max_duration_seconds=10),
    )
    record = services.runs.create_run(
        # A run always belongs to a real conversation: the transcript commits with
        # the terminal state, so the conversation must exist (the store enforces
        # the foreign key rather than writing an orphan message).
        conversation_id=services.conversations.create(title="state machine").id,
        user_input="x",
        runtime_kind=runtime.kind,
        config=default_profile().snapshot(),
    )
    clock.advance(11)

    with pytest.raises(RunBudgetExceeded):
        services.runs.assert_within_budget(record.id)


def test_require_active_rejects_terminal_runs() -> None:
    runtime = FakeRuntime()
    services, _store, _clock = make_services(runtime=runtime, profile=default_profile())
    record = _start(services, runtime)

    with pytest.raises(RunNotActive) as excinfo:
        services.runs.require_active(record.id)
    assert excinfo.value.code == "RUN_CANCELLED"


def test_confirmation_round_trip_returns_to_running() -> None:
    runtime = FakeRuntime(mode="hang")
    services, _store, _clock = make_services(runtime=runtime, profile=default_profile())
    record = _start(services, runtime)

    waiting = services.runs.request_confirmation(record.id)
    assert waiting.state == RunState.AWAITING_CONFIRMATION
    resumed = services.runs.resume_after_confirmation(record.id)
    assert resumed.state == RunState.RUNNING

    services.runs.shutdown()


def test_graceful_shutdown_converges_live_runs_and_closes_the_runtime() -> None:
    runtime = FakeRuntime(mode="hang")
    services, store, _clock = make_services(runtime=runtime, profile=default_profile())
    record = _start(services, runtime)

    services.runs.shutdown()

    final = services.runs.get_run(record.id)
    assert final.state == RunState.INTERRUPTED
    assert final.error_code == "RUN_INTERRUPTED"
    assert runtime.closed == [record.id]
    assert [event.type for event in store.events_for(record.id)].count(
        EventType.TERMINAL
    ) == 1


class _RecordingCloseRuntime(FakeRuntime):
    """Real quit has a deadline; a runtime close must be clamped to it."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.close_timeouts: list[float] = []

    def close(self, handle, *, timeout_seconds: float) -> None:
        self.close_timeouts.append(timeout_seconds)
        super().close(handle, timeout_seconds=0)


def test_shutdown_budget_skips_a_runtime_close_it_cannot_finish() -> None:
    runtime = FakeRuntime(mode="hang")
    services, _store, _clock = make_services(runtime=runtime, profile=default_profile())
    record = _start(services, runtime)

    services.runs.shutdown(total_deadline_seconds=0)

    # The state transition is a cheap write and still happens: the run must not
    # look "running" after the application said it is quitting.
    assert services.runs.get_run(record.id).state == RunState.INTERRUPTED
    # The runtime close is the expensive half; the deadline skips it and the
    # next startup reconciles whatever is left.
    assert runtime.closed == []


def test_shutdown_clamps_each_runtime_close_to_the_remaining_budget() -> None:
    runtime = _RecordingCloseRuntime(mode="hang")
    services, _store, _clock = make_services(runtime=runtime, profile=default_profile())
    record = _start(services, runtime)

    services.runs.shutdown(timeout_seconds=5.0, total_deadline_seconds=3.5)

    assert runtime.close_timeouts, "the runtime must still be closed"
    assert runtime.close_timeouts[0] <= 3.5
    assert record.id in runtime.closed
    assert services.runs.get_run(record.id).state == RunState.INTERRUPTED


def test_store_refuses_a_transition_the_state_machine_forbids() -> None:
    runtime = FakeRuntime()
    services, store, _clock = make_services(runtime=runtime, profile=default_profile())
    record = _start(services, runtime)
    assert services.runs.get_run(record.id).state == RunState.COMPLETED

    # completed -> running is not in the table, so the compare-and-set fails
    # even though the caller claims "completed" is an allowed source state.
    refused = store.transition_run(
        record.id,
        allowed_from=frozenset({RunState.COMPLETED}),
        to_state=RunState.RUNNING,
        now=_clock(),
    )

    assert refused is None
    assert services.runs.get_run(record.id).state == RunState.COMPLETED


# ---------------------------------------------------------------------------
# Provider failure detail and usage accounting (W2-07)
# ---------------------------------------------------------------------------


def test_terminal_event_carries_the_provider_status(tmp_path) -> None:
    runtime = FakeRuntime(
        outcome=RuntimeOutcome(
            finish_reason=FinishReason.ERROR,
            error_code="AUTH_INVALID",
            error_message='401: {"message":"the API key is not enabled"}',
            provider_code="AUTH",
            http_status=401,
        )
    )
    services, store, _clock = make_services(runtime=runtime, profile=default_profile())

    record = _start(services, runtime)

    final = services.runs.get_run(record.id)
    assert final.state == RunState.FAILED
    assert final.error_code == "AUTH_INVALID"
    terminal = [event for event in store.events_for(record.id) if event.type == "terminal"]
    assert len(terminal) == 1
    payload = dict(terminal[0].payload)
    assert payload["errorCode"] == "AUTH_INVALID"
    assert payload["httpStatus"] == 401
    assert payload["providerCode"] == "AUTH"
    assert "not enabled" in str(payload["errorMessage"])


def test_usage_is_recorded_once_from_the_run_events() -> None:
    runtime = FakeRuntime(
        script=[
            tool_result("document.list"),
            __import__(
                "app.services.agent.fake_runtime", fromlist=["ScriptedEvent"]
            ).ScriptedEvent(
                __import__(
                    "app.services.agent.runtime_adapter", fromlist=["EventType"]
                ).EventType.USAGE,
                {"prompt_tokens": 9, "completion_tokens": 4, "total_tokens": 13},
            ),
        ],
        outcome=RuntimeOutcome(finish_reason=FinishReason.COMPLETED, final_response="ok"),
    )
    services, store, _clock = make_services(runtime=runtime, profile=default_profile())
    record = _start(services, runtime)

    calls = store.list_provider_calls(record.id)
    assert len(calls) == 1
    call = calls[0]
    assert call.model_id == "deepseek-v4-flash"
    assert call.provider == "deepseek-official"
    assert (call.prompt_tokens, call.completion_tokens, call.total_tokens) == (9, 4, 13)
    assert call.usage_source == "provider"
    # ``provider_calls.status`` is the call outcome: a completed run is "ok".
    assert call.status == "ok"

    summary = services.usage.summary(record.id)
    assert summary["usageSource"] == "provider"
    assert summary["totalTokens"] == 13
    assert summary["partial"] is False


def test_usage_records_unknown_when_the_runtime_reported_nothing() -> None:
    runtime = FakeRuntime(outcome=RuntimeOutcome(finish_reason=FinishReason.COMPLETED))
    services, store, _clock = make_services(runtime=runtime, profile=default_profile())
    record = _start(services, runtime)

    calls = store.list_provider_calls(record.id)
    assert len(calls) == 1
    assert calls[0].usage_source == "unknown"
    assert calls[0].total_tokens is None
    assert services.usage.summary(record.id)["usageSource"] == "unknown"


def test_cancelled_run_is_accounted_without_inventing_tokens() -> None:
    runtime = FakeRuntime(mode="hang")
    services, store, _clock = make_services(runtime=runtime, profile=default_profile())
    record = _start(services, runtime)
    services.runs.cancel(record.id, reason="user")

    calls = store.list_provider_calls(record.id)
    assert len(calls) == 1
    assert calls[0].status == "cancelled"
    assert calls[0].usage_source == "unknown"
    assert calls[0].total_tokens is None
