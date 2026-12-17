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
from collections.abc import Iterable, Mapping
from typing import Any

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


def list_recent_messages(
    conn: sqlite3.Connection,
    conversation_id: str,
    *,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """The newest ``limit`` messages, returned oldest-first.

    Reading a conversation backwards is what bounds prompt history without
    scanning the whole log: the SQL reads at most ``limit`` rows, so a long
    conversation costs the same as a short one.
    """
    rows = conn.execute(
        """
        SELECT * FROM messages
        WHERE conversation_id = ?
        ORDER BY seq DESC
        LIMIT ?;
        """,
        (conversation_id, limit),
    ).fetchall()
    return list(reversed(_dicts(rows)))


def find_message_ref(
    conn: sqlite3.Connection,
    *,
    conversation_id: str,
    ref_kind: str,
    key: str,
    value: str,
) -> dict[str, Any] | None:
    """The newest message of one conversation whose refs carry this ref.

    A ref is a small JSON object inside ``refs_json`` (an artifact id, a run id, a
    recommendation). Callers that hold only that id — a client accepting a
    recommendation names nothing else — need the message that published it, and
    the conversation is the bound of the search: it is the thread's own transcript,
    so no id from another conversation can be resolved here. ``json_each`` reads
    the stored array, so no JSON formatting assumption is made.
    """

    row = conn.execute(
        """
        SELECT m.* FROM messages m, json_each(m.refs_json) AS ref
        WHERE m.conversation_id = ?
          AND json_extract(ref.value, '$.kind') = ?
          AND json_extract(ref.value, ?) = ?
        ORDER BY m.seq DESC
        LIMIT 1;
        """,
        (conversation_id, ref_kind, f"$.{key}", value),
    ).fetchone()
    return None if row is None else dict(row)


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


def list_runs_in_states_for_conversation(
    conn: sqlite3.Connection,
    conversation_id: str,
    *,
    states: tuple[str, ...],
) -> list[dict[str, Any]]:
    """Runs of one conversation in the given states (at most ``len(states)`` rows
    in practice; the caller decides what an active run means)."""

    if not states:
        return []
    placeholders = ", ".join("?" for _ in states)
    rows = conn.execute(
        f"""
        SELECT * FROM agent_runs
        WHERE conversation_id = ? AND state IN ({placeholders})
        ORDER BY created_at ASC;
        """,
        (conversation_id, *states),
    ).fetchall()
    return _dicts(rows)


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


def list_artifact_ready_payload_json(
    conn: sqlite3.Connection, conversation_id: str
) -> list[str]:
    """Narrow projection: ``artifact_ready`` payloads owned by one conversation.

    Reads only the events the restore path needs (never the transcript), and
    joins through ``agent_runs.conversation_id`` so a conversation can only see
    cards produced by its own runs. Ordered oldest run/event first, which is the
    order the live client saw them.
    """

    rows = conn.execute(
        """
        SELECT e.payload_json AS payload_json
        FROM run_events e
        JOIN agent_runs r ON r.id = e.run_id
        WHERE r.conversation_id = ? AND e.type = 'artifact_ready'
        ORDER BY r.created_at ASC, r.id ASC, e.seq ASC;
        """,
        (conversation_id,),
    ).fetchall()
    return [str(row[0]) for row in rows]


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
    run_id: str | None,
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
    source: str = "agent_run",
    cached_tokens: int | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO provider_calls (
          id, run_id, provider_profile_id, provider, model_id, started_at,
          ended_at, status, prompt_tokens, completion_tokens, total_tokens,
          usage_source, cost_estimate, cost_currency, price_version, source,
          cached_tokens
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            id, run_id, provider_profile_id, provider, model_id, started_at,
            ended_at, status, prompt_tokens, completion_tokens, total_tokens,
            usage_source, cost_estimate, cost_currency, price_version, source,
            cached_tokens,
        ),
    )


def list_provider_calls(conn: sqlite3.Connection, run_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM provider_calls WHERE run_id = ? ORDER BY started_at, id;", (run_id,)
    ).fetchall()
    return _dicts(rows)

def list_provider_calls_between(
    conn: sqlite3.Connection, *, since: str, until: str
) -> list[dict[str, Any]]:
    """Every call that started inside ``[since, until)``, oldest first.

    Aggregation stays in the usage service: the honesty rules ("unknown is not
    zero", "a partial sum is not a total") must not exist twice, once in SQL and
    once in Python. This primitive only bounds the row set by an index-friendly
    range on ``started_at``.
    """

    rows = conn.execute(
        "SELECT * FROM provider_calls WHERE started_at >= ? AND started_at < ? "
        "ORDER BY started_at, id;",
        (since, until),
    ).fetchall()
    return _dicts(rows)


# ---------------------------------------------------------------------------
# Provider configuration and prices
# ---------------------------------------------------------------------------


def insert_agent_provider(
    conn: sqlite3.Connection,
    *,
    id: str,
    name: str,
    kind: str,
    protocol: str,
    base_url: str,
    credential_ref: str | None,
    models_json: str,
    current_model_id: str | None,
    created_at: str,
    updated_at: str,
    auth_mode: str | None = None,
    source: str | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO agent_providers (
          id, name, kind, protocol, base_url, credential_ref, models_json,
          current_model_id, created_at, updated_at, auth_mode, source
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            id, name, kind, protocol, base_url, credential_ref, models_json,
            current_model_id, created_at, updated_at, auth_mode, source,
        ),
    )


def update_agent_provider(
    conn: sqlite3.Connection,
    *,
    id: str,
    name: str,
    kind: str,
    protocol: str,
    base_url: str,
    credential_ref: str | None,
    models_json: str,
    current_model_id: str | None,
    updated_at: str,
    auth_mode: str | None = None,
) -> int:
    """Update one provider row; the caller has already confirmed it exists."""

    cursor = conn.execute(
        """
        UPDATE agent_providers
        SET name = ?, kind = ?, protocol = ?, base_url = ?, credential_ref = ?,
            models_json = ?, current_model_id = ?, updated_at = ?, auth_mode = ?
        WHERE id = ?;
        """,
        (
            name, kind, protocol, base_url, credential_ref, models_json,
            current_model_id, updated_at, auth_mode, id,
        ),
    )
    return cursor.rowcount


def delete_agent_provider(conn: sqlite3.Connection, provider_id: str) -> int:
    """Delete one provider; its prices go with it (``ON DELETE CASCADE``)."""

    cursor = conn.execute("DELETE FROM agent_providers WHERE id = ?;", (provider_id,))
    return cursor.rowcount


def get_agent_provider(conn: sqlite3.Connection, provider_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM agent_providers WHERE id = ?;", (provider_id,)
    ).fetchone()
    return None if row is None else dict(row)


def list_agent_providers(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM agent_providers ORDER BY created_at, id;"
    ).fetchall()
    return _dicts(rows)


def upsert_agent_model_price(
    conn: sqlite3.Connection,
    *,
    provider_id: str,
    model_id: str,
    input_per_mtok: float,
    output_per_mtok: float,
    currency: str,
    price_version: str,
    updated_at: str,
) -> None:
    """One price per ``(provider, model)``; saving again replaces it."""

    conn.execute(
        """
        INSERT INTO agent_model_prices (
          provider_id, model_id, input_per_mtok, output_per_mtok, currency,
          price_version, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(provider_id, model_id) DO UPDATE SET
          input_per_mtok = excluded.input_per_mtok,
          output_per_mtok = excluded.output_per_mtok,
          currency = excluded.currency,
          price_version = excluded.price_version,
          updated_at = excluded.updated_at;
        """,
        (
            provider_id, model_id, input_per_mtok, output_per_mtok, currency,
            price_version, updated_at,
        ),
    )


def delete_agent_model_price(
    conn: sqlite3.Connection, *, provider_id: str, model_id: str
) -> int:
    cursor = conn.execute(
        "DELETE FROM agent_model_prices WHERE provider_id = ? AND model_id = ?;",
        (provider_id, model_id),
    )
    return cursor.rowcount


def get_agent_model_price(
    conn: sqlite3.Connection, *, provider_id: str, model_id: str
) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM agent_model_prices WHERE provider_id = ? AND model_id = ?;",
        (provider_id, model_id),
    ).fetchone()
    return None if row is None else dict(row)


def list_agent_model_prices(
    conn: sqlite3.Connection, provider_id: str
) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM agent_model_prices WHERE provider_id = ? ORDER BY model_id;",
        (provider_id,),
    ).fetchall()
    return _dicts(rows)


# ---------------------------------------------------------------------------
# Agent settings (migration 0016)
# ---------------------------------------------------------------------------
#
# The single row is created lazily: a read path opens this table read-only and
# must keep working when nothing was ever written (invariant 4), so every write
# helper below ensures the row itself. All three facts live in one row on
# purpose — one write statement can never leave the selection and the migration
# mark disagreeing about which provider row they describe.

AGENT_SETTINGS_ID = "agent"


def get_agent_settings(conn: sqlite3.Connection) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM agent_settings WHERE id = ?;", (AGENT_SETTINGS_ID,)
    ).fetchone()
    return None if row is None else dict(row)


def ensure_agent_settings(conn: sqlite3.Connection, *, updated_at: str) -> None:
    """Create the single row if it does not exist yet; never touches an existing one."""

    conn.execute(
        """
        INSERT INTO agent_settings (id, active_provider_id, legacy_desktop_llm_migrated_at, updated_at)
        VALUES (?, NULL, NULL, ?)
        ON CONFLICT(id) DO NOTHING;
        """,
        (AGENT_SETTINGS_ID, updated_at),
    )


def set_active_provider(
    conn: sqlite3.Connection, *, provider_id: str | None, updated_at: str
) -> None:
    """Write the selection; ``None`` clears it (``PUT /agent/active-provider``)."""

    ensure_agent_settings(conn, updated_at=updated_at)
    conn.execute(
        "UPDATE agent_settings SET active_provider_id = ?, updated_at = ? WHERE id = ?;",
        (provider_id, updated_at, AGENT_SETTINGS_ID),
    )


def set_active_provider_if_unset(
    conn: sqlite3.Connection, *, provider_id: str, updated_at: str
) -> bool:
    """Make ``provider_id`` active only when nothing is selected.

    This is what "the first provider is usable without a second request" means,
    and it is deliberately a conditional UPDATE: a concurrent second create can
    never steal a selection the user already sees.
    """

    ensure_agent_settings(conn, updated_at=updated_at)
    cursor = conn.execute(
        """
        UPDATE agent_settings
        SET active_provider_id = ?, updated_at = ?
        WHERE id = ? AND active_provider_id IS NULL;
        """,
        (provider_id, updated_at, AGENT_SETTINGS_ID),
    )
    return cursor.rowcount == 1


def mark_legacy_desktop_llm_migrated(conn: sqlite3.Connection, *, at: str) -> None:
    """Record that the legacy ``llm`` section has been imported (idempotence mark)."""

    ensure_agent_settings(conn, updated_at=at)
    conn.execute(
        "UPDATE agent_settings SET legacy_desktop_llm_migrated_at = ?, updated_at = ? "
        "WHERE id = ?;",
        (at, at, AGENT_SETTINGS_ID),
    )


def count_agent_providers(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT COUNT(*) FROM agent_providers;").fetchone()
    return int(row[0])
