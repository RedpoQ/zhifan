"""Roll back 0289 before starting a build that predates it.

The migration ledger carries a checksum per row and ``database._verify_ledger``
refuses to start when a recorded version is unknown to the running build, so
"roll back" cannot mean "start the old binary": that build would refuse this
database. This script is the explicit step to run first.

It does exactly one thing: delete the ``0289_fsrs_card_objective_identity`` ledger
row, so the build that owns this migration applies it again on its next start. The
step is re-runnable and detects its own shape, so a second run is a no-op.

It deliberately does **not** restore ``fsrs_cards.learning_unit_id NOT NULL`` and
does **not** drop ``objective_version_id``. SQLite can only remove a column or
restore that constraint by rebuilding the table, and every rebuild of a table that
already holds Objective-identity cards has to either delete them or invent a
LearningUnit identity for them. Losing the cards or fabricating a unit they never
named is worse than a schema that is more permissive than the reading code, so this
script refuses both. A pre-0289 build keeps working: it selects and inserts named
columns, and an added nullable column is not in the way.

Usage::

    python backend/scripts/rollback_m0289_fsrs_card_objective_identity.py --db <path>
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.storage.database import get_connection
from app.storage.migrations.m0289_fsrs_card_objective_identity import VERSION

TABLE = "fsrs_cards"
REBUILD_TABLE = "fsrs_cards__objective_identity_rebuild"
INDEX = "idx_fsrs_cards_learning_unit"
# Byte-for-byte the CHECK predicates the frozen 0017 step declares. A drift test
# extracts them from that module's source text and fails when the two differ.
FROZEN_STATE_CHECK = "state TEXT NOT NULL CHECK(state IN ('new', 'review'))"
FROZEN_REVIEW_COUNT_CHECK = "review_count INTEGER NOT NULL DEFAULT 0 CHECK(review_count >= 0)"
FROZEN_INDEX_SQL = "CREATE INDEX IF NOT EXISTS {index} ON fsrs_cards(learning_unit_id, id)".format(
    index=INDEX
)
INBOUND_TABLES = ("fsrs_review_history", "release_review_attempts")

REFUSED_REASONS = {
    "--restore-not-null": "restoring NOT NULL requires rebuilding fsrs_cards",
    "--tighten": "restoring NOT NULL requires rebuilding fsrs_cards",
    "--drop-objective-column": "dropping objective_version_id discards cards this rollback must keep",
    "--delete-objective-cards": "deleting Objective-identity cards loses data this rollback must keep",
    "--backfill-learning-unit": "inventing a LearningUnit identity fabricates material",
    "--invent-learning-unit": "inventing a LearningUnit identity fabricates material",
}

NOT_RESTORED = (
    "learning_unit_id stays nullable and objective_version_id stays on the table on "
    "purpose: SQLite can only tighten or drop a column by rebuilding fsrs_cards, and a "
    "rebuild that already holds Objective-identity cards must either delete them or "
    "invent a LearningUnit identity for them. Neither is allowed, so this rollback keeps "
    "the rows and the permissive shape, and the reading code tolerates both target kinds."
)


def refuse(argv: list[str]) -> str | None:
    """Return the refusal message when argv asks for a data-destroying rollback."""
    for argument in argv:
        flag = argument.split("=", 1)[0]
        reason = REFUSED_REASONS.get(flag)
        if reason is not None:
            return (
                f"REFUSED {flag}: {reason}. This rollback never deletes a card and never "
                "invents a LearningUnit identity, so it cannot tighten the table back. "
                + NOT_RESTORED
            )
    return None


def normalized(sql: str) -> str:
    return " ".join(sql.split())


def stored_form(ddl: str) -> str:
    """How sqlite_master keeps this statement: no IF NOT EXISTS, whitespace collapsed."""
    return normalized(ddl.replace("IF NOT EXISTS ", "", 1))


def _table_ddl(connection: sqlite3.Connection) -> str:
    row = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (TABLE,)
    ).fetchone()
    if row is None:
        raise ValueError(f"{TABLE} table is missing")
    return str(row[0])


def inspect(connection: sqlite3.Connection) -> dict[str, object]:
    ddl = normalized(_table_ddl(connection))
    columns = {
        str(row["name"]): int(row["notnull"])
        for row in connection.execute(f"PRAGMA table_info({TABLE})")
    }
    index_sql = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'index' AND name = ?", (INDEX,)
    ).fetchone()
    inbound = {
        table: sorted(
            {
                (str(row["table"]), str(row["from"]))
                for row in connection.execute(f"PRAGMA foreign_key_list({table})")
            }
        )
        for table in INBOUND_TABLES
    }
    return {
        "columns": columns,
        "objectiveColumnPresent": "objective_version_id" in columns,
        "learningUnitIdNullable": columns.get("learning_unit_id") == 0,
        "stateCheckPresent": normalized(FROZEN_STATE_CHECK) in ddl,
        "reviewCountCheckPresent": normalized(FROZEN_REVIEW_COUNT_CHECK) in ddl,
        "indexRestored": index_sql is not None
        and normalized(str(index_sql[0])) == stored_form(FROZEN_INDEX_SQL),
        "inboundForeignKeys": inbound,
        "cards": int(connection.execute(f"SELECT COUNT(*) FROM {TABLE}").fetchone()[0]),
        "objectiveCards": int(
            connection.execute(
                f"SELECT COUNT(*) FROM {TABLE} WHERE objective_version_id IS NOT NULL"
            ).fetchone()[0]
        ),
        "unitCards": int(
            connection.execute(
                f"SELECT COUNT(*) FROM {TABLE}"
                " WHERE objective_version_id IS NULL AND learning_unit_id IS NOT NULL"
            ).fetchone()[0]
        ),
        "foreignKeyCheck": list(connection.execute("PRAGMA foreign_key_check")),
        "integrityCheck": str(connection.execute("PRAGMA integrity_check").fetchone()[0]),
    }


def rollback(db_path: Path) -> dict[str, object]:
    connection = get_connection(db_path)
    try:
        ledger = connection.execute(
            "SELECT COUNT(*) FROM schema_migrations WHERE version = ?", (VERSION,)
        ).fetchone()[0]
        state = inspect(connection)
        if state["objectiveColumnPresent"] is not True or state["learningUnitIdNullable"] is not True:
            raise ValueError(
                "fsrs_cards is not in its post-0289 shape; this rollback refuses to "
                "guess which data a rebuild already lost"
            )
        connection.execute("BEGIN IMMEDIATE")
        try:
            removed = connection.execute(
                "DELETE FROM schema_migrations WHERE version = ?", (VERSION,)
            ).rowcount
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        stale_rebuild = int(
            connection.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE name = ?", (REBUILD_TABLE,)
            ).fetchone()[0]
        )
        return {
            "ledgerRowsBefore": int(ledger),
            "ledgerRowsRemoved": int(removed),
            "leftoverRebuildTable": stale_rebuild,
            **state,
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
    try:
        result = rollback(args.db)
    except ValueError as exc:
        print(f"BLOCKED: {exc}", file=sys.stderr)
        return 2
    print(f"database: {args.db}")
    print(f"ledger rows for {VERSION} before: {result['ledgerRowsBefore']}")
    print(f"ledger rows removed: {result['ledgerRowsRemoved']}")
    print(
        f"{TABLE} preserved: {result['cards']} "
        f"(objective-identity: {result['objectiveCards']}, unit-identity: {result['unitCards']})"
    )
    print(f"objective_version_id still present: {result['objectiveColumnPresent']}")
    print(f"learning_unit_id still nullable: {result['learningUnitIdNullable']}")
    print(f"{INDEX} still present: {result['indexRestored']}")
    print(f"state / review_count CHECK still present: {result['stateCheckPresent']} / "
          f"{result['reviewCountCheckPresent']}")
    print(f"inbound foreign keys: {result['inboundForeignKeys']}")
    print(f"foreign_key_check: {'ok' if not result['foreignKeyCheck'] else result['foreignKeyCheck']}")
    print(f"integrity_check: {result['integrityCheck']}")
    print(NOT_RESTORED)
    return 0


if __name__ == "__main__":
    sys.exit(main())
