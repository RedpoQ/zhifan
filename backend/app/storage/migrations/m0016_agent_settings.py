"""0016: one global ``agent_settings`` row (active provider + migration mark).

Two facts belong to the whole Agent, not to a provider row:

* **which provider a run uses** when the caller does not name one. Before this
  step the answer was "whichever profile the registry listed first", i.e. the
  alphabetical id — not explainable to a user and unrelated to anything they
  selected. The selection is now explicit state.
* **whether the legacy desktop ``llm`` section has already been imported** into
  this table. The mark is what makes the import idempotent without "the table is
  empty" being the condition: a user who deletes every provider on purpose must
  not get the old key migrated back on the next start.

Shape decisions:

* **single row** (``CHECK(id = 'agent')``) instead of an ``is_active`` flag on
  ``agent_providers``. A flag would need a partial unique index and every write
  would have to clear the previous holder; one row has one value and no race.
* ``active_provider_id`` is a **real foreign key** with ``ON DELETE SET NULL``,
  so deleting the active provider clears the selection inside the same
  transaction as the delete — no request path has to remember to do it, and no
  dangling id can survive. Connections run with ``PRAGMA foreign_keys = ON``.
* both the selection and the mark are nullable: "nothing selected yet" and
  "never migrated" are legal states, and the row itself is created lazily by the
  first write (a read path must not write — invariant 4).

No learning table is touched and nothing is backfilled: an existing database
simply has no settings row, which reads as "no selection".
"""
from __future__ import annotations

import sqlite3

from . import Migration

TABLES = ("agent_settings",)

STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS agent_settings (
      id TEXT PRIMARY KEY NOT NULL CHECK(id = 'agent'),
      active_provider_id TEXT,
      legacy_desktop_llm_migrated_at TEXT,
      updated_at TEXT NOT NULL,
      FOREIGN KEY(active_provider_id) REFERENCES agent_providers(id)
        ON DELETE SET NULL ON UPDATE RESTRICT
    )
    """,
)


def apply(connection: sqlite3.Connection) -> None:
    """Create the single-row settings table. Runs inside the runner's transaction."""
    for statement in STATEMENTS:
        connection.execute(statement)


MIGRATION = Migration(version="0016_agent_settings", name="agent_settings", apply=apply)
