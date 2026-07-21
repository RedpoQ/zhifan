import sqlite3
from pathlib import Path

import pytest

from app.storage import (
    ensure_storage_dirs,
    get_connection,
    init_database,
)


def test_ensure_storage_dirs_creates_expected_directories(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"

    created_root = ensure_storage_dirs(data_dir)

    assert created_root == data_dir
    assert (data_dir / "documents").is_dir()
    assert (data_dir / "index").is_dir()
    assert (data_dir / "wrong_questions").is_dir()


def test_init_database_creates_database_and_required_tables(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"

    created_db_path = init_database(db_path)

    assert created_db_path == db_path
    assert db_path.is_file()

    with get_connection(db_path) as connection:
        tables = {
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table', 'virtual table');"
            )
        }

    assert "documents" in tables
    assert "pages" in tables
    assert "chunks" in tables
    assert "chunks_fts" in tables
    assert "wrong_questions" in tables
    assert "review_tasks" in tables


def test_init_database_creates_required_indexes(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    init_database(db_path)

    with get_connection(db_path) as connection:
        indexes = {
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index';"
            )
        }

    assert "idx_pages_document_id" in indexes
    assert "idx_chunks_document_id" in indexes
    assert "idx_wrong_questions_document_id" in indexes
    assert "idx_review_tasks_document_id" in indexes
    assert "idx_review_tasks_status" in indexes


def test_init_database_upgrades_existing_database_and_is_repeatable(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    init_database(db_path)

    with get_connection(db_path) as connection:
        connection.execute("DROP TABLE review_tasks;")
        connection.commit()

    init_database(db_path)
    init_database(db_path)

    with get_connection(db_path) as connection:
        table = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'review_tasks';"
        ).fetchone()
        indexes = {
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index';"
            )
        }

    assert table is not None
    assert "idx_review_tasks_document_id" in indexes
    assert "idx_review_tasks_status" in indexes


def test_review_task_weakness_uniqueness_constraint(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    init_database(db_path)

    with get_connection(db_path) as connection:
        connection.execute(
            "INSERT INTO documents VALUES (?, ?, ?, ?, ?, ?, ?, ?);",
            ("doc", "资料", "a.pdf", "/a.pdf", 1, "ready", "t", "t"),
        )
        connection.execute(
            """
            INSERT INTO learning_units
              (id, document_id, title, status, created_at, updated_at)
            VALUES ('lu', 'doc', '单元', 'active', 't', 't');
            """
        )
        connection.execute(
            """
            INSERT INTO questions
              (id, learning_unit_id, type, stem, answer, created_at)
            VALUES ('q', 'lu', 'concept_recall', '问题', '答案', 't');
            """
        )
        connection.execute(
            """
            INSERT INTO answer_attempts
              (id, question_id, user_answer, result, created_at)
            VALUES ('attempt', 'q', '错误', 'wrong', 't');
            """
        )
        connection.execute(
            """
            INSERT INTO weakness_items
              (id, document_id, learning_unit_id, question_id, attempt_id, created_at, updated_at)
            VALUES ('weakness', 'doc', 'lu', 'q', 'attempt', 't', 't');
            """
        )
        connection.execute(
            """
            INSERT INTO review_tasks
              (id, weakness_item_id, document_id, learning_unit_id, question_id,
               source_attempt_id, action_type, status, created_at)
            VALUES ('rt-1', 'weakness', 'doc', 'lu', 'q', 'attempt',
                    'review_learning_unit', 'pending', 't');
            """
        )

        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """
                INSERT INTO review_tasks
                  (id, weakness_item_id, document_id, learning_unit_id, question_id,
                   source_attempt_id, action_type, status, created_at)
                VALUES ('rt-2', 'weakness', 'doc', 'lu', 'q', 'attempt',
                        'review_learning_unit', 'pending', 't');
                """
            )


def test_get_connection_returns_queryable_connection(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    init_database(db_path)

    with get_connection(db_path) as connection:
        row = connection.execute("SELECT 1 AS value;").fetchone()
        foreign_keys_enabled = connection.execute("PRAGMA foreign_keys;").fetchone()

    assert row is not None
    assert row["value"] == 1
    assert foreign_keys_enabled is not None
    assert foreign_keys_enabled[0] == 1


def test_chunks_fts_supports_insert_and_query(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    init_database(db_path)

    with get_connection(db_path) as connection:
        connection.execute(
            "INSERT INTO chunks_fts (chunk_id, document_id, content) VALUES (?, ?, ?);",
            ("chunk-001", "doc-001", "loss function measures model output error"),
        )
        connection.commit()
        row = connection.execute(
            "SELECT chunk_id, document_id FROM chunks_fts WHERE chunks_fts MATCH ?;",
            ("loss",),
        ).fetchone()

    assert row is not None
    assert row["chunk_id"] == "chunk-001"
    assert row["document_id"] == "doc-001"
