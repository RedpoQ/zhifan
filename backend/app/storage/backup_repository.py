"""Storage primitives for consistent backups: database copy and the ledger.

Contract: `docs/ARCHITECTURE_CONTRACT.md` §6 (cross-resource writes) and the
plan §5.6 (a backup must contain the SQLite file and the referenced files
together).

Why the copy lives here: gate **G8** allows ``sqlite3.connect`` only inside
``app/storage``, and a backup must not be a naive file copy. ``Connection.backup``
is SQLite's own online-backup API: it reads a consistent snapshot of the source
database (no half-written pages, no "copied a file while a writer was active")
and writes it into a fresh target file. WAL is not enabled, but the same API is
what keeps the copy valid regardless.

Nothing here decides *when* to copy, where the artifact goes, or how a failure is
cleaned up; that ordering is ``app/services/backup_service.py``.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from .database import get_readonly_connection


def copy_database(source_db_path: Path | str, target_db_path: Path | str) -> None:
    """Write a consistent copy of ``source`` into ``target`` (must not exist yet)."""
    source_path = Path(source_db_path)
    target_path = Path(target_db_path)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(get_readonly_connection(source_path)) as source:
        with closing(sqlite3.connect(target_path)) as target:
            source.backup(target)


def integrity_check(conn: sqlite3.Connection) -> str:
    row = conn.execute("PRAGMA integrity_check;").fetchone()
    return str(row[0]) if row is not None else "unknown"


def foreign_key_violations(conn: sqlite3.Connection) -> list[tuple[Any, ...]]:
    return [tuple(row) for row in conn.execute("PRAGMA foreign_key_check;").fetchall()]


def applied_schema_versions(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute("SELECT version FROM schema_migrations ORDER BY version;").fetchall()
    return [str(row[0]) for row in rows]


def document_ids(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute("SELECT id FROM documents ORDER BY id;").fetchall()
    return [str(row[0]) for row in rows]


def insert_backup(
    conn: sqlite3.Connection,
    *,
    id: str,
    created_at: str,
    format_version: int,
    artifact_path: str,
    database_sha256: str,
    manifest_sha256: str,
    file_count: int,
    total_bytes: int,
) -> None:
    conn.execute(
        """
        INSERT INTO backups (
          id, created_at, format_version, artifact_path, database_sha256,
          manifest_sha256, file_count, total_bytes
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            id, created_at, format_version, artifact_path, database_sha256,
            manifest_sha256, file_count, total_bytes,
        ),
    )


def get_backup(conn: sqlite3.Connection, backup_id: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM backups WHERE id = ?;", (backup_id,)).fetchone()
    return None if row is None else dict(row)


def list_backups(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM backups ORDER BY created_at DESC, id DESC;"
    ).fetchall()
    return [dict(row) for row in rows]
