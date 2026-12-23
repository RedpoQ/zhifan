"""Storage primitives for explainer generation sessions (m1228).

One row per attempt, with a partial unique index over ``request_key`` for running
rows, so the database itself is the arbiter of "who is generating this chapter
right now" - not a process-local registry that a restart erases. The caller owns
every transaction; nothing here commits.
"""
from __future__ import annotations

import sqlite3
from typing import Any

COLUMNS = (
    "id",
    "request_key",
    "idempotency_key",
    "request_fingerprint",
    "learning_unit_id",
    "study_thread_id",
    "force_interactive",
    "regenerate",
    "state",
    "artifact_id",
    "artifact_revision",
    "error_code",
    "error_message",
    "created_at",
    "updated_at",
    "finished_at",
)

_COLUMN_LIST = ", ".join(COLUMNS)


def insert_running(
    conn: sqlite3.Connection,
    *,
    session_id: str,
    request_key: str,
    learning_unit_id: str | None,
    study_thread_id: str | None,
    force_interactive: bool,
    regenerate: bool,
    created_at: str,
    idempotency_key: str | None = None,
    request_fingerprint: str | None = None,
) -> dict[str, Any] | None:
    """Claim the request key, or return ``None`` when another attempt holds it.

    ``INSERT OR IGNORE`` is answered by the partial unique index over
    ``request_key`` for running rows: the losing writer inserts nothing instead of
    raising, so a duplicate request falls through to "join the holder" rather than
    into an error path.
    """
    cursor = conn.execute(
        """
        INSERT OR IGNORE INTO explainer_generation_sessions
          (id, request_key, idempotency_key, request_fingerprint,
           learning_unit_id, study_thread_id,
           force_interactive, regenerate, state, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'running', ?, ?);
        """,
        (
            session_id,
            request_key,
            idempotency_key,
            request_fingerprint,
            learning_unit_id,
            study_thread_id,
            1 if force_interactive else 0,
            1 if regenerate else 0,
            created_at,
            created_at,
        ),
    )
    if cursor.rowcount != 1:
        return None
    return get_session(conn, session_id)


def by_idempotency_key(
    conn: sqlite3.Connection, idempotency_key: str
) -> dict[str, Any] | None:
    """The attempt this caller already made under its own key, if any."""
    row = conn.execute(
        f"SELECT {_COLUMN_LIST} FROM explainer_generation_sessions"
        " WHERE idempotency_key = ?;",
        (idempotency_key,),
    ).fetchone()
    return None if row is None else dict(row)


def get_session(conn: sqlite3.Connection, session_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        f"SELECT {_COLUMN_LIST} FROM explainer_generation_sessions WHERE id = ?;",
        (session_id,),
    ).fetchone()
    return None if row is None else dict(row)


def running_for_key(
    conn: sqlite3.Connection, request_key: str
) -> dict[str, Any] | None:
    row = conn.execute(
        f"""
        SELECT {_COLUMN_LIST} FROM explainer_generation_sessions
         WHERE request_key = ? AND state = 'running';
        """,
        (request_key,),
    ).fetchone()
    return None if row is None else dict(row)


def latest_for_key(
    conn: sqlite3.Connection, request_key: str
) -> dict[str, Any] | None:
    """The most recent attempt for one request key, in any state."""
    row = conn.execute(
        f"""
        SELECT {_COLUMN_LIST} FROM explainer_generation_sessions
         WHERE request_key = ?
         ORDER BY created_at DESC, id DESC LIMIT 1;
        """,
        (request_key,),
    ).fetchone()
    return None if row is None else dict(row)


def latest_for_binding(
    conn: sqlite3.Connection,
    *,
    learning_unit_id: str | None,
    study_thread_id: str | None,
) -> dict[str, Any] | None:
    """The most recent attempt for exactly one binding, in any state."""
    if (learning_unit_id is None) == (study_thread_id is None):
        return None
    column, other, value = (
        ("learning_unit_id", "study_thread_id", learning_unit_id)
        if learning_unit_id is not None
        else ("study_thread_id", "learning_unit_id", study_thread_id)
    )
    row = conn.execute(
        f"""
        SELECT {_COLUMN_LIST} FROM explainer_generation_sessions
         WHERE {column} = ? AND {other} IS NULL
         ORDER BY created_at DESC, id DESC LIMIT 1;
        """,
        (value,),
    ).fetchone()
    return None if row is None else dict(row)


def running_for_binding(
    conn: sqlite3.Connection,
    *,
    learning_unit_id: str | None,
    study_thread_id: str | None,
) -> dict[str, Any] | None:
    """The one attempt currently generating for this binding, or ``None``.

    Read-only and bounded: the partial unique index over running ``request_key``
    values means there is at most one such row per request, and a bundle read only
    needs to say "something is running for this thread" without listing history.
    """
    if (learning_unit_id is None) == (study_thread_id is None):
        return None
    column, other, value = (
        ("learning_unit_id", "study_thread_id", learning_unit_id)
        if learning_unit_id is not None
        else ("study_thread_id", "learning_unit_id", study_thread_id)
    )
    row = conn.execute(
        f"""
        SELECT {_COLUMN_LIST} FROM explainer_generation_sessions
         WHERE {column} = ? AND {other} IS NULL AND state = 'running'
         ORDER BY created_at DESC, id DESC LIMIT 1;
        """,
        (value,),
    ).fetchone()
    return None if row is None else dict(row)


def finish(
    conn: sqlite3.Connection,
    *,
    session_id: str,
    state: str,
    finished_at: str,
    artifact_id: str | None = None,
    artifact_revision: int | None = None,
    error_code: str | None = None,
    error_message: str | None = None,
) -> bool:
    """Move one running row to a terminal state; a lost race writes nothing.

    The transition is a compare-and-set on ``state = 'running'``: two settlers (a
    completion and a cancel, or two identical retries) cannot both win, so the
    loser learns it changed nothing instead of overwriting a fact.
    """
    updated = conn.execute(
        """
        UPDATE explainer_generation_sessions
           SET state = ?, artifact_id = COALESCE(?, artifact_id),
               artifact_revision = ?, error_code = ?, error_message = ?,
               updated_at = ?, finished_at = ?
         WHERE id = ? AND state = 'running';
        """,
        (
            state,
            artifact_id,
            artifact_revision,
            error_code,
            error_message,
            finished_at,
            finished_at,
            session_id,
        ),
    )
    return updated.rowcount == 1


def interrupt_running(
    conn: sqlite3.Connection,
    *,
    reason: str,
    error_code: str,
    timestamp: str,
) -> list[str]:
    """Terminate every still-running row as interrupted; returns their ids.

    Only the startup path calls this: no process is generating them any more, so
    leaving them ``running`` would make every later request for the same key wait
    for a turn nobody will ever release.
    """
    ids = [
        row["id"]
        for row in conn.execute(
            "SELECT id FROM explainer_generation_sessions WHERE state = 'running'"
        ).fetchall()
    ]
    for session_id in ids:
        finish(
            conn,
            session_id=session_id,
            state="interrupted",
            finished_at=timestamp,
            error_code=error_code,
            error_message=reason,
        )
    return ids
