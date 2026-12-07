"""Exercise 0578 through SQLite on both fresh and pre-0578 databases."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app.storage import database, migrations
from app.storage.artifact_repository import refresh_explainer
from app.storage.migrations.m0578_state_invariants import MIGRATION

_DOCUMENT = """INSERT INTO documents (id, title, file_name, file_path, status, created_at, updated_at)
               VALUES (?, 'doc', 'doc.md', '/doc.md', ?, 't', 't')"""
_UNIT = """INSERT INTO learning_units (id, document_id, title, status, created_at, updated_at)
           VALUES (?, 'doc', 'unit', ?, 't', 't')"""
_PROVIDER = """INSERT INTO agent_providers
               (id, name, kind, protocol, base_url, created_at, updated_at, auth_mode, source)
               VALUES (?, 'provider', 'api_key', 'openai-compatible', 'http://x', 't', 't', ?, ?)"""
_ACTIVITY = """INSERT INTO learning_activities
               (id, activity_kind, status, started_at, ended_at, created_at, updated_at)
               VALUES (?, 'reading', ?, 'start', ?, 'start', 'last-update')"""
_RUN = """INSERT INTO agent_runs
          (id, conversation_id, state, runtime_kind, config_json, user_input, created_at, updated_at)
          VALUES (?, ?, ?, 'fake', '{}', 'input', 't', 't')"""
_REVIEW = """INTO fsrs_review_history
             (id, card_id, attempt_id, rating, reviewed_at, next_stability, next_difficulty,
              model_version, params_hash, rating_map_version)
             VALUES (?, 'card', 'attempt', ?, 't', 2.0, 5.0, 'fsrs', 'hash', 'v1')"""
_RECEIPT = """INTO study_thread_receipts (idempotency_key, command, request_fingerprint, result_json, created_at)
              VALUES ('receipt', ?, ?, '{}', 't')"""
_ARTIFACT = """INTO artifacts (id, kind, title, renderer_kind, schema_version, catalog_version,
                              raw, document_json, created_at, updated_at)
               VALUES (?, 'lesson', 'title', ?, 1, 1, 'raw', '{}', 't', 't')"""


def _seed(conn: sqlite3.Connection) -> None:
    conn.execute(_DOCUMENT, ('doc', 'ready'))
    conn.execute(_UNIT, ('unit', 'active'))
    conn.execute(_PROVIDER, ('provider', None, 'legacy_migration'))
    conn.execute(_ACTIVITY, ('activity', 'active', None))
    conn.executemany("INSERT INTO conversations (id, created_at, updated_at) VALUES (?, 't', 't')",
                     [('conversation',), ('other',)])
    conn.execute(_RUN, ('run', 'conversation', 'queued'))
    conn.execute("""INSERT INTO fsrs_cards
        (id, learning_unit_id, model_version, params_hash, rating_map_version, state, created_at, updated_at)
        VALUES ('card', 'unit', 'fsrs', 'hash', 'v1', 'new', 't', 't')""")
    conn.execute(f"INSERT {_REVIEW}", ('review', 1))
    conn.execute(f"INSERT {_RECEIPT}", ('generate_structured_practice_pack', 'x' * 64))
    conn.executemany(f"INSERT {_ARTIFACT}", [
        ('card-artifact', 'openui'), ('explainer', 'interactive_html'), ('archive@1', 'interactive_html'),
    ])


@pytest.fixture()
def fresh(tmp_path: Path):
    path = tmp_path / 'index' / 'zhifan.sqlite3'
    database.init_database(path)
    with closing(database.get_connection(path)) as conn:
        _seed(conn)
        yield conn


@pytest.mark.parametrize(('sql', 'params', 'message'), [
    (_DOCUMENT, ('new', 'parsed'), 'invalid documents.status'),
    ("UPDATE documents SET status = 'bad'", (), 'invalid documents.status'),
    (_UNIT, ('new', 'bad'), 'invalid learning_units.status'),
    ("UPDATE learning_units SET status = 'bad'", (), 'invalid learning_units.status'),
    (_PROVIDER, ('new', 'bad', 'user'), 'invalid agent_providers.auth_mode'),
    ("UPDATE agent_providers SET auth_mode = 'bad'", (), 'invalid agent_providers.auth_mode'),
    (_PROVIDER, ('new', None, 'bad'), 'invalid agent_providers.source'),
    ("UPDATE agent_providers SET source = NULL", (), 'invalid agent_providers.source'),
    (_ACTIVITY, ('new', 'planned', 'end'), 'invalid learning_activities.ended_at'),
    (_ACTIVITY, ('new', 'abandoned', None), 'invalid learning_activities.ended_at'),
    ("UPDATE learning_activities SET status = 'completed'", (), 'invalid learning_activities.ended_at'),
    ("UPDATE learning_activities SET ended_at = 'end'", (), 'invalid learning_activities.ended_at'),
    (f"INSERT OR REPLACE {_RECEIPT}", ('replay_only', 'y' * 64), 'cannot replace committed rows'),
    ("UPDATE fsrs_review_history SET rating = 2", (), 'fsrs_review_history is immutable'),
    ("DELETE FROM fsrs_review_history", (), 'fsrs_review_history is immutable'),
    (f"INSERT OR REPLACE {_REVIEW}", ('review', 2), 'cannot replace committed rows'),
    (f"INSERT OR REPLACE {_REVIEW}", ('different-id', 2), 'cannot replace committed rows'),
    (f"INSERT OR REPLACE {_ARTIFACT}", ('archive@1', 'interactive_html'), 'cannot replace committed rows'),
    (f"INSERT OR REPLACE {_ARTIFACT}", ('card-artifact', 'openui'), 'cannot replace committed rows'),
    ("DELETE FROM artifacts WHERE id = 'card-artifact'", (), 'a committed artifact cannot be deleted'),
    ("UPDATE artifacts SET revision = 2 WHERE id = 'card-artifact'", (), 'archived explainer refresh'),
    ("UPDATE artifacts SET title = 'new' WHERE id = 'explainer'", (), 'archived explainer refresh'),
    ("UPDATE artifacts SET revision = 2 WHERE id = 'explainer'", (), 'archived explainer refresh'),
    (_RUN, ('other-run', 'conversation', 'running'), 'UNIQUE constraint failed'),
    ("UPDATE agent_runs SET state = 'running' WHERE id = 'completed-run'", (), 'UNIQUE constraint failed'),
])
def test_sqlite_refuses_invalid_writes(fresh, sql, params, message) -> None:
    assert fresh.execute('PRAGMA recursive_triggers').fetchone()[0] == 0
    fresh.execute(_RUN, ('completed-run', 'conversation', 'completed'))
    with pytest.raises(sqlite3.IntegrityError, match=message):
        fresh.execute(sql, params)


def test_permitted_writes_keep_their_existing_paths(fresh) -> None:
    fresh.execute(_RUN, ('other-run', 'other', 'awaiting_confirmation'))
    fresh.execute("UPDATE agent_runs SET state = 'completed' WHERE id = 'run'")
    fresh.execute(_RUN, ('successor', 'conversation', 'running'))
    fresh.execute("UPDATE learning_activities SET status = 'completed', ended_at = 'end'")
    fresh.execute(_PROVIDER, ('custom', 'custom', 'user'))
    fresh.execute("""INSERT INTO study_thread_receipts
        SELECT 'replay', thread_id, 'replay_only', request_fingerprint, result_json, created_at
          FROM study_thread_receipts WHERE idempotency_key = 'receipt'""")
    fresh.execute("DELETE FROM study_thread_receipts WHERE idempotency_key = 'replay'")
    assert refresh_explainer(
        fresh, artifact_id='explainer', revision=1, title='updated', document_json='{"v":2}',
        raw='updated', sources_json=None, updated_at='end',
    )
    assert [tuple(row) for row in fresh.execute(
        "SELECT id, revision, raw FROM artifacts WHERE id LIKE 'explainer%' ORDER BY id"
    )] == [('explainer', 2, 'updated'), ('explainer@1', 1, 'raw')]


def test_upgrade_repairs_legacy_states_and_preserves_history(tmp_path, monkeypatch) -> None:
    path = tmp_path / 'index' / 'zhifan.sqlite3'
    steps = migrations.registered()
    with monkeypatch.context() as legacy:
        legacy.setattr(migrations, 'registered', lambda: tuple(step for step in steps if step.version < MIGRATION.version))
        database.init_database(path)
    with closing(database.get_connection(path)) as conn, conn:
        _seed(conn)
        conn.execute("UPDATE documents SET status = 'unrecognized'")
        conn.execute(_DOCUMENT, ('parsed-doc', 'parsed'))
        conn.execute("""INSERT INTO chunks
            (id, document_id, page_start, page_end, content, created_at)
            VALUES ('chunk', 'parsed-doc', 1, 1, 'committed text', 't')""")
        conn.execute("UPDATE learning_units SET status = 'unrecognized'")
        conn.execute("UPDATE agent_providers SET auth_mode = 'unrecognized', source = NULL")
        conn.execute("UPDATE learning_activities SET ended_at = 'extraneous'")
        conn.execute(_ACTIVITY, ('terminal', 'abandoned', None))
        conn.execute(_RUN, ('duplicate', 'conversation', 'running'))
        conn.execute(_RUN, ('singleton', 'other', 'awaiting_confirmation'))
        conn.execute("INSERT INTO run_events VALUES ('run', 1, 'usage', 't', '{}')")
        before = {table: conn.execute(f'SELECT * FROM {table}').fetchall() for table in (
            'study_thread_receipts', 'fsrs_review_history', 'artifacts',
        )}

    database.init_database(path)
    database.init_database(path)

    with closing(database.get_connection(path)) as conn:
        assert conn.execute('PRAGMA foreign_key_check').fetchall() == []
        assert dict(conn.execute('SELECT id, status FROM documents')) == {
            'doc': 'failed', 'parsed-doc': 'ready',
        }
        assert conn.execute('SELECT status FROM learning_units').fetchone()[0] == 'active'
        assert tuple(conn.execute('SELECT auth_mode, source FROM agent_providers').fetchone()) == (None, 'user')
        assert dict(conn.execute('SELECT id, ended_at FROM learning_activities')) == {
            'activity': None, 'terminal': 'last-update',
        }
        assert [tuple(row) for row in conn.execute(
            'SELECT id, state, last_seq FROM agent_runs ORDER BY id'
        )] == [('duplicate', 'interrupted', 1), ('run', 'interrupted', 2),
               ('singleton', 'awaiting_confirmation', 0)]
        assert [tuple(row) for row in conn.execute("""
            SELECT run_id, seq, type, json_extract(payload_json, '$.state')
              FROM run_events ORDER BY run_id, seq
        """)] == [('duplicate', 1, 'terminal', 'interrupted'), ('run', 1, 'usage', None),
                   ('run', 2, 'terminal', 'interrupted')]
        for table, rows in before.items():
            assert conn.execute(f'SELECT * FROM {table}').fetchall() == rows
        with pytest.raises(sqlite3.IntegrityError, match='UNIQUE constraint failed'):
            conn.execute(_RUN, ('competing', 'other', 'queued'))
        assert conn.execute('SELECT COUNT(*) FROM schema_migrations WHERE version = ?',
                            (MIGRATION.version,)).fetchone()[0] == 1


def test_upgrade_logs_invalid_document_status_before_repair(tmp_path, monkeypatch, caplog) -> None:
    path = tmp_path / 'index' / 'zhifan.sqlite3'
    steps = migrations.registered()
    with monkeypatch.context() as legacy:
        legacy.setattr(migrations, 'registered', lambda: tuple(step for step in steps if step.version < MIGRATION.version))
        database.init_database(path)
    with closing(database.get_connection(path)) as conn, conn:
        conn.execute(_DOCUMENT, ('legacy-doc', 'invalid\nlegacy-status'))
        conn.execute(_DOCUMENT, ('ready-doc', 'ready'))

    database.init_database(path)

    with closing(database.get_connection(path)) as conn:
        assert dict(conn.execute('SELECT id, status FROM documents')) == {
            'legacy-doc': 'failed', 'ready-doc': 'ready',
        }
    assert [record.getMessage() for record in caplog.records if record.name == MIGRATION.apply.__module__] == [
        "0578_state_invariants table=documents id='legacy-doc' column=status old='invalid\\nlegacy-status' new='failed'",
    ]


def test_replaying_after_ledger_loss_keeps_rows_and_guards(tmp_path: Path) -> None:
    path = tmp_path / 'index' / 'zhifan.sqlite3'
    database.init_database(path)
    with closing(database.get_connection(path)) as conn, conn:
        _seed(conn)
        conn.execute('DROP TABLE schema_migrations')

    database.init_database(path)

    with closing(database.get_connection(path)) as conn:
        assert tuple(conn.execute('SELECT id, status FROM documents').fetchone()) == ('doc', 'ready')
        assert tuple(conn.execute('SELECT id, rating FROM fsrs_review_history').fetchone()) == ('review', 1)
        versions = [row[0] for row in conn.execute('SELECT version FROM schema_migrations ORDER BY version')]
        assert versions == list(migrations.baseline_and_steps())
        with pytest.raises(sqlite3.IntegrityError, match='invalid documents.status'):
            conn.execute("UPDATE documents SET status = 'parsed'")
        with pytest.raises(sqlite3.IntegrityError, match='fsrs_review_history is immutable'):
            conn.execute('DELETE FROM fsrs_review_history')
        with pytest.raises(sqlite3.IntegrityError, match='UNIQUE constraint failed'):
            conn.execute(_RUN, ('duplicate', 'conversation', 'running'))
