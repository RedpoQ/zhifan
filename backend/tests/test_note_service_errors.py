"""Note connection wrappers translate storage gaps and never swallow note errors."""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.services.note_service_errors import (
    NoteError,
    readable_connection,
    writable_connection,
)


@pytest.mark.parametrize("wrapper", [writable_connection, readable_connection])
def test_an_unmigrated_database_reports_one_readable_code(
    tmp_path: Path, wrapper
):
    path = tmp_path / "index" / "zhifan.sqlite3"
    path.parent.mkdir(parents=True)
    sqlite3.connect(path).close()

    with pytest.raises(NoteError) as raised:
        with wrapper(path) as conn:
            conn.execute("SELECT * FROM notes").fetchall()

    assert raised.value.code == "MIGRATION_REQUIRED"
    assert raised.value.status == 503


@pytest.mark.parametrize("wrapper", [writable_connection, readable_connection])
def test_a_note_error_from_the_body_is_not_rewritten(tmp_path: Path, wrapper):
    path = tmp_path / "index" / "zhifan.sqlite3"
    path.parent.mkdir(parents=True)
    sqlite3.connect(path).close()

    with pytest.raises(NoteError) as raised:
        with wrapper(path) as _conn:
            raise NoteError("REVISION_CONFLICT", "笔记已在别处更新。", 409)

    assert raised.value.code == "REVISION_CONFLICT"
    assert raised.value.status == 409
