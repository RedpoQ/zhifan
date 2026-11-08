"""0007: the single workspace snapshot row.

Contract: `DESKTOP_V1_CONTRACTS.md` §2.1. One row, one workspace, backend-owned
``workspaceId``:

* ``revision`` is the compare-and-set token the client must send on save; it
  starts at 1 on the first save and only moves forward;
* ``payload_json`` holds the layout, tabs, sizes, focus and each view's
  ``serializeState()``. It never holds domain text (note bodies, documents,
  review history) - those have their own tables and their own owners;
* "at most one row" is a database constraint, not a convention: two concurrent
  first saves would otherwise create two workspaces, and a single-window app
  would then have to guess which one is "the" workspace. Supporting several
  workspaces later means dropping this index in a new migration, not deleting
  rows.

The JSON validity check keeps an unreadable payload out of the table at write
time. A row that is still unreadable (written by an older/newer build, or
damaged on disk) is *degraded on read* - ``payload = null`` plus
``resetRequired = true`` - so a broken layout resets the layout only and never
touches domain data.
"""
from __future__ import annotations

import sqlite3

from . import Migration

TABLES = ("workspace_snapshots",)

STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS workspace_snapshots (
      workspace_id TEXT PRIMARY KEY NOT NULL CHECK(length(trim(workspace_id)) > 0),
      revision INTEGER NOT NULL CHECK(typeof(revision) = 'integer' AND revision >= 1),
      schema_version INTEGER NOT NULL
        CHECK(typeof(schema_version) = 'integer' AND schema_version >= 1),
      payload_json TEXT NOT NULL
        CHECK(json_valid(payload_json) AND json_type(payload_json) = 'object'),
      updated_at TEXT NOT NULL
    )
    """,
    # Single window, single workspace (contracts §2.1): at most one row, and the
    # loser of a concurrent first save gets a constraint error instead of a
    # second workspace.
    """
    CREATE UNIQUE INDEX IF NOT EXISTS uq_workspace_snapshots_single
    ON workspace_snapshots((1))
    """,
)


def apply(connection: sqlite3.Connection) -> None:
    """Create the workspace snapshot table. Runs inside the runner's transaction."""
    for statement in STATEMENTS:
        connection.execute(statement)


MIGRATION = Migration(version="0007_workspace_snapshots", name="workspace_snapshots", apply=apply)
