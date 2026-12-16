"""Upgrade a pre-0826 database to the direct-call source vocabulary.

The step rebuilds ``provider_calls`` because SQLite cannot widen a CHECK
constraint in place. This file proves the upgrade through the real runner keeps
every existing row and foreign key, accepts each new direct source, still
rejects an unknown source, and is idempotent.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app.services.agent.direct_usage import CALL_SOURCES
from app.storage import database
from app.storage.migrations import registered
from app.storage.migrations.m0826_direct_call_sources import (
    ALLOWED_SOURCES,
    MIGRATION,
)

OLD_DDL = """
CREATE TABLE provider_calls (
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

SELECT_ALL = (
    "SELECT id, run_id, provider_profile_id, provider, model_id, started_at,"
    " ended_at, status, prompt_tokens, completion_tokens, total_tokens,"
    " usage_source, cost_estimate, cost_currency, price_version, source"
    " FROM provider_calls ORDER BY id"
)
INSERT_NEW = (
    "INSERT INTO provider_calls"
    " (id, run_id, provider_profile_id, provider, model_id, started_at, ended_at,"
    " status, prompt_tokens, completion_tokens, total_tokens, usage_source,"
    " cost_estimate, cost_currency, price_version, source)"
    " VALUES (?, ?, 'magpie', 'magpie', 'fixture-model', '2026-12-12T00:00:00+00:00',"
    " '2026-12-12T00:00:02+00:00', 'ok', ?, ?, ?, ?, NULL, NULL, NULL, ?)"
)


def _restore_pre_0826_shape(conn: sqlite3.Connection) -> None:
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
        "INSERT INTO provider_calls"
        " (id, run_id, provider_profile_id, provider, model_id, started_at,"
        " ended_at, status, prompt_tokens, completion_tokens, total_tokens,"
        " usage_source, cost_estimate, cost_currency, price_version, source)"
        " VALUES ('call-run', 'run-1', 'magpie', 'magpie', 'fixture-model',"
        " '2026-12-12T00:00:00+00:00', '2026-12-12T00:00:02+00:00', 'ok',"
        " 10, 5, 15, 'provider', 0.25, 'USD', 'v1', 'agent_run')"
    )
    conn.execute(
        "INSERT INTO provider_calls"
        " (id, run_id, provider_profile_id, provider, model_id, started_at,"
        " ended_at, status, prompt_tokens, completion_tokens, total_tokens,"
        " usage_source, cost_estimate, cost_currency, price_version, source)"
        " VALUES ('call-ask', NULL, 'magpie', 'magpie', 'fixture-model',"
        " '2026-12-12T00:01:00+00:00', '2026-12-12T00:01:01+00:00', 'ok',"
        " 7, 3, 10, 'provider', NULL, NULL, NULL, 'document_ask')"
    )
    conn.commit()


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


def test_the_source_vocabulary_matches_the_accounting_module() -> None:
    assert set(ALLOWED_SOURCES) == set(CALL_SOURCES)


def test_runner_upgrade_preserves_old_rows_and_accepts_direct_sources(
    db_path: Path,
) -> None:
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        _restore_pre_0826_shape(conn)
        before = [tuple(row) for row in conn.execute(SELECT_ALL).fetchall()]
        conn.execute("DELETE FROM schema_migrations WHERE version = '0826_direct_call_sources'")
        conn.commit()

    database.init_database(db_path)

    with closing(database.get_connection(db_path)) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        after = [tuple(row) for row in conn.execute(SELECT_ALL).fetchall()]
        assert after == before
        names = {
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master"
                " WHERE type = 'index' AND tbl_name = 'provider_calls'"
            )
        }
        assert "idx_provider_calls_run_started" in names
        ledger = {
            row[0]
            for row in conn.execute("SELECT version FROM schema_migrations")
        }
        assert "0826_direct_call_sources" in ledger
        conn.execute(
            INSERT_NEW, ("call-pack", None, 20, 10, 30, "provider", "practice_pack")
        )
        conn.execute(
            INSERT_NEW, ("call-unknown", None, None, None, None, "unknown", "chat_probe")
        )
        conn.commit()
        assert conn.execute(
            "SELECT source FROM provider_calls WHERE id = 'call-pack'"
        ).fetchone()[0] == "practice_pack"
        assert conn.execute(
            "SELECT usage_source FROM provider_calls WHERE id = 'call-unknown'"
        ).fetchone()[0] == "unknown"
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            conn.execute(
                INSERT_NEW, ("call-bad", None, 1, 1, 2, "provider", "invented")
            )
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            conn.execute(
                INSERT_NEW, ("call-bad-run", "no-such-run", 1, 1, 2, "provider", "explainer")
            )


def test_every_registered_source_is_accepted_by_the_step(db_path: Path) -> None:
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        _restore_pre_0826_shape(conn)
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        MIGRATION.apply(conn)
        for index, source in enumerate(ALLOWED_SOURCES):
            conn.execute(
                INSERT_NEW,
                (f"call-{index}", None, 1, 1, 2, "provider", source),
            )
        conn.commit()
        stored = {
            row[0]
            for row in conn.execute(
                "SELECT DISTINCT source FROM provider_calls"
            ).fetchall()
        }
        assert stored == set(ALLOWED_SOURCES)


def test_the_step_is_idempotent(db_path: Path) -> None:
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        _restore_pre_0826_shape(conn)
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        MIGRATION.apply(conn)
        before = [tuple(row) for row in conn.execute(SELECT_ALL).fetchall()]
        MIGRATION.apply(conn)
        assert [tuple(row) for row in conn.execute(SELECT_ALL).fetchall()] == before


def test_registered_version_is_present() -> None:
    versions = {migration.version for migration in registered()}
    assert "0826_direct_call_sources" in versions
