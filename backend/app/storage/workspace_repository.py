"""Storage primitives for the single workspace snapshot row.

Contract: `DESKTOP_V1_CONTRACTS.md` §2.1. W1 owns the SQL; the decision logic
(what is a valid snapshot, when a save conflicts, how a bad row degrades) lives
in ``app/services/workspace_snapshot_service.py``.

Both writes are single statements so two writers cannot interleave:

* ``insert_snapshot`` — the first save. The single-row unique index makes the
  loser of a concurrent first save fail loudly instead of creating a second
  workspace.
* ``cas_snapshot`` — ``UPDATE ... WHERE workspace_id = ? AND revision = ?``;
  ``rowcount = 0`` means the caller's ``expectedRevision`` is stale (or the row
  is gone), and the caller must not overwrite.
"""
from __future__ import annotations

import sqlite3
from typing import Any


def insert_snapshot(
    conn: sqlite3.Connection,
    *,
    workspace_id: str,
    revision: int,
    schema_version: int,
    payload_json: str,
    updated_at: str,
) -> None:
    conn.execute(
        """
        INSERT INTO workspace_snapshots
          (workspace_id, revision, schema_version, payload_json, updated_at)
        VALUES (?, ?, ?, ?, ?);
        """,
        (workspace_id, revision, schema_version, payload_json, updated_at),
    )


def get_snapshot(conn: sqlite3.Connection, workspace_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM workspace_snapshots WHERE workspace_id = ?;", (workspace_id,)
    ).fetchone()
    return None if row is None else dict(row)


def get_any_snapshot(conn: sqlite3.Connection) -> dict[str, Any] | None:
    """The single workspace row, if one exists (single-window product)."""
    row = conn.execute("SELECT * FROM workspace_snapshots LIMIT 1;").fetchone()
    return None if row is None else dict(row)


def cas_snapshot(
    conn: sqlite3.Connection,
    *,
    workspace_id: str,
    expected_revision: int,
    schema_version: int,
    payload_json: str,
    updated_at: str,
) -> int:
    """Advance the revision only from ``expected_revision``; returns rowcount."""
    cursor = conn.execute(
        """
        UPDATE workspace_snapshots
        SET revision = revision + 1, schema_version = ?, payload_json = ?, updated_at = ?
        WHERE workspace_id = ? AND revision = ?;
        """,
        (schema_version, payload_json, updated_at, workspace_id, expected_revision),
    )
    return cursor.rowcount
