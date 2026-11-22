"""0024: Explicit note references to saved external learning records.

Start with an empty relation set. An activity's resource links do not identify
which of its external records a note is meant to cite.
"""
from __future__ import annotations

import sqlite3

from . import Migration

TABLES = ("note_external_sources",)


def apply(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS note_external_sources (
          note_id TEXT NOT NULL REFERENCES notes(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
          external_record_id TEXT NOT NULL REFERENCES external_learning_records(id)
            ON DELETE RESTRICT ON UPDATE RESTRICT,
          PRIMARY KEY (note_id, external_record_id)
        );
        """
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_note_external_sources_record "
        "ON note_external_sources(external_record_id);"
    )


MIGRATION = Migration(version="0024_note_external_sources", name="note_external_sources", apply=apply)
