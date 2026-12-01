"""0289: a review card names an Objective version, and may name no material.

Two changes, one rebuild:

1. ``fsrs_cards.learning_unit_id`` becomes nullable, so a card can schedule
   review for a material-free Objective (#286's ``criterion_text_contract``).
2. ``fsrs_cards.objective_version_id`` is added, referencing the exact sealed
   ``objective_versions`` row the card schedules.

A card keeps at least one identity: the new table-level ``CHECK`` refuses a row
that names neither an Objective version nor a LearningUnit. Old cards keep
``learning_unit_id`` and gain a NULL ``objective_version_id``; nothing about
their scheduling, their history or the derived release state changes.

SQLite cannot drop a NOT NULL constraint, so the column change is a table
rebuild. The runner owns the transaction and keeps ``PRAGMA foreign_keys`` ON,
and both ``PRAGMA foreign_keys`` and ``PRAGMA writable_schema`` are unusable
there. The step therefore defers the constraint checks: ``PRAGMA defer_foreign_keys``
still works inside a transaction, so ``DROP TABLE fsrs_cards`` does not fail on
the rows that ``fsrs_review_history`` and ``release_review_attempts`` still
reference. The step turns deferral off again before it returns, which re-checks
those constraints immediately, inside the transaction. Dropping the table also
leaves the two referencing tables' DDL untouched; renaming the old table away
would rewrite their ``REFERENCES`` clauses. P1 rehearsed exactly this on all
three candidate tables before this step existed.

The ``state`` / ``review_count`` CHECK texts, the ``idx_fsrs_cards_learning_unit``
index and both inbound foreign keys survive byte for byte; the step derives the
new DDL from the stored one and refuses to run when the round trip does not
reproduce it exactly.

The step is re-runnable after the rollback script removes its ledger row: a
database that already has ``objective_version_id`` only skips the rebuild.
"""
from __future__ import annotations

import sqlite3

from . import Migration

VERSION = "0289_fsrs_card_objective_identity"
TABLE = "fsrs_cards"
REBUILD_TABLE = "fsrs_cards__objective_identity_rebuild"
STRICT_COLUMN = "learning_unit_id TEXT NOT NULL"
RELAXED_COLUMN = "learning_unit_id TEXT"
OBJECTIVE_COLUMN = (
    "objective_version_id TEXT"
    " REFERENCES objective_versions(id) ON DELETE RESTRICT ON UPDATE RESTRICT"
)
# Both anchors are the stored 0017 text, so a schema that drifted fails loudly
# instead of producing a silently different table.
FOREIGN_KEY_ANCHOR = "FOREIGN KEY(learning_unit_id) REFERENCES learning_units(id)"
CHECK_ANCHOR = "CHECK(\n        (state = 'new'"
IDENTITY_CHECK = (
    "CHECK(objective_version_id IS NOT NULL OR learning_unit_id IS NOT NULL),\n      "
)


def _table_ddl(connection: sqlite3.Connection, name: str) -> str | None:
    row = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
    ).fetchone()
    return None if row is None else str(row[0])


def relaxed_ddl(ddl: str) -> str:
    """The 0289 shape, derived from the stored 0017 text.

    The round trip at the end is the guard: it returns the caller's bytes exactly,
    so a schema whose text drifted cannot become a different table by accident.
    """
    relaxed = ddl.replace(STRICT_COLUMN, RELAXED_COLUMN, 1)
    if relaxed.count(FOREIGN_KEY_ANCHOR) != 1 or relaxed.count(CHECK_ANCHOR) != 1:
        raise ValueError("fsrs_cards DDL has an unexpected shape")
    with_column = relaxed.replace(
        FOREIGN_KEY_ANCHOR, f"{OBJECTIVE_COLUMN},\n      {FOREIGN_KEY_ANCHOR}", 1
    )
    with_check = with_column.replace(CHECK_ANCHOR, IDENTITY_CHECK + CHECK_ANCHOR, 1)
    rebuilt = with_check.replace(IDENTITY_CHECK + CHECK_ANCHOR, CHECK_ANCHOR, 1)
    rebuilt = rebuilt.replace(f"{OBJECTIVE_COLUMN},\n      ", "", 1)
    if rebuilt.replace(RELAXED_COLUMN, STRICT_COLUMN, 1) != ddl:
        raise ValueError("fsrs_cards DDL round trip did not reproduce the stored text")
    return with_check


def _index_sql(connection: sqlite3.Connection) -> list[str]:
    return [
        str(row[0])
        for row in connection.execute(
            "SELECT sql FROM sqlite_master"
            " WHERE type = 'index' AND tbl_name = ? AND sql IS NOT NULL",
            (TABLE,),
        )
    ]


def add_objective_identity(connection: sqlite3.Connection) -> bool:
    """Rebuild ``fsrs_cards``; returns False when the shape was already 0289's."""
    ddl = _table_ddl(connection, TABLE)
    if ddl is None:
        raise ValueError("fsrs_cards table is missing")
    if "objective_version_id" in ddl:
        return False  # Already applied by an earlier run of this step.
    rebuilt_ddl = relaxed_ddl(ddl)
    index_sql = _index_sql(connection)
    connection.execute(f"CREATE TABLE {REBUILD_TABLE} (" + rebuilt_ddl.partition("(")[2])
    columns = ",".join(
        str(row["name"]) for row in connection.execute(f"PRAGMA table_info({TABLE})")
    )
    connection.execute(
        f"INSERT INTO {REBUILD_TABLE} ({columns}) SELECT {columns} FROM {TABLE}"
    )
    # Deferral is the only constraint switch that works inside the runner's
    # transaction. It is turned off again below, before this step returns.
    connection.execute("PRAGMA defer_foreign_keys = ON")
    connection.execute(f"DROP TABLE {TABLE}")
    connection.execute(f"ALTER TABLE {REBUILD_TABLE} RENAME TO {TABLE}")
    for sql in index_sql:
        connection.execute(sql)
    connection.execute("PRAGMA defer_foreign_keys = OFF")
    return True


def apply(connection: sqlite3.Connection) -> None:
    add_objective_identity(connection)


MIGRATION = Migration(
    version=VERSION, name="fsrs_card_objective_identity", apply=apply
)
