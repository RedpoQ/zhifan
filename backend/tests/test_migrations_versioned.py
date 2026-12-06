"""0002 migration ledger: baseline stamping, ordering, and step atomicity.

Contract: `docs/architecture/DESKTOP_V1_CONTRACTS.md` §3. The historical
`schema.sql` + `_migrate_existing_database` patches are the frozen
`0001_baseline`; every later step lives in `app/storage/migrations/` and runs
inside one `BEGIN IMMEDIATE` with `PRAGMA foreign_key_check` before the ledger
row is written.
"""
from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from threading import Event, Lock, current_thread

import pytest

from app.storage import database, migrations
from app.storage.migrations import Migration, MigrationFailed


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "index" / "zhifan.sqlite3"


def _ledger(path: Path) -> list[tuple[str, str]]:
    with closing(database.get_connection(path)) as conn:
        return [
            (row["version"], row["applied_at"])
            for row in conn.execute("SELECT version, applied_at FROM schema_migrations ORDER BY version")
        ]


def _table_names(path: Path) -> set[str]:
    with closing(database.get_connection(path)) as conn:
        return {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }


def test_fresh_database_records_baseline_then_each_step(db_path: Path) -> None:
    database.init_database(db_path)

    versions = [version for version, _applied_at in _ledger(db_path)]

    # Derived from the registry: adding a step must not require editing this
    # test, and a step silently missing from the ledger still fails.
    assert versions == list(migrations.baseline_and_steps())
    tables = _table_names(db_path)
    assert {
        "schema_migrations",
        "learning_activities",
        "activity_resources",
        "activity_goals",
        "external_learning_records",
        "learning_observations",
        "notes",
        "note_revisions",
    } <= tables


def test_failed_baseline_ddl_rolls_back_before_retry(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken_schema = db_path.parent.parent / "broken-schema.sql"
    broken_schema.write_bytes(
        database._get_schema_path().read_bytes()
        + b"\nINSERT INTO missing_baseline_table VALUES (1);\n"
    )
    with monkeypatch.context() as patch:
        patch.setattr(database, "_get_schema_path", lambda: broken_schema)
        with pytest.raises(sqlite3.OperationalError, match="missing_baseline_table"):
            database.init_database(db_path)

    assert _table_names(db_path) == set()
    database.init_database(db_path)
    assert [version for version, _ in _ledger(db_path)] == list(migrations.baseline_and_steps())


def test_repeated_init_neither_duplicates_nor_redates_the_ledger(db_path: Path) -> None:
    database.init_database(db_path)
    first = _ledger(db_path)

    database.init_database(db_path)
    database.init_database(db_path)

    assert _ledger(db_path) == first


def test_existing_database_without_a_ledger_is_stamped_not_replayed(db_path: Path) -> None:
    database.init_database(db_path)
    with closing(database.get_connection(db_path)) as conn:
        conn.execute(
            "INSERT INTO documents (id, title, file_name, file_path, page_count, status,"
            " created_at, updated_at, current_content_revision_id)"
            " VALUES ('doc-1', '资料', 'a.pdf', '/a.pdf', 1, 'ready', 't', 't', 'revision_1')"
        )
        conn.execute("DROP TABLE schema_migrations")
        conn.commit()

    database.init_database(db_path)

    assert [version for version, _ in _ledger(db_path)] == list(migrations.baseline_and_steps())
    with closing(database.get_connection(db_path)) as conn:
        row = conn.execute("SELECT current_content_revision_id FROM documents WHERE id = 'doc-1'").fetchone()
    # The baseline row records "the historical patches already ran"; it never
    # rewrites facts that those patches produced.
    assert row["current_content_revision_id"] == "revision_1"


def test_a_step_already_in_the_ledger_is_not_applied_again(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []

    def _step(conn: sqlite3.Connection) -> None:
        calls.append("ran")

    bogus = Migration(version="0002_does_nothing", name="does_nothing", apply=_step)
    monkeypatch.setattr(migrations, "registered", lambda: (bogus,))
    database.init_database(db_path)
    assert calls == ["ran"]

    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations(version, applied_at) VALUES (?, ?)",
            (bogus.version, "seeded"),
        )
        conn.commit()

    database.init_database(db_path)

    assert calls == ["ran"], "a recorded step must never run twice"


def test_failing_step_rolls_back_and_is_not_recorded(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _boom(conn: sqlite3.Connection) -> None:
        conn.execute("CREATE TABLE doomed_step_table (id TEXT PRIMARY KEY)")
        conn.execute("INSERT INTO doomed_step_table(id) VALUES ('x')")
        raise RuntimeError("injected failure")

    failing = Migration(version="0003_injected_failure", name="injected", apply=_boom)
    real_registered = migrations.registered
    monkeypatch.setattr(migrations, "registered", lambda: (failing,))

    with pytest.raises(MigrationFailed) as raised:
        database.init_database(db_path)

    assert raised.value.version == "0003_injected_failure"
    assert "injected failure" in raised.value.reason
    assert isinstance(raised.value.__cause__, RuntimeError)
    assert "0003_injected_failure" not in [version for version, _ in _ledger(db_path)]
    # No half-written table, no half-written row.
    assert "doomed_step_table" not in _table_names(db_path)
    # A retry after the cause is fixed still works: nothing was recorded.
    monkeypatch.setattr(migrations, "registered", real_registered)
    database.init_database(db_path)
    assert [version for version, _ in _ledger(db_path)] == list(migrations.baseline_and_steps())


def test_step_that_breaks_foreign_keys_is_rolled_back(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database.init_database(db_path)
    # Seed a dangling reference outside the runner's transaction, exactly like a
    # damaged legacy database would look.
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute(
            "INSERT INTO pages (id, document_id, page_number, text, created_at)"
            " VALUES ('page-orphan', 'missing-doc', 1, 'x', 't')"
        )
        conn.commit()

    def _harmless(conn: sqlite3.Connection) -> None:
        conn.execute("CREATE TABLE step_table (id TEXT PRIMARY KEY)")

    damaged = Migration(version="0003_on_damaged_db", name="damaged", apply=_harmless)
    # The registry stays complete: a ledger row that this build no longer knows
    # is itself a refusal, and this test is about the foreign_key_check rollback.
    real_registered = migrations.registered
    monkeypatch.setattr(migrations, "registered", lambda: (*real_registered(), damaged))

    with pytest.raises(MigrationFailed) as raised:
        database.init_database(db_path)

    assert "foreign_key_check" in raised.value.reason
    assert "pages" in raised.value.reason
    assert "step_table" not in _table_names(db_path)
    assert "0003_on_damaged_db" not in [version for version, _ in _ledger(db_path)]


def test_step_that_commits_is_refused(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _committing(conn: sqlite3.Connection) -> None:
        conn.execute("CREATE TABLE committed_behind_the_runners_back (id TEXT)")
        conn.commit()

    escapee = Migration(version="0003_commits", name="commits", apply=_committing)
    monkeypatch.setattr(migrations, "registered", lambda: (escapee,))

    with pytest.raises(MigrationFailed) as raised:
        database.init_database(db_path)

    assert "ended its transaction" in raised.value.reason
    # The runner cannot undo a step's own COMMIT; it can only refuse to record
    # the step, which is why commits inside a step are a contract violation.
    assert "committed_behind_the_runners_back" in _table_names(db_path)
    assert "0003_commits" not in [version for version, _ in _ledger(db_path)]


def test_runner_refuses_a_connection_with_a_pending_transaction(db_path: Path) -> None:
    database.init_database(db_path)
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        with pytest.raises(RuntimeError, match="pending transaction"):
            database._apply_schema_migrations(conn)
        conn.rollback()


def test_migration_versions_are_validated(db_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match="0002_snake_name"):
        Migration(version="2-too-short", name="bad", apply=lambda conn: None)

    duplicate = Migration(version="0002_activity_observation", name="dup", apply=lambda conn: None)
    monkeypatch.setattr(migrations, "_load_registry", lambda: (duplicate, duplicate))
    with pytest.raises(ValueError, match="duplicate"):
        migrations.registered()


def test_concurrent_first_starts_produce_a_single_ledger(db_path: Path) -> None:
    """Four starts racing on a fresh file must not double-stamp the baseline."""
    def boot() -> None:
        database.init_database(db_path)

    with ThreadPoolExecutor(max_workers=4) as pool:
        for future in [pool.submit(boot) for _ in range(4)]:
            future.result()

    assert [version for version, _ in _ledger(db_path)] == list(migrations.baseline_and_steps())


class _WatchedConnection:
    """Delegating connection that reports when the WAL conversion is entered."""

    def __init__(self, connection: sqlite3.Connection, watch: Callable[[], None]) -> None:
        object.__setattr__(self, "_connection", connection)
        object.__setattr__(self, "_watch", watch)

    def __getattr__(self, name: str) -> object:
        return getattr(self._connection, name)

    def __setattr__(self, name: str, value: object) -> None:
        setattr(self._connection, name, value)

    def execute(self, sql: str, *args: object) -> sqlite3.Cursor:
        if "journal_mode = WAL" in sql:
            self._watch()
        return self._connection.execute(sql, *args)


def test_first_start_conversions_never_run_at_the_same_time(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#500: ``PRAGMA journal_mode = WAL`` must not overlap across starts.

    Converting the journal mode needs exclusive access to the file, and SQLite
    answers SQLITE_BUSY at once instead of waiting, so ``timeout`` gives no
    cover: the start that loses aborts with "database is locked". Holding the
    statement open keeps that window wide enough to observe, so the assertion
    fails on the unguarded factory instead of depending on scheduling luck.
    """
    counter = Lock()
    in_flight = 0
    overlap = 0

    def watch() -> None:
        nonlocal in_flight, overlap
        with counter:
            in_flight += 1
            overlap = max(overlap, in_flight)
        try:
            time.sleep(0.05)
        finally:
            with counter:
                in_flight -= 1

    real_connect = sqlite3.connect
    monkeypatch.setattr(
        database.sqlite3,
        "connect",
        lambda *args, **kwargs: _WatchedConnection(real_connect(*args, **kwargs), watch),
    )

    with ThreadPoolExecutor(max_workers=4) as pool:
        for future in [pool.submit(database.init_database, db_path) for _ in range(4)]:
            future.result()

    assert overlap == 1
    assert [version for version, _ in _ledger(db_path)] == list(migrations.baseline_and_steps())


@pytest.mark.parametrize("different_checksum", [False, True], ids=["same-build", "different-build"])
def test_overlapping_starts_recheck_ledger_after_taking_write_lock(
    db_path: Path, monkeypatch: pytest.MonkeyPatch, different_checksum: bool
) -> None:
    registry = migrations.registered()
    first, *remaining = registry
    winner = current_thread()
    waiting_for_lock = Event()
    winner_finished = Event()
    run_step = database._run_migration_step

    def changed_step(conn: sqlite3.Connection) -> None:
        first.apply(conn)

    changed = replace(first, apply=changed_step)
    assert changed.checksum != first.checksum
    monkeypatch.setattr(
        migrations, "registered",
        lambda: (changed, *remaining) if different_checksum and current_thread() is not winner else registry,
    )

    def pause_before_lock(conn: sqlite3.Connection, migration: Migration, *args) -> None:
        if current_thread() is not winner and migration.version == first.version:
            waiting_for_lock.set()
            assert winner_finished.wait(timeout=10), "winning startup did not finish"
        run_step(conn, migration, *args)

    monkeypatch.setattr(database, "_run_migration_step", pause_before_lock)
    with ThreadPoolExecutor(max_workers=1) as pool:
        waiting_start = pool.submit(database.init_database, db_path)
        try:
            assert waiting_for_lock.wait(timeout=10), "waiting startup did not reach the migration"
            assert database.init_database(db_path) == db_path
            first_ledger = _ledger(db_path)
        finally:
            winner_finished.set()

        if different_checksum:
            with pytest.raises(migrations.LedgerDrift) as raised:
                waiting_start.result(timeout=10)
            mismatch, = raised.value.mismatches
            assert (mismatch.version, mismatch.recorded, mismatch.current) == (
                first.version, first.checksum, changed.checksum,
            )
        else:
            assert waiting_start.result(timeout=10) == db_path

    assert [version for version, _ in first_ledger] == list(migrations.baseline_and_steps())
    assert database.init_database(db_path) == db_path
    assert _ledger(db_path) == first_ledger


def test_read_path_does_not_create_or_migrate(db_path: Path) -> None:
    database.init_database(db_path)
    before = db_path.read_bytes()
    expected = len(migrations.baseline_and_steps())

    with closing(database.get_readonly_connection(db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0] == expected

    assert db_path.read_bytes() == before

    missing = db_path.parent / "absent.sqlite3"
    with pytest.raises(sqlite3.OperationalError):
        database.get_readonly_connection(missing)
    assert not missing.exists()
