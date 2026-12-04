"""A checkpoint-stable byte snapshot of one SQLite file (#421).

Several read-path tests compare ``db_path.read_bytes()`` before and after a read
to prove the read wrote nothing. Since #421 that comparison is unstable on its
own: with WAL enabled, committed pages live in ``<file>-wal`` until a connection
checkpoints them, so the main file's bytes depend on when *other* connections
open and close, not on the read under test.

Folding the write-ahead log into the file first makes the snapshot describe the
committed content at one instant, which is what those assertions are about. On a
database still in rollback-journal mode the checkpoint is a no-op, so callers do
not have to know which journal mode the file uses.
"""

from __future__ import annotations

from pathlib import Path

from app.storage import database


def checkpointed_bytes(db_path: Path | str) -> bytes:
    """Return the file's bytes with any committed write-ahead log folded in.

    ``TRUNCATE`` leaves no frames behind, so two calls with no write in between
    return identical bytes. The connection comes from the product factory (never
    a raw ``sqlite3.connect``) and is closed here.
    """
    path = Path(db_path)
    connection = database.get_connection(path)
    try:
        # ``wal_checkpoint`` reports ``(busy, log, checkpointed)``. A busy
        # checkpoint means another connection held the lock, so frames are still
        # in the log and the main file does *not* describe the committed content:
        # returning its bytes here would let a "the read wrote nothing" assertion
        # pass on a snapshot that never saw the write. Fail loudly instead.
        row = connection.execute("PRAGMA wal_checkpoint(TRUNCATE);").fetchone()
    finally:
        connection.close()
    busy = 0 if row is None else int(row[0])
    if busy:
        raise RuntimeError(
            "wal_checkpoint was busy ("
            f"busy={busy}); the byte snapshot would describe pre-checkpoint "
            "content. Close the competing writer/reader, or assert on rows."
        )
    return path.read_bytes()
