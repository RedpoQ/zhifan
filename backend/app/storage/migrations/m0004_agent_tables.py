"""0004: agent persistence tables (conversations → runs → events/actions/grants).

Shape requested by W2 in `.logs/agent-tables.md`; ownership per
`docs/architecture/DESKTOP_V1_CONTRACTS.md` §4 (W1 owns the DDL, W2 owns the
domain services). Nothing here touches a learning table: deleting a
conversation cascades inside this family only, and no learning row references
these tables.

Three invariants are enforced by the database, not only by the store, because
each one is a correctness property rather than a convention:

* ``run_events`` has at most one ``terminal`` row per run (partial unique
  index), and no event may be appended after it (insert trigger);
* ``agent_runs.last_seq`` never decreases (update trigger), so a stale writer
  cannot rewind a run's cursor;
* ``provider_calls`` cannot claim ``usage_source='unknown'`` while carrying
  token counts, and no token count may be negative (A26: unknown is not zero).

The four ``source_type``-style enum lists below are written out literally (no
f-string interpolation) so the SQL stays readable; `tests/test_agent_sqlite_store.py`
pins them against the runtime enums so the two cannot drift silently.
"""
from __future__ import annotations

import sqlite3

from . import Migration

TABLES = (
    "conversations",
    "messages",
    "agent_runs",
    "run_events",
    "agent_actions",
    "agent_authorizations",
    "provider_calls",
)

STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS conversations (
      id TEXT PRIMARY KEY NOT NULL,
      title TEXT NOT NULL DEFAULT '',
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_conversations_updated_at
    ON conversations(updated_at DESC)
    """,
    """
    CREATE TABLE IF NOT EXISTS messages (
      id TEXT PRIMARY KEY NOT NULL,
      conversation_id TEXT NOT NULL,
      seq INTEGER NOT NULL CHECK(typeof(seq) = 'integer' AND seq >= 1),
      role TEXT NOT NULL CHECK(role IN ('user', 'assistant', 'system', 'tool')),
      content TEXT NOT NULL,
      refs_json TEXT NOT NULL DEFAULT '[]'
        CHECK(json_valid(refs_json) AND json_type(refs_json) = 'array'),
      created_at TEXT NOT NULL,
      UNIQUE(conversation_id, seq),
      FOREIGN KEY(conversation_id) REFERENCES conversations(id)
        ON DELETE CASCADE ON UPDATE RESTRICT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS agent_runs (
      id TEXT PRIMARY KEY NOT NULL,
      conversation_id TEXT NOT NULL,
      state TEXT NOT NULL CHECK(state IN
        ('queued', 'running', 'awaiting_confirmation',
         'completed', 'failed', 'cancelled', 'interrupted')),
      runtime_kind TEXT NOT NULL CHECK(length(trim(runtime_kind)) > 0),
      config_json TEXT NOT NULL
        CHECK(json_valid(config_json) AND json_type(config_json) = 'object'),
      user_input TEXT NOT NULL,
      context_json TEXT NOT NULL DEFAULT '{}'
        CHECK(json_valid(context_json) AND json_type(context_json) = 'object'),
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL,
      started_at TEXT,
      finished_at TEXT,
      finish_reason TEXT CHECK(finish_reason IS NULL OR finish_reason IN
        ('completed', 'max-tokens', 'cancelled', 'error', 'interrupted')),
      error_code TEXT,
      error_message TEXT,
      last_seq INTEGER NOT NULL DEFAULT 0
        CHECK(typeof(last_seq) = 'integer' AND last_seq >= 0),
      FOREIGN KEY(conversation_id) REFERENCES conversations(id)
        ON DELETE CASCADE ON UPDATE RESTRICT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_agent_runs_state ON agent_runs(state)
    """,
    # Startup reconciliation only ever scans active runs; the table grows forever.
    """
    CREATE INDEX IF NOT EXISTS idx_agent_runs_active
    ON agent_runs(state)
    WHERE state IN ('queued', 'running', 'awaiting_confirmation')
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_agent_runs_conversation
    ON agent_runs(conversation_id, created_at DESC)
    """,
    """
    CREATE TABLE IF NOT EXISTS run_events (
      run_id TEXT NOT NULL,
      seq INTEGER NOT NULL CHECK(typeof(seq) = 'integer' AND seq >= 1),
      type TEXT NOT NULL CHECK(type IN
        ('text_delta', 'tool_proposed', 'tool_result',
         'artifact_ready', 'usage', 'terminal')),
      timestamp TEXT NOT NULL,
      payload_json TEXT NOT NULL
        CHECK(json_valid(payload_json) AND json_type(payload_json) = 'object'),
      PRIMARY KEY (run_id, seq),
      FOREIGN KEY(run_id) REFERENCES agent_runs(id)
        ON DELETE CASCADE ON UPDATE RESTRICT
    )
    """,
    # One terminal event per run, enforced by the database as well as the store.
    """
    CREATE UNIQUE INDEX IF NOT EXISTS uq_run_events_terminal
    ON run_events(run_id) WHERE type = 'terminal'
    """,
    """
    CREATE TRIGGER IF NOT EXISTS run_events_no_events_after_terminal
    BEFORE INSERT ON run_events
    WHEN NEW.type <> 'terminal'
      AND EXISTS (SELECT 1 FROM run_events WHERE run_id = NEW.run_id AND type = 'terminal')
    BEGIN SELECT RAISE(ABORT, 'run already has its terminal event'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS agent_runs_last_seq_monotonic
    BEFORE UPDATE OF last_seq ON agent_runs
    WHEN NEW.last_seq < OLD.last_seq
    BEGIN SELECT RAISE(ABORT, 'agent run last_seq must not decrease'); END
    """,
    """
    CREATE TABLE IF NOT EXISTS agent_actions (
      id TEXT PRIMARY KEY NOT NULL,
      run_id TEXT NOT NULL,
      tool_name TEXT NOT NULL CHECK(length(trim(tool_name)) > 0),
      command_id TEXT NOT NULL,
      idempotency_key TEXT NOT NULL CHECK(length(trim(idempotency_key)) > 0),
      fingerprint TEXT NOT NULL CHECK(length(fingerprint) = 64),
      status TEXT NOT NULL CHECK(status IN
        ('proposed', 'confirmed', 'rejected', 'applied')),
      resource_ids_json TEXT NOT NULL DEFAULT '[]'
        CHECK(json_valid(resource_ids_json) AND json_type(resource_ids_json) = 'array'),
      revisions_json TEXT NOT NULL DEFAULT '{}'
        CHECK(json_valid(revisions_json) AND json_type(revisions_json) = 'object'),
      created_at TEXT NOT NULL,
      UNIQUE(run_id, idempotency_key),
      FOREIGN KEY(run_id) REFERENCES agent_runs(id)
        ON DELETE CASCADE ON UPDATE RESTRICT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_agent_actions_run_status
    ON agent_actions(run_id, status)
    """,
    """
    CREATE TABLE IF NOT EXISTS agent_authorizations (
      ref TEXT PRIMARY KEY NOT NULL CHECK(length(ref) >= 32),
      run_id TEXT NOT NULL,
      action_category TEXT NOT NULL CHECK(length(trim(action_category)) > 0),
      scope_json TEXT NOT NULL
        CHECK(json_valid(scope_json) AND json_type(scope_json) = 'object'),
      issued_at TEXT NOT NULL,
      expires_at TEXT NOT NULL,
      consumed_at TEXT,
      CHECK(expires_at > issued_at),
      FOREIGN KEY(run_id) REFERENCES agent_runs(id)
        ON DELETE CASCADE ON UPDATE RESTRICT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_agent_authorizations_run
    ON agent_authorizations(run_id)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_agent_authorizations_expires
    ON agent_authorizations(expires_at)
    """,
    """
    CREATE TABLE IF NOT EXISTS provider_calls (
      id TEXT PRIMARY KEY NOT NULL,
      run_id TEXT NOT NULL,
      provider_profile_id TEXT NOT NULL,
      provider TEXT NOT NULL,
      model_id TEXT NOT NULL,
      started_at TEXT NOT NULL,
      ended_at TEXT,
      status TEXT NOT NULL CHECK(status IN ('ok', 'error', 'cancelled')),
      prompt_tokens INTEGER CHECK(prompt_tokens IS NULL OR
        (typeof(prompt_tokens) = 'integer' AND prompt_tokens >= 0)),
      completion_tokens INTEGER CHECK(completion_tokens IS NULL OR
        (typeof(completion_tokens) = 'integer' AND completion_tokens >= 0)),
      total_tokens INTEGER CHECK(total_tokens IS NULL OR
        (typeof(total_tokens) = 'integer' AND total_tokens >= 0)),
      usage_source TEXT NOT NULL CHECK(usage_source IN ('provider', 'unknown')),
      cost_estimate REAL,
      cost_currency TEXT,
      price_version TEXT,
      CHECK(usage_source <> 'unknown' OR
        (prompt_tokens IS NULL AND completion_tokens IS NULL AND total_tokens IS NULL)),
      FOREIGN KEY(run_id) REFERENCES agent_runs(id)
        ON DELETE CASCADE ON UPDATE RESTRICT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_provider_calls_run_started
    ON provider_calls(run_id, started_at)
    """,
)


def apply(connection: sqlite3.Connection) -> None:
    """Create the agent tables. Runs inside the runner's transaction."""
    for statement in STATEMENTS:
        connection.execute(statement)


MIGRATION = Migration(version="0004_agent_tables", name="agent_tables", apply=apply)
