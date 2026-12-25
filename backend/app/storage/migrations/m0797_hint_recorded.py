"""0797: record whether a write supplied the hint flag or omitted it.

Both existing hint columns are NOT NULL booleans with a default of 0, so an
omitted request and an explicit ``false`` were stored identically. The new
nullable-free flag is 1 only when the caller supplied a boolean and 0 when the
field was omitted or the row predates this step. Readers keep both facts apart:
an unrecorded row projects to ``unknown`` rather than ``false``.
"""
from __future__ import annotations

import sqlite3

from . import Migration

COLUMNS = (
    ("learning_observations", "hint_recorded"),
    ("review_session_responses", "hint_recorded"),
)


def apply(conn: sqlite3.Connection) -> None:
    for table, column in COLUMNS:
        existing = {str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")}
        if column in existing:
            continue
        conn.execute(
            f"ALTER TABLE {table} ADD COLUMN {column} INTEGER NOT NULL DEFAULT 0"
            f" CHECK({column} IN (0, 1))"
        )


MIGRATION = Migration(
    version="0797_hint_recorded", name="hint_recorded", apply=apply,
)
