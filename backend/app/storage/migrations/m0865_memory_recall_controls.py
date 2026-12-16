"""0865: explicit scope grants and revocations for long-term-memory recall.

The recall projection itself stays read-only (``LONGTERM_MEMORY_CONTRACT`` §2.2
and §4): it never creates memory rows, summaries or indexes. This step adds the
smallest user-control record that A14 (#865) requires:

* ``grant`` — a user explicitly allows one existing learning record to be used
  as bounded recall background for one exact run scope (the canonical scope key
  derived from that run's ``LearningContext``; no other thread inherits it);
* ``revoke`` — the user disables one existing record for all future recall. A
  revocation is global (``scope_key = '*'``) so a new session cannot resurrect
  it, and it never deletes the original history row.

Rows are append-only: the triggers reject replacement, update and delete, and a
deterministic id / unique tuple makes a repeated command an idempotent no-op.
"""

from __future__ import annotations

import sqlite3

from . import Migration

TABLES = ("memory_recall_controls",)

STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS memory_recall_controls (
      id TEXT PRIMARY KEY NOT NULL,
      action TEXT NOT NULL CHECK(action IN ('grant', 'revoke')),
      scope_key TEXT NOT NULL CHECK(length(trim(scope_key)) > 0),
      source_ref TEXT NOT NULL CHECK(length(trim(source_ref)) > 0),
      created_at TEXT NOT NULL CHECK(length(trim(created_at)) > 0),
      UNIQUE(action, scope_key, source_ref)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_memory_recall_controls_scope"
    " ON memory_recall_controls(scope_key, action, source_ref)",
    "CREATE INDEX IF NOT EXISTS idx_memory_recall_controls_source"
    " ON memory_recall_controls(source_ref, action)",
    """
    CREATE TRIGGER IF NOT EXISTS memory_recall_controls_no_replace
    BEFORE INSERT ON memory_recall_controls
    WHEN EXISTS (
      SELECT 1 FROM memory_recall_controls
      WHERE id = NEW.id
        OR (
          action = NEW.action
          AND scope_key = NEW.scope_key
          AND source_ref = NEW.source_ref
        )
    )
    BEGIN SELECT RAISE(ABORT, 'memory recall control is append-only'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS memory_recall_controls_no_update
    BEFORE UPDATE ON memory_recall_controls
    BEGIN SELECT RAISE(ABORT, 'memory recall control is append-only'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS memory_recall_controls_no_delete
    BEFORE DELETE ON memory_recall_controls
    BEGIN SELECT RAISE(ABORT, 'memory recall control is append-only'); END
    """,
)


def apply(connection: sqlite3.Connection) -> None:
    """Create the append-only control table inside the runner's transaction."""
    for statement in STATEMENTS:
        connection.execute(statement)


MIGRATION = Migration(
    version="0865_memory_recall_controls",
    name="memory_recall_controls",
    apply=apply,
)
