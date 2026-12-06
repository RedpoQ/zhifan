"""#500: a first start must not fail on the WAL conversion, in this process or another.

``PRAGMA journal_mode = WAL`` is the one statement in the bootstrap that cannot
queue: while any other connection owns the file SQLite answers ``SQLITE_BUSY`` at
once and the connection's ``timeout`` never runs
(`docs/architecture/DESKTOP_V1_CONTRACTS.md` §3.10). Threads of one process and
separate processes opening the same fresh file therefore lost the race and
aborted the start with "database is locked".

The contract these tests pin: the conversion is retried only while SQLite says
busy, only within ``BUSY_TIMEOUT_SECONDS``, never for another code, and a busy
database never stalls another database.

Harness scope: the thread and process cases drive the real ``init_database`` on
one new database file per trial - storage initialization only. They do not start
Tauri, the Windows desktop shell, a provider, or any user data.
"""
from __future__ import annotations

import multiprocessing
import sqlite3
import sys
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
from threading import Barrier

import pytest

from app.storage import database, migrations

STARTS_PER_TRIAL = 4
THREAD_TRIALS = 60
PROCESS_TRIALS = 30
_PROCESS_CONTEXT = multiprocessing.get_context("fork" if sys.platform != "win32" else "spawn")


def _db_path(tmp_path: Path, name: str) -> Path:
    return tmp_path / name / "index" / "zhifan.sqlite3"


def _assert_exact_ledger(db_path: Path) -> None:
    """The whole database, not only a query: every ledger row and checksum."""
    schema_source = Path(database.__file__).with_name("schema.sql").read_bytes()
    with closing(database.get_connection(db_path)) as conn:
        rows = conn.execute(
            "SELECT version, applied_at FROM schema_migrations ORDER BY version"
        ).fetchall()
        assert [row["version"] for row in rows] == list(migrations.baseline_and_steps())
        assert all(row["applied_at"] for row in rows)
        assert database._verify_ledger(conn, database._expected_checksums(schema_source)) == set(
            migrations.baseline_and_steps()
        )


def _thread_start(db_path: Path, barrier: Barrier) -> None:
    barrier.wait(timeout=120)
    database.init_database(db_path)


def _process_start(db_path: str, barrier) -> None:
    barrier.wait(timeout=120)
    database.init_database(Path(db_path))


def test_simultaneous_threads_on_a_fresh_file_all_start(tmp_path: Path) -> None:
    """4 threads, one new file per trial: every start must commit its own ledger."""
    for trial in range(THREAD_TRIALS):
        db_path = _db_path(tmp_path, f"threads-{trial:02d}")
        barrier = Barrier(STARTS_PER_TRIAL)
        with ThreadPoolExecutor(max_workers=STARTS_PER_TRIAL) as pool:
            futures = [
                pool.submit(_thread_start, db_path, barrier) for _ in range(STARTS_PER_TRIAL)
            ]
            for future in futures:
                future.result(timeout=120)
        _assert_exact_ledger(db_path)


@pytest.mark.filterwarnings("ignore:This process:DeprecationWarning")
def test_simultaneous_processes_on_a_fresh_file_all_start(tmp_path: Path) -> None:
    """4 real OS processes, one new file per trial, released together by a barrier.

    Forking a multi-threaded pytest process is deliberate: each child only opens
    and migrates one file, takes no lock shared with the parent, and every join
    below is bounded, so a stuck child fails the trial instead of hanging it.
    """
    for trial in range(PROCESS_TRIALS):
        db_path = _db_path(tmp_path, f"processes-{trial:02d}")
        barrier = _PROCESS_CONTEXT.Barrier(STARTS_PER_TRIAL)
        workers = [
            _PROCESS_CONTEXT.Process(target=_process_start, args=(str(db_path), barrier))
            for _ in range(STARTS_PER_TRIAL)
        ]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=180)
        exitcodes = [worker.exitcode for worker in workers]
        assert exitcodes == [0] * STARTS_PER_TRIAL, f"trial {trial}: exit codes {exitcodes}"
        _assert_exact_ledger(db_path)


@contextmanager
def _held_writer(db_path: Path) -> Iterator[sqlite3.Connection]:
    """Own the file with a rollback-journal write transaction, like a rival writer."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    holder = sqlite3.connect(db_path)
    try:
        holder.execute("CREATE TABLE held (id INTEGER)")
        holder.commit()
        holder.execute("BEGIN IMMEDIATE")
        holder.execute("INSERT INTO held VALUES (1)")
        yield holder
        holder.rollback()
    finally:
        holder.close()


def test_conversion_waits_for_a_held_writer_and_then_succeeds(tmp_path: Path) -> None:
    """A held file delays the start within the bound instead of failing it."""
    db_path = _db_path(tmp_path, "released")
    with _held_writer(db_path) as holder:
        started = time.monotonic()
        with ThreadPoolExecutor(max_workers=1) as pool:
            start = pool.submit(database.init_database, db_path)
            time.sleep(0.2)
            assert not start.done(), "a start must wait for the holder instead of failing at once"
            holder.rollback()
            assert start.result(timeout=60) == db_path
        assert time.monotonic() - started < database.BUSY_TIMEOUT_SECONDS + 10
    _assert_exact_ledger(db_path)


def test_a_permanently_held_file_fails_within_the_busy_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bounded: the retry budget ends the start, and the same file starts later."""
    monkeypatch.setattr(database, "BUSY_TIMEOUT_SECONDS", 0.5)
    db_path = _db_path(tmp_path, "held")
    with _held_writer(db_path) as holder:
        started = time.monotonic()
        with pytest.raises(sqlite3.OperationalError, match="database is locked") as raised:
            database.init_database(db_path)
        elapsed = time.monotonic() - started
        assert raised.value.sqlite_errorcode & 0xFF == sqlite3.SQLITE_BUSY
        assert elapsed >= 0.45, "the conversion must have been retried, not failed at once"
        assert elapsed < 2.0, "the retry budget must bound the wait"
        holder.rollback()
    database.init_database(db_path)
    _assert_exact_ledger(db_path)


def test_a_busy_database_does_not_stall_another_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The wait happens outside the lock that every database in this process shares."""
    monkeypatch.setattr(database, "BUSY_TIMEOUT_SECONDS", 5.0)
    busy_path = _db_path(tmp_path, "busy")
    other_path = _db_path(tmp_path, "other")
    with _held_writer(busy_path) as holder:
        with ThreadPoolExecutor(max_workers=1) as pool:
            blocked = pool.submit(database.init_database, busy_path)
            time.sleep(0.2)
            assert not blocked.done(), "the blocked start must still be waiting"
            started = time.monotonic()
            assert database.init_database(other_path) == other_path
            assert time.monotonic() - started < 1.0, "an unrelated database must not wait"
            holder.rollback()
            blocked.result(timeout=60)
    _assert_exact_ledger(busy_path)
    _assert_exact_ledger(other_path)


class _StubbedConversion:
    """Delegate to the real connection but answer the conversion with a chosen code."""

    def __init__(
        self,
        connection: sqlite3.Connection,
        *,
        code: int,
        message: str,
        busy_replies: int,
        attempts: list[float],
    ) -> None:
        self._connection = connection
        self._code = code
        self._message = message
        self._busy_replies = busy_replies
        self._attempts = attempts

    def __getattr__(self, name: str) -> object:
        return getattr(self._connection, name)

    def execute(self, sql: str, *args: object) -> sqlite3.Cursor:
        if "journal_mode = WAL" not in sql:
            return self._connection.execute(sql, *args)
        self._attempts.append(time.monotonic())
        if len(self._attempts) > self._busy_replies:
            return self._connection.execute(sql, *args)
        error = sqlite3.OperationalError(self._message)
        error.sqlite_errorcode = self._code
        raise error


@pytest.mark.parametrize(
    ("code", "message", "busy_replies", "retried"),
    [
        (sqlite3.SQLITE_BUSY, "database is locked", 2, True),
        (sqlite3.SQLITE_BUSY | (2 << 8), "database is locked", 1, True),
        (sqlite3.SQLITE_READONLY, "attempt to write a readonly database", 99, False),
        (sqlite3.SQLITE_CANTOPEN, "unable to open database file", 99, False),
    ],
    ids=["busy", "busy-snapshot", "readonly", "cantopen"],
)
def test_only_a_busy_answer_to_the_conversion_is_retried(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    code: int,
    message: str,
    busy_replies: int,
    retried: bool,
) -> None:
    """Every other code, and every other statement, keeps its old failing behaviour."""
    attempts: list[float] = []
    real_connect = sqlite3.connect
    monkeypatch.setattr(
        database.sqlite3,
        "connect",
        lambda *args, **kwargs: _StubbedConversion(
            real_connect(*args, **kwargs),
            code=code,
            message=message,
            busy_replies=busy_replies,
            attempts=attempts,
        ),
    )
    db_path = _db_path(tmp_path, "stubbed")
    db_path.parent.mkdir(parents=True, exist_ok=True)

    started = time.monotonic()
    if retried:
        with closing(database.get_connection(db_path)) as conn:
            assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert len(attempts) == busy_replies + 1
        return

    with pytest.raises(sqlite3.OperationalError, match=message) as raised:
        database.get_connection(db_path)
    assert raised.value.sqlite_errorcode == code
    assert len(attempts) == 1, "a non-busy code must not be retried"
    assert time.monotonic() - started < 0.5, "a non-busy code must not spend the retry budget"
