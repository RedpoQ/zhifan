"""The byte snapshot must never describe pre-checkpoint content (#421 review).

``checkpointed_bytes`` backs assertions of the form "this read wrote nothing".
A busy ``wal_checkpoint`` leaves committed frames in ``-wal``, so the main file
still describes the older content. Returning it silently would let a request that
*did* write pass the comparison, which is worse than a false negative.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.storage import database
from tests.support.database_bytes import checkpointed_bytes


def _wal_database(path: Path) -> None:
    connection = database.get_connection(path)
    try:
        connection.execute("CREATE TABLE t (x INTEGER);")
        connection.execute("INSERT INTO t VALUES (1);")
        connection.commit()
        assert connection.execute("PRAGMA journal_mode;").fetchone()[0] == "wal"
    finally:
        connection.close()


def test_snapshot_folds_the_log_when_nothing_competes(tmp_path: Path) -> None:
    db_path = tmp_path / "t.sqlite3"
    _wal_database(db_path)

    first = checkpointed_bytes(db_path)
    second = checkpointed_bytes(db_path)

    assert first == second


def test_snapshot_refuses_a_busy_checkpoint(tmp_path: Path) -> None:
    db_path = tmp_path / "t.sqlite3"
    _wal_database(db_path)

    holder = database.get_connection(db_path)
    try:
        holder.execute("BEGIN IMMEDIATE;")
        holder.execute("INSERT INTO t VALUES (2);")

        with pytest.raises(RuntimeError, match="wal_checkpoint was busy"):
            checkpointed_bytes(db_path)
    finally:
        holder.rollback()
        holder.close()

    # With the holder gone the snapshot works again, so the refusal is about the
    # contention, not about the file being unusable.
    assert checkpointed_bytes(db_path)
