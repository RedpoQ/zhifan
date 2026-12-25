"""0013: which intent version was current when the user marked a goal completed.

Why a new table instead of a column (proof, version-tracked:
`docs/architecture/GOAL_COMPLETION_CONFIRMATION_PROOF.md`):

* ``goal_lifecycle_events`` is an append-only event stream whose only foreign key
  is ``goal_id -> goals``. It has no column that could hold an intent version, and
  adding one cannot express "a ``completed`` event must name a version": an
  ``ALTER ... ADD COLUMN ... CHECK`` over a database that already contains
  ``completed`` rows is rejected outright, and a single-column FK cannot see
  ``goal_id``, so a confirmation could point at another goal's version.
* Deriving the version from timestamps is not an option. ``_now()`` has
  second-level precision, so "complete then edit the criteria" inside one second
  makes ``occurred_at`` and ``created_at`` tie and any heuristic silently picks the
  wrong version.
* Writing the version id into ``note`` is free text: it is unvalidated, it shares
  a domain with human notes, and it cannot be corrected afterwards.

So the completion assertion gets its own append-only table:

* ``(intent_version_id, goal_id) -> goal_intent_versions(id, goal_id)`` uses the
  composite unique key that ``m0005`` already declares. "This version belongs to
  another goal" is therefore impossible rather than merely unlikely, and a
  dangling version id is rejected by SQLite.
* ``confirmation_no`` is the ordering key, not ``confirmed_at``: the newest
  confirmation is ``MAX(confirmation_no)``, so the answer never depends on clock
  resolution. ``confirmed_at`` keeps the wall-clock moment as a record only.
* ``UNIQUE(goal_id, intent_version_id)`` makes "confirm the same version twice" a
  conflict instead of a second, almost identical history row.
* The step does **not** backfill. A completion that happened before this table
  existed never involved the user asserting a specific version, and the proof
  shows the information is not recoverable. Legacy ``completed`` goals therefore
  stay at zero rows and are read as ``unknown``; that state is computed by
  ``app/services/goal_intent_service.py`` at read time and is not stored here.

The table changes nothing about lifecycle: ``completed`` still means "the user
pressed complete", the status set is unchanged, and the ``completed -> archived``
transition table is untouched. A confirmation is written by exactly two
application-layer entry points, both inside their own ``BEGIN IMMEDIATE``
transaction and both routed through ``app.services.goal_intent_service``:
``change_lifecycle`` (the first confirmation, for the version current when the
goal really becomes ``completed``) and ``confirm_completion`` (an explicit later
assertion, ADR 2026-11-08). Neither rewrites history; the table itself stays
append-only.
"""
from __future__ import annotations

import sqlite3

from . import Migration

TABLES = ("goal_completion_confirmations",)

STATEMENTS: tuple[str, ...] = (
    # ------------------------------------------------------------------
    # Confirmation rows (append-only; "newest" is MAX(confirmation_no))
    # ------------------------------------------------------------------
    """
    CREATE TABLE IF NOT EXISTS goal_completion_confirmations (
      id TEXT PRIMARY KEY NOT NULL,
      goal_id TEXT NOT NULL,
      confirmation_no INTEGER NOT NULL
        CHECK(typeof(confirmation_no) = 'integer' AND confirmation_no > 0),
      intent_version_id TEXT NOT NULL,
      confirmed_at TEXT NOT NULL,
      created_at TEXT NOT NULL,
      UNIQUE(goal_id, confirmation_no),
      UNIQUE(goal_id, intent_version_id),
      FOREIGN KEY(intent_version_id, goal_id)
        REFERENCES goal_intent_versions(id, goal_id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
      FOREIGN KEY(goal_id) REFERENCES goals(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT
    )
    """,
    # ------------------------------------------------------------------
    # Immutability and "next confirmation" guards
    # ------------------------------------------------------------------
    """
    CREATE TRIGGER IF NOT EXISTS goal_completion_confirmations_no_update
    BEFORE UPDATE ON goal_completion_confirmations
    BEGIN SELECT RAISE(ABORT, 'goal completion confirmation is immutable'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS goal_completion_confirmations_no_delete
    BEFORE DELETE ON goal_completion_confirmations
    BEGIN SELECT RAISE(ABORT, 'goal completion confirmation history is append-only'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS goal_completion_confirmations_insert_guard
    BEFORE INSERT ON goal_completion_confirmations
    BEGIN
      SELECT RAISE(ABORT, 'goal completion confirmation already exists')
        WHERE EXISTS (SELECT 1 FROM goal_completion_confirmations WHERE id = NEW.id);
      SELECT RAISE(ABORT, 'goal completion confirmation must be the next one')
        WHERE NEW.confirmation_no <> (
          SELECT COALESCE(MAX(confirmation_no), 0) + 1
          FROM goal_completion_confirmations WHERE goal_id = NEW.goal_id
        );
    END
    """,
)


def apply(connection: sqlite3.Connection) -> None:
    """Create the confirmation table and its guards. Runs inside the runner's transaction."""
    for statement in STATEMENTS:
        connection.execute(statement)


MIGRATION = Migration(
    version="0013_goal_completion_confirmations",
    name="goal_completion_confirmations",
    apply=apply,
)
