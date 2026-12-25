from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from app.storage.database import connection, readonly_connection
from app.storage.note_repository import get_note_folder, get_note_view


class NoteError(ValueError):
    """Domain error carrying a frozen contract code and an HTTP status."""

    def __init__(
        self,
        code: str,
        message: str,
        status: int = 422,
        *,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        self.code = code
        self.status = status
        self.details = dict(details or {})
        super().__init__(message)


def require_note_view(conn: sqlite3.Connection, identifier: str) -> sqlite3.Row:
    row = get_note_view(conn, identifier)
    if row is None:
        raise NoteError("RESOURCE_NOT_FOUND", "笔记不存在。", 404)
    return row


def require_live_note(conn: sqlite3.Connection, identifier: str) -> sqlite3.Row:
    row = require_note_view(conn, identifier)
    if row["deleted_at"] is not None:
        raise NoteError("RESOURCE_NOT_FOUND", "笔记已删除。", 404)
    return row


def require_note_folder(conn: sqlite3.Connection, identifier: str) -> sqlite3.Row:
    row = get_note_folder(conn, identifier)
    if row is None:
        raise NoteError("RESOURCE_NOT_FOUND", "文件夹不存在。", 404)
    return row


def _raise_storage_error(exc: sqlite3.Error) -> None:
    """A missing table or file means the database was never migrated.

    Only that one case is translated: reads and writes report
    ``MIGRATION_REQUIRED`` instead of pretending the vault is empty (plan §10: an
    empty list must not hide a failed request). Anything else stays a real
    ``sqlite3`` error - the contract has no frozen code for "storage broke",
    and inventing one locally would fork the error vocabulary.
    """
    text = str(exc).lower()
    if "no such table" in text or "unable to open database file" in text:
        raise NoteError(
            "MIGRATION_REQUIRED",
            "数据库尚未初始化或需要迁移，笔记暂不可用。",
            503,
        ) from exc
    raise exc


@contextmanager
def writable_connection(db_path: Path | str) -> Iterator[sqlite3.Connection]:
    """A note write connection that reports storage gaps as frozen note errors."""
    try:
        with connection(Path(db_path)) as conn:
            yield conn
    except NoteError:
        raise
    except sqlite3.Error as exc:
        _raise_storage_error(exc)


@contextmanager
def readable_connection(db_path: Path | str) -> Iterator[sqlite3.Connection]:
    """A note read connection with the same storage-gap translation."""
    try:
        with readonly_connection(Path(db_path)) as conn:
            yield conn
    except NoteError:
        raise
    except sqlite3.Error as exc:
        _raise_storage_error(exc)
