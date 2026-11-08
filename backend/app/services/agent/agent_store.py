"""Persistence port for agent runs.

The tables live with W1 (``conversations``, ``messages``, ``agent_runs``,
``run_events``, ``agent_actions``, ``agent_authorizations``,
``provider_calls``); this module only declares the operations the W2 services
need, so the SQLite repository can be implemented against a written contract
instead of guessed call sites. Table shapes are requested in
``.logs/agent-tables.md``.

Design rules the port encodes:

* ``seq`` is assigned by the store, never by a caller — for run events and for
  conversation messages. A run's event stream is therefore contiguous with no
  gaps and no reordering, and two message writers cannot pick the same number.
* ``transition_run`` is compare-and-set on the current state: the caller passes
  the states it believes are still legal, the store applies the change only if
  the run is still in one of them **and** the target state is reachable under
  ``runtime_adapter.RUN_STATE_ORDER``. That is what makes "one terminal commit
  per run" a property of the storage layer rather than a convention.
* ``append_event`` refuses a second ``terminal`` event for the same run,
  refuses non-terminal events once the run is terminal, and allows the single
  terminal event to be written after the terminal state transition (that order
  is what makes the state the commit point).
* ``consume_grant`` is a single-use compare-and-set: an authorization is spent
  exactly once, even under concurrent dispatch.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Mapping, Protocol, Sequence


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class AgentStoreError(RuntimeError):
    """Base class for store contract violations."""


class DuplicateTerminalEvent(AgentStoreError):
    """A run already has its single ``terminal`` event."""


class RunAlreadyTerminal(AgentStoreError):
    """An event or state change was attempted on a finished run."""


class MessageSeqConflict(AgentStoreError):
    """Two writers produced the same message seq for one conversation."""


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ConversationRecord:
    id: str
    title: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class MessageRecord:
    id: str
    conversation_id: str
    seq: int
    role: str
    content: str
    refs: tuple[Mapping[str, object], ...] = ()
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class RunRecord:
    id: str
    conversation_id: str
    state: str
    runtime_kind: str
    config: Mapping[str, object]
    user_input: str
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    finish_reason: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    last_seq: int = 0
    context: Mapping[str, object] = field(default_factory=dict)

    def is_terminal(self) -> bool:
        from app.services.agent.runtime_adapter import TERMINAL_RUN_STATES

        return self.state in TERMINAL_RUN_STATES


@dataclass(frozen=True, slots=True)
class StoredEvent:
    run_id: str
    seq: int
    type: str
    timestamp: datetime
    payload: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class ActionRecord:
    """One dispatched write command and its committed result."""

    id: str
    run_id: str
    tool_name: str
    command_id: str
    idempotency_key: str
    fingerprint: str
    status: str
    resource_ids: tuple[str, ...]
    revisions: Mapping[str, int]
    created_at: datetime


@dataclass(frozen=True, slots=True)
class GrantRecord:
    """A single-use authorization bound to a run, category and scope."""

    ref: str
    run_id: str
    action_category: str
    scope: Mapping[str, object]
    issued_at: datetime
    expires_at: datetime
    consumed_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class ProviderCallRecord:
    id: str
    run_id: str
    provider_profile_id: str
    provider: str
    model_id: str
    started_at: datetime
    ended_at: datetime | None
    status: str
    prompt_tokens: int | None
    completion_tokens: int | None
    total_tokens: int | None
    usage_source: str
    cost_estimate: float | None
    cost_currency: str | None
    price_version: str | None


# ---------------------------------------------------------------------------
# Port
# ---------------------------------------------------------------------------


class AgentStore(Protocol):
    """Persistence operations W2 needs. Implemented by W1 for SQLite."""

    # -- conversations ---------------------------------------------------
    def create_conversation(self, record: ConversationRecord) -> ConversationRecord: ...

    def get_conversation(self, conversation_id: str) -> ConversationRecord | None: ...

    def append_message(self, record: MessageRecord) -> MessageRecord:
        """Append with the next per-conversation ``seq``; the store assigns it."""
        ...

    def list_messages(
        self, conversation_id: str, *, after_seq: int = 0, limit: int = 50
    ) -> Sequence[MessageRecord]: ...

    # -- runs ------------------------------------------------------------
    def insert_run(self, record: RunRecord) -> RunRecord: ...

    def get_run(self, run_id: str) -> RunRecord | None: ...

    def transition_run(
        self,
        run_id: str,
        *,
        allowed_from: frozenset[str],
        to_state: str,
        now: datetime,
        fields: Mapping[str, object] | None = None,
    ) -> RunRecord | None:
        """Compare-and-set the state; ``None`` means the run moved on already."""
        ...

    def list_runs_in_states(self, states: frozenset[str]) -> Sequence[RunRecord]: ...

    # -- events ----------------------------------------------------------
    def append_event(
        self,
        *,
        run_id: str,
        event_type: str,
        timestamp: datetime,
        payload: Mapping[str, object],
    ) -> StoredEvent: ...

    def list_events(
        self, run_id: str, *, after_seq: int = 0, limit: int = 100
    ) -> Sequence[StoredEvent]: ...

    def count_events(self, run_id: str) -> int: ...

    # -- authorizations ---------------------------------------------------
    def put_grant(self, record: GrantRecord) -> GrantRecord: ...

    def get_grant(self, ref: str) -> GrantRecord | None: ...

    def consume_grant(self, ref: str, *, now: datetime) -> GrantRecord | None:
        """Spend the grant once. ``None`` when missing, expired or already spent."""
        ...

    # -- actions ----------------------------------------------------------
    def record_action(self, record: ActionRecord) -> ActionRecord: ...

    def get_action(self, action_id: str) -> ActionRecord | None: ...

    def update_action(
        self, action_id: str, *, status: str, fields: Mapping[str, object] | None = None
    ) -> ActionRecord | None:
        """Replace the mutable part of an action record (status, results)."""
        ...

    def find_action(self, *, run_id: str, idempotency_key: str) -> ActionRecord | None: ...

    # -- provider calls ---------------------------------------------------
    def record_provider_call(self, record: ProviderCallRecord) -> ProviderCallRecord: ...

    def list_provider_calls(self, run_id: str) -> Sequence[ProviderCallRecord]: ...
