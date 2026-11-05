"""Deterministic in-memory implementation of :class:`AgentStore`.

Scope: tests and local composition only. It is **not** durable and must never
be presented as production persistence — the process losing it is exactly the
restart case the run service has to converge to ``interrupted``. W1 owns the
SQLite implementation; this class exists so the state machine, paging,
authorization and dispatch rules can be tested for real today.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from threading import RLock
from typing import Iterable, Mapping, Sequence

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
    StoredEvent,
)
from app.services.agent.runtime_adapter import (
    RUN_STATE_ORDER,
    TERMINAL_RUN_STATES,
    EventType,
    RunState,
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

    # -- runs ------------------------------------------------------------
    def insert_run(self, record: RunRecord) -> RunRecord:
        with self._lock:
            if record.id in self._runs:
                raise AgentStoreError(f"run {record.id} already exists")
            self._runs[record.id] = record
            self._events.setdefault(record.id, [])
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
        with self._lock:
            current = self._runs.get(run_id)
            if current is None or current.state not in allowed_from:
                return None
            if to_state not in RUN_STATE_ORDER[RunState(current.state)]:
                # The table is the contract; a store must not allow a jump the
                # state machine forbids even if a caller asks for it.
                return None
            changes: dict[str, object] = dict(fields or {})
            changes["state"] = to_state
            changes["updated_at"] = now
            updated = replace(current, **changes)
            self._runs[run_id] = updated
            return updated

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

    # -- provider calls ---------------------------------------------------
    def record_provider_call(self, record: ProviderCallRecord) -> ProviderCallRecord:
        with self._lock:
            self._provider_calls.setdefault(record.run_id, []).append(record)
            return record

    def list_provider_calls(self, run_id: str) -> Sequence[ProviderCallRecord]:
        with self._lock:
            return list(self._provider_calls.get(run_id, ()))

    # -- test helpers ------------------------------------------------------
    def events_for(self, run_id: str) -> Iterable[StoredEvent]:
        with self._lock:
            return list(self._events.get(run_id, ()))
