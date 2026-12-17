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
* ``settle_run`` can commit the terminal event and transcript with the run state.
  ``append_event`` rejects duplicate terminal events and non-terminal writes
  after settlement.
* ``consume_grant`` is a single-use compare-and-set: an authorization is spent
  exactly once, even under concurrent dispatch.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Protocol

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


class DeliveryAlreadyMade(AgentStoreError):
    """A message carrying this delivery's receipt is already in the conversation.

    Raised by :meth:`AgentStore.insert_run_exclusive` from inside the same
    transaction as the receipt check, so two deliveries that both read "not sent
    yet" before either wrote its receipt cannot both insert a run. ``run_id`` is
    the run the committed receipt names, which is the run the refused caller must
    replay instead of sending again.
    """

    def __init__(self, message: str, *, run_id: str | None = None) -> None:
        super().__init__(message)
        self.run_id = run_id


class ConversationBusy(AgentStoreError):
    """The conversation already has a run in an active state.

    Raised by :meth:`AgentStore.insert_run_exclusive` from inside the same
    transaction as the insert, so two concurrent sends cannot both pass a check
    that ran before the write. ``run_id`` names the run that blocks the new one:
    the client needs it to offer "stop that run" instead of a dead end, because a
    hung runtime keeps the run active until someone cancels it.
    """

    def __init__(self, message: str, *, run_id: str | None = None) -> None:
        super().__init__(message)
        self.run_id = run_id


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
class MessageRefKey:
    """The one ref that makes a message a delivery's receipt.

    A command that must send once passes the ref it cannot repeat — the ref kind,
    the field inside it, and the value — and the store refuses an insert whose
    conversation already carries that ref. The identity stays with the command
    that owns it; the store only reads it.
    """

    kind: str
    key: str
    value: str


#: Ref kind the run command appends to the user message of every run it writes.
RUN_INPUT_REF_KIND = "agent_run_input"


def run_id_from_refs(refs: object) -> str | None:
    """The run id named by a message's own ``agent_run_input`` ref, or ``None``.

    A message is written with its run's id already known, so the id lives there
    rather than in the caller that could not know it before the run existed.
    """

    if not isinstance(refs, (list, tuple)):
        return None
    for ref in refs:
        if isinstance(ref, Mapping) and ref.get("kind") == RUN_INPUT_REF_KIND:
            run_id = ref.get("runId")
            if isinstance(run_id, str) and run_id:
                return run_id
    return None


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
    http_status: int | None = None
    provider_code: str | None = None

    def is_terminal(self) -> bool:
        from app.services.agent.runtime_adapter import TERMINAL_RUN_STATES

        return self.state in TERMINAL_RUN_STATES

    def terminal_event_payload(self, details: Mapping[str, object]) -> dict[str, object]:
        if not self.is_terminal():
            raise AgentStoreError(f"cannot append a terminal event for run in {self.state}")
        payload = {**details, "state": self.state}
        if self.error_code is not None:
            payload["errorCode"] = self.error_code
        if self.error_message is not None:
            payload["errorMessage"] = self.error_message
        return payload

    def with_terminal_event(self, event: StoredEvent) -> RunRecord:
        status = event.payload.get("httpStatus")
        provider_code = event.payload.get("providerCode")
        return replace(
            self,
            last_seq=event.seq,
            http_status=status if isinstance(status, int) else None,
            provider_code=provider_code if isinstance(provider_code, str) else None,
        )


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
    """One settled model call, as accounting stores it.

    ``source`` says which kind of call this was: one a run made, or a direct one
    that no run made and that therefore has no ``run_id``. The two are told apart
    here rather than by which column happens to be null, so a reader never has to
    guess, and an existing row keeps meaning ``agent_run``.
    """

    id: str
    run_id: str | None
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
    source: str = "agent_run"
    cached_tokens: int | None = None


# ---------------------------------------------------------------------------
# Port
# ---------------------------------------------------------------------------


class WriteTransaction(Protocol):
    """One store-owned write transaction (``AgentStore.write_transaction``).

    The dispatcher's last steps (replay re-check, execute, receipt, announced
    event) have to be **one** commit: a card whose receipt or ``artifact_ready``
    event is written separately can be announced twice, or exist with nothing for
    a retry to replay. The order and the rules stay with the dispatcher; this
    handle only gives it a transaction whose boundaries the store owns.

    Implementations must not commit or roll back on their own: the context
    manager that produced the handle decides, so a raising handler leaves no
    half-written receipt behind.
    """

    def connection(self) -> object | None:
        """The store's own connection, or ``None`` when it has no database.

        A write that must insert its row in the same commit (``artifact.create``)
        passes this handle to its domain service instead of opening a second
        connection: a second writer would either block on the lock this
        transaction holds or commit out of step with its receipt.
        """
        ...

    def get_run(self, run_id: str) -> RunRecord | None:
        """Read the run row inside the transaction (state re-check)."""
        ...

    def get_action(self, action_id: str) -> ActionRecord | None: ...

    def put_grant(self, record: GrantRecord) -> GrantRecord: ...

    def find_action(
        self, *, run_id: str, idempotency_key: str
    ) -> ActionRecord | None: ...

    def record_action(self, record: ActionRecord) -> ActionRecord: ...

    def update_action(
        self, action_id: str, *, status: str, fields: Mapping[str, object] | None = None
    ) -> ActionRecord | None: ...

    def append_event(
        self,
        *,
        run_id: str,
        event_type: str,
        timestamp: datetime,
        payload: Mapping[str, object],
    ) -> StoredEvent: ...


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

    def list_recent_messages(
        self, conversation_id: str, *, limit: int = 50
    ) -> Sequence[MessageRecord]:
        """The newest ``limit`` messages, oldest first.

        A separate operation from :meth:`list_messages` because prompt history
        needs the *tail* of a conversation: paging forwards would read the whole
        log to find it, which makes a long conversation cost more than a short
        one. The store reads at most ``limit`` rows either direction.
        """
        ...

    # -- runs ------------------------------------------------------------
    def insert_run(self, record: RunRecord) -> RunRecord: ...

    def insert_run_exclusive(
        self,
        record: RunRecord,
        *,
        message: MessageRecord | None = None,
        unique_ref: MessageRefKey | None = None,
    ) -> RunRecord:
        """Insert a run unless the conversation refuses it, atomically.

        One conversation has at most one run in ``queued``/``running``/
        ``awaiting_confirmation``. This is the same operation as :meth:`insert_run`
        plus that rule, evaluated atomically with the insert; callers that are not
        a new user turn (tests, fixtures) may keep using ``insert_run``.

        ``message`` is the run's own user turn, written in the same transaction so
        a run can never exist without it. ``unique_ref`` is the receipt a command
        that must deliver once cannot repeat: a matching message in the same
        conversation refuses the insert with :class:`DeliveryAlreadyMade` instead
        of writing a second run. Both checks and both inserts share one write
        transaction, so neither can be decided from a moment another writer has
        already moved on from.
        """
        ...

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
        """CAS with an optional transcript and terminal event in one commit.

        A terminal event payload is accepted only for a terminal target. A lost
        CAS writes nothing. Failure to persist any part rolls back the settlement.
        """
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

    def list_artifact_event_payloads(
        self, conversation_id: str
    ) -> Sequence[Mapping[str, object]]:
        """``artifact_ready`` payloads from every run of one conversation.

        A narrow read for restoring cards after a refresh (including a database
        written before assistant-message refs carried artifact ids). It must not
        read the conversation transcript; callers combine it with the message
        refs they already have.
        """
        ...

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

    # -- write transactions -----------------------------------------------
    def write_transaction(self) -> AbstractContextManager[WriteTransaction]:
        """One write transaction, committed on a clean exit and rolled back on error.

        The SQLite store gives a real ``BEGIN IMMEDIATE`` transaction, so a
        dispatch that runs inside it commits its row, its receipt and its event
        together and cannot interleave with the run's terminal transition. The
        in-memory store yields a delegating handle without that guarantee (it has
        no database); services must not assume crash-atomicity there.
        """
        ...

    # -- provider calls ---------------------------------------------------
    def record_provider_call(self, record: ProviderCallRecord) -> ProviderCallRecord: ...

    def list_provider_calls(self, run_id: str) -> Sequence[ProviderCallRecord]: ...

    def list_provider_calls_between(
        self, *, since: datetime, until: datetime
    ) -> Sequence[ProviderCallRecord]:
        """Every call started in ``[since, until)``, oldest first (aggregation)."""
        ...
