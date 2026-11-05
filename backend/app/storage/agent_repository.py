"""Storage primitives for the agent tables (conversations → runs → events).

Ownership: W1 owns the SQL (DESKTOP_V1_CONTRACTS §4); W2 owns the domain
services that call it. Every function here takes an open connection and never
commits, rolls back or opens its own (gate G8), and nothing here imports
``app.services`` (gate G1) — the ``AgentStore`` adapter that maps these rows to
the W2 records lives in ``app/services/agent/sqlite_store.py``.

Two properties are deliberately expressed as single statements instead of
read-then-write, because they are the ones two writers can race on:

* ``cas_run_state`` — ``UPDATE ... WHERE id = ? AND state = ?`` (compare-and-set
  on the state the caller observed); ``rowcount = 0`` means another writer moved
  the run first and the caller must give up.
* ``consume_grant`` — ``UPDATE ... WHERE ref = ? AND consumed_at IS NULL AND
  expires_at > ?``; only one dispatch can ever see ``rowcount = 1``.
"""
from __future__ import annotations

import sqlite3
from typing import Any, Iterable, Mapping

#: Columns a run transition may assign besides ``state``/``updated_at``.
RUN_TRANSITION_COLUMNS = frozenset(
    {"started_at", "finished_at", "finish_reason", "error_code", "error_message", "last_seq"}
)


def _dicts(rows: Iterable[sqlite3.Row]) -> list[dict[str, Any]]:
    return [dict(row) for row in rows]


# ---------------------------------------------------------------------------
# Conversations and messages
# ---------------------------------------------------------------------------


def insert_conversation(
    conn: sqlite3.Connection,
    *,
    id: str,
    title: str,
    created_at: str,
    updated_at: str,
) -> None:
    conn.execute(
        "INSERT INTO conversations (id, title, created_at, updated_at) VALUES (?, ?, ?, ?);",
        (id, title, created_at, updated_at),
    )


def get_conversation(conn: sqlite3.Connection, conversation_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM conversations WHERE id = ?;", (conversation_id,)
    ).fetchone()
    return None if row is None else dict(row)


def next_message_seq(conn: sqlite3.Connection, conversation_id: str) -> int:
    row = conn.execute(
        "SELECT COALESCE(MAX(seq), 0) + 1 FROM messages WHERE conversation_id = ?;",
        (conversation_id,),
    ).fetchone()
    return int(row[0])


def insert_message(
    conn: sqlite3.Connection,
    *,
    id: str,
    conversation_id: str,
    seq: int,
    role: str,
    content: str,
    refs_json: str,
    created_at: str,
) -> None:
    conn.execute(
        """
        INSERT INTO messages (id, conversation_id, seq, role, content, refs_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?);
        """,
        (id, conversation_id, seq, role, content, refs_json, created_at),
    )


def list_messages(
    conn: sqlite3.Connection,
    conversation_id: str,
    *,
    after_seq: int = 0,
    limit: int = 50,
) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT * FROM messages
        WHERE conversation_id = ? AND seq > ?
        ORDER BY seq ASC
        LIMIT ?;
        """,
        (conversation_id, after_seq, limit),
    ).fetchall()
    return _dicts(rows)


# ---------------------------------------------------------------------------
# Runs
# ---------------------------------------------------------------------------


def insert_run(
    conn: sqlite3.Connection,
    *,
    id: str,
    conversation_id: str,
    state: str,
    runtime_kind: str,
    config_json: str,
    user_input: str,
    context_json: str,
    created_at: str,
    updated_at: str,
    started_at: str | None = None,
    finished_at: str | None = None,
    finish_reason: str | None = None,
    error_code: str | None = None,
    error_message: str | None = None,
    last_seq: int = 0,
) -> None:
    conn.execute(
        """
        INSERT INTO agent_runs (
          id, conversation_id, state, runtime_kind, config_json, user_input,
          context_json, created_at, updated_at, started_at, finished_at,
          finish_reason, error_code, error_message, last_seq
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            id, conversation_id, state, runtime_kind, config_json, user_input,
            context_json, created_at, updated_at, started_at, finished_at,
            finish_reason, error_code, error_message, last_seq,
        ),
    )


def get_run(conn: sqlite3.Connection, run_id: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM agent_runs WHERE id = ?;", (run_id,)).fetchone()
    return None if row is None else dict(row)


def cas_run_state(
    conn: sqlite3.Connection,
    run_id: str,
    *,
    expected_state: str,
    to_state: str,
    now: str,
    assignments: Mapping[str, object] | None = None,
) -> dict[str, Any] | None:
    """Compare-and-set one run row; ``None`` when the state already moved on.

    The precondition is part of the UPDATE, so a concurrent transition cannot
    slip between the read and the write. Unknown assignment columns raise
    instead of being silently dropped.
    """
    extra = dict(assignments or {})
    unknown = set(extra) - RUN_TRANSITION_COLUMNS
    if unknown:
        raise ValueError(f"unknown run transition columns: {sorted(unknown)}")
    columns = ["state", "updated_at", *(sorted(extra))]
    values = [to_state, now, *(extra[column] for column in sorted(extra))]
    cursor = conn.execute(
        f"UPDATE agent_runs SET {', '.join(f'{column} = ?' for column in columns)} "
        "WHERE id = ? AND state = ?;",
        (*values, run_id, expected_state),
    )
    if cursor.rowcount != 1:
        return None
    return get_run(conn, run_id)


def list_runs_in_states(
    conn: sqlite3.Connection, states: Iterable[str]
) -> list[dict[str, Any]]:
    values = sorted(set(states))
    if not values:
        return []
    placeholders = ", ".join("?" for _ in values)
    rows = conn.execute(
        f"SELECT * FROM agent_runs WHERE state IN ({placeholders}) ORDER BY created_at, id;",
        tuple(values),
    ).fetchall()
    return _dicts(rows)


# ---------------------------------------------------------------------------
# Run events
# ---------------------------------------------------------------------------


def next_event_seq(conn: sqlite3.Connection, run_id: str) -> int:
    row = conn.execute(
        "SELECT COALESCE(MAX(seq), 0) + 1 FROM run_events WHERE run_id = ?;", (run_id,)
    ).fetchone()
    return int(row[0])


def has_terminal_event(conn: sqlite3.Connection, run_id: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM run_events WHERE run_id = ? AND type = 'terminal' LIMIT 1;", (run_id,)
    ).fetchone()
    return row is not None


def insert_run_event(
    conn: sqlite3.Connection,
    *,
    run_id: str,
    seq: int,
    type: str,
    timestamp: str,
    payload_json: str,
) -> None:
    conn.execute(
        """
        INSERT INTO run_events (run_id, seq, type, timestamp, payload_json)
        VALUES (?, ?, ?, ?, ?);
        """,
        (run_id, seq, type, timestamp, payload_json),
    )


def set_run_last_seq(
    conn: sqlite3.Connection, run_id: str, *, seq: int, updated_at: str
) -> None:
    conn.execute(
        "UPDATE agent_runs SET last_seq = ?, updated_at = ? WHERE id = ?;",
        (seq, updated_at, run_id),
    )


def list_run_events(
    conn: sqlite3.Connection,
    run_id: str,
    *,
    after_seq: int = 0,
    limit: int = 100,
) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT * FROM run_events
        WHERE run_id = ? AND seq > ?
        ORDER BY seq ASC
        LIMIT ?;
        """,
        (run_id, after_seq, limit),
    ).fetchall()
    return _dicts(rows)


def count_run_events(conn: sqlite3.Connection, run_id: str) -> int:
    row = conn.execute(
        "SELECT COUNT(*) FROM run_events WHERE run_id = ?;", (run_id,)
    ).fetchone()
    return int(row[0])


# ---------------------------------------------------------------------------
# Authorizations
# ---------------------------------------------------------------------------


def insert_grant(
    conn: sqlite3.Connection,
    *,
    ref: str,
    run_id: str,
    action_category: str,
    scope_json: str,
    issued_at: str,
    expires_at: str,
) -> None:
    conn.execute(
        """
        INSERT INTO agent_authorizations
          (ref, run_id, action_category, scope_json, issued_at, expires_at, consumed_at)
        VALUES (?, ?, ?, ?, ?, ?, NULL);
        """,
        (ref, run_id, action_category, scope_json, issued_at, expires_at),
    )


def get_grant(conn: sqlite3.Connection, ref: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM agent_authorizations WHERE ref = ?;", (ref,)
    ).fetchone()
    return None if row is None else dict(row)


def consume_grant(conn: sqlite3.Connection, ref: str, *, now: str) -> dict[str, Any] | None:
    """Spend a grant with one conditional UPDATE; ``None`` when unusable."""
    cursor = conn.execute(
        """
        UPDATE agent_authorizations SET consumed_at = ?
        WHERE ref = ? AND consumed_at IS NULL AND expires_at > ?;
        """,
        (now, ref, now),
    )
    if cursor.rowcount != 1:
        return None
    return get_grant(conn, ref)


# ---------------------------------------------------------------------------
# Actions
# ---------------------------------------------------------------------------


def insert_action(
    conn: sqlite3.Connection,
    *,
    id: str,
    run_id: str,
    tool_name: str,
    command_id: str,
    idempotency_key: str,
    fingerprint: str,
    status: str,
    resource_ids_json: str,
    revisions_json: str,
    created_at: str,
) -> None:
    conn.execute(
        """
        INSERT INTO agent_actions (
          id, run_id, tool_name, command_id, idempotency_key, fingerprint,
          status, resource_ids_json, revisions_json, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            id, run_id, tool_name, command_id, idempotency_key, fingerprint,
            status, resource_ids_json, revisions_json, created_at,
        ),
    )


def get_action(conn: sqlite3.Connection, action_id: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM agent_actions WHERE id = ?;", (action_id,)).fetchone()
    return None if row is None else dict(row)


def update_action(
    conn: sqlite3.Connection,
    action_id: str,
    *,
    status: str,
    resource_ids_json: str | None = None,
    revisions_json: str | None = None,
) -> dict[str, Any] | None:
    assignments = ["status = ?"]
    values: list[object] = [status]
    if resource_ids_json is not None:
        assignments.append("resource_ids_json = ?")
        values.append(resource_ids_json)
    if revisions_json is not None:
        assignments.append("revisions_json = ?")
        values.append(revisions_json)
    cursor = conn.execute(
        f"UPDATE agent_actions SET {', '.join(assignments)} WHERE id = ?;",
        (*values, action_id),
    )
    if cursor.rowcount != 1:
        return None
    return get_action(conn, action_id)


def find_action(
    conn: sqlite3.Connection, *, run_id: str, idempotency_key: str
) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM agent_actions WHERE run_id = ? AND idempotency_key = ?;",
        (run_id, idempotency_key),
    ).fetchone()
    return None if row is None else dict(row)


# ---------------------------------------------------------------------------
# Provider calls
# ---------------------------------------------------------------------------


def insert_provider_call(
    conn: sqlite3.Connection,
    *,
    id: str,
    run_id: str,
    provider_profile_id: str,
    provider: str,
    model_id: str,
    started_at: str,
    ended_at: str | None,
    status: str,
    prompt_tokens: int | None,
    completion_tokens: int | None,
    total_tokens: int | None,
    usage_source: str,
    cost_estimate: float | None,
    cost_currency: str | None,
    price_version: str | None,
) -> None:
    conn.execute(
        """
        INSERT INTO provider_calls (
          id, run_id, provider_profile_id, provider, model_id, started_at,
          ended_at, status, prompt_tokens, completion_tokens, total_tokens,
          usage_source, cost_estimate, cost_currency, price_version
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            id, run_id, provider_profile_id, provider, model_id, started_at,
            ended_at, status, prompt_tokens, completion_tokens, total_tokens,
            usage_source, cost_estimate, cost_currency, price_version,
        ),
    )


def list_provider_calls(conn: sqlite3.Connection, run_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM provider_calls WHERE run_id = ? ORDER BY started_at, id;", (run_id,)
    ).fetchall()
    return _dicts(rows)
