"""The one bootstrap statement that cannot queue: converting the file to WAL.

``PRAGMA journal_mode = WAL`` is a file property (#421), so every writable
connection sets it. Unlike the rest of the startup path it is not a lock wait:
while any other connection owns the file SQLite answers ``SQLITE_BUSY`` at once
and the connection's ``timeout`` never runs
(`docs/architecture/DESKTOP_V1_CONTRACTS.md` §3.10), so starts that ran together
with another thread or process lost the race (#500).

This module owns that statement and its bound. Only a busy answer to *this*
statement is retried, only within the caller's timeout budget, and every other
code or error propagates untouched.
"""
from __future__ import annotations

import sqlite3
import time
from threading import Lock

#: Pause between attempts. The statement itself takes microseconds once it runs.
RETRY_DELAY_SECONDS = 0.005
#: One lock for every database in this process: it serialises the attempts of
#: this process's threads on the same self-locking statement. The wait is always
#: taken outside it, so one busy file never stalls another database's conversion.
_LOCK = Lock()


def _is_busy(exc: sqlite3.Error) -> bool:
    """True only for SQLITE_BUSY, extended codes included - never another code."""
    return getattr(exc, "sqlite_errorcode", 0) & 0xFF == sqlite3.SQLITE_BUSY


def enable_wal(connection: sqlite3.Connection, *, timeout: float) -> None:
    """Convert ``connection``'s file to WAL, retrying a busy answer for ``timeout``.

    The conversion is a one-shot file property, so repeating it is cheap and it
    never needs to survive a permanent lock: once the budget is spent the last
    ``sqlite3.Error`` is re-raised, so a genuinely held file fails the start
    exactly as before instead of waiting forever.
    """
    deadline = time.monotonic() + timeout
    while True:
        try:
            with _LOCK:
                connection.execute("PRAGMA journal_mode = WAL;")
            return
        except sqlite3.OperationalError as exc:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not _is_busy(exc):
                raise
            time.sleep(min(RETRY_DELAY_SECONDS, remaining))
