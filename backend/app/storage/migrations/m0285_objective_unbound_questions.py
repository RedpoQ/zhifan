"""0285: an Objective may be observed without material.

Two changes, one step:

1. ``questions.learning_unit_id`` becomes nullable, so an instrument can carry
   an Objective identity without naming a Document, LearningUnit or chunk.
2. ``questions_objective_binding_insert_guard`` splits by whether the target
   Objective version has material bindings. The material branch is the baseline
   predicate unchanged, byte for byte, including its message. The material-free
   branch requires a sealed version, ``learning_unit_id IS NULL``, a JSON-valid
   snapshot whose ``objectiveTarget`` names that version with
   ``bindingSemantics='designed_to_observe'``, and no material identity at all.
   Snapshot format and criterion semantics stay outside this step (#286).

SQLite cannot drop a NOT NULL constraint, so the column change is a table
rebuild. The runner owns the transaction and keeps ``PRAGMA foreign_keys`` ON, and
both ``PRAGMA foreign_keys`` and ``PRAGMA writable_schema`` are unusable there.
The step therefore defers the constraint checks: ``PRAGMA defer_foreign_keys``
still works inside a transaction, so ``DROP TABLE questions`` does not fail on the
rows that ``answer_attempts``, ``weakness_items``, ``review_tasks`` and
``recall_submissions`` still reference. The step turns deferral off again before
it returns, which re-checks those constraints immediately, inside the
transaction. Dropping the table also leaves the four referencing tables' DDL
untouched; renaming the old table away would rewrite their ``REFERENCES`` clauses.

The step is re-runnable after the rollback script removes its ledger row: a
database whose column is already nullable only gets the guard trigger replaced.
"""
from __future__ import annotations

import sqlite3

from . import Migration

VERSION = "0285_objective_unbound_questions"
GUARD = "questions_objective_binding_insert_guard"
REBUILD_TABLE = "questions__unbound_rebuild"
STRICT_COLUMN = "learning_unit_id TEXT NOT NULL"
RELAXED_COLUMN = "learning_unit_id TEXT"

GUARD_DDL = """
CREATE TRIGGER questions_objective_binding_insert_guard
BEFORE INSERT ON questions
WHEN NEW.objective_version_id IS NOT NULL AND NOT (
  EXISTS (SELECT 1 FROM objective_learning_unit_bindings b
          WHERE b.objective_version_id = NEW.objective_version_id)
  AND EXISTS (
    SELECT 1
    FROM objective_versions ov
    JOIN objective_learning_unit_bindings b
      ON b.objective_version_id = ov.id
    JOIN learning_units lu ON lu.id = b.learning_unit_id
    JOIN documents d ON d.id = lu.document_id
    WHERE ov.id = NEW.objective_version_id
      AND ov.sealed_at IS NOT NULL
      AND b.learning_unit_id = NEW.learning_unit_id
      AND b.document_id = lu.document_id
      AND b.content_revision_id = lu.content_revision_id
      AND lu.content_revision_id = d.current_content_revision_id
      AND json_valid(NEW.instrument_snapshot_json)
      AND json_extract(NEW.instrument_snapshot_json, '$.formatVersion') = 2
      AND json_extract(NEW.instrument_snapshot_json, '$.id') = 'instrument:' || NEW.id || ':v2'
      AND json_extract(NEW.instrument_snapshot_json, '$.questionId') = NEW.id
      AND json_extract(NEW.instrument_snapshot_json, '$.learningUnitId') = NEW.learning_unit_id
      AND json_extract(NEW.instrument_snapshot_json, '$.documentId') = b.document_id
      AND json_extract(NEW.instrument_snapshot_json, '$.contentRevisionId') = b.content_revision_id
      AND json_type(NEW.instrument_snapshot_json, '$.objectiveTarget') = 'object'
      AND (SELECT COUNT(*) FROM json_each(NEW.instrument_snapshot_json, '$.objectiveTarget')) = 4
      AND json_extract(NEW.instrument_snapshot_json, '$.objectiveTarget.objectiveId') = ov.objective_id
      AND json_extract(NEW.instrument_snapshot_json, '$.objectiveTarget.objectiveVersionId') = ov.id
      AND json_extract(NEW.instrument_snapshot_json, '$.objectiveTarget.constructFamily') = ov.construct_family
      AND json_extract(NEW.instrument_snapshot_json, '$.objectiveTarget.bindingSemantics') = 'designed_to_observe'
  )
  OR (
    NOT EXISTS (SELECT 1 FROM objective_learning_unit_bindings b
                WHERE b.objective_version_id = NEW.objective_version_id)
    AND EXISTS (SELECT 1 FROM objective_versions ov
                WHERE ov.id = NEW.objective_version_id AND ov.sealed_at IS NOT NULL)
    AND NEW.learning_unit_id IS NULL
    AND json_valid(NEW.instrument_snapshot_json)
    AND json_type(NEW.instrument_snapshot_json, '$.objectiveTarget') = 'object'
    AND json_extract(NEW.instrument_snapshot_json, '$.objectiveTarget.objectiveVersionId') = NEW.objective_version_id
    AND json_extract(NEW.instrument_snapshot_json, '$.objectiveTarget.bindingSemantics') = 'designed_to_observe'
    AND json_extract(NEW.instrument_snapshot_json, '$.learningUnitId') IS NULL
    AND json_extract(NEW.instrument_snapshot_json, '$.documentId') IS NULL
    AND json_extract(NEW.instrument_snapshot_json, '$.contentRevisionId') IS NULL
  )
)
BEGIN SELECT RAISE(ABORT, 'bound question requires a sealed objective and matching v2 snapshot'); END
"""


def _table_ddl(connection: sqlite3.Connection, name: str) -> str | None:
    row = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
    ).fetchone()
    return None if row is None else str(row[0])


def relax_learning_unit_id(connection: sqlite3.Connection) -> None:
    """Rebuild ``questions`` with a nullable ``learning_unit_id``."""
    ddl = _table_ddl(connection, "questions")
    if ddl is None:
        raise ValueError("questions table is missing")
    if STRICT_COLUMN not in ddl:
        return  # Already relaxed by an earlier run of this step.
    relaxed = ddl.replace(STRICT_COLUMN, RELAXED_COLUMN, 1)
    if relaxed.replace(RELAXED_COLUMN, STRICT_COLUMN, 1) != ddl:
        raise ValueError("questions DDL has an unexpected learning_unit_id declaration")
    index_sql = [
        str(row[0])
        for row in connection.execute(
            "SELECT sql FROM sqlite_master"
            " WHERE type = 'index' AND tbl_name = 'questions' AND sql IS NOT NULL"
        )
    ]
    triggers = [
        (str(row[0]), str(row[1]))
        for row in connection.execute(
            "SELECT name, sql FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'questions'"
        )
    ]
    connection.execute(f"CREATE TABLE {REBUILD_TABLE} (" + relaxed.partition("(")[2])
    columns = ",".join(str(row[1]) for row in connection.execute("PRAGMA table_info(questions)"))
    connection.execute(
        f"INSERT INTO {REBUILD_TABLE} ({columns}) SELECT {columns} FROM questions"
    )
    # Deferral is the only constraint switch that works inside the runner's
    # transaction. It is turned off again below, before this step returns.
    connection.execute("PRAGMA defer_foreign_keys = ON")
    connection.execute("DROP TABLE questions")
    connection.execute(f"ALTER TABLE {REBUILD_TABLE} RENAME TO questions")
    for sql in index_sql:
        connection.execute(sql)
    for name, sql in triggers:
        if name != GUARD:
            connection.execute(sql)
    connection.execute("PRAGMA defer_foreign_keys = OFF")


def replace_guard(connection: sqlite3.Connection) -> None:
    """Install the material / no-material split binding guard."""
    connection.execute(f"DROP TRIGGER IF EXISTS {GUARD}")
    connection.execute(GUARD_DDL)


def apply(connection: sqlite3.Connection) -> None:
    relax_learning_unit_id(connection)
    replace_guard(connection)


MIGRATION = Migration(
    version=VERSION, name="objective_unbound_questions", apply=apply
)
