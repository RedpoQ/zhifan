"""Roll back 0285 before starting a build that predates it.

The migration ledger carries a checksum per row and ``database._verify_ledger``
refuses to start when a recorded version is unknown to the running build, so
"roll back" cannot mean "start the old binary": that build would refuse this
database. This script is the explicit step to run first.

It does exactly two things:

1. ``DROP TRIGGER questions_objective_binding_insert_guard`` and recreate it from
   the frozen 0001 baseline text, so a pre-0285 build sees the guard it expects.
2. Delete the ``0285_objective_unbound_questions`` ledger row, so the build that
   owns this migration applies it again on its next start.

It deliberately does **not** restore ``questions.learning_unit_id NOT NULL``.
SQLite can only restore that constraint by rebuilding the table, and every
rebuild of a table that already holds material-free rows has to either delete
them or invent a LearningUnit identity for them. Losing the rows or fabricating
their material identity is worse than a schema that is more permissive than the
code that reads it, so this script refuses both.

The column therefore stays nullable and the reading code that tolerates a NULL
LearningUnit stays on the branch. Nothing is deleted, nothing is invented.

Usage::

    python backend/scripts/rollback_m0285_objective_unbound_questions.py --db <path>
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.storage.database import get_connection
from app.storage.migrations.m0285_objective_unbound_questions import VERSION

GUARD = "questions_objective_binding_insert_guard"

# Byte-for-byte the text `app/storage/database.py` creates in the frozen 0001
# baseline, including its eight-space continuation indents. A drift test extracts
# that string from the source and fails when the two differ.
STRICT_GUARD_DDL = """\
CREATE TRIGGER IF NOT EXISTS questions_objective_binding_insert_guard
        BEFORE INSERT ON questions
        WHEN NEW.objective_version_id IS NOT NULL AND NOT EXISTS (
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
        BEGIN SELECT RAISE(ABORT, 'bound question requires a sealed objective and matching v2 snapshot'); END"""


def stored_guard_form(ddl: str) -> str:
    """How sqlite_master keeps this statement: no IF NOT EXISTS, whitespace collapsed."""
    return " ".join(ddl.replace("IF NOT EXISTS ", "", 1).split())

REFUSED_REASONS = {
    "--restore-not-null": "restoring NOT NULL requires rebuilding questions",
    "--tighten": "restoring NOT NULL requires rebuilding questions",
    "--delete-null-unit-rows": "deleting material-free rows loses data this rollback must keep",
    "--drop-null-unit-questions": "deleting material-free rows loses data this rollback must keep",
    "--backfill-learning-unit": "inventing a LearningUnit identity fabricates material",
    "--invent-learning-unit": "inventing a LearningUnit identity fabricates material",
}

NOT_RESTORED = (
    "learning_unit_id stays nullable on purpose: SQLite can only restore NOT NULL by "
    "rebuilding questions, and a rebuild that already holds material-free rows must "
    "either delete them or invent a LearningUnit identity for them. Neither is allowed, "
    "so this rollback keeps the rows and the permissive column, and reading tolerates a "
    "NULL LearningUnit in code."
)


def refuse(argv: list[str]) -> str | None:
    """Return the refusal message when argv asks for a data-destroying rollback."""
    for argument in argv:
        flag = argument.split("=", 1)[0]
        reason = REFUSED_REASONS.get(flag)
        if reason is not None:
            return (
                f"REFUSED {flag}: {reason}. This rollback never deletes a row and never "
                "invents a material identity, so it cannot tighten the column back. "
                + NOT_RESTORED
            )
    return None


def rollback(db_path: Path) -> dict[str, object]:
    connection = get_connection(db_path)
    try:
        ledger = connection.execute(
            "SELECT COUNT(*) FROM schema_migrations WHERE version = ?", (VERSION,)
        ).fetchone()[0]
        connection.execute("BEGIN IMMEDIATE")
        try:
            connection.execute(f"DROP TRIGGER IF EXISTS {GUARD}")
            connection.execute(STRICT_GUARD_DDL)
            removed = connection.execute(
                "DELETE FROM schema_migrations WHERE version = ?", (VERSION,)
            ).rowcount
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        columns = {
            row["name"]: row["notnull"] for row in connection.execute("PRAGMA table_info(questions)")
        }
        material_free = connection.execute(
            "SELECT COUNT(*) FROM questions WHERE learning_unit_id IS NULL"
        ).fetchone()[0]
        guard_sql = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'trigger' AND name = ?", (GUARD,)
        ).fetchone()[0]
        return {
            "ledgerRowsBefore": int(ledger),
            "ledgerRowsRemoved": int(removed),
            "questionsPreserved": int(
                connection.execute("SELECT COUNT(*) FROM questions").fetchone()[0]
            ),
            "materialFreeQuestionsPreserved": int(material_free),
            "learningUnitIdNullable": columns.get("learning_unit_id") == 0,
            "guardRestored": " ".join(str(guard_sql).split()) == stored_guard_form(STRICT_GUARD_DDL),
        }
    finally:
        connection.close()


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    refusal = refuse(argv)
    if refusal is not None:
        print(refusal, file=sys.stderr)
        return 3
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", required=True, type=Path, help="path to zhifan.sqlite3")
    args = parser.parse_args(argv)
    if not args.db.is_file():
        print(f"BLOCKED: {args.db} is not a file", file=sys.stderr)
        return 2
    result = rollback(args.db)
    print(f"database: {args.db}")
    print(f"ledger rows for {VERSION} before: {result['ledgerRowsBefore']}")
    print(f"ledger rows removed: {result['ledgerRowsRemoved']}")
    print(f"questions preserved: {result['questionsPreserved']} "
          f"(material-free: {result['materialFreeQuestionsPreserved']})")
    print(f"{GUARD} restored from the 0001 baseline: {result['guardRestored']}")
    print(f"learning_unit_id still nullable: {result['learningUnitIdNullable']}")
    print(NOT_RESTORED)
    return 0


if __name__ == "__main__":
    sys.exit(main())
