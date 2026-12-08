"""The abandon rule at the commit boundary, without a worker or an app.

``test_ipc_cancelled_write.py`` drives the whole path (worker frames → ASGI →
service → SQLite). This file pins the rule itself, including the two cases a
full-stack drive cannot easily reach, so a future "simplification" of
``WriteGuardedConnection`` has to face them:

* a row that already committed on this connection is not re-judged — a cancel
  never rolls back or refuses a settled commit;
* a connection with nothing uncommitted is never refused, so an abandoned call
  that only read does not turn into an error on its way out.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.storage import database
from app.storage.write_scope import (
    WriteAbandoned,
    WriteScope,
    bound_scope,
    refuse_abandoned_write,
)


def _open(tmp_path: Path):
    db_path = database.init_database(tmp_path / "zhifan.sqlite3")
    return database.connection(db_path)


def test_abandoned_write_with_uncommitted_rows_is_refused(tmp_path: Path) -> None:
    scope = WriteScope()
    with pytest.raises(WriteAbandoned):
        with bound_scope(scope), _open(tmp_path) as conn:
            conn.execute(
                "INSERT INTO documents (id, title, file_name, file_path, status, "
                "created_at, updated_at) VALUES ('d1', 'title', 'f.pdf', 'f.pdf', "
                "'ready', 'now', 'now');"
            )
            scope.abandon()
    assert _document_ids(tmp_path) == []


def test_a_commit_that_already_landed_is_not_rolled_back(tmp_path: Path) -> None:
    """The caller's answer never un-commits a row: that is the contract's other half."""

    scope = WriteScope()
    with bound_scope(scope), _open(tmp_path) as conn:
        conn.execute(
            "INSERT INTO documents (id, title, file_name, file_path, status, "
            "created_at, updated_at) VALUES ('d1', 'title', 'f.pdf', 'f.pdf', "
            "'ready', 'now', 'now');"
        )
        conn.commit()
        scope.abandon()
    assert _document_ids(tmp_path) == ["d1"]


def test_an_abandoned_call_that_only_read_raises_nothing(tmp_path: Path) -> None:
    scope = WriteScope()
    with bound_scope(scope), _open(tmp_path) as conn:
        conn.execute("SELECT count(*) FROM documents;").fetchone()
        scope.abandon()
    assert _document_ids(tmp_path) == []


def test_no_scope_means_no_refusal() -> None:
    refuse_abandoned_write(1)  # nothing is bound: every non-IPC writer commits


def _document_ids(tmp_path: Path) -> list[str]:
    import sqlite3

    db_path = database.init_database(tmp_path / "zhifan.sqlite3")
    connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return [
            row[0] for row in connection.execute("SELECT id FROM documents ORDER BY id;")
        ]
    finally:
        connection.close()
