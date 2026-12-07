"""One contract, two stores: `MemoryAgentStore` and the SQLite `AgentStore`.

Every test body below runs against both implementations, so the durable store
cannot quietly change the semantics W2's services rely on (seq assignment,
compare-and-set transitions, one terminal event, single-use grants, action
idempotency keys). SQLite-only properties (foreign keys, durability across
instances, database-enforced invariants, races) live in
`tests/test_agent_sqlite_store.py`.

Both stores are given an existing conversation before a run is inserted: the
SQLite tables carry the foreign key from the W2 table design, and a store that
accepted an orphan run would be the weaker contract.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.services.agent.agent_store import (
    ActionRecord,
    AgentStoreError,
    ConversationRecord,
    DuplicateTerminalEvent,
    GrantRecord,
    MessageRecord,
    ProviderCallRecord,
    RunAlreadyTerminal,
    RunRecord,
)
from app.services.agent.memory_store import MemoryAgentStore
from app.services.agent.runtime_adapter import EventType, RunState
from app.services.agent_store_sqlite import build_store
from app.storage import init_database

NOW = datetime(2026, 11, 5, 12, 0, tzinfo=UTC)
CONFIG = {"providerProfileId": "p", "provider": "deepseek-official", "modelId": "m"}


@pytest.fixture(params=["memory", "sqlite"])
def store(request: pytest.FixtureRequest, tmp_path: Path):
    if request.param == "memory":
        yield MemoryAgentStore()
        return
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(db_path)
    yield build_store(db_path)


def _conversation(store, conversation_id: str = "conv-1") -> ConversationRecord:
    return store.create_conversation(
        ConversationRecord(
            id=conversation_id, title="对话", created_at=NOW, updated_at=NOW
        )
    )


def _run(store, run_id: str = "run-1", *, conversation_id: str = "conv-1") -> RunRecord:
    return store.insert_run(
        RunRecord(
            id=run_id,
            conversation_id=conversation_id,
            state=RunState.QUEUED,
            runtime_kind="fake",
            config=CONFIG,
            user_input="解释二分查找",
            created_at=NOW,
            updated_at=NOW,
        )
    )


def _run_to_running(store, run_id: str = "run-1") -> RunRecord:
    updated = store.transition_run(
        run_id,
        allowed_from=frozenset({RunState.QUEUED}),
        to_state=RunState.RUNNING,
        now=NOW,
        fields={"started_at": NOW},
    )
    assert updated is not None
    return updated


# ---------------------------------------------------------------------------
# Conversations and messages
# ---------------------------------------------------------------------------


def test_conversation_round_trip_and_duplicate_rejected(store) -> None:
    created = _conversation(store)

    assert store.get_conversation("conv-1") == created
    assert store.get_conversation("conv-missing") is None
    with pytest.raises(AgentStoreError):
        _conversation(store)


def test_message_seq_is_assigned_by_the_store(store) -> None:
    _conversation(store)

    first = store.append_message(
        MessageRecord(
            id="m1", conversation_id="conv-1", seq=99, role="user", content="你好"
        )
    )
    second = store.append_message(
        MessageRecord(
            id="m2",
            conversation_id="conv-1",
            seq=1,
            role="assistant",
            content="在",
            refs=({"kind": "note", "id": "n1"},),
            created_at=NOW,
        )
    )

    assert (first.seq, second.seq) == (1, 2), "caller-supplied seq must be ignored"
    assert second.refs == ({"kind": "note", "id": "n1"},)
    assert [row.id for row in store.list_messages("conv-1")] == ["m1", "m2"]
    assert [row.id for row in store.list_messages("conv-1", after_seq=1)] == ["m2"]
    assert [row.id for row in store.list_messages("conv-1", limit=1)] == ["m1"]


# ---------------------------------------------------------------------------
# Runs
# ---------------------------------------------------------------------------


def test_run_round_trip_and_transition_table(store) -> None:
    _conversation(store)
    inserted = _run(store)

    fetched = store.get_run("run-1")
    assert fetched == inserted
    assert fetched.is_terminal() is False

    running = _run_to_running(store)
    assert running.state == RunState.RUNNING
    assert running.started_at == NOW

    # A stale caller (still thinks the run is queued) must lose.
    assert (
        store.transition_run(
            "run-1",
            allowed_from=frozenset({RunState.QUEUED}),
            to_state=RunState.RUNNING,
            now=NOW,
        )
        is None
    )
    # A jump the state machine forbids is refused even when asked for.
    assert (
        store.transition_run(
            "run-1",
            allowed_from=frozenset({RunState.RUNNING}),
            to_state=RunState.QUEUED,
            now=NOW,
        )
        is None
    )
    # Unknown run.
    assert (
        store.transition_run(
            "run-missing",
            allowed_from=frozenset({RunState.QUEUED}),
            to_state=RunState.RUNNING,
            now=NOW,
        )
        is None
    )


def test_list_runs_in_states(store) -> None:
    _conversation(store)
    _conversation(store, "conv-2")
    _run(store, "run-1")
    _run(store, "run-2", conversation_id="conv-2")
    _run_to_running(store, "run-2")

    queued = store.list_runs_in_states(frozenset({RunState.QUEUED}))
    active = store.list_runs_in_states(
        frozenset({RunState.QUEUED, RunState.RUNNING})
    )

    assert [record.id for record in queued] == ["run-1"]
    assert {record.id for record in active} == {"run-1", "run-2"}
    assert store.list_runs_in_states(frozenset()) == []


def test_terminal_transition_is_committed_once(store) -> None:
    _conversation(store)
    _run(store)
    _run_to_running(store)

    first = store.transition_run(
        "run-1",
        allowed_from=frozenset({RunState.RUNNING}),
        to_state=RunState.COMPLETED,
        now=NOW,
        fields={"finished_at": NOW, "finish_reason": "completed"},
    )
    second = store.transition_run(
        "run-1",
        allowed_from=frozenset({RunState.RUNNING}),
        to_state=RunState.CANCELLED,
        now=NOW,
    )

    assert first is not None and first.state == RunState.COMPLETED
    assert second is None
    assert store.get_run("run-1").state == RunState.COMPLETED


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------


def test_event_seq_is_contiguous_and_paged(store) -> None:
    _conversation(store)
    _run(store)
    _run_to_running(store)

    first = store.append_event(
        run_id="run-1", event_type=EventType.TEXT_DELTA, timestamp=NOW, payload={"text": "二"}
    )
    second = store.append_event(
        run_id="run-1", event_type=EventType.USAGE, timestamp=NOW, payload={"total": 3}
    )

    assert (first.seq, second.seq) == (1, 2)
    assert [event.seq for event in store.list_events("run-1")] == [1, 2]
    assert [event.seq for event in store.list_events("run-1", after_seq=1)] == [2]
    assert store.count_events("run-1") == 2
    assert store.get_run("run-1").last_seq == 2
    assert store.list_events("run-missing") == []


def test_exactly_one_terminal_event_and_nothing_after_it(store) -> None:
    _conversation(store)
    _run(store)
    _run_to_running(store)
    store.transition_run(
        "run-1",
        allowed_from=frozenset({RunState.RUNNING}),
        to_state=RunState.COMPLETED,
        now=NOW,
    )

    terminal = store.append_event(
        run_id="run-1",
        event_type=EventType.TERMINAL,
        timestamp=NOW,
        payload={"state": "completed"},
    )
    assert terminal.seq == 1

    with pytest.raises(DuplicateTerminalEvent):
        store.append_event(
            run_id="run-1", event_type=EventType.TERMINAL, timestamp=NOW, payload={}
        )
    with pytest.raises(RunAlreadyTerminal):
        store.append_event(
            run_id="run-1", event_type=EventType.USAGE, timestamp=NOW, payload={}
        )


def test_events_require_an_existing_run(store) -> None:
    with pytest.raises(AgentStoreError):
        store.append_event(
            run_id="run-missing", event_type=EventType.USAGE, timestamp=NOW, payload={}
        )


# ---------------------------------------------------------------------------
# Authorizations
# ---------------------------------------------------------------------------


def _grant(store, *, ttl_seconds: int = 60, ref: str = "r" * 40) -> GrantRecord:
    return store.put_grant(
        GrantRecord(
            ref=ref,
            run_id="run-1",
            action_category="note.create",
            scope={"runId": "run-1", "tool": "note.create"},
            issued_at=NOW,
            expires_at=NOW + timedelta(seconds=ttl_seconds),
        )
    )


def test_grant_is_consumed_exactly_once(store) -> None:
    _conversation(store)
    _run(store)
    grant = _grant(store)

    assert store.get_grant(grant.ref) == grant
    consumed = store.consume_grant(grant.ref, now=NOW)

    assert consumed is not None and consumed.consumed_at == NOW
    assert store.consume_grant(grant.ref, now=NOW) is None
    with pytest.raises(AgentStoreError):
        _grant(store)


def test_expired_and_unknown_grants_cannot_be_consumed(store) -> None:
    _conversation(store)
    _run(store)
    grant = _grant(store, ttl_seconds=1)

    assert store.consume_grant(grant.ref, now=NOW + timedelta(seconds=5)) is None
    assert store.consume_grant("unknown" * 6, now=NOW) is None
    assert store.get_grant(grant.ref).consumed_at is None


# ---------------------------------------------------------------------------
# Actions
# ---------------------------------------------------------------------------


def _action(store, action_id: str = "action-1", key: str = "key-1") -> ActionRecord:
    return store.record_action(
        ActionRecord(
            id=action_id,
            run_id="run-1",
            tool_name="note.create",
            command_id="cmd-1",
            idempotency_key=key,
            fingerprint="f" * 64,
            status="proposed",
            resource_ids=(),
            revisions={},
            created_at=NOW,
        )
    )


def test_action_lifecycle_stays_on_one_row(store) -> None:
    _conversation(store)
    _run(store)
    proposed = _action(store)

    assert store.get_action("action-1") == proposed
    assert store.find_action(run_id="run-1", idempotency_key="key-1") == proposed
    assert store.find_action(run_id="run-1", idempotency_key="key-2") is None

    confirmed = store.update_action("action-1", status="confirmed")
    applied = store.update_action(
        "action-1",
        status="applied",
        fields={"resource_ids": ("note-1",), "revisions": {"note-1": 3}},
    )

    assert confirmed.status == "confirmed"
    assert applied.status == "applied"
    assert applied.resource_ids == ("note-1",)
    assert applied.revisions == {"note-1": 3}
    assert store.find_action(run_id="run-1", idempotency_key="key-1").status == "applied"
    assert store.update_action("action-missing", status="applied") is None


def test_action_idempotency_key_is_unique_per_run(store) -> None:
    _conversation(store)
    _run(store)
    _action(store)

    with pytest.raises(AgentStoreError):
        _action(store, action_id="action-2", key="key-1")


# ---------------------------------------------------------------------------
# Provider calls
# ---------------------------------------------------------------------------


def test_provider_calls_keep_unknown_usage_unknown(store) -> None:
    _conversation(store)
    _run(store)

    recorded = store.record_provider_call(
        ProviderCallRecord(
            id="call-1",
            run_id="run-1",
            provider_profile_id="profile-1",
            provider="deepseek-official",
            model_id="deepseek-v4-flash",
            started_at=NOW,
            ended_at=NOW,
            status="ok",
            prompt_tokens=None,
            completion_tokens=None,
            total_tokens=None,
            usage_source="unknown",
            cost_estimate=None,
            cost_currency=None,
            price_version=None,
        )
    )

    assert store.list_provider_calls("run-1") == [recorded]
    assert recorded.usage_source == "unknown"
    assert recorded.total_tokens is None
    assert store.list_provider_calls("run-missing") == []


def test_provider_calls_in_a_window_are_ordered_and_half_open(store) -> None:
    _conversation(store)
    _run(store)

    def call(call_id: str, started_at: datetime) -> None:
        store.record_provider_call(
            ProviderCallRecord(
                id=call_id,
                run_id="run-1",
                provider_profile_id="profile-1",
                provider="deepseek-official",
                model_id="deepseek-v4-flash",
                started_at=started_at,
                ended_at=started_at,
                status="ok",
                prompt_tokens=1,
                completion_tokens=1,
                total_tokens=2,
                usage_source="provider",
                cost_estimate=None,
                cost_currency=None,
                price_version=None,
            )
        )

    call("call-early", NOW - timedelta(days=2))
    call("call-inside", NOW)
    call("call-late", NOW + timedelta(days=2))

    # ``[since, until)``: the upper bound is exclusive, so a window that ends at
    # a call's own timestamp does not include it.
    inside = store.list_provider_calls_between(since=NOW, until=NOW + timedelta(seconds=1))
    assert [record.id for record in inside] == ["call-inside"]

    everything = store.list_provider_calls_between(
        since=NOW - timedelta(days=3), until=NOW + timedelta(days=3)
    )
    assert [record.id for record in everything] == ["call-early", "call-inside", "call-late"]


# ---------------------------------------------------------------------------
# Write transactions
# ---------------------------------------------------------------------------


def test_a_write_transaction_sees_its_own_writes_before_it_commits(store) -> None:
    """One handle owns the receipt and the event of a single dispatch.

    Both implementations must let a caller read back what it wrote inside the
    handle and see it again after a clean exit: that is what lets a dispatch make
    its decisions against the transaction it is committing, instead of against a
    second connection that answers from another moment.

    Crash-atomicity is deliberately not asserted here: it is a SQLite property
    and is covered by the failure-injection tests on the real dispatcher
    (``test_governance_artifact_idempotency.py``). The in-memory store says so in
    its own docstring rather than pretending.
    """

    _conversation(store)
    _run(store)

    with store.write_transaction() as txn:
        assert txn.get_run("run-1") is not None
        assert txn.get_run("run-missing") is None
        assert txn.find_action(run_id="run-1", idempotency_key="key-1") is None
        txn.record_action(
            ActionRecord(
                id="action-1",
                run_id="run-1",
                tool_name="artifact.create",
                command_id="call-1",
                idempotency_key="key-1",
                fingerprint="f" * 64,
                status="applied",
                resource_ids=("art-1",),
                revisions={"art-1": 1},
                created_at=NOW,
            )
        )
        stored = txn.append_event(
            run_id="run-1",
            event_type=EventType.ARTIFACT_READY,
            timestamp=NOW,
            payload={"artifactId": "art-1"},
        )
        # Visible inside the transaction, at the sequence the store assigned.
        inside = txn.find_action(run_id="run-1", idempotency_key="key-1")
        assert inside is not None and inside.resource_ids == ("art-1",)
        assert stored.seq == 1

    applied = store.find_action(run_id="run-1", idempotency_key="key-1")
    assert applied is not None and applied.status == "applied"
    assert applied.revisions == {"art-1": 1}
    assert [event.type for event in store.list_events("run-1")] == [
        EventType.ARTIFACT_READY
    ]
    assert store.get_run("run-1").last_seq == 1
