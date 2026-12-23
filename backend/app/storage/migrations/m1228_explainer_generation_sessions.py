"""1228: one durable row per explainer generation attempt, so it survives a restart.

Why a table and not the process-local turn registry it now sits beside:

* the registry in ``interactive_explainer_service`` only answers "is this chapter
  being generated *in this process* right now". A desktop restart, a second
  window or a reloaded page cannot see it, so a request that arrives after the
  process died starts a second model call for work that already happened (#1228);
* a generation is a user-visible fact with a beginning and an end: it is either
  running, or it finished with a published artifact revision, or it failed, or it
  was cancelled, or the process died under it (``interrupted``). That is state,
  and state lives in SQLite (``ARCHITECTURE_CONTRACT.md`` §6);
* the row is the idempotency record: ``request_key`` names the request (one
  binding plus the two flags) and the partial unique index keeps at most one
  *running* row per key, so a duplicate request joins instead of calling the model
  again. A key whose rows are all terminal is free - a retry after a failure must
  not be blocked by history.

``idempotency_key`` is the caller's own name for one request, and
``request_fingerprint`` is what that key asked for. A retry that lost its answer
- the completion reached nobody, the page reloaded, the tab died - replays the key
so it gets the published revision instead of paying for a second model call; the
same key asking something else is ``IDEMPOTENCY_CONFLICT``, never a silent
substitution. Both columns are nullable because a request without a key is legal;
the unique index is partial so terminal rows of the same key stay historical facts.

``artifact_id`` is nullable and written only when the attempt publishes: an
attempt is a record of *intent*, and one that never published has nothing to
point at. It is deliberately not a foreign key - a row must outlive the artifact
it names (``RESOURCE_NOT_FOUND`` on read, not a blocked delete).

``finished_at`` is checked against ``state``, so "running but finished" and
"terminal but still running" cannot both be stored, and a completed row must name
the revision it published.
"""
from __future__ import annotations

import sqlite3

from . import Migration

TABLES = ("explainer_generation_sessions",)

STATES = ("running", "completed", "interrupted", "cancelled", "failed")

STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS explainer_generation_sessions (
      id TEXT PRIMARY KEY NOT NULL CHECK(length(trim(id)) > 0),
      request_key TEXT NOT NULL CHECK(length(trim(request_key)) > 0),
      idempotency_key TEXT CHECK(
        idempotency_key IS NULL OR length(trim(idempotency_key)) > 0),
      request_fingerprint TEXT CHECK(
        request_fingerprint IS NULL OR length(trim(request_fingerprint)) > 0),
      learning_unit_id TEXT CHECK(
        learning_unit_id IS NULL OR length(trim(learning_unit_id)) > 0),
      study_thread_id TEXT CHECK(
        study_thread_id IS NULL OR length(trim(study_thread_id)) > 0),
      force_interactive INTEGER NOT NULL
        CHECK(force_interactive IN (0, 1)),
      regenerate INTEGER NOT NULL CHECK(regenerate IN (0, 1)),
      state TEXT NOT NULL
        CHECK(state IN ('running', 'completed', 'interrupted', 'cancelled', 'failed')),
      artifact_id TEXT CHECK(
        artifact_id IS NULL OR length(trim(artifact_id)) > 0),
      artifact_revision INTEGER
        CHECK(artifact_revision IS NULL OR artifact_revision >= 1),
      error_code TEXT CHECK(error_code IS NULL OR length(trim(error_code)) > 0),
      error_message TEXT,
      created_at TEXT NOT NULL CHECK(length(trim(created_at)) > 0),
      updated_at TEXT NOT NULL CHECK(length(trim(updated_at)) > 0),
      finished_at TEXT,
      CHECK((state = 'running') = (finished_at IS NULL)),
      CHECK((learning_unit_id IS NULL) <> (study_thread_id IS NULL)),
      CHECK(state <> 'completed' OR (artifact_id IS NOT NULL
        AND artifact_revision IS NOT NULL))
    )
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_explainer_sessions_running
    ON explainer_generation_sessions(request_key)
    WHERE state = 'running'
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_explainer_sessions_idempotency
    ON explainer_generation_sessions(idempotency_key)
    WHERE idempotency_key IS NOT NULL
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_explainer_sessions_binding
    ON explainer_generation_sessions(learning_unit_id, study_thread_id, created_at DESC)
    """,
)


def apply(connection: sqlite3.Connection) -> None:
    """Create the session table. Runs inside the runner's transaction."""
    for statement in STATEMENTS:
        connection.execute(statement)


MIGRATION = Migration(
    version="1228_explainer_generation_sessions",
    name="explainer_generation_sessions",
    apply=apply,
)
