"""Deterministic in-memory implementation of :class:`AgentStore`.

Scope: tests and local composition only. It is **not** durable and must never
be presented as production persistence — the process losing it is exactly the
restart case the run service has to converge to ``interrupted``. W1 owns the
SQLite implementation; this class exists so the state machine, paging,
authorization and dispatch rules can be tested for real today.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime
from threading import RLock

from app.services.agent.agent_store import (
    ActionRecord,
    AgentStoreError,
    ConversationBusy,
    ConversationRecord,
    DeliveryAlreadyMade,
    DuplicateTerminalEvent,
    GrantRecord,
    MessageRecord,
    MessageRefKey,
    ProviderCallRecord,
    RunAlreadyTerminal,
    RunRecord,
    StoredEvent,
    run_id_from_refs,
)
from app.services.agent.runtime_adapter import (
    ACTIVE_RUN_STATES,
    RUN_STATE_ORDER,
    TERMINAL_RUN_STATES,
    EventType,
    RunState,
)


class _MemoryWriteTransaction:
    """Delegating ``WriteTransaction`` for the store that has no database.

    It serializes the caller's ordinary store operations under a reentrant lock.
    A process that dies loses the store. Only SQLite can guarantee durability.
    """

    def __init__(self, store: MemoryAgentStore) -> None:
        self._store = store

    def connection(self) -> None:
        return None

    def get_run(self, run_id: str) -> RunRecord | None:
        return self._store.get_run(run_id)

    def get_action(self, action_id: str) -> ActionRecord | None:
        return self._store.get_action(action_id)

    def put_grant(self, record: GrantRecord) -> GrantRecord:
        return self._store.put_grant(record)

    def find_action(
        self, *, run_id: str, idempotency_key: str
    ) -> ActionRecord | None:
        return self._store.find_action(
            run_id=run_id, idempotency_key=idempotency_key
        )

    def record_action(self, record: ActionRecord) -> ActionRecord:
        return self._store.record_action(record)

    def update_action(
        self, action_id: str, *, status: str, fields: Mapping[str, object] | None = None
    ) -> ActionRecord | None:
        return self._store.update_action(action_id, status=status, fields=fields)

    def append_event(
        self,
        *,
        run_id: str,
        event_type: str,
        timestamp: datetime,
        payload: Mapping[str, object],
    ) -> StoredEvent:
        return self._store.append_event(
            run_id=run_id,
            event_type=event_type,
            timestamp=timestamp,
            payload=payload,
        )


class MemoryAgentStore:
    """Thread-safe, process-local store with the same contract as the SQLite one."""

    persistence = "memory"

    def __init__(self) -> None:
        self._lock = RLock()
        self._conversations: dict[str, ConversationRecord] = {}
        self._messages: dict[str, list[MessageRecord]] = {}
        self._runs: dict[str, RunRecord] = {}
        self._events: dict[str, list[StoredEvent]] = {}
        self._grants: dict[str, GrantRecord] = {}
        self._actions: dict[tuple[str, str], ActionRecord] = {}
        self._actions_by_id: dict[str, ActionRecord] = {}
        self._provider_calls: dict[str, list[ProviderCallRecord]] = {}

    # -- conversations ---------------------------------------------------
    def create_conversation(self, record: ConversationRecord) -> ConversationRecord:
        with self._lock:
            if record.id in self._conversations:
                raise AgentStoreError(f"conversation {record.id} already exists")
            self._conversations[record.id] = record
            self._messages.setdefault(record.id, [])
            return record

    def get_conversation(self, conversation_id: str) -> ConversationRecord | None:
        with self._lock:
            return self._conversations.get(conversation_id)

    def append_message(self, record: MessageRecord) -> MessageRecord:
        with self._lock:
            return self._append_locked(record)

    def _append_locked(self, record: MessageRecord) -> MessageRecord:
        messages = self._messages.setdefault(record.conversation_id, [])
        # The store assigns seq; a caller-supplied value is ignored so two
        # writers can never pick the same number silently.
        seq = (messages[-1].seq + 1) if messages else 1
        stored = replace(record, seq=seq)
        messages.append(stored)
        return stored

    def list_messages(
        self, conversation_id: str, *, after_seq: int = 0, limit: int = 50
    ) -> Sequence[MessageRecord]:
        with self._lock:
            rows = self._messages.get(conversation_id, [])
            return [row for row in rows if row.seq > after_seq][:limit]

    def list_recent_messages(
        self, conversation_id: str, *, limit: int = 50
    ) -> Sequence[MessageRecord]:
        with self._lock:
            rows = self._messages.get(conversation_id, [])
            return list(rows[-limit:]) if limit > 0 else []

    # -- runs ------------------------------------------------------------
    def insert_run(self, record: RunRecord) -> RunRecord:
        with self._lock:
            if record.id in self._runs:
                raise AgentStoreError(f"run {record.id} already exists")
            self._runs[record.id] = record
            self._events.setdefault(record.id, [])
            return record

    def insert_run_exclusive(
        self,
        record: RunRecord,
        *,
        message: MessageRecord | None = None,
        unique_ref: MessageRefKey | None = None,
    ) -> RunRecord:
        with self._lock:
            if unique_ref is not None:
                delivered = next(
                    (
                        row
                        for row in self._messages.get(record.conversation_id, [])
                        if any(
                            ref.get("kind") == unique_ref.kind
                            and ref.get(unique_ref.key) == unique_ref.value
                            for ref in row.refs
                        )
                    ),
                    None,
                )
                if delivered is not None:
                    raise DeliveryAlreadyMade(
                        f"conversation {record.conversation_id} already carries "
                        f"{unique_ref.kind} {unique_ref.value}",
                        run_id=run_id_from_refs(delivered.refs),
                    )
            blocking = next(
                (
                    run
                    for run in self._runs.values()
                    if run.conversation_id == record.conversation_id
                    and run.state in ACTIVE_RUN_STATES
                ),
                None,
            )
            if blocking is not None:
                raise ConversationBusy(
                    f"conversation {record.conversation_id} already has an active run",
                    run_id=blocking.id,
                )
            if record.id in self._runs:
                raise AgentStoreError(f"run {record.id} already exists")
            self._runs[record.id] = record
            self._events.setdefault(record.id, [])
            if message is not None:
                self._append_locked(message)
            return record

    def get_run(self, run_id: str) -> RunRecord | None:
        with self._lock:
            return self._runs.get(run_id)

    def transition_run(
        self,
        run_id: str,
        *,
        allowed_from: frozenset[str],
        to_state: str,
        now: datetime,
        fields: Mapping[str, object] | None = None,
    ) -> RunRecord | None:
        updated, _ = self.settle_run(
            run_id, allowed_from=allowed_from, to_state=to_state, now=now, fields=fields,
        )
        return updated

    def settle_run(
        self,
        run_id: str,
        *,
        allowed_from: frozenset[str],
        to_state: str,
        now: datetime,
        fields: Mapping[str, object] | None,
        message: MessageRecord | None = None,
        terminal_event: Mapping[str, object] | None = None,
    ) -> tuple[RunRecord | None, MessageRecord | None]:
        with self._lock:
            return self._settle_locked(
                run_id,
                allowed_from=allowed_from,
                to_state=to_state,
                now=now,
                fields=fields,
                message=message,
                terminal_event=terminal_event,
            )

    def _settle_locked(
        self,
        run_id: str,
        *,
        allowed_from: frozenset[str],
        to_state: str,
        now: datetime,
        fields: Mapping[str, object] | None,
        message: MessageRecord | None,
        terminal_event: Mapping[str, object] | None,
    ) -> tuple[RunRecord | None, MessageRecord | None]:
        current = self._runs.get(run_id)
        if current is None or current.state not in allowed_from:
            return None, None
        if to_state not in RUN_STATE_ORDER[RunState(current.state)]:
            # The table is the contract; a store must not allow a jump the
            # state machine forbids even if a caller asks for it.
            return None, None
        stored_message: MessageRecord | None = None
        if message is not None:
            if message.conversation_id not in self._conversations:
                raise AgentStoreError(
                    f"unknown conversation {message.conversation_id}"
                )
            rows = self._messages.get(message.conversation_id, ())
            stored_message = replace(message, seq=len(rows) + 1)
        changes: dict[str, object] = dict(fields or {})
        changes["state"] = to_state
        changes["updated_at"] = now
        updated = replace(current, **changes)
        if terminal_event is not None:
            event = self.append_event(
                run_id=run_id, event_type=EventType.TERMINAL, timestamp=now,
                payload=updated.terminal_event_payload(terminal_event),
            )
            updated = updated.with_terminal_event(event)
        if stored_message is not None:
            self._messages.setdefault(stored_message.conversation_id, []).append(stored_message)
        self._runs[run_id] = updated
        return updated, stored_message

    def list_runs_in_states(self, states: frozenset[str]) -> Sequence[RunRecord]:
        with self._lock:
            return [run for run in self._runs.values() if run.state in states]

    # -- events ----------------------------------------------------------
    def append_event(
        self,
        *,
        run_id: str,
        event_type: str,
        timestamp: datetime,
        payload: Mapping[str, object],
    ) -> StoredEvent:
        with self._lock:
            run = self._runs.get(run_id)
            if run is None:
                raise AgentStoreError(f"unknown run {run_id}")
            events = self._events.setdefault(run_id, [])
            if event_type == EventType.TERMINAL:
                if any(event.type == EventType.TERMINAL for event in events):
                    raise DuplicateTerminalEvent(
                        f"run {run_id} already has a terminal event"
                    )
            elif run.state in TERMINAL_RUN_STATES:
                raise RunAlreadyTerminal(f"run {run_id} is {run.state}")
            seq = events[-1].seq + 1 if events else 1
            stored = StoredEvent(
                run_id=run_id,
                seq=seq,
                type=str(event_type),
                timestamp=timestamp,
                payload=dict(payload),
            )
            events.append(stored)
            self._runs[run_id] = replace(run, last_seq=seq, updated_at=timestamp)
            return stored

    def list_events(
        self, run_id: str, *, after_seq: int = 0, limit: int = 100
    ) -> Sequence[StoredEvent]:
        with self._lock:
            rows = self._events.get(run_id, [])
            return [row for row in rows if row.seq > after_seq][:limit]

    def count_events(self, run_id: str) -> int:
        with self._lock:
            return len(self._events.get(run_id, []))

    def list_artifact_event_payloads(
        self, conversation_id: str
    ) -> Sequence[Mapping[str, object]]:
        with self._lock:
            runs = sorted(
                (run for run in self._runs.values() if run.conversation_id == conversation_id),
                key=lambda run: (run.created_at, run.id),
            )
            payloads: list[Mapping[str, object]] = []
            for run in runs:
                for event in self._events.get(run.id, []):
                    if event.type != EventType.ARTIFACT_READY.value:
                        continue
                    payloads.append(dict(event.payload))
            return payloads

    # -- authorizations ---------------------------------------------------
    def put_grant(self, record: GrantRecord) -> GrantRecord:
        with self._lock:
            if record.ref in self._grants:
                raise AgentStoreError("authorization ref collision")
            self._grants[record.ref] = record
            return record

    def get_grant(self, ref: str) -> GrantRecord | None:
        with self._lock:
            return self._grants.get(ref)

    def consume_grant(self, ref: str, *, now: datetime) -> GrantRecord | None:
        with self._lock:
            grant = self._grants.get(ref)
            if grant is None or grant.consumed_at is not None or grant.expires_at <= now:
                return None
            consumed = replace(grant, consumed_at=now)
            self._grants[ref] = consumed
            return consumed

    # -- actions ----------------------------------------------------------
    def record_action(self, record: ActionRecord) -> ActionRecord:
        with self._lock:
            key = (record.run_id, record.idempotency_key)
            if key in self._actions:
                raise AgentStoreError("action idempotency key already recorded")
            if record.id in self._actions_by_id:
                raise AgentStoreError("action id already recorded")
            self._actions[key] = record
            self._actions_by_id[record.id] = record
            return record

    def get_action(self, action_id: str) -> ActionRecord | None:
        with self._lock:
            return self._actions_by_id.get(action_id)

    def update_action(
        self, action_id: str, *, status: str, fields: Mapping[str, object] | None = None
    ) -> ActionRecord | None:
        with self._lock:
            current = self._actions_by_id.get(action_id)
            if current is None:
                return None
            changes: dict[str, object] = dict(fields or {})
            changes["status"] = status
            updated = replace(current, **changes)
            self._actions_by_id[action_id] = updated
            self._actions[(updated.run_id, updated.idempotency_key)] = updated
            return updated

    def find_action(self, *, run_id: str, idempotency_key: str) -> ActionRecord | None:
        with self._lock:
            return self._actions.get((run_id, idempotency_key))

    # -- write transactions -----------------------------------------------
    @contextmanager
    def write_transaction(self) -> Iterator[_MemoryWriteTransaction]:
        """A delegating handle; see the class docstring for what it cannot promise."""

        with self._lock:
            yield _MemoryWriteTransaction(self)

    # -- provider calls ---------------------------------------------------
    def record_provider_call(self, record: ProviderCallRecord) -> ProviderCallRecord:
        with self._lock:
            self._provider_calls.setdefault(record.run_id, []).append(record)
            return record

    def list_provider_calls(self, run_id: str) -> Sequence[ProviderCallRecord]:
        with self._lock:
            return list(self._provider_calls.get(run_id, ()))

    def list_provider_calls_between(
        self, *, since: datetime, until: datetime
    ) -> Sequence[ProviderCallRecord]:
        with self._lock:
            calls = [
                call
                for calls in self._provider_calls.values()
                for call in calls
                if since <= call.started_at < until
            ]
        return sorted(calls, key=lambda call: (call.started_at, call.id))

    # -- test helpers ------------------------------------------------------
    def events_for(self, run_id: str) -> Iterable[StoredEvent]:
        with self._lock:
            return list(self._events.get(run_id, ()))
