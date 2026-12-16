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

import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from .database import get_readonly_connection

_FTS_SHADOW_SUFFIXES = ("_data", "_idx", "_content", "_docsize", "_config")


def file_sha256(path: Path | str) -> str:
    """Return the hex SHA-256 digest of ``path``."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def probe_write_lock(db_path: Path | str) -> bool:
    """Return True only when an immediate SQLite write lock can be acquired cleanly."""
    target = Path(db_path)
    if not target.is_file():
        return True
    uri = f"{target.resolve().as_uri()}?mode=rw"
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=0.0, isolation_level=None)
        conn.execute("PRAGMA busy_timeout = 0;")
        conn.execute("BEGIN IMMEDIATE;")
        conn.execute("ROLLBACK;")
        return True
    except sqlite3.OperationalError as exc:
        lowered = str(exc).lower()
        if "locked" in lowered or "busy" in lowered:
            return False
        raise
    finally:
        if conn is not None:
            conn.close()


def has_table(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name = ?;",
        (table_name,),
    ).fetchone()
    return row is not None


def list_user_tables(conn: sqlite3.Connection) -> list[str]:
    """Discover non-system, non-FTS-shadow tables dynamically from sqlite_master."""
    virtual_roots = [
        str(row[0])
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND sql LIKE 'CREATE VIRTUAL TABLE%';"
        ).fetchall()
    ]
    shadow_tables = {
        f"{root}{suffix}" for root in virtual_roots for suffix in _FTS_SHADOW_SUFFIXES
    }
    excluded = shadow_tables | set(virtual_roots)
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name NOT LIKE 'sqlite_%' ORDER BY name;"
    ).fetchall()
    return [str(row[0]) for row in rows if str(row[0]) not in excluded]


def table_row_counts(conn: sqlite3.Connection) -> dict[str, int]:
    return {
        name: int(conn.execute(f'SELECT COUNT(*) FROM "{name.replace(chr(34), chr(34) * 2)}";').fetchone()[0])
        for name in list_user_tables(conn)
    }


def table_row_digests(conn: sqlite3.Connection) -> dict[str, str]:
    """Order-stable per-table content digest without any fixed business table list."""
    digests: dict[str, str] = {}
    for name in list_user_tables(conn):
        safe_name = name.replace('"', '""')
        rows = [
            json.dumps(tuple(row), ensure_ascii=False, default=str, sort_keys=True)
            for row in conn.execute(f'SELECT * FROM "{safe_name}";').fetchall()
        ]
        rows.sort()
        payload = json.dumps(rows, ensure_ascii=False).encode("utf-8")
        digests[name] = hashlib.sha256(payload).hexdigest()
    return digests


def inspect_sqlite_snapshot(
    db_path: Path | str, *, immutable: bool = False
) -> dict[str, Any]:
    """Inspect a SQLite database read-only for integrity, FKs, versions, and tables.

    ``immutable=True`` is for artifacts (a finished backup or a staged copy),
    which have no writer by definition: since #421 the live file is in WAL mode
    and a plain ``mode=ro`` read needs to create or recover ``-wal``/``-shm``
    beside it, so inspecting an artifact that sits on read-only media fails. See
    ``database.get_readonly_connection``.
    """
    with closing(get_readonly_connection(Path(db_path), immutable=immutable)) as conn:
        integrity = integrity_check(conn)
        fk_violations = foreign_key_violations(conn)
        versions = applied_schema_versions(conn) if has_table(conn, "schema_migrations") else []
        counts = table_row_counts(conn)
        tables = list(counts)
        doc_ids = document_ids(conn) if "documents" in counts else []
        doc_paths = (
            [
                str(row[0])
                for row in conn.execute("SELECT file_path FROM documents ORDER BY id;").fetchall()
            ]
            if "documents" in counts
            else []
        )
    return {
        "integrity": integrity,
        "foreignKeyViolations": len(fk_violations),
        "schemaVersions": versions,
        "tables": tables,
        "tableCounts": counts,
        "documentIds": doc_ids,
        "documentFilePaths": doc_paths,
    }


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


def document_file_paths(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    """Every document row's id and stored source path, ordered by id."""
    rows = conn.execute("SELECT id, file_path FROM documents ORDER BY id;").fetchall()
    return [(str(row[0]), str(row[1])) for row in rows]


def update_document_file_path(
    conn: sqlite3.Connection, *, document_id: str, file_path: str
) -> None:
    """Point one document row at its source file under the restored data root.

    This is the only DML against ``documents`` owned by backup/restore: the
    restore path rebases the absolute paths recorded against the backup's data
    root (``app.services.backup_restore_service``). It never changes any other
    document column.
    """
    conn.execute(
        "UPDATE documents SET file_path = ? WHERE id = ?;",
        (file_path, document_id),
    )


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
