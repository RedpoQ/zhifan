from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from typing import Any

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
