"""SQLite implementation of the W2 ``AgentStore`` port.

Layering, and why this file is here instead of in ``app/storage``:

* the SQL lives in ``app/storage/agent_repository.py`` (W1 owns it, gates G1/G8);
* the records it must return (``RunRecord``, ``StoredEvent``, …) are W2's
  contract in ``app/services/agent/agent_store.py``;
* gate **G1 forbids ``app/storage`` from importing ``app.services``**, and the
  baseline may only shrink, so the adapter that maps rows to those records
  cannot live under ``app/storage`` without a governance change. It therefore
  sits in the application layer, outside W2's ``services/agent/**`` directory,
  and contains no business rule of its own.

What it does own: the transaction boundaries (one ``BEGIN IMMEDIATE`` per
write, commit only after every row of that write is in place) and the
translation of database constraint violations into the port's error types.

Contract points implemented here, matching ``memory_store.MemoryAgentStore``:

* ``seq`` is assigned by the store, never by the caller (messages, run events);
* ``transition_run`` is compare-and-set: the caller's ``allowed_from`` set and
  the ``RUN_STATE_ORDER`` table must both allow it, and the UPDATE itself is
  guarded by the observed state, so two terminal commits cannot both win;
* ``append_event`` allows exactly one ``terminal`` event per run and refuses any
  event once the run is terminal (the database enforces both as well);
* ``consume_grant`` is a single conditional UPDATE: one winner, ever;
* reads use a read-only connection and never create, migrate or write the file.

Deliberate, documented differences from the in-memory store:

* the SQLite store enforces the foreign keys from the table design, so
  ``insert_run`` for an unknown conversation fails instead of creating an
  orphan; ``append_message.created_at`` is required by the column and defaults
  to "now" when the caller leaves it out.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

from app.services.agent.agent_store import (
    ActionRecord,
    AgentStoreError,
    ConversationBusy,
    ConversationRecord,
    DuplicateTerminalEvent,
    GrantRecord,
    MessageRecord,
    MessageSeqConflict,
    ProviderCallRecord,
    RunAlreadyTerminal,
    RunRecord,
    StoredEvent,
)
from app.services.agent.runtime_adapter import (
    ACTIVE_RUN_STATES,
    RUN_STATE_ORDER,
    TERMINAL_RUN_STATES,
    EventType,
    RunState,
)
from app.storage import agent_repository as repo
from app.storage.database import connection, readonly_connection

TERMINAL_EVENT = str(EventType.TERMINAL)


# ---------------------------------------------------------------------------
# Value conversion
# ---------------------------------------------------------------------------


def _text(value: datetime | None) -> str | None:
    if value is None:
        return None
    aware = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    return aware.astimezone(UTC).isoformat()


def _time(value: str | None) -> datetime | None:
    return None if value is None else datetime.fromisoformat(value)


def _dump(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _load(text: str | None, fallback: Any) -> Any:
    if not text:
        return fallback
    return json.loads(text)


# ---------------------------------------------------------------------------
# Row → record mapping
# ---------------------------------------------------------------------------


def _conversation(row: Mapping[str, Any]) -> ConversationRecord:
    return ConversationRecord(
        id=row["id"],
        title=row["title"],
        created_at=_time(row["created_at"]),  # type: ignore[arg-type]
        updated_at=_time(row["updated_at"]),  # type: ignore[arg-type]
    )


def _message(row: Mapping[str, Any]) -> MessageRecord:
    return MessageRecord(
        id=row["id"],
        conversation_id=row["conversation_id"],
        seq=int(row["seq"]),
        role=row["role"],
        content=row["content"],
        refs=tuple(_load(row["refs_json"], [])),
        created_at=_time(row["created_at"]),
    )


def _run(row: Mapping[str, Any]) -> RunRecord:
    return RunRecord(
        id=row["id"],
        conversation_id=row["conversation_id"],
        state=row["state"],
        runtime_kind=row["runtime_kind"],
        config=_load(row["config_json"], {}),
        user_input=row["user_input"],
        created_at=_time(row["created_at"]),  # type: ignore[arg-type]
        updated_at=_time(row["updated_at"]),  # type: ignore[arg-type]
        started_at=_time(row["started_at"]),
        finished_at=_time(row["finished_at"]),
        finish_reason=row["finish_reason"],
        error_code=row["error_code"],
        error_message=row["error_message"],
        last_seq=int(row["last_seq"]),
        context=_load(row["context_json"], {}),
    )


def _event(row: Mapping[str, Any]) -> StoredEvent:
    return StoredEvent(
        run_id=row["run_id"],
        seq=int(row["seq"]),
        type=row["type"],
        timestamp=_time(row["timestamp"]),  # type: ignore[arg-type]
        payload=_load(row["payload_json"], {}),
    )


def _action(row: Mapping[str, Any]) -> ActionRecord:
    return ActionRecord(
        id=row["id"],
        run_id=row["run_id"],
        tool_name=row["tool_name"],
        command_id=row["command_id"],
        idempotency_key=row["idempotency_key"],
        fingerprint=row["fingerprint"],
        status=row["status"],
        resource_ids=tuple(_load(row["resource_ids_json"], [])),
        revisions={key: int(value) for key, value in _load(row["revisions_json"], {}).items()},
        created_at=_time(row["created_at"]),  # type: ignore[arg-type]
    )


def _grant(row: Mapping[str, Any]) -> GrantRecord:
    return GrantRecord(
        ref=row["ref"],
        run_id=row["run_id"],
        action_category=row["action_category"],
        scope=_load(row["scope_json"], {}),
        issued_at=_time(row["issued_at"]),  # type: ignore[arg-type]
        expires_at=_time(row["expires_at"]),  # type: ignore[arg-type]
        consumed_at=_time(row["consumed_at"]),
    )


def _provider_call(row: Mapping[str, Any]) -> ProviderCallRecord:
    return ProviderCallRecord(
        id=row["id"],
        run_id=row["run_id"],
        provider_profile_id=row["provider_profile_id"],
        provider=row["provider"],
        model_id=row["model_id"],
        started_at=_time(row["started_at"]),  # type: ignore[arg-type]
        ended_at=_time(row["ended_at"]),
        status=row["status"],
        prompt_tokens=row["prompt_tokens"],
        completion_tokens=row["completion_tokens"],
        total_tokens=row["total_tokens"],
        usage_source=row["usage_source"],
        cost_estimate=row["cost_estimate"],
        cost_currency=row["cost_currency"],
        price_version=row["price_version"],
    )


def create_conversation_in_tx(
    conn: sqlite3.Connection,
    *,
    conversation_id: str,
    title: str,
    created_at: str,
    updated_at: str,
) -> None:
    """Create a conversation on a caller-owned connection (no begin/commit).

    A study-thread create command binds thread + artifact note + conversation in
    one SQLite transaction. This is the composable entry the thread service uses;
    the public store method keeps owning its own ``BEGIN IMMEDIATE``.
    """
    repo.insert_conversation(
        conn,
        id=conversation_id,
        title=title,
        created_at=created_at,
        updated_at=updated_at,
    )


def record_action_in_tx(
    conn: sqlite3.Connection, record: ActionRecord
) -> ActionRecord:
    """Insert one APPLIED receipt on a caller-owned connection.

    No begin/commit: the dispatch owns the transaction that also writes the
    artifact row and its ``artifact_ready`` event, so the three either land
    together or not at all. The public store method keeps owning its own
    ``BEGIN IMMEDIATE`` for callers that are not in a transaction.
    """
    try:
        repo.insert_action(
            conn,
            id=record.id,
            run_id=record.run_id,
            tool_name=record.tool_name,
            command_id=record.command_id,
            idempotency_key=record.idempotency_key,
            fingerprint=record.fingerprint,
            status=record.status,
            resource_ids_json=_dump(list(record.resource_ids)),
            revisions_json=_dump(
                {key: int(value) for key, value in record.revisions.items()}
            ),
            created_at=_text(record.created_at),  # type: ignore[arg-type]
        )
    except sqlite3.IntegrityError as exc:
        message = str(exc)
        if "FOREIGN KEY" in message:
            raise AgentStoreError(f"unknown run {record.run_id}") from exc
        if "agent_actions.run_id, agent_actions.idempotency_key" in message:
            raise AgentStoreError("action idempotency key already recorded") from exc
        raise AgentStoreError("action id already recorded") from exc
    return record


def update_action_in_tx(
    conn: sqlite3.Connection,
    action_id: str,
    *,
    status: str,
    fields: Mapping[str, object] | None = None,
) -> ActionRecord | None:
    """Replace the mutable part of a receipt on a caller-owned connection."""
    extra = dict(fields or {})
    unknown = set(extra) - {"resource_ids", "revisions"}
    if unknown:
        raise ValueError(f"unknown action fields: {sorted(unknown)}")
    resource_ids = extra.get("resource_ids")
    revisions = extra.get("revisions")
    row = repo.update_action(
        conn,
        action_id,
        status=str(status),
        resource_ids_json=None if resource_ids is None else _dump(list(resource_ids)),  # type: ignore[arg-type]
        revisions_json=None
        if revisions is None
        else _dump({key: int(value) for key, value in dict(revisions).items()}),  # type: ignore[arg-type]
    )
    return None if row is None else _action(row)


def append_event_in_tx(
    conn: sqlite3.Connection,
    *,
    run_id: str,
    event_type: str,
    timestamp: datetime,
    payload: Mapping[str, object],
) -> StoredEvent:
    """Append one run event on a caller-owned connection.

    Same rules as :meth:`SqliteAgentStore.append_event` (one ``terminal`` event
    per run, nothing after it, ``seq`` assigned by the store) and, importantly,
    the same ``seq`` source: reading ``MAX(seq)`` inside the writer's own
    transaction is what keeps a dispatch event contiguous with the run state it
    is ordered against.
    """
    kind = str(event_type)
    run = repo.get_run(conn, run_id)
    if run is None:
        raise AgentStoreError(f"unknown run {run_id}")
    if kind == TERMINAL_EVENT:
        if repo.has_terminal_event(conn, run_id):
            raise DuplicateTerminalEvent(f"run {run_id} already has a terminal event")
    elif run["state"] in TERMINAL_RUN_STATES:
        raise RunAlreadyTerminal(f"run {run_id} is {run['state']}")
    seq = repo.next_event_seq(conn, run_id)
    try:
        repo.insert_run_event(
            conn,
            run_id=run_id,
            seq=seq,
            type=kind,
            timestamp=_text(timestamp),  # type: ignore[arg-type]
            payload_json=_dump(dict(payload)),
        )
    except sqlite3.IntegrityError as exc:
        message = str(exc)
        if "terminal" in message:
            raise DuplicateTerminalEvent(
                f"run {run_id} already has a terminal event"
            ) from exc
        raise AgentStoreError(message) from exc
    repo.set_run_last_seq(
        conn, run_id, seq=seq, updated_at=_text(timestamp)  # type: ignore[arg-type]
    )
    return StoredEvent(
        run_id=run_id,
        seq=seq,
        type=kind,
        timestamp=timestamp,
        payload=dict(payload),
    )


def put_grant_in_tx(conn: sqlite3.Connection, record: GrantRecord) -> GrantRecord:
    try:
        repo.insert_grant(
            conn,
            ref=record.ref,
            run_id=record.run_id,
            action_category=record.action_category,
            scope_json=_dump(dict(record.scope)),
            issued_at=_text(record.issued_at),  # type: ignore[arg-type]
            expires_at=_text(record.expires_at),  # type: ignore[arg-type]
        )
    except sqlite3.IntegrityError as exc:
        message = str(exc)
        if "FOREIGN KEY" in message:
            raise AgentStoreError(f"unknown run {record.run_id}") from exc
        if "UNIQUE" in message or "PRIMARY KEY" in message:
            raise AgentStoreError("authorization ref collision") from exc
        raise AgentStoreError(f"authorization rejected: {message}") from exc
    return record


class _SqliteWriteTransaction:
    """The connection-scoped half of a store write (``WriteTransaction``).

    Deliberately dumb: every method is the same repository call the public store
    already makes, minus begin/commit. The context manager that produced this
    handle owns the commit, so a raising handler rolls the whole dispatch back.
    """

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def connection(self) -> sqlite3.Connection:
        return self._conn

    def get_run(self, run_id: str) -> RunRecord | None:
        row = repo.get_run(self._conn, run_id)
        return None if row is None else _run(row)

    def get_action(self, action_id: str) -> ActionRecord | None:
        row = repo.get_action(self._conn, action_id)
        return None if row is None else _action(row)

    def put_grant(self, record: GrantRecord) -> GrantRecord:
        return put_grant_in_tx(self._conn, record)

    def find_action(self, *, run_id: str, idempotency_key: str) -> ActionRecord | None:
        row = repo.find_action(
            self._conn, run_id=run_id, idempotency_key=idempotency_key
        )
        return None if row is None else _action(row)

    def record_action(self, record: ActionRecord) -> ActionRecord:
        return record_action_in_tx(self._conn, record)

    def update_action(
        self, action_id: str, *, status: str, fields: Mapping[str, object] | None = None
    ) -> ActionRecord | None:
        return update_action_in_tx(
            self._conn, action_id, status=status, fields=fields
        )

    def append_event(
        self,
        *,
        run_id: str,
        event_type: str,
        timestamp: datetime,
        payload: Mapping[str, object],
    ) -> StoredEvent:
        return append_event_in_tx(
            self._conn,
            run_id=run_id,
            event_type=event_type,
            timestamp=timestamp,
            payload=payload,
        )


class SqliteAgentStore:
    """Durable :class:`AgentStore`; one ``BEGIN IMMEDIATE`` per write."""

    persistence = "sqlite"

    def __init__(self, db_path: Path | str) -> None:
        self._db_path = Path(db_path)

    # -- transaction helpers ---------------------------------------------
    def _write(self):
        return connection(self._db_path)

    def _read(self):
        # ``readonly_connection`` already closes in a ``finally``; wrapping it in
        # ``closing`` would close the context manager, not the connection.
        return readonly_connection(self._db_path)

    @contextmanager
    def write_transaction(self) -> Iterator[_SqliteWriteTransaction]:
        """One ``BEGIN IMMEDIATE`` transaction; commit on clean exit only.

        The lock is taken before the first statement, so the run state read
        inside the transaction cannot change until it commits: a dispatch that
        observed an active run wins over a cancel that arrives later, and one
        that finds a terminal run writes nothing. That ordering is what makes an
        artifact's row, receipt and event consistent with the run's end state.
        """

        with self._write() as conn:
            conn.execute("BEGIN IMMEDIATE")
            yield _SqliteWriteTransaction(conn)
            conn.commit()

    # -- conversations ----------------------------------------------------
    def create_conversation(self, record: ConversationRecord) -> ConversationRecord:
        with self._write() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                repo.insert_conversation(
                    conn,
                    id=record.id,
                    title=record.title,
                    created_at=_text(record.created_at),  # type: ignore[arg-type]
                    updated_at=_text(record.updated_at),  # type: ignore[arg-type]
                )
            except sqlite3.IntegrityError as exc:
                raise AgentStoreError(f"conversation {record.id} already exists") from exc
            conn.commit()
        return record

    def get_conversation(self, conversation_id: str) -> ConversationRecord | None:
        with self._read() as conn:
            row = repo.get_conversation(conn, conversation_id)
        return None if row is None else _conversation(row)

    def append_message(self, record: MessageRecord) -> MessageRecord:
        with self._write() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                stored = self._insert_message(conn, record)
            except BaseException:
                conn.rollback()
                raise
            conn.commit()
        return stored

    def list_messages(
        self, conversation_id: str, *, after_seq: int = 0, limit: int = 50
    ) -> Sequence[MessageRecord]:
        with self._read() as conn:
            rows = repo.list_messages(
                conn, conversation_id, after_seq=after_seq, limit=limit
            )
        return [_message(row) for row in rows]

    def list_recent_messages(
        self, conversation_id: str, *, limit: int = 50
    ) -> Sequence[MessageRecord]:
        with self._read() as conn:
            rows = repo.list_recent_messages(
                conn, conversation_id, limit=max(0, int(limit))
            )
        return [_message(row) for row in rows]

    # -- runs --------------------------------------------------------------
    def insert_run(self, record: RunRecord) -> RunRecord:
        with self._write() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                repo.insert_run(
                    conn,
                    id=record.id,
                    conversation_id=record.conversation_id,
                    state=str(record.state),
                    runtime_kind=record.runtime_kind,
                    config_json=_dump(dict(record.config)),
                    user_input=record.user_input,
                    context_json=_dump(dict(record.context)),
                    created_at=_text(record.created_at),  # type: ignore[arg-type]
                    updated_at=_text(record.updated_at),  # type: ignore[arg-type]
                    started_at=_text(record.started_at),
                    finished_at=_text(record.finished_at),
                    finish_reason=None
                    if record.finish_reason is None
                    else str(record.finish_reason),
                    error_code=record.error_code,
                    error_message=record.error_message,
                    last_seq=record.last_seq,
                )
            except sqlite3.IntegrityError as exc:
                message = str(exc)
                if "FOREIGN KEY" in message:
                    raise AgentStoreError(
                        f"unknown conversation {record.conversation_id}"
                    ) from exc
                raise AgentStoreError(f"run {record.id} already exists") from exc
            conn.commit()
        return record

    def insert_run_exclusive(self, record: RunRecord) -> RunRecord:
        """Insert a run, refusing when the conversation already has an active one.

        The check and the insert share one ``BEGIN IMMEDIATE`` transaction, so two
        concurrent sends cannot both observe "no active run" and then both insert.
        """

        with self._write() as conn:
            conn.execute("BEGIN IMMEDIATE")
            active = repo.list_runs_in_states_for_conversation(
                conn, record.conversation_id, states=tuple(sorted(ACTIVE_RUN_STATES))
            )
            if active:
                conn.rollback()
                raise ConversationBusy(
                    f"conversation {record.conversation_id} already has an active run",
                    run_id=str(active[0]["id"]),
                )
            try:
                repo.insert_run(
                    conn,
                    id=record.id,
                    conversation_id=record.conversation_id,
                    state=str(record.state),
                    runtime_kind=record.runtime_kind,
                    config_json=_dump(dict(record.config)),
                    user_input=record.user_input,
                    context_json=_dump(dict(record.context)),
                    created_at=_text(record.created_at),  # type: ignore[arg-type]
                    updated_at=_text(record.updated_at),  # type: ignore[arg-type]
                    started_at=_text(record.started_at),
                    finished_at=_text(record.finished_at),
                    finish_reason=None
                    if record.finish_reason is None
                    else str(record.finish_reason),
                    error_code=record.error_code,
                    error_message=record.error_message,
                    last_seq=record.last_seq,
                )
            except sqlite3.IntegrityError as exc:
                message = str(exc)
                if "FOREIGN KEY" in message:
                    conn.rollback()
                    raise AgentStoreError(
                        f"unknown conversation {record.conversation_id}"
                    ) from exc
                conn.rollback()
                raise AgentStoreError(f"run {record.id} already exists") from exc
            conn.commit()
        return record

    def get_run(self, run_id: str) -> RunRecord | None:
        with self._read() as conn:
            row = repo.get_run(conn, run_id)
        return None if row is None else _run(row)

    def transition_run(
        self,
        run_id: str,
        *,
        allowed_from: frozenset[str],
        to_state: str,
        now: datetime,
        fields: Mapping[str, object] | None = None,
    ) -> RunRecord | None:
        updated, _message = self.settle_run(
            run_id,
            allowed_from=allowed_from,
            to_state=to_state,
            now=now,
            fields=fields,
            message=None,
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
    ) -> tuple[RunRecord | None, MessageRecord | None]:
        """Terminal CAS + assistant message, in one ``BEGIN IMMEDIATE``.

        The transcript is part of the commit, not a best-effort follow-up: a run
        marked ``completed`` without its answer would be unrecoverable, because no
        later step may win the terminal CAS again. A failing message insert rolls
        the whole transaction back, leaving the run active for a deliberate retry.
        """
        with self._write() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = repo.get_run(conn, run_id)
            if row is None or row["state"] not in allowed_from:
                conn.commit()
                return None, None
            try:
                current = RunState(row["state"])
                target = RunState(str(to_state))
            except ValueError:
                conn.commit()
                return None, None
            if target not in RUN_STATE_ORDER[current]:
                # The transition table is the contract; refuse an illegal jump
                # even when the caller asked for it.
                conn.commit()
                return None, None
            assignments: dict[str, object] = {}
            for key, value in (fields or {}).items():
                assignments[key] = _text(value) if isinstance(value, datetime) else value
            updated = repo.cas_run_state(
                conn,
                run_id,
                expected_state=row["state"],
                to_state=str(target),
                now=_text(now),  # type: ignore[arg-type]
                assignments=assignments,
            )
            if updated is None:
                conn.commit()
                return None, None
            stored_message: MessageRecord | None = None
            try:
                if message is not None:
                    stored_message = self._insert_message(conn, message)
            except BaseException:
                # Nothing of this settlement becomes visible.
                conn.rollback()
                raise
            conn.commit()
        return _run(updated), stored_message

    def _insert_message(
        self, conn: sqlite3.Connection, record: MessageRecord
    ) -> MessageRecord:
        """Insert one message with the next per-conversation ``seq``."""
        if repo.get_conversation(conn, record.conversation_id) is None:
            raise AgentStoreError(f"unknown conversation {record.conversation_id}")
        seq = repo.next_message_seq(conn, record.conversation_id)
        created_at = _text(record.created_at) or _text(datetime.now(UTC))
        try:
            repo.insert_message(
                conn,
                id=record.id,
                conversation_id=record.conversation_id,
                seq=seq,
                role=record.role,
                content=record.content,
                refs_json=_dump([dict(ref) for ref in record.refs]),
                created_at=created_at,  # type: ignore[arg-type]
            )
        except sqlite3.IntegrityError as exc:
            if "messages.conversation_id, messages.seq" in str(exc):
                raise MessageSeqConflict(
                    f"conversation {record.conversation_id} seq {seq} already used"
                ) from exc
            raise AgentStoreError(str(exc)) from exc
        return replace(record, seq=seq, created_at=_time(created_at))

    def list_runs_in_states(self, states: frozenset[str]) -> Sequence[RunRecord]:
        with self._read() as conn:
            rows = repo.list_runs_in_states(conn, states)
        return [_run(row) for row in rows]

    # -- events ------------------------------------------------------------
    def append_event(
        self,
        *,
        run_id: str,
        event_type: str,
        timestamp: datetime,
        payload: Mapping[str, object],
    ) -> StoredEvent:
        with self._write() as conn:
            conn.execute("BEGIN IMMEDIATE")
            stored = append_event_in_tx(
                conn,
                run_id=run_id,
                event_type=event_type,
                timestamp=timestamp,
                payload=payload,
            )
            conn.commit()
        return stored

    def list_events(
        self, run_id: str, *, after_seq: int = 0, limit: int = 100
    ) -> Sequence[StoredEvent]:
        with self._read() as conn:
            rows = repo.list_run_events(conn, run_id, after_seq=after_seq, limit=limit)
        return [_event(row) for row in rows]

    def count_events(self, run_id: str) -> int:
        with self._read() as conn:
            return repo.count_run_events(conn, run_id)

    def list_artifact_event_payloads(
        self, conversation_id: str
    ) -> Sequence[Mapping[str, object]]:
        with self._read() as conn:
            rows = repo.list_artifact_ready_payload_json(conn, conversation_id)
        payloads: list[Mapping[str, object]] = []
        for text in rows:
            try:
                payload = _load(text, {})
            except (TypeError, ValueError):
                # A corrupt historical payload is not a reason to hide the
                # conversation's other cards.
                continue
            if isinstance(payload, Mapping):
                payloads.append(dict(payload))
        return payloads

    # -- authorizations ----------------------------------------------------
    def put_grant(self, record: GrantRecord) -> GrantRecord:
        with self._write() as conn:
            conn.execute("BEGIN IMMEDIATE")
            stored = put_grant_in_tx(conn, record)
            conn.commit()
        return stored

    def get_grant(self, ref: str) -> GrantRecord | None:
        with self._read() as conn:
            row = repo.get_grant(conn, ref)
        return None if row is None else _grant(row)

    def consume_grant(self, ref: str, *, now: datetime) -> GrantRecord | None:
        with self._write() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = repo.consume_grant(conn, ref, now=_text(now))  # type: ignore[arg-type]
            conn.commit()
        return None if row is None else _grant(row)

    # -- actions -----------------------------------------------------------
    def record_action(self, record: ActionRecord) -> ActionRecord:
        with self._write() as conn:
            conn.execute("BEGIN IMMEDIATE")
            record_action_in_tx(conn, record)
            conn.commit()
        return record

    def get_action(self, action_id: str) -> ActionRecord | None:
        with self._read() as conn:
            row = repo.get_action(conn, action_id)
        return None if row is None else _action(row)

    def update_action(
        self, action_id: str, *, status: str, fields: Mapping[str, object] | None = None
    ) -> ActionRecord | None:
        with self._write() as conn:
            conn.execute("BEGIN IMMEDIATE")
            record = update_action_in_tx(
                conn, action_id, status=status, fields=fields
            )
            conn.commit()
        return record

    def find_action(self, *, run_id: str, idempotency_key: str) -> ActionRecord | None:
        with self._read() as conn:
            row = repo.find_action(conn, run_id=run_id, idempotency_key=idempotency_key)
        return None if row is None else _action(row)

    # -- provider calls -----------------------------------------------------
    def record_provider_call(self, record: ProviderCallRecord) -> ProviderCallRecord:
        with self._write() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                repo.insert_provider_call(
                    conn,
                    id=record.id,
                    run_id=record.run_id,
                    provider_profile_id=record.provider_profile_id,
                    provider=record.provider,
                    model_id=record.model_id,
                    started_at=_text(record.started_at),  # type: ignore[arg-type]
                    ended_at=_text(record.ended_at),
                    status=record.status,
                    prompt_tokens=record.prompt_tokens,
                    completion_tokens=record.completion_tokens,
                    total_tokens=record.total_tokens,
                    usage_source=record.usage_source,
                    cost_estimate=record.cost_estimate,
                    cost_currency=record.cost_currency,
                    price_version=record.price_version,
                )
            except sqlite3.IntegrityError as exc:
                message = str(exc)
                if "FOREIGN KEY" in message:
                    raise AgentStoreError(f"unknown run {record.run_id}") from exc
                raise AgentStoreError(f"provider call {record.id} rejected: {message}") from exc
            conn.commit()
        return record

    def list_provider_calls(self, run_id: str) -> Sequence[ProviderCallRecord]:
        with self._read() as conn:
            rows = repo.list_provider_calls(conn, run_id)
        return [_provider_call(row) for row in rows]

    def list_provider_calls_between(
        self, *, since: datetime, until: datetime
    ) -> Sequence[ProviderCallRecord]:
        with self._read() as conn:
            rows = repo.list_provider_calls_between(
                conn,
                since=_text(since),  # type: ignore[arg-type]
                until=_text(until),  # type: ignore[arg-type]
            )
        return [_provider_call(row) for row in rows]


def build_store(db_path: Path | str) -> SqliteAgentStore:
    """Factory for the composition root (``wiring.build_services(store=...)``)."""
    return SqliteAgentStore(db_path)


__all__ = ["SqliteAgentStore", "build_store"]
