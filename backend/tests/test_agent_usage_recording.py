"""D2 regression: a real run's accounting must survive the ``provider_calls`` schema.

The defect this file pins: ``RunService._record_usage`` used to hand the run's
terminal state ("completed"/"failed"/…) to ``provider_calls.status``, whose CHECK
only allows ``'ok' | 'error' | 'cancelled'``. The write was rejected with an
IntegrityError that the accounting hook swallowed, so a run finished correctly
while ``provider_calls`` stayed empty and every token/cost number was lost.

Why these tests use the SQLite store and not the in-memory one: the in-memory
store has no CHECK constraint, so the old implementation passed there. Only the
real schema can falsify the mapping, which is exactly why the defect survived a
green test suite. Removing the mapping in ``usage_service`` turns every test in
this file red.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.services.agent.fake_runtime import FakeRuntime, ScriptedEvent, text
from app.services.agent.agent_store import ConversationRecord, RunRecord, StoredEvent
from app.services.agent.run_service import RunLimits
from app.services.agent.runtime_adapter import (
    EventType,
    FinishReason,
    RunState,
    RuntimeOutcome,
)
from app.services.agent.usage_service import (
    CALL_STATUS_BY_RUN_STATE,
    UsageService,
    call_status_for_run_state,
)
from app.services.agent.runtime_adapter import RuntimeConfigSnapshot
from app.services.agent_store_sqlite import build_store
from app.storage import database
from tests.agent_support import START, MutableClock, default_profile, make_services

USAGE_PAYLOAD = {"prompt_tokens": 9, "completion_tokens": 4, "total_tokens": 13}


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


def _sqlite_services(db_path: Path, runtime: FakeRuntime, clock: MutableClock | None = None):
    return make_services(
        store=build_store(db_path),
        db_path=db_path,
        clock=clock,
        runtime=runtime,
        profile=default_profile(),
    )


def _start(services, runtime: FakeRuntime):
    # The SQLite store enforces the conversation foreign key, so the durable
    # path creates one the same way the API does.
    conversation = services.conversations.create(title="D2 regression")
    record = services.runs.create_run(
        conversation_id=conversation.id,
        user_input="解释二分查找",
        runtime_kind=runtime.kind,
        config=default_profile().snapshot(),
    )
    return services.runs.start_run(record.id, adapter=runtime)


# ---------------------------------------------------------------------------
# The mapping itself
# ---------------------------------------------------------------------------


def test_every_terminal_run_state_maps_into_the_column_vocabulary() -> None:
    assert set(CALL_STATUS_BY_RUN_STATE) == {
        RunState.COMPLETED,
        RunState.FAILED,
        RunState.CANCELLED,
        RunState.INTERRUPTED,
    }
    assert {status for status in CALL_STATUS_BY_RUN_STATE.values()} == {
        "ok",
        "error",
        "cancelled",
    }
    assert call_status_for_run_state("completed") == "ok"
    assert call_status_for_run_state("failed") == "error"
    assert call_status_for_run_state("cancelled") == "cancelled"
    # An aborted run is an aborted call, not a provider error.
    assert call_status_for_run_state("interrupted") == "cancelled"


@pytest.mark.parametrize("state", ["queued", "running", "awaiting_confirmation", "nonsense"])
def test_an_active_state_has_no_call_to_account_for(state: str) -> None:
    with pytest.raises(ValueError):
        call_status_for_run_state(state)


# ---------------------------------------------------------------------------
# Real runs through the real schema
# ---------------------------------------------------------------------------


def test_completed_run_records_one_call_with_status_ok(db_path: Path) -> None:
    runtime = FakeRuntime(
        script=[
            text("二分查找"),
            ScriptedEvent(EventType.USAGE, USAGE_PAYLOAD),
        ],
        outcome=RuntimeOutcome(
            finish_reason=FinishReason.COMPLETED, final_response="二分查找是…"
        ),
    )
    services, store, _clock = _sqlite_services(db_path, runtime)

    record = _start(services, runtime)

    assert record.state == RunState.COMPLETED
    calls = store.list_provider_calls(record.id)
    assert len(calls) == 1
    assert calls[0].status == "ok"
    assert calls[0].run_id == record.id
    assert calls[0].model_id == "deepseek-v4-flash"
    assert (calls[0].prompt_tokens, calls[0].completion_tokens) == (9, 4)
    assert calls[0].usage_source == "provider"
    # Duration comes from the run, and it is a real span, not a zero.
    assert calls[0].ended_at is not None
    assert calls[0].ended_at >= calls[0].started_at


def test_failed_run_records_status_error(db_path: Path) -> None:
    runtime = FakeRuntime(
        outcome=RuntimeOutcome(
            finish_reason=FinishReason.ERROR,
            error_code="AUTH_INVALID",
            error_message="gateway rejected the credential",
        )
    )
    services, store, _clock = _sqlite_services(db_path, runtime)

    record = _start(services, runtime)

    assert record.state == RunState.FAILED
    calls = store.list_provider_calls(record.id)
    assert [call.status for call in calls] == ["error"]
    # Nothing measured, so nothing is invented.
    assert calls[0].usage_source == "unknown"
    assert calls[0].total_tokens is None


def test_cancelled_run_records_status_cancelled(db_path: Path) -> None:
    runtime = FakeRuntime(mode="hang")
    services, store, _clock = _sqlite_services(db_path, runtime)

    record = _start(services, runtime)
    services.runs.cancel(record.id, reason="user")

    calls = store.list_provider_calls(record.id)
    assert [call.status for call in calls] == ["cancelled"]


def test_interrupted_run_records_status_cancelled(db_path: Path) -> None:
    runtime = FakeRuntime(
        script=[
            ScriptedEvent(EventType.USAGE, USAGE_PAYLOAD),
            ScriptedEvent(EventType.TEXT_DELTA, {"text": "x"}),
        ],
        outcome=RuntimeOutcome(finish_reason=FinishReason.COMPLETED),
    )
    clock = MutableClock()
    services, store, _clock = make_services(
        store=build_store(db_path),
        db_path=db_path,
        clock=clock,
        runtime=runtime,
        profile=default_profile(),
        # One event is already over budget, so the run is interrupted, not failed.
        limits=RunLimits(max_events=1),
    )

    record = _start(services, runtime)

    assert record.state == RunState.INTERRUPTED
    calls = store.list_provider_calls(record.id)
    assert [call.status for call in calls] == ["cancelled"]
    assert calls[0].usage_source == "provider"


def test_a_run_is_accounted_exactly_once(db_path: Path) -> None:
    runtime = FakeRuntime(
        script=[ScriptedEvent(EventType.USAGE, USAGE_PAYLOAD)],
        outcome=RuntimeOutcome(finish_reason=FinishReason.COMPLETED),
    )
    services, store, _clock = _sqlite_services(db_path, runtime)
    record = _start(services, runtime)
    first = store.list_provider_calls(record.id)
    assert len(first) == 1

    # Re-accounting the same run (a restarted reconcile, a retried hook) must
    # return the existing row instead of appending a second one.
    again = services.usage.record_from_run(
        run_id=record.id,
        config=default_profile().snapshot(),
        events=[],
        started_at=record.created_at,
        ended_at=record.finished_at,
        run_state=str(record.state),
    )

    assert again.id == first[0].id
    assert len(store.list_provider_calls(record.id)) == 1


def test_accounting_failure_does_not_break_the_run_state_machine(db_path: Path) -> None:
    class ExplodingUsage:
        def record_from_run(self, **_kwargs):
            raise RuntimeError("accounting backend is down")

    # A completed run must carry an answer (F1); the subject here is accounting.
    runtime = FakeRuntime(
        outcome=RuntimeOutcome(finish_reason=FinishReason.COMPLETED, final_response="ok")
    )
    services, store, _clock = make_services(
        store=build_store(db_path),
        db_path=db_path,
        runtime=runtime,
        profile=default_profile(),
    )
    services.runs._usage = ExplodingUsage()

    record = _start(services, runtime)

    assert record.state == RunState.COMPLETED
    assert services.runs.get_run(record.id).state == RunState.COMPLETED


def test_usage_service_is_the_only_place_that_maps_the_state(db_path: Path) -> None:
    """The vocabulary translation must not be duplicated next to the state machine."""

    import inspect

    from app.services.agent import run_service, run_usage

    # The settled run is handed to the usage service by the accounting module
    # (split out of ``run_service`` for gate G11); neither names a call status.
    assert "run_state=str(record.state)" in inspect.getsource(run_usage)
    source = inspect.getsource(run_service)
    assert "run_state=str(record.state)" not in source
    # The run service passes the run state through; it never names the call
    # statuses the column accepts.
    assert '"ok"' not in source
    # And the mapping exists in exactly one place.
    assert UsageService.record_from_run.__module__ == "app.services.agent.usage_service"


# ---------------------------------------------------------------------------
# D3: the live session usage shape must reach the accounting row
# ---------------------------------------------------------------------------


def test_accounting_reads_the_live_assistant_message_usage(db_path: Path) -> None:
    """A real DSH reports usage on ``assistant/message``, not as its own event.

    The adapter used to look for an event whose *type* contains "usage"/"token".
    A real session has no such event, so a live run recorded ``usage_source =
    unknown`` with every token null — green tests only because the fake runtime
    invented an ``llm/usage`` event. This test goes through the same mapping the
    adapter uses, so removing the ``assistant/message`` usage branch turns it red.
    """

    from app.services.agent.dsh_runtime import map_session_event

    live_event = {
        "type": "assistant/message",
        "seq": 14,
        "data": {
            "turn": 1,
            "step": 1,
            "message": {
                "role": "assistant",
                "content": [{"type": "text", "text": "二分查找是 O(log n)"}],
            },
            "usage": {
                "inputTokens": 254,
                "outputTokens": 66,
                "totalTokens": 5952,
                "cacheReadTokens": 5632,
            },
        },
    }
    drafts = map_session_event(live_event)
    assert [draft.type for draft in drafts] == [EventType.USAGE]
    events = [
        StoredEvent(
            run_id="run-1",
            seq=index + 1,
            type=str(draft.type),
            timestamp=START,
            payload=dict(draft.payload),
        )
        for index, draft in enumerate(drafts)
    ]

    store = build_store(db_path)
    # ``provider_calls.run_id`` is a real foreign key, so the run has to exist.
    conversation = store.create_conversation(
        ConversationRecord(id="conv-usage", title="live usage", created_at=START, updated_at=START)
    )
    store.insert_run(
        RunRecord(
            id="run-1",
            conversation_id=conversation.id,
            state=RunState.COMPLETED,
            runtime_kind="dsh",
            config={},
            user_input="x",
            created_at=START,
            updated_at=START,
            started_at=START,
            finished_at=START,
            finish_reason="completed",
        )
    )
    service = UsageService(store, clock=lambda: START, prices=None)
    record = service.record_from_run(
        run_id="run-1",
        config=RuntimeConfigSnapshot(
            provider_profile_id="magpie",
            provider="magpie",
            model_id="opencode-go/deepseek-v4.1-flash",
            base_url="http://127.0.0.1:3425/v1",
            credential_ref="",
        ),
        events=events,
        started_at=START,
        ended_at=START,
        run_state="completed",
    )

    assert record.usage_source == "provider"
    # prompt = inputTokens + cacheReadTokens; completion = outputTokens.
    assert (record.prompt_tokens, record.completion_tokens) == (254 + 5632, 66)
    assert record.total_tokens == 5952
    assert record.status == "ok"


def test_the_old_invented_usage_event_shape_records_nothing() -> None:
    """Falsification for D3: the previous fake shape must not produce tokens."""

    from app.services.agent.dsh_runtime import map_session_event

    # ``llm/usage`` with snake_case keys is what the old fixture emitted; a real
    # session never sends it, so it must not be treated as a measurement.
    assert map_session_event(
        {"type": "llm/usage", "data": {"prompt_tokens": 12, "completion_tokens": 3, "total_tokens": 15}}
    ) == ()
