"""Exclusion between ordinary writes and the data root's maintenance window.

``app/services/backup_service.maintenance_lock`` holds the data root exclusively
while a backup, a restore or an offline drill swaps files and the database. An
ordinary API write that commits inside that window used to be answered with success
and then be overwritten by the swap: the caller was told the write landed and it
was gone. This module is the gate that makes that answer impossible.

Two layers, both owned here because ``app/storage/database.py`` opens every
writable connection:

* **This process**: a writable connection checks the gate before it opens, before a
  statement starts and before it commits. The maintenance window waits for commits
  already inside SQLite to finish and then closes the gate for its whole duration.
  A write therefore either commits before the window opens (and the restore
  overwrites it on purpose, as restoring does) or is refused with
  :class:`WriteRefused`; it cannot return success and disappear.
* **Other processes**: the maintenance window also holds the OS lock on the shared
  lock file ``.zhifan-backup.lock``. Every write probes whether that lock file is
  currently held before it commits, so a second process's write that overlaps the
  window is refused instead of being silently overwritten. The probe only reads the
  lock state; the lock file is never created by an ordinary write, and a crashed
  holder leaves no residue because the operating system owns the lock.

The other half is the stale connection: a connection opened before a restore still
points at the replaced database file, so a commit through it would land on a file
that no longer names the live database. A writable connection remembers the
database file's identity (``st_dev``, ``st_ino``) when it opens and refuses a commit
once the live path names a different file.

A refusal is :class:`WriteRefused`, a ``RuntimeError`` and never a
``sqlite3.Error``: storage's retry and business-error handlers must not turn "the
data root is under maintenance" into a retryable domain error or a silent no-op.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import IO

from .data_root import infer_data_dir_from_db_path

try:
    import fcntl
except ImportError:
    fcntl = None

try:
    import msvcrt
except ImportError:
    msvcrt = None

MAINTENANCE_LOCK_NAME = ".zhifan-backup.lock"
MAINTENANCE_ACTIVE_CODE = "BACKUP_MAINTENANCE_ACTIVE"
DATABASE_REPLACED_CODE = "DATABASE_REPLACED"


def _maintenance_active_message() -> str:
    return "数据根正在执行备份或恢复，本次写入已被拒绝，请稍后重试。"


def _database_replaced_message() -> str:
    return "数据库文件已被恢复替换，本次写入已被拒绝，请重新发起。"


class WriteRefused(RuntimeError):
    """A write was refused because maintenance owns the data root or the file moved.

    Carries the contract code and HTTP status so ``app/main.py`` can answer with
    the same ``detail.code`` shape every other refusal uses, while this module stays
    free of transport imports.
    """

    status = 409

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message

    def body(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message}


_condition = threading.Condition()
_owners: dict[str, int] = {}
_in_commit: dict[str, int] = {}


def _key(lock_path: Path) -> str:
    return os.path.abspath(os.fspath(lock_path))


def _owner_here(key: str) -> bool:
    owner = _owners.get(key)
    return owner is not None and owner == threading.get_ident()


def _refuse_when_owned_elsewhere(key: str) -> None:
    owner = _owners.get(key)
    if owner is not None and owner != threading.get_ident():
        raise WriteRefused(MAINTENANCE_ACTIVE_CODE, _maintenance_active_message())


def _try_exclusive(handle: IO[bytes]) -> None:
    if fcntl is not None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return
    handle.seek(0, os.SEEK_END)
    if handle.tell() == 0:
        handle.write(b"\0")
        handle.flush()
    handle.seek(0)
    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)


def _unlock(handle: IO[bytes]) -> None:
    if fcntl is not None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        return
    handle.seek(0)
    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def maintenance_lock_held(lock_path: Path) -> bool:
    """Whether a holder currently owns ``lock_path``'s OS lock.

    A missing file means no maintenance operation ever ran here, so the data root is
    not held. An unexpected open/lock error is treated as held: refusing a write is
    recoverable, a write silently overwritten by a swap is not.
    """
    try:
        handle = lock_path.open("r+b")
    except FileNotFoundError:
        return False
    except OSError:
        return True
    try:
        if fcntl is None and msvcrt is None:
            return True
        try:
            _try_exclusive(handle)
        except OSError:
            return True
        try:
            _unlock(handle)
        except OSError:
            return True
        return False
    finally:
        handle.close()


@contextmanager
def exclusive_maintenance(lock_path: Path) -> Iterator[None]:
    """Close the gate to every other writer in this process for one data root.

    Commits already inside SQLite are allowed to finish before the owner is set, so
    a write that started before maintenance either completes before the window opens
    or is refused; none can straddle it. The gate is keyed by the data root's lock
    file, so maintenance on one root does not block a write to an unrelated root.
    """
    key = _key(lock_path)
    if _owner_here(key):
        raise RuntimeError("maintenance gate is not re-entrant")
    with _condition:
        if key in _owners:
            raise WriteRefused(MAINTENANCE_ACTIVE_CODE, _maintenance_active_message())
        while _in_commit.get(key, 0):
            _condition.wait()
        _owners[key] = threading.get_ident()
    try:
        yield
    finally:
        with _condition:
            if _owners.get(key) == threading.get_ident():
                _owners.pop(key, None)
            _condition.notify_all()


def _identity(database_file: Path) -> tuple[int, int] | None:
    try:
        stat = os.stat(database_file)
    except OSError:
        return None
    return (stat.st_dev, stat.st_ino)


class ConnectionGate:
    """The gate state one writable connection carries for its lifetime."""

    __slots__ = ("database_file", "lock_path", "key", "identity", "bypass")

    def __init__(self, database_file: Path, lock_path: Path, *, bypass: bool) -> None:
        self.database_file = database_file
        self.lock_path = lock_path
        self.key = _key(lock_path)
        self.identity = _identity(database_file)
        self.bypass = bypass

    def refuse_if_closed(self) -> None:
        """A statement may not start while another thread owns maintenance."""
        if self.bypass:
            return
        _refuse_when_owned_elsewhere(self.key)

    def check_before_commit(self) -> None:
        """Refuse a commit whose database file was replaced since this connection opened.

        The maintenance probe and the in-process owner check already ran while this
        commit was registered, so only the file identity can still have changed.
        """
        if self.bypass:
            return
        current = _identity(self.database_file)
        if self.identity is None:
            self.identity = current
            return
        if current is None or current != self.identity:
            raise WriteRefused(DATABASE_REPLACED_CODE, _database_replaced_message())


def connection_gate(database_file: Path) -> ConnectionGate:
    """The gate a newly opened writable connection carries.

    Refuses before SQLite opens the file when maintenance already owns this data
    root, in this process or in another one. Connections opened on the maintenance
    thread itself bypass the gate: its own staging and migration writes are exactly
    what the window is for.
    """
    lock_path = infer_data_dir_from_db_path(database_file) / MAINTENANCE_LOCK_NAME
    key = _key(lock_path)
    bypass = _owner_here(key)
    if bypass:
        return ConnectionGate(database_file, lock_path, bypass=True)
    _refuse_when_owned_elsewhere(key)
    if maintenance_lock_held(lock_path):
        raise WriteRefused(MAINTENANCE_ACTIVE_CODE, _maintenance_active_message())
    return ConnectionGate(database_file, lock_path, bypass=False)


@contextmanager
def commit_window(gate: ConnectionGate) -> Iterator[None]:
    """Hold this data root's commit slot, refusing a closed gate or held root."""
    if gate.bypass:
        yield
        return
    key = gate.key
    with _condition:
        _refuse_when_owned_elsewhere(key)
        if maintenance_lock_held(gate.lock_path):
            raise WriteRefused(MAINTENANCE_ACTIVE_CODE, _maintenance_active_message())
        _in_commit[key] = _in_commit.get(key, 0) + 1
    try:
        gate.check_before_commit()
        yield
    finally:
        with _condition:
            remaining = _in_commit.get(key, 1) - 1
            if remaining <= 0:
                _in_commit.pop(key, None)
            else:
                _in_commit[key] = remaining
            _condition.notify_all()


__all__ = [
    "DATABASE_REPLACED_CODE",
    "MAINTENANCE_ACTIVE_CODE",
    "MAINTENANCE_LOCK_NAME",
    "ConnectionGate",
    "WriteRefused",
    "commit_window",
    "connection_gate",
    "exclusive_maintenance",
    "maintenance_lock_held",
]
