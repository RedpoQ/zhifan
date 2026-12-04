"""Ledger checksums and the connection-level ``busy_timeout``.

Contract: `docs/architecture/DESKTOP_V1_CONTRACTS.md` §3.8–§3.11.

* every applied version carries the sha256 of the source that defines it;
* an installation stamped before the column existed is upgraded and backfilled
  exactly once, and only while the value is NULL;
* a recorded step that no longer matches its source, or a recorded version this
  build does not know, refuses startup instead of repairing anything;
* the busy timeout arrives as the ``sqlite3.connect`` timeout argument, so the
  read path issues no statement of its own and adds no write.

These tests own the ledger itself. They are not a second copy of
``test_migrations_versioned.py`` (ordering/atomicity) or of the per-step
migration tests (the DDL each step creates).
"""
from __future__ import annotations

import hashlib
import sqlite3
import sys
import types
from contextlib import closing
from pathlib import Path

import pytest

from app.storage import database, migrations

LEDGER_COLUMNS = ("version", "applied_at", "checksum")

# The pre-checksum ledger, kept as a literal so the "old install" test does not
# depend on DROP COLUMN support in the SQLite the interpreter happens to bundle.
LEGACY_LEDGER_DDL = """
CREATE TABLE schema_migrations (
  version TEXT PRIMARY KEY NOT NULL,
  applied_at TEXT NOT NULL
)
"""


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "index" / "zhifan.sqlite3"


def _rows(path: Path) -> list[sqlite3.Row]:
    with closing(database.get_connection(path)) as conn:
        return list(
            conn.execute("SELECT version, applied_at, checksum FROM schema_migrations ORDER BY version")
        )


def _row(path: Path, version: str) -> sqlite3.Row:
    with closing(database.get_connection(path)) as conn:
        row = conn.execute(
            "SELECT version, applied_at, checksum FROM schema_migrations WHERE version = ?",
            (version,),
        ).fetchone()
    assert row is not None, f"{version} must be in the ledger"
    return row


def _set_checksum(path: Path, version: str, value: str | None) -> None:
    with closing(database.get_connection(path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("UPDATE schema_migrations SET checksum = ? WHERE version = ?", (value, version))
        conn.commit()


def _tables(path: Path) -> set[str]:
    with closing(database.get_connection(path)) as conn:
        return {row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def _step_module_file(version: str) -> Path:
    migration = next(item for item in migrations.registered() if item.version == version)
    source = Path(sys.modules[migration.apply.__module__].__file__)
    assert source.is_file()
    return source


def _legacy_ledger(path: Path) -> list[tuple[str, str]]:
    """Rewrite the ledger into its pre-checksum shape, keeping the applied rows."""
    keep = [(row["version"], row["applied_at"]) for row in _rows(path)]
    with closing(database.get_connection(path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DROP TABLE schema_migrations")
        conn.execute(LEGACY_LEDGER_DDL)
        conn.executemany(
            "INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)", keep
        )
        conn.commit()
    return keep


# ---------------------------------------------------------------------------
# Fresh databases record a checksum
# ---------------------------------------------------------------------------


def test_every_ledger_row_of_a_new_database_carries_a_checksum(db_path: Path) -> None:
    database.init_database(db_path)

    rows = _rows(db_path)

    assert [row["version"] for row in rows] == list(migrations.baseline_and_steps())
    for row in rows:
        checksum = row["checksum"]
        assert isinstance(checksum, str), f"{row['version']} has no checksum"
        assert len(checksum) == 64
        assert checksum == checksum.lower()
        int(checksum, 16)  # hex only


def test_a_steps_checksum_is_the_sha256_of_its_module_file(db_path: Path) -> None:
    database.init_database(db_path)

    # Pins the algorithm *and* the source: a different file, a different spelling
    # of the same code, or an inspect.getsource-style AST hash all fail here.
    for migration in migrations.registered():
        expected = hashlib.sha256(_step_module_file(migration.version).read_bytes()).hexdigest()
        assert migration.checksum == expected
        assert _row(db_path, migration.version)["checksum"] == expected


def test_the_baseline_row_is_checksummed_from_the_baseline_schema_file(db_path: Path) -> None:
    database.init_database(db_path)

    schema_file = Path(database.__file__).with_name("schema.sql")
    baseline = _row(db_path, migrations.BASELINE_VERSION)

    assert baseline["checksum"] == hashlib.sha256(schema_file.read_bytes()).hexdigest()


def test_a_step_applied_later_records_its_current_checksum(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_registered = migrations.registered
    last = real_registered()[-1]
    earlier = tuple(item for item in real_registered() if item.version != last.version)

    monkeypatch.setattr(migrations, "registered", lambda: earlier)
    database.init_database(db_path)
    assert last.version not in [row["version"] for row in _rows(db_path)]

    monkeypatch.setattr(migrations, "registered", real_registered)
    database.init_database(db_path)

    assert _row(db_path, last.version)["checksum"] == last.checksum


# ---------------------------------------------------------------------------
# Old installations: add the column, backfill once
# ---------------------------------------------------------------------------


def test_old_ledger_gains_the_column_and_is_backfilled_exactly_once(db_path: Path) -> None:
    database.init_database(db_path)
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "INSERT INTO documents (id, title, file_name, file_path, page_count, status,"
            " created_at, updated_at, current_content_revision_id)"
            " VALUES ('doc-1', '资料', 'a.pdf', '/a.pdf', 1, 'ready', 't', 't', 'revision_1')"
        )
        conn.commit()
    applied_before = _legacy_ledger(db_path)
    with closing(database.get_connection(db_path)) as conn:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(schema_migrations)")}
    assert "checksum" not in columns, "the fixture must look like a pre-checksum install"

    database.init_database(db_path)

    with closing(database.get_connection(db_path)) as conn:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(schema_migrations)")}
        document = conn.execute(
            "SELECT current_content_revision_id FROM documents WHERE id = 'doc-1'"
        ).fetchone()
    assert tuple(column for column in LEDGER_COLUMNS if column in columns) == LEDGER_COLUMNS
    assert document["current_content_revision_id"] == "revision_1", "domain rows are kept"

    rows = _rows(db_path)
    assert [(row["version"], row["applied_at"]) for row in rows] == applied_before
    expected = {migration.version: migration.checksum for migration in migrations.registered()}
    expected[migrations.BASELINE_VERSION] = migrations.checksum_of(
        Path(database.__file__).with_name("schema.sql").read_bytes()
    )
    assert {row["version"]: row["checksum"] for row in rows} == expected

    # Second start: nothing left to fill, so nothing is written at all.
    after_backfill = db_path.read_bytes()
    after_rows = [(row["version"], row["applied_at"], row["checksum"]) for row in rows]
    database.init_database(db_path)
    database.init_database(db_path)

    assert db_path.read_bytes() == after_backfill
    assert [
        (row["version"], row["applied_at"], row["checksum"]) for row in _rows(db_path)
    ] == after_rows


def test_concurrent_first_starts_on_an_old_ledger_add_the_column_once(db_path: Path) -> None:
    """Four starts racing to add the column must not collide on it."""
    from concurrent.futures import ThreadPoolExecutor

    database.init_database(db_path)
    applied_before = _legacy_ledger(db_path)

    with ThreadPoolExecutor(max_workers=4) as pool:
        for future in [pool.submit(database.init_database, db_path) for _ in range(4)]:
            future.result()

    rows = _rows(db_path)
    assert [(row["version"], row["applied_at"]) for row in rows] == applied_before
    assert all(row["checksum"] for row in rows)


def test_a_tampered_checksum_refuses_startup_and_is_not_repaired(db_path: Path) -> None:
    database.init_database(db_path)
    target = "0012_artifacts"
    # The checksum of the tampered version, not "whatever the newest step is":
    # registering another step must not turn this into a different assertion.
    current = next(
        migration.checksum
        for migration in migrations.registered()
        if migration.version == target
    )
    tampered = "0" * 64
    _set_checksum(db_path, target, tampered)

    with pytest.raises(migrations.LedgerDrift) as raised:
        database.init_database(db_path)

    message = str(raised.value)
    assert target in message, "the message names the offending version"
    assert tampered in message, "the message shows the recorded value"
    assert current in message, "the message shows the current value"
    assert "refusing to start" in message
    assert raised.value.version == target
    assert raised.value.mismatches[0].recorded == tampered
    assert raised.value.mismatches[0].current == current

    # No repair, no replay, no cleared ledger.
    assert _row(db_path, target)["checksum"] == tampered
    assert [row["version"] for row in _rows(db_path)] == list(migrations.baseline_and_steps())


def test_an_applied_version_missing_from_the_registry_refuses_startup(db_path: Path) -> None:
    database.init_database(db_path)
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "INSERT INTO schema_migrations(version, applied_at, checksum) VALUES (?, ?, ?)",
            ("0999_ghost", "2026-11-06T00:00:00+00:00", "a" * 64),
        )
        conn.commit()

    with pytest.raises(migrations.LedgerDrift) as raised:
        database.init_database(db_path)

    message = str(raised.value)
    assert "0999_ghost" in message
    assert "not in this build's registry" in message
    assert "not registered" in message
    assert _row(db_path, "0999_ghost")["checksum"] == "a" * 64


def test_a_ghost_version_without_a_checksum_is_not_backfilled_and_refuses_startup(
    db_path: Path,
) -> None:
    """Backfill needs a registry entry; an unknown version is never guessed."""
    database.init_database(db_path)
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
            ("0999_ghost", "2026-11-06T00:00:00+00:00"),
        )
        conn.commit()

    with pytest.raises(migrations.LedgerDrift) as raised:
        database.init_database(db_path)

    assert "0999_ghost" in str(raised.value)
    assert _row(db_path, "0999_ghost")["checksum"] is None


def test_the_ledger_is_verified_before_any_missing_step_runs(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database.init_database(db_path)
    last = migrations.registered()[-1]
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM schema_migrations WHERE version = ?", (last.version,))
        conn.execute("DROP TABLE artifacts")
        conn.commit()
    _set_checksum(db_path, migrations.BASELINE_VERSION, "f" * 64)

    with pytest.raises(migrations.LedgerDrift):
        database.init_database(db_path)

    assert "artifacts" not in _tables(db_path), "no step runs on a database the ledger rejects"
    assert last.version not in [row["version"] for row in _rows(db_path)]


def test_a_step_without_a_readable_source_file_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    synthetic = types.ModuleType("synthetic_bundled_step")
    monkeypatch.setitem(sys.modules, "synthetic_bundled_step", synthetic)

    with pytest.raises(migrations.MigrationSourceUnavailable) as raised:
        migrations.source_checksum("synthetic_bundled_step")
    assert "no source file" in str(raised.value)
    with pytest.raises(migrations.MigrationSourceUnavailable):
        migrations.source_checksum("synthetic_never_imported")


# ---------------------------------------------------------------------------
# Busy timeout
# ---------------------------------------------------------------------------


def test_the_contracted_busy_timeout_is_five_seconds_on_both_connections(db_path: Path) -> None:
    database.init_database(db_path)

    with closing(database.get_connection(db_path)) as writable:
        assert writable.execute("PRAGMA busy_timeout;").fetchone()[0] == 5000
    with closing(database.get_readonly_connection(db_path)) as readable:
        assert readable.execute("PRAGMA busy_timeout;").fetchone()[0] == 5000


def test_the_busy_timeout_is_a_connect_argument_not_an_inherited_default(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``sqlite3.connect(timeout=5.0)`` is already the default; this proves ours."""
    database.init_database(db_path)
    monkeypatch.setattr(database, "BUSY_TIMEOUT_SECONDS", 2.5)

    with closing(database.get_connection(db_path)) as writable:
        assert writable.execute("PRAGMA busy_timeout;").fetchone()[0] == 2500
    with closing(database.get_readonly_connection(db_path)) as readable:
        assert readable.execute("PRAGMA busy_timeout;").fetchone()[0] == 2500


def test_the_read_only_connection_issues_no_statement_of_its_own(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The read path is guarded by an authorizer that only allows reads.

    This is the shape ``tests/test_learning_loop_projection.py`` uses: opening the
    read-only connection must survive it, which means the factory sends no PRAGMA
    - not even the harmless-looking ``busy_timeout``.
    """
    database.init_database(db_path)
    open_connection = sqlite3.connect
    statements: list[str] = []

    def guarded_connect(*args: object, **kwargs: object) -> sqlite3.Connection:
        conn = open_connection(*args, **kwargs)  # type: ignore[arg-type]
        allowed = {
            sqlite3.SQLITE_SELECT,
            sqlite3.SQLITE_READ,
            sqlite3.SQLITE_FUNCTION,
            sqlite3.SQLITE_TRANSACTION,
        }
        conn.set_authorizer(
            lambda action, *_: sqlite3.SQLITE_OK if action in allowed else sqlite3.SQLITE_DENY
        )
        conn.set_trace_callback(statements.append)
        return conn

    with monkeypatch.context() as patch:
        patch.setattr(sqlite3, "connect", guarded_connect)
        with closing(database.get_readonly_connection(db_path)) as conn:
            count = conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0]

    assert count == len(migrations.baseline_and_steps())
    assert statements, "the probe query must be traced, or this test proves nothing"
    assert [statement for statement in statements if "PRAGMA" in statement.upper()] == []
    assert all(statement.lstrip().startswith(("SELECT", "BEGIN")) for statement in statements)


def test_the_read_only_connection_writes_nothing(db_path: Path) -> None:
    database.init_database(db_path)
    before_bytes = db_path.read_bytes()
    before_stat = db_path.stat()

    with closing(database.get_readonly_connection(db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0] == len(
            migrations.baseline_and_steps()
        )
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("DELETE FROM schema_migrations")

    assert db_path.read_bytes() == before_bytes
    assert db_path.stat().st_mtime_ns == before_stat.st_mtime_ns
    assert db_path.stat().st_size == before_stat.st_size
    # WAL keeps -wal/-shm next to the file whenever a connection is open, so they
    # are not evidence of a write; a rollback journal, or frames appended to the
    # write-ahead log, would be (#421).
    siblings = {path.name for path in db_path.parent.iterdir()}
    assert not [name for name in siblings if name.endswith("-journal")], (
        f"a read connection must not start a write transaction: {sorted(siblings)}"
    )
    wal_path = db_path.with_name(db_path.name + "-wal")
    assert not wal_path.exists() or wal_path.stat().st_size == 0, (
        "a read connection must not append frames to the write-ahead log"
    )
