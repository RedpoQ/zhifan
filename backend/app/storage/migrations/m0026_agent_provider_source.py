"""0026: where an Agent provider row came from.

Why this exists: since the config unification one install can hold a provider the
one-time legacy desktop import created (the old ``llm`` section is its source)
next to providers the user saved. The settings screen has to say which is which
- "this one came from your old config, replace its key rather than delete it"
(#413) - and the origin has to survive the row being edited, because a migrated
provider whose key was re-entered is still the migrated provider.

Why a column instead of a derivation: the import writes the provider row and the
``legacy_desktop_llm_migrated_at`` mark with the same stamp, and it only runs
against an empty table. So ``created_at == mark`` identifies the imported row
*today*, but that is two timestamps happening to be equal, not a stored fact.
Nothing enforces "no two rows share a stamp" - a fixed clock in a test makes a
collision routine - and a rule that can silently label a hand-made provider as
imported is worse than no label.

The backfill uses that equality exactly once, where it is sound: at the moment
this step runs, the import has either never run (no mark, nothing to label) or it
wrote the row and the mark in one transaction against an empty table. Afterwards
every row carries a value, so "the column is NULL" is never a state readers have
to interpret.

Values: ``legacy_migration`` / ``user``. ``ALTER TABLE`` cannot add a CHECK, so
the column stays permissive at the storage layer (the trade 0022/0023 made); the
Service layer writes each of them and no request can set one.
"""

from __future__ import annotations

import sqlite3

from . import Migration

TABLE = "agent_providers"
COLUMN = "source"
SETTINGS_TABLE = "agent_settings"
SETTINGS_ID = "agent"
LEGACY_MIGRATION = "legacy_migration"
USER = "user"


def _columns(connection: sqlite3.Connection, table: str) -> set[str]:
    return {
        str(row[1])
        for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
    }


def apply(connection: sqlite3.Connection) -> None:
    """Add the total provenance column; repeatable and row-preserving."""
    if COLUMN not in _columns(connection, TABLE):
        connection.execute(f"ALTER TABLE {TABLE} ADD COLUMN {COLUMN} TEXT")
    has_mark = SETTINGS_TABLE in {
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
    }
    if has_mark:
        connection.execute(
            f"""
            UPDATE {TABLE}
               SET {COLUMN} = ?
             WHERE {COLUMN} IS NULL
               AND created_at = (
                     SELECT legacy_desktop_llm_migrated_at
                       FROM {SETTINGS_TABLE}
                      WHERE id = ?
                   )
            """,
            (LEGACY_MIGRATION, SETTINGS_ID),
        )
    connection.execute(
        f"UPDATE {TABLE} SET {COLUMN} = ? WHERE {COLUMN} IS NULL", (USER,)
    )


MIGRATION = Migration(
    version="0026_agent_provider_source",
    name="agent_provider_source",
    apply=apply,
)
