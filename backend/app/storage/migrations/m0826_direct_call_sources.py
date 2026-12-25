"""0826: every direct model action writes its own ``source`` value.

0581 made ``provider_calls.run_id`` nullable and named two kinds of call:
``agent_run`` and ``document_ask``. The remaining direct actions (#826) now
write rows too, and each needs its own source so a report can tell which entry
spent a token. The CHECK constraint is the closed vocabulary, so the table is
rebuilt with the extended set while every existing row keeps its exact values.

SQLite cannot alter a CHECK constraint in place. The rebuild copies every row,
restores the indexes read back from ``sqlite_master``, and runs under
``PRAGMA defer_foreign_keys`` because the runner owns the transaction. Nothing
is backfilled or invented.
"""

from __future__ import annotations

import sqlite3

from . import Migration

TABLE = "provider_calls"
REBUILD_TABLE = "provider_calls_rebuild_0826"
TABLES = (TABLE,)

ALLOWED_SOURCES = (
    "agent_run",
    "document_ask",
    "explainer",
    "question_generation",
    "practice_pack",
    "challenge_prompt",
    "response_commentary",
    "ai_learning_tasks",
    "chat_probe",
)
_SOURCE_LIST = ", ".join(f"'{source}'" for source in ALLOWED_SOURCES)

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
    CHECK(source IN ({_SOURCE_LIST})),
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


def _already_extended(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?",
        (TABLE,),
    ).fetchone()
    return row is not None and "chat_probe" in str(row[0])


def apply(conn: sqlite3.Connection) -> None:
    columns = _columns(conn)
    if not columns or "source" not in columns or _already_extended(conn):
        return
    indexes = _index_sql(conn)
    conn.execute(DDL)
    column_list = ",".join(columns)
    conn.execute(
        f"INSERT INTO {REBUILD_TABLE} ({column_list}) "
        f"SELECT {column_list} FROM {TABLE}"
    )
    conn.execute("PRAGMA defer_foreign_keys = ON")
    conn.execute(f"DROP TABLE {TABLE}")
    conn.execute(f"ALTER TABLE {REBUILD_TABLE} RENAME TO {TABLE}")
    for sql in indexes:
        conn.execute(sql)
    conn.execute("PRAGMA defer_foreign_keys = OFF")


MIGRATION = Migration(
    version="0826_direct_call_sources", name="direct_call_sources", apply=apply,
)
