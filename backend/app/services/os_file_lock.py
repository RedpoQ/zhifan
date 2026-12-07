"""Exclusive file locks that the operating system owns, not this process.

Two callers need "one worker at a time" on something file-shaped: the offline
backup/restore maintenance lock, and the per-answer claim that keeps a model
commentary to a single generation. Both need the exclusion to reach *other
processes* -- a process-local set cannot, because each process has its own copy
-- and neither may outlive its holder: a crashed worker must not leave the
resource claimed forever.

``flock`` (POSIX) and ``msvcrt.locking`` (Windows) are locks owned by an open
handle: exclusive by construction, and dropped by the kernel when the holder
dies. The file only *names* the lock; its content is never read, so a lock file
left behind by a killed holder is harmless. Only when neither primitive exists
(no supported platform is in that state) does the lock fall back to creating the
file with ``O_CREAT | O_EXCL``, which is the one form that does outlive a killed
holder.

Deleting the lock file is not offered, because it is the unsafe part: any
unlink lets a waiter create a fresh file and lock that inode while the previous
holder still owns the unlinked one, so two holders exist at once and no
post-lock path check can see it (the waiter's path *is* the file it locked).
``acquire`` still re-checks after locking that the path names the file it locked,
which closes the other half: a lock taken on a path another process has already
replaced is dropped and retried rather than trusted.

A lock file therefore outlives its holder, and that is harmless: it is never
read, the kernel owns the lock, and the next caller locks the same file again.
"""
from __future__ import annotations

import errno
import json
import os
from pathlib import Path
from typing import IO

try:  # pragma: no cover - exactly one of these two imports succeeds
    import fcntl
except ImportError:  # pragma: no cover - Windows: the msvcrt branch below runs
    fcntl = None  # type: ignore[assignment]

try:  # pragma: no cover - exactly one of these two imports succeeds
    import msvcrt
except ImportError:  # pragma: no cover - POSIX: the fcntl branch above runs
    msvcrt = None  # type: ignore[assignment]


#: ``errno`` values the OS reports when another holder owns the lock.
LOCK_CONFLICTS = (
    errno.EACCES,
    errno.EAGAIN,
    getattr(errno, "EWOULDBLOCK", errno.EAGAIN),
    getattr(errno, "EDEADLK", errno.EAGAIN),
    getattr(errno, "EDEADLOCK", errno.EAGAIN),
)

#: A release can unlink the file between our ``open`` and our ``flock``; the retry
#: is bounded so a caller cannot spin on a path another process keeps replacing.
_ATTEMPTS = 3

__all__ = ["ExclusiveFileLock", "FileLockBusy", "LOCK_CONFLICTS"]


class FileLockBusy(Exception):
    """Another holder owns the lock file. Nothing was taken."""

    def __init__(self, path: Path) -> None:
        super().__init__(f"lock file is held by another holder: {path}")
        self.path = path


def _lock(handle: IO[bytes]) -> None:
    """Take the exclusive lock on ``handle`` immediately, or raise ``OSError``."""
    if fcntl is not None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return
    # ``_locking`` counts from the current position: byte 0 for every holder.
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


def _names_the_locked_file(path: Path, handle: IO[bytes]) -> bool:
    """Whether ``path`` still resolves to the file this handle locked."""
    try:
        on_disk = os.stat(path)
    except FileNotFoundError:
        return False
    locked = os.fstat(handle.fileno())
    return (on_disk.st_dev, on_disk.st_ino) == (locked.st_dev, locked.st_ino)


class ExclusiveFileLock:
    """One held claim on a lock file. ``release()`` is idempotent."""

    def __init__(
        self,
        path: Path,
        handle: IO[bytes] | None,
        *,
        created_exclusively: bool = False,
    ) -> None:
        self.path = path
        self._handle = handle
        self._created_exclusively = created_exclusively

    @classmethod
    def acquire(cls, path: Path | str) -> "ExclusiveFileLock":
        """Take the lock on ``path`` now; ``FileLockBusy`` if someone else holds it.

        Other ``OSError`` values (a directory that cannot be created, a disk that
        cannot hold the lock file) are the caller's to report: what they mean
        depends on the operation being guarded.
        """
        resolved = Path(path)
        resolved.parent.mkdir(parents=True, exist_ok=True)
        if fcntl is None and msvcrt is None:
            return cls._create_exclusively(resolved)
        for _ in range(_ATTEMPTS):
            handle = resolved.open("a+b")
            try:
                _lock(handle)
            except OSError as exc:
                handle.close()
                if exc.errno in LOCK_CONFLICTS:
                    raise FileLockBusy(resolved) from exc
                raise
            if _names_the_locked_file(resolved, handle):
                return cls(resolved, handle)
            # The file was replaced or removed while we were locking it: the lock
            # we hold is on an inode nobody else will open. Start over on the file
            # the path names now.
            _unlock(handle)
            handle.close()
        raise FileLockBusy(resolved)

    @classmethod
    def _create_exclusively(cls, path: Path) -> "ExclusiveFileLock":
        try:
            descriptor = os.open(
                path,
                os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0),
                0o600,
            )
        except FileExistsError as exc:
            raise FileLockBusy(path) from exc
        try:
            os.write(descriptor, json.dumps({"pid": os.getpid()}).encode("utf-8"))
        finally:
            os.close(descriptor)
        return cls(path, None, created_exclusively=True)

    def release(self) -> None:
        handle, self._handle = self._handle, None
        if handle is None:
            # The ``O_CREAT | O_EXCL`` fallback: the file *is* the lock, so it has
            # to go, and it only goes once the work it guards has finished.
            if self._created_exclusively:
                self._created_exclusively = False
                self.path.unlink(missing_ok=True)
            return
        try:
            _unlock(handle)
        finally:
            handle.close()

    def __enter__(self) -> "ExclusiveFileLock":
        return self

    def __exit__(self, *exc_info: object) -> bool:
        self.release()
        return False
