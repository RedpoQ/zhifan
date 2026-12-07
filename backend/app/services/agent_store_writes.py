"""Row values and the run rows of the SQLite agent store.

Split out of ``app/services/agent_store_sqlite.py`` so that file stays inside its
registered size ceiling (gate G11). The split follows the same ownership the
store states for itself: the store keeps the **transaction boundaries** (one
``BEGIN IMMEDIATE`` per write, commit only after every row of that write is in
place) and the translation of a failure into the port's error types; these
functions keep *how* a row is written and how a stored value converts back.

Why the run write lives here at all: a run is inserted together with the check
that refuses a repeated delivery (#399). Keeping the check next to the row it
guards is what makes "read the receipt and insert" one expression the store can
hold in one transaction instead of two reads taken at different moments.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from typing import Any

from app.services.agent.agent_store import (
    AgentStoreError,
    ConversationBusy,
    DeliveryAlreadyMade,
    MessageRefKey,
    RunRecord,
    run_id_from_refs,
)
from app.services.agent.runtime_adapter import ACTIVE_RUN_STATES
from app.storage import agent_repository as repo


# ---------------------------------------------------------------------------
# Value conversion
# ---------------------------------------------------------------------------


def text(value: datetime | None) -> str | None:
    if value is None:
        return None
    aware = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    return aware.astimezone(UTC).isoformat()


def time(value: str | None) -> datetime | None:
    return None if value is None else datetime.fromisoformat(value)


def dump(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def load(text: str | None, fallback: Any) -> Any:
    if not text:
        return fallback
    return json.loads(text)


# ---------------------------------------------------------------------------
# Run rows
# ---------------------------------------------------------------------------


def insert_run_row(conn: sqlite3.Connection, record: RunRecord) -> None:
    """Write one run row. The caller's transaction decides what commits with it."""

    try:
        repo.insert_run(
            conn,
            id=record.id,
            conversation_id=record.conversation_id,
            state=str(record.state),
            runtime_kind=record.runtime_kind,
            config_json=dump(dict(record.config)),
            user_input=record.user_input,
            context_json=dump(dict(record.context)),
            created_at=text(record.created_at),
            updated_at=text(record.updated_at),
            started_at=text(record.started_at),
            finished_at=text(record.finished_at),
            finish_reason=None
            if record.finish_reason is None
            else str(record.finish_reason),
            error_code=record.error_code,
            error_message=record.error_message,
            last_seq=record.last_seq,
        )
    except sqlite3.IntegrityError as exc:
        message = str(exc)
        if message == "UNIQUE constraint failed: agent_runs.conversation_id":
            raise ConversationBusy(
                f"conversation {record.conversation_id} already has an active run"
            ) from exc
        if "FOREIGN KEY" in message:
            raise AgentStoreError(
                f"unknown conversation {record.conversation_id}"
            ) from exc
        raise AgentStoreError(f"run {record.id} already exists") from exc


def insert_exclusive_row(
    conn: sqlite3.Connection,
    record: RunRecord,
    *,
    unique_ref: MessageRefKey | None = None,
) -> None:
    """Write one run row, refusing a repeated delivery or a busy conversation.

    Both refusals read what the transaction already committed, under the write
    lock that transaction took, so neither can be decided from a moment another
    writer has moved past. ``unique_ref`` is the receipt a command that must send
    once cannot repeat: the message carrying it is the send that already happened,
    and the run it names is the one the caller must replay.
    """

    if unique_ref is not None:
        delivered = repo.find_message_ref(
            conn,
            conversation_id=record.conversation_id,
            ref_kind=unique_ref.kind,
            key=unique_ref.key,
            value=unique_ref.value,
        )
        if delivered is not None:
            raise DeliveryAlreadyMade(
                f"conversation {record.conversation_id} already carries "
                f"{unique_ref.kind} {unique_ref.value}",
                run_id=run_id_from_refs(load(delivered["refs_json"], [])),
            )
    active = repo.list_runs_in_states_for_conversation(
        conn, record.conversation_id, states=tuple(sorted(ACTIVE_RUN_STATES))
    )
    if active:
        raise ConversationBusy(
            f"conversation {record.conversation_id} already has an active run",
            run_id=str(active[0]["id"]),
        )
    insert_run_row(conn, record)


__all__ = [
    "dump",
    "insert_exclusive_row",
    "insert_run_row",
    "load",
    "text",
    "time",
]
