"""0018: which practice question an interactive artifact card exercises.

An OpenUI card can be a *practice* on one stored question. That binding is the
only way a submission can become real evidence: a WeaknessItem needs a
``question_id`` and a ``learning_unit_id`` (``insert_weakness_item`` refuses to
write without current rows for both), and an artifact row holds neither.

Shape decisions:

* one nullable column on ``artifacts`` instead of a link table: an artifact
  exercises at most one question, and the column is written once at creation
  together with every other envelope field. A link table would model a
  many-to-many relation nothing in the product has;
* **nullable** means "this card is not bound to a stored question" - the normal
  case for a diagnostic card the model invents. A submission from such a card is
  still an observation, it just cannot claim a blind spot in a question set;
* **no foreign key**: ``artifacts`` is written by the agent tool layer and read
  on a read-only connection; a FK to ``questions`` would make an artifact
  undeletable-when-the-question-changed and would fail an old artifact after a
  re-import. The submission path resolves the question through the answer
  service and degrades with a stated reason when it is gone;
* **no backfill**: an existing artifact was created before the binding existed,
  so "no bound question" is the truthful value. Guessing one from a document id
  or a title would invent evidence.

Nothing here writes ``weakness_items``, ``review_tasks``,
``review_sessions`` or ``review_schedules``; this step only adds a nullable
column to an existing table. The runner owns the single ``BEGIN IMMEDIATE`` and
the ``PRAGMA foreign_key_check``, and the ALTER is idempotent so a manual
re-apply cannot fail on a duplicate column.
"""
from __future__ import annotations

import sqlite3

from . import Migration

#: The optional practice binding on ``artifacts``.
PRACTICE_COLUMN = "practice_question_id"

TABLES: tuple[str, ...] = ()


def _column_exists(conn: sqlite3.Connection, table: str, column: str) -> bool:
    return any(str(row[1]) == column for row in conn.execute(f"PRAGMA table_info({table})"))


def apply(connection: sqlite3.Connection) -> None:
    """Add the nullable binding column. Runs inside the runner's transaction."""
    if _column_exists(connection, "artifacts", PRACTICE_COLUMN):
        return
    connection.execute(f"ALTER TABLE artifacts ADD COLUMN {PRACTICE_COLUMN} TEXT")


MIGRATION = Migration(
    version="0018_artifact_practice_question",
    name="artifact_practice_question",
    apply=apply,
)
