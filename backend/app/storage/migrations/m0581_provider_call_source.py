"""0581: one model call does not always belong to one agent run.

``provider_calls.run_id`` was a foreign key into ``agent_runs``, so the only
recordable model call was one a run made. Document Q&A (``/documents/{id}/ask``)
calls the model directly, with no run and no conversation, so its calls were
never recorded: how often it ran, how often it failed and what it cost were
unobservable, while every agent run was accounted for. That asymmetry is a
reporting gap, not a design choice anybody made.

Two columns change. ``run_id`` becomes nullable — SQLite's foreign key is
satisfied by NULL, so a run's calls keep their referential guarantee and a call
with no run is legal rather than fake reference data. ``source`` names which kind
of call it was (``agent_run`` or ``document_ask``), defaulting to ``agent_run``
so every existing row keeps its current meaning and the first readers that do not
know about the column yet still see a valid table.

SQLite cannot alter a foreign key in place, so the table is rebuilt: create the
new shape, copy every row with ``source = 'agent_run'``, drop the old table and
rename, all under ``PRAGMA defer_foreign_keys`` because the runner owns the
transaction. Index DDL is read back from ``sqlite_master`` instead of being
copied here, so an index added later is not silently lost by this step.

Nothing is backfilled or invented: a database that has no document-ask rows
simply keeps having none.
"""

from __future__ import annotations

import sqlite3

from . import Migration

TABLE = "provider_calls"
REBUILD_TABLE = "provider_calls_rebuild_0581"
TABLES = (TABLE,)

DDL = f"""
CREATE TABLE {REBUILD_TABLE} (
  id TEXT PRIMARY KEY NOT NULL,
  run_id TEXT,
  provider_profile_id TEXT NOT NULL,
  provider TEXT NOT NULL,
  model_id TEXT NOT NULL,
  started_at TEXT NOT NULL,
  ended_at TEXT,
  status TEXT NOT NULL CHECK(status IN ('ok', 'error', 'cancelled')),
  prompt_tokens INTEGER CHECK(prompt_tokens IS NULL OR
    (typeof(prompt_tokens) = 'integer' AND prompt_tokens >= 0)),
  completion_tokens INTEGER CHECK(completion_tokens IS NULL OR
    (typeof(completion_tokens) = 'integer' AND completion_tokens >= 0)),
  total_tokens INTEGER CHECK(total_tokens IS NULL OR
    (typeof(total_tokens) = 'integer' AND total_tokens >= 0)),
  usage_source TEXT NOT NULL CHECK(usage_source IN ('provider', 'unknown')),
  cost_estimate REAL,
  cost_currency TEXT,
  price_version TEXT,
  source TEXT NOT NULL DEFAULT 'agent_run'
    CHECK(source IN ('agent_run', 'document_ask')),
  CHECK(usage_source <> 'unknown' OR
    (prompt_tokens IS NULL AND completion_tokens IS NULL AND total_tokens IS NULL)),
  FOREIGN KEY(run_id) REFERENCES agent_runs(id)
    ON DELETE CASCADE ON UPDATE RESTRICT
)
"""


def _columns(conn: sqlite3.Connection) -> list[str]:
    return [str(row[1]) for row in conn.execute(f"PRAGMA table_info({TABLE})")]


def _index_sql(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT sql FROM sqlite_master"
        " WHERE type = 'index' AND tbl_name = ? AND sql IS NOT NULL",
        (TABLE,),
    ).fetchall()
    return [str(row[0]) for row in rows]


def apply(conn: sqlite3.Connection) -> None:
    columns = _columns(conn)
    if not columns:
        return
    if "source" in columns:
        return
    indexes = _index_sql(conn)
    conn.execute(DDL)
    column_list = ",".join(columns)
    conn.execute(
        f"INSERT INTO {REBUILD_TABLE} ({column_list}, source) "
        f"SELECT {column_list}, 'agent_run' FROM {TABLE}"
    )
    conn.execute("PRAGMA defer_foreign_keys = ON")
    conn.execute(f"DROP TABLE {TABLE}")
    conn.execute(f"ALTER TABLE {REBUILD_TABLE} RENAME TO {TABLE}")
    for sql in indexes:
        conn.execute(sql)
    conn.execute("PRAGMA defer_foreign_keys = OFF")


MIGRATION = Migration(
    version="0581_provider_call_source", name="provider_call_source", apply=apply,
)
