"""Exercise 0581 on a pre-0581 database: the rebuild keeps rows and guarantees.

The step rebuilds ``provider_calls`` because SQLite cannot relax a foreign key in
place. A rebuild is the one kind of migration that can silently lose data, so this
file proves what a rebuild has to keep: every existing row with the values it had,
the foreign key into ``agent_runs``, and the index the usage queries rely on. It
also proves the new behaviour the step exists for: a call with no run is legal.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app.storage import database
from app.storage.migrations.m0581_provider_call_source import MIGRATION

OLD_DDL = """
CREATE TABLE provider_calls (
  id TEXT PRIMARY KEY NOT NULL,
  run_id TEXT NOT NULL,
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
  CHECK(usage_source <> 'unknown' OR
    (prompt_tokens IS NULL AND completion_tokens IS NULL AND total_tokens IS NULL)),
  FOREIGN KEY(run_id) REFERENCES agent_runs(id)
    ON DELETE CASCADE ON UPDATE RESTRICT
)
"""

RUN_COLUMNS = (
    "id, run_id, provider_profile_id, provider, model_id, started_at,"
    " ended_at, status, prompt_tokens, completion_tokens, total_tokens,"
    " usage_source, cost_estimate, cost_currency, price_version"
)
DIRECT_COLUMNS = (
    "id, run_id, provider_profile_id, provider, model_id, started_at,"
    " status, usage_source, source"
)
DIRECT_INSERT = f"INSERT INTO provider_calls ({DIRECT_COLUMNS})"
RUN_INSERT = f"INSERT INTO provider_calls ({RUN_COLUMNS})"
SELECT_ROW = "SELECT id, source FROM provider_calls ORDER BY id"
SELECT_ALL = (
    "SELECT id, run_id, status, prompt_tokens, ended_at, cost_estimate, source"
    " FROM provider_calls ORDER BY id"
)


def _old_shape(conn: sqlite3.Connection) -> None:
    conn.execute("DROP TABLE provider_calls")
    conn.execute(OLD_DDL)
    conn.execute(
        "CREATE INDEX idx_provider_calls_run_started"
        " ON provider_calls(run_id, started_at)"
    )
    conn.execute(
        "INSERT INTO conversations (id, created_at, updated_at)"
        " VALUES ('conversation', 't', 't')"
    )
    conn.execute(
        "INSERT INTO agent_runs (id, conversation_id, state, runtime_kind,"
        " config_json, user_input, created_at, updated_at) VALUES"
        " ('run-1', 'conversation', 'completed', 'fake', '{}', 'input', 't', 't')"
    )
    conn.execute(
        f"{RUN_INSERT} VALUES ("
        "'call-1', 'run-1', 'magpie-local', 'magpie', 'test-model',"
        " '2026-12-12T00:00:00+00:00', '2026-12-12T00:00:02+00:00', 'ok',"
        " 10, 5, 15, 'provider', 0.25, 'USD', 'v1')"
    )
    conn.execute(
        f"{RUN_INSERT} VALUES ("
        "'call-2', 'run-1', 'magpie-local', 'magpie', 'test-model',"
        " '2026-12-12T00:00:00+00:00', '2026-12-12T00:00:02+00:00', 'ok',"
        " 7, 3, 10, 'provider', NULL, NULL, NULL)"
    )


@pytest.fixture()
def pre_0581(tmp_path: Path):
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    with closing(database.get_connection(path)) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        _old_shape(conn)
        yield conn


def test_every_row_survives_the_rebuild(pre_0581: sqlite3.Connection) -> None:
    conn = pre_0581

    MIGRATION.apply(conn)

    rows = conn.execute(SELECT_ALL).fetchall()
    assert [tuple(row) for row in rows] == [
        ("call-1", "run-1", "ok", 10, "2026-12-12T00:00:02+00:00", 0.25, "agent_run"),
        ("call-2", "run-1", "ok", 7, "2026-12-12T00:00:02+00:00", None, "agent_run"),
    ]


def test_the_index_the_usage_queries_use_is_back(pre_0581: sqlite3.Connection) -> None:
    conn = pre_0581

    MIGRATION.apply(conn)

    names = {
        str(row[0])
        for row in conn.execute(
            "SELECT name FROM sqlite_master"
            " WHERE type = 'index' AND tbl_name = 'provider_calls'"
        )
    }
    assert "idx_provider_calls_run_started" in names


def test_the_foreign_key_still_rejects_an_unknown_run(
    pre_0581: sqlite3.Connection,
) -> None:
    conn = pre_0581
    MIGRATION.apply(conn)

    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        conn.execute(
            f"{DIRECT_INSERT} VALUES ("
            "'call-3', 'no-such-run', 'p', 'prov', 'm', 't', 'ok', 'unknown',"
            " 'agent_run')"
        )


def test_a_call_with_no_run_can_be_recorded(pre_0581: sqlite3.Connection) -> None:
    conn = pre_0581
    MIGRATION.apply(conn)

    conn.execute(
        f"{DIRECT_INSERT} VALUES ("
        "'call-3', NULL, 'magpie-local', 'magpie', 'test-model', 't', 'ok',"
        " 'unknown', 'document_ask')"
    )

    row = conn.execute(
        "SELECT run_id, source FROM provider_calls WHERE id = 'call-3'"
    ).fetchone()
    assert (row["run_id"], row["source"]) == (None, "document_ask")


def test_source_can_only_be_one_of_the_two_kinds(pre_0581: sqlite3.Connection) -> None:
    conn = pre_0581
    MIGRATION.apply(conn)

    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        conn.execute(
            f"{DIRECT_INSERT} VALUES ("
            "'call-4', NULL, 'p', 'prov', 'm', 't', 'ok', 'unknown', 'invented')"
        )


def test_running_the_step_again_changes_nothing(pre_0581: sqlite3.Connection) -> None:
    conn = pre_0581
    MIGRATION.apply(conn)
    before = conn.execute(SELECT_ROW).fetchall()

    MIGRATION.apply(conn)

    assert conn.execute(SELECT_ROW).fetchall() == before
