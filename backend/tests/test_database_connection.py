"""Contract tests for the storage connection context managers.

``with get_connection(...) as conn:`` only committed or rolled back: sqlite3's
``Connection.__exit__`` never closed the connection. ``database.connection``
keeps that commit/rollback behaviour and adds ``close()``; these tests pin both
halves of the contract so a future "just wrap it in contextlib.closing" change
fails loudly.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.storage import database


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    """A throwaway database whose schema is built without the code under test."""
    path = tmp_path / "connection.sqlite3"
    raw = sqlite3.connect(path)
    try:
        raw.execute("CREATE TABLE items (id TEXT PRIMARY KEY);")
        raw.commit()
    finally:
        raw.close()
    return path


def _ids(db_path: Path) -> list[str]:
    raw = sqlite3.connect(db_path)
    try:
        return [str(row[0]) for row in raw.execute("SELECT id FROM items ORDER BY id")]
    finally:
        raw.close()


def _is_closed(conn: sqlite3.Connection) -> bool:
    with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
        conn.execute("SELECT 1")
    return True


# ---------------------------------------------------------------------------
# Commit / rollback semantics are preserved
# ---------------------------------------------------------------------------


def test_normal_exit_commits_the_transaction(db_path: Path) -> None:
    with database.connection(db_path) as conn:
        conn.execute("INSERT INTO items (id) VALUES ('keep')")

    # A plain closing() wrapper would have rolled this back on close.
    assert _ids(db_path) == ["keep"]


def test_explicit_begin_immediate_and_commit_like_the_migrated_services(
    db_path: Path,
) -> None:
    with database.connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        conn.execute("INSERT INTO items (id) VALUES ('explicit')")
        conn.commit()

    assert _ids(db_path) == ["explicit"]


def test_body_failure_rolls_back_and_reraises_the_same_exception(db_path: Path) -> None:
    failure = RuntimeError("injected body failure")

    with pytest.raises(RuntimeError) as caught:
        with database.connection(db_path) as conn:
            conn.execute("BEGIN IMMEDIATE;")
            conn.execute("INSERT INTO items (id) VALUES ('discard')")
            raise failure

    assert caught.value is failure
    assert _ids(db_path) == []


def test_explicit_rollback_inside_the_body_is_not_undone_by_exit(db_path: Path) -> None:
    # Mirrors `conn.rollback(); return None` in the migrated services.
    with database.connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        conn.execute("INSERT INTO items (id) VALUES ('discard')")
        conn.rollback()

    assert _ids(db_path) == []


def test_early_return_commits_and_still_closes(db_path: Path) -> None:
    def submit() -> sqlite3.Connection:
        with database.connection(db_path) as conn:
            conn.execute("BEGIN IMMEDIATE;")
            conn.execute("INSERT INTO items (id) VALUES ('early')")
            conn.commit()
            return conn

    conn = submit()

    assert _ids(db_path) == ["early"]
    assert _is_closed(conn)


# ---------------------------------------------------------------------------
# The connection is always closed
# ---------------------------------------------------------------------------


def test_connection_is_closed_after_normal_exit(db_path: Path) -> None:
    with database.connection(db_path) as conn:
        pass

    assert _is_closed(conn)


def test_connection_is_closed_after_a_body_failure(db_path: Path) -> None:
    holder: dict[str, sqlite3.Connection] = {}

    with pytest.raises(RuntimeError, match="boom"):
        with database.connection(db_path) as conn:
            holder["conn"] = conn
            raise RuntimeError("boom")

    assert _is_closed(holder["conn"])


# ---------------------------------------------------------------------------
# Read-only connection
# ---------------------------------------------------------------------------


def test_readonly_connection_reads_and_refuses_writes(db_path: Path) -> None:
    with database.connection(db_path) as conn:
        conn.execute("INSERT INTO items (id) VALUES ('seed')")

    holder: dict[str, sqlite3.Connection] = {}
    with database.readonly_connection(db_path) as ro:
        holder["conn"] = ro
        assert [str(row[0]) for row in ro.execute("SELECT id FROM items")] == ["seed"]
        with pytest.raises(
            sqlite3.OperationalError, match="attempt to write a readonly database"
        ):
            ro.execute("INSERT INTO items (id) VALUES ('nope')")

    assert _ids(db_path) == ["seed"]
    assert _is_closed(holder["conn"])


def test_readonly_connection_is_closed_after_a_raised_error(db_path: Path) -> None:
    holder: dict[str, sqlite3.Connection] = {}

    with pytest.raises(sqlite3.OperationalError, match="attempt to write"):
        with database.readonly_connection(db_path) as ro:
            holder["conn"] = ro
            ro.execute("INSERT INTO items (id) VALUES ('nope')")

    assert _is_closed(holder["conn"])


# ---------------------------------------------------------------------------
# Existing fixtures monkeypatch the module-level factory
# ---------------------------------------------------------------------------


def test_connection_uses_a_monkeypatched_get_connection(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[object, ...]] = []
    real_get_connection = database.get_connection

    def fake_get_connection(*args: object, **kwargs: object) -> sqlite3.Connection:
        calls.append(args)
        return real_get_connection(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(database, "get_connection", fake_get_connection)

    with database.connection(db_path) as conn:
        conn.execute("INSERT INTO items (id) VALUES ('patched')")

    assert calls == [(db_path,)]
    assert _ids(db_path) == ["patched"]
    assert _is_closed(conn)
