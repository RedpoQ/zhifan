"""0153: a study thread remembers the Objective version sealed in it (#153).

One nullable column on ``study_threads``:

    objective_version_id TEXT REFERENCES objective_versions(id)

Semantics:

* the column is a **pointer**, like ``note_id`` and ``conversation_id``. The
  frozen definition, its grounding snapshot, its Questions, its Attempts and its
  Evidence stay with ``objective_versions`` and the owners that already hold
  them; nothing is copied here;
* it names the version the learner last sealed *in this thread*, so the normal
  entry (the thread list) can reopen that version instead of an empty form.
  It is deliberately not "the newest version overall": a version sealed in
  another thread, or found by title, is never adopted;
* the foreign key makes a dangling pointer impossible. Sealed versions are
  immutable and never deleted, so a bound version stays readable for the life of
  the thread; a version that is not bound stays readable through its own URL;
* NULL is the honest value for every thread that existed before this step and for
  any thread whose Objective cannot be proven to belong to it. This step
  backfills nothing: guessing an owner would silently move one thread's evidence
  into another.

SQLite accepts ``ADD COLUMN`` with a ``REFERENCES`` clause as long as the default
value is NULL, so no table rebuild is needed and the inbound foreign keys of
``study_thread_checkpoints`` / ``study_thread_challenges`` are untouched.

The step is re-runnable after the rollback script removes its ledger row: a
database that already has the column is left alone.
"""
from __future__ import annotations

import sqlite3

from . import Migration

VERSION = "0153_study_thread_objective_binding"
TABLE = "study_threads"
COLUMN = "objective_version_id"

ADD_COLUMN = (
    "ALTER TABLE study_threads ADD COLUMN objective_version_id TEXT"
    " REFERENCES objective_versions(id) ON DELETE RESTRICT ON UPDATE RESTRICT"
)


def _has_column(connection: sqlite3.Connection) -> bool:
    return any(
        str(row["name"]) == COLUMN
        for row in connection.execute(f"PRAGMA table_info({TABLE})")
    )


def apply(connection: sqlite3.Connection) -> None:
    """Add the binding column inside the runner's transaction."""
    if _has_column(connection):
        return
    connection.execute(ADD_COLUMN)


MIGRATION = Migration(
    version=VERSION, name="study_thread_objective_binding", apply=apply
)
