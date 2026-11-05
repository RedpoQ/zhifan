"""0011: the backup ledger.

Numbering: 0010 belongs to W4's `0010_note_links`. A version number, once
allocated, is never reused; this step was renumbered from 0010 to 0011 before
integration, so an installation that only has 0009 applies 0010 and then 0011 in
that order on the next start (the runner applies every registered version that
is missing from the ledger, in version order).

Contract: `docs/ARCHITECTURE_CONTRACT.md` §6 — a cross-resource write is
"staging → atomic rename → commit the database row, cleaning the published
artifact on failure". This table is that commit point for a backup: the artifact
directory is published first, then exactly one row records it. If the row cannot
be written, the artifact is removed, so `backups` never names a directory that
does not exist.

What the row is *not*: the authority on whether an artifact is usable. Restore
re-verifies the manifest and every file hash; the ledger only answers "which
snapshots did this installation publish".

The backup's own copy of the database therefore contains every row written
before it and not its own row - a snapshot describes the state it captured, not
the act of capturing it.
"""
from __future__ import annotations

import sqlite3

from . import Migration

TABLES = ("backups",)

STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS backups (
      id TEXT PRIMARY KEY NOT NULL CHECK(length(trim(id)) > 0),
      created_at TEXT NOT NULL,
      format_version INTEGER NOT NULL CHECK(format_version >= 1),
      artifact_path TEXT NOT NULL CHECK(length(trim(artifact_path)) > 0),
      database_sha256 TEXT NOT NULL CHECK(length(database_sha256) = 64),
      manifest_sha256 TEXT NOT NULL CHECK(length(manifest_sha256) = 64),
      file_count INTEGER NOT NULL CHECK(typeof(file_count) = 'integer' AND file_count >= 0),
      total_bytes INTEGER NOT NULL CHECK(typeof(total_bytes) = 'integer' AND total_bytes >= 0)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_backups_created_at ON backups(created_at DESC)
    """,
)


def apply(connection: sqlite3.Connection) -> None:
    """Create the backup ledger. Runs inside the runner's transaction."""
    for statement in STATEMENTS:
        connection.execute(statement)


MIGRATION = Migration(version="0011_backups", name="backups", apply=apply)
