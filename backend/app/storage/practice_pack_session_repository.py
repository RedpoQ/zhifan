"""Storage primitives for practice-pack generation sessions (m1229).

One row per attempt. The partial unique index over ``request_key`` for running
rows makes the database the arbiter of "who is generating this pack right now",
so a second click, a reloaded page and a second window all converge on one model
call. The caller owns every transaction; nothing here commits.
"""
from __future__ import annotations

import sqlite3
from typing import Any

COLUMNS = (
    "id",
    "request_key",
    "idempotency_key",
    "request_fingerprint",
    "thread_id",
    "regenerate",
    "focus_hint",
    "state",
    "pack_id",
    "error_code",
    "error_reason",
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
    thread_id: str,
    regenerate: bool,
    focus_hint: str | None,
    created_at: str,
    idempotency_key: str | None = None,
    request_fingerprint: str | None = None,
) -> dict[str, Any] | None:
    """Claim the request key, or return ``None`` when another attempt holds it.

    ``INSERT OR IGNORE`` is answered by the partial unique index over running
    rows: the losing writer inserts nothing instead of raising, so a duplicate
    request falls through to "join the holder" rather than into an error path.
    """
    cursor = conn.execute(
        """
        INSERT OR IGNORE INTO practice_pack_generation_sessions
          (id, request_key, idempotency_key, request_fingerprint, thread_id,
           regenerate, focus_hint, state, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, 'running', ?, ?);
        """,
        (
            session_id,
            request_key,
            idempotency_key,
            request_fingerprint,
            thread_id,
            1 if regenerate else 0,
            focus_hint,
            created_at,
            created_at,
        ),
    )
    if cursor.rowcount != 1:
        return None
    return get_session(conn, session_id)


def get_session(conn: sqlite3.Connection, session_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        f"SELECT {_COLUMN_LIST} FROM practice_pack_generation_sessions WHERE id = ?;",
        (session_id,),
    ).fetchone()
    return None if row is None else dict(row)


def by_idempotency_key(
    conn: sqlite3.Connection, idempotency_key: str
) -> dict[str, Any] | None:
    """The attempt this caller already made under its own key, if any."""
    row = conn.execute(
        f"SELECT {_COLUMN_LIST} FROM practice_pack_generation_sessions"
        " WHERE idempotency_key = ?;",
        (idempotency_key,),
    ).fetchone()
    return None if row is None else dict(row)


def running_for_key(
    conn: sqlite3.Connection, request_key: str
) -> dict[str, Any] | None:
    row = conn.execute(
        f"""
        SELECT {_COLUMN_LIST} FROM practice_pack_generation_sessions
         WHERE request_key = ? AND state = 'running';
        """,
        (request_key,),
    ).fetchone()
    return None if row is None else dict(row)


def latest_for_thread(
    conn: sqlite3.Connection, thread_id: str
) -> dict[str, Any] | None:
    """The most recent attempt for one thread, in any state."""
    row = conn.execute(
        f"""
        SELECT {_COLUMN_LIST} FROM practice_pack_generation_sessions
         WHERE thread_id = ?
         ORDER BY created_at DESC, id DESC LIMIT 1;
        """,
        (thread_id,),
    ).fetchone()
    return None if row is None else dict(row)


def running_for_thread(
    conn: sqlite3.Connection, thread_id: str
) -> dict[str, Any] | None:
    """The attempt currently generating this thread's pack, or ``None``.

    Read-only and bounded: a bundle read only needs to say "something is running
    for this thread" without listing history.
    """
    row = conn.execute(
        f"""
        SELECT {_COLUMN_LIST} FROM practice_pack_generation_sessions
         WHERE thread_id = ? AND state = 'running'
         ORDER BY created_at DESC, id DESC LIMIT 1;
        """,
        (thread_id,),
    ).fetchone()
    return None if row is None else dict(row)


def finish(
    conn: sqlite3.Connection,
    *,
    session_id: str,
    state: str,
    finished_at: str,
    pack_id: str | None = None,
    error_code: str | None = None,
    error_reason: str | None = None,
    error_message: str | None = None,
) -> bool:
    """Move one running row to a terminal state; a lost race writes nothing.

    The transition is a compare-and-set on ``state = 'running'``: two settlers (a
    completion and a cancel, or two identical retries) cannot both win, so the
    loser learns it changed nothing instead of overwriting a fact.
    """
    updated = conn.execute(
        """
        UPDATE practice_pack_generation_sessions
           SET state = ?, pack_id = COALESCE(?, pack_id),
               error_code = ?, error_reason = ?, error_message = ?,
               updated_at = ?, finished_at = ?
         WHERE id = ? AND state = 'running';
        """,
        (
            state,
            pack_id,
            error_code,
            error_reason,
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
            "SELECT id FROM practice_pack_generation_sessions WHERE state = 'running'"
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
