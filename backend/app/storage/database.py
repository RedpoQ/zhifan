from __future__ import annotations

import json
import sqlite3
import uuid
from pathlib import Path


def get_default_data_dir() -> Path:
    return Path(__file__).resolve().parents[3] / "data"


def get_default_database_path() -> Path:
    return get_default_data_dir() / "index" / "zhifan.sqlite3"


def ensure_storage_dirs(data_dir: Path | None = None) -> Path:
    storage_root = Path(data_dir) if data_dir is not None else get_default_data_dir()
    storage_root.mkdir(parents=True, exist_ok=True)
    (storage_root / "documents").mkdir(parents=True, exist_ok=True)
    (storage_root / "index").mkdir(parents=True, exist_ok=True)
    (storage_root / "wrong_questions").mkdir(parents=True, exist_ok=True)
    return storage_root


def _infer_data_dir_from_db_path(db_path: Path) -> Path:
    if db_path.parent.name == "index":
        return db_path.parent.parent
    return db_path.parent


def _get_schema_path() -> Path:
    return Path(__file__).resolve().with_name("schema.sql")


def get_connection(db_path: Path | None = None) -> sqlite3.Connection:
    target_path = Path(db_path) if db_path is not None else get_default_database_path()
    connection = sqlite3.connect(target_path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON;")
    return connection


def _column_names(connection: sqlite3.Connection, table_name: str) -> set[str]:
    return {
        row["name"]
        for row in connection.execute(f"PRAGMA table_info({table_name});").fetchall()
    }


def _add_column_if_missing(
    connection: sqlite3.Connection,
    *,
    table_name: str,
    column_name: str,
    column_sql: str,
) -> None:
    if column_name not in _column_names(connection, table_name):
        connection.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_sql};")


def _upgrade_review_tasks_for_validation(connection: sqlite3.Connection) -> None:
    row = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'review_tasks';"
    ).fetchone()
    if row is None or "'validated'" in str(row["sql"] or ""):
        return

    # SQLite cannot extend an existing CHECK constraint with ALTER TABLE. The
    # E1 table is rebuilt in place while preserving every existing task and its
    # awaiting_validation status. The new history table is empty on this first
    # E2 migration because it did not exist in E1.
    connection.commit()
    connection.execute("PRAGMA foreign_keys = OFF;")
    try:
        connection.executescript(
            """
            BEGIN IMMEDIATE;
            DROP TABLE IF EXISTS review_validation_attempts;
            ALTER TABLE review_tasks RENAME TO review_tasks_e1;

            CREATE TABLE review_tasks (
              id TEXT PRIMARY KEY,
              weakness_item_id TEXT NOT NULL UNIQUE,
              document_id TEXT NOT NULL,
              learning_unit_id TEXT NOT NULL,
              question_id TEXT NOT NULL,
              source_attempt_id TEXT NOT NULL,
              action_type TEXT NOT NULL CHECK(action_type = 'review_learning_unit'),
              status TEXT NOT NULL DEFAULT 'pending'
                CHECK(status IN ('pending', 'in_progress', 'awaiting_validation', 'validated')),
              created_at TEXT NOT NULL,
              started_at TEXT,
              action_completed_at TEXT,
              validation_attempt_id TEXT,
              validation_count INTEGER NOT NULL DEFAULT 0 CHECK(validation_count >= 0),
              validation_result TEXT
                CHECK(validation_result IS NULL OR validation_result IN ('correct', 'partial', 'wrong', 'unknown')),
              validated_at TEXT,
              FOREIGN KEY(weakness_item_id) REFERENCES weakness_items(id),
              FOREIGN KEY(document_id) REFERENCES documents(id),
              FOREIGN KEY(learning_unit_id) REFERENCES learning_units(id),
              FOREIGN KEY(question_id) REFERENCES questions(id),
              FOREIGN KEY(source_attempt_id) REFERENCES answer_attempts(id),
              FOREIGN KEY(validation_attempt_id) REFERENCES answer_attempts(id)
            );

            INSERT INTO review_tasks (
              id, weakness_item_id, document_id, learning_unit_id, question_id,
              source_attempt_id, action_type, status, created_at, started_at,
              action_completed_at, validation_attempt_id, validation_count,
              validation_result, validated_at
            )
            SELECT
              id, weakness_item_id, document_id, learning_unit_id, question_id,
              source_attempt_id, action_type, status, created_at, started_at,
              action_completed_at, NULL, 0, NULL, NULL
            FROM review_tasks_e1;

            DROP TABLE review_tasks_e1;
            CREATE INDEX idx_review_tasks_document_id ON review_tasks(document_id);
            CREATE INDEX idx_review_tasks_status ON review_tasks(status);

            CREATE TABLE review_validation_attempts (
              answer_attempt_id TEXT PRIMARY KEY,
              review_task_id TEXT NOT NULL,
              idempotency_key TEXT NOT NULL,
              request_fingerprint TEXT NOT NULL,
              result TEXT NOT NULL CHECK(result IN ('correct', 'partial', 'wrong', 'unknown')),
              created_at TEXT NOT NULL,
              FOREIGN KEY(answer_attempt_id) REFERENCES answer_attempts(id),
              FOREIGN KEY(review_task_id) REFERENCES review_tasks(id),
              UNIQUE(review_task_id, idempotency_key)
            );
            CREATE INDEX idx_review_validation_attempts_task_id
              ON review_validation_attempts(review_task_id);
            COMMIT;
            """
        )
    except Exception:
        if connection.in_transaction:
            connection.rollback()
        raise
    finally:
        connection.execute("PRAGMA foreign_keys = ON;")


def _migrate_existing_database(connection: sqlite3.Connection) -> None:
    _upgrade_review_tasks_for_validation(connection)

    for column_name, column_sql in [
        ("interaction_mode", "interaction_mode TEXT NOT NULL DEFAULT 'text'"),
        ("options_json", "options_json TEXT NOT NULL DEFAULT '[]'"),
        ("correct_answers_json", "correct_answers_json TEXT NOT NULL DEFAULT '[]'"),
        ("distractors_json", "distractors_json TEXT NOT NULL DEFAULT '[]'"),
        ("evaluation_json", "evaluation_json TEXT NOT NULL DEFAULT '{}'")
    ]:
        _add_column_if_missing(
            connection,
            table_name="questions",
            column_name=column_name,
            column_sql=column_sql,
        )

    for column_name, column_sql in [
        ("interaction_mode", "interaction_mode TEXT NOT NULL DEFAULT 'text'"),
        ("answer_payload_json", "answer_payload_json TEXT NOT NULL DEFAULT '{}'") ,
        ("evaluation_json", "evaluation_json TEXT NOT NULL DEFAULT '{}'")
    ]:
        _add_column_if_missing(
            connection,
            table_name="answer_attempts",
            column_name=column_name,
            column_sql=column_sql,
        )

    if not connection.in_transaction:
        connection.execute("BEGIN IMMEDIATE;")
    for table, column in [
        ("documents", "current_content_revision_id"),
        ("learning_units", "content_revision_id"),
        ("questions", "instrument_snapshot_json"),
        ("answer_attempts", "observation_context_json"),
    ]:
        _add_column_if_missing(connection, table_name=table, column_name=column,
                               column_sql=f"{column} TEXT")
    # Create the Slice 1A composite parent key after legacy revision columns
    # exist, but before any parent-row updates can invoke the new foreign key.
    connection.execute("""CREATE UNIQUE INDEX IF NOT EXISTS uq_learning_units_grounding
        ON learning_units(id, document_id, content_revision_id)""")
    # One-time baseline identity describes the upgrade boundary, not first import.
    for doc in connection.execute("SELECT id FROM documents WHERE current_content_revision_id IS NULL").fetchall():
        connection.execute("UPDATE documents SET current_content_revision_id = ? WHERE id = ?",
                           (f"baseline_{uuid.uuid4().hex}", doc["id"]))
    connection.execute("""UPDATE learning_units SET content_revision_id = (
        SELECT current_content_revision_id FROM documents WHERE documents.id = learning_units.document_id
    ) WHERE content_revision_id IS NULL""")
    from .history import ensure_instrument_snapshot, observation_context, upgrade_observation_context
    for question in connection.execute("SELECT * FROM questions WHERE instrument_snapshot_json IS NULL").fetchall():
        ensure_instrument_snapshot(connection, question)
    for attempt in connection.execute("SELECT * FROM answer_attempts WHERE observation_context_json IS NULL").fetchall():
        question = connection.execute("SELECT * FROM questions WHERE id = ?", (attempt["question_id"],)).fetchone()
        snapshot = ensure_instrument_snapshot(connection, question)
        connection.execute("UPDATE answer_attempts SET observation_context_json = ? WHERE id = ?",
                           (json.dumps(observation_context(snapshot, legacy=True)), attempt["id"]))
    for attempt in connection.execute("SELECT id, observation_context_json FROM answer_attempts").fetchall():
        context = json.loads(attempt["observation_context_json"])
        upgraded = upgrade_observation_context(context)
        if upgraded != context:
            connection.execute("UPDATE answer_attempts SET observation_context_json = ? WHERE id = ?",
                               (json.dumps(upgraded, ensure_ascii=False), attempt["id"]))
    connection.execute("CREATE INDEX IF NOT EXISTS idx_learning_units_revision ON learning_units(document_id, content_revision_id)")
    connection.execute("""CREATE TRIGGER IF NOT EXISTS immutable_instrument_snapshot
        BEFORE UPDATE OF instrument_snapshot_json ON questions
        WHEN OLD.instrument_snapshot_json IS NOT NULL AND NEW.instrument_snapshot_json IS NOT OLD.instrument_snapshot_json
        BEGIN SELECT RAISE(ABORT, 'instrument snapshot is immutable'); END""")


def init_database(db_path: Path | None = None) -> Path:
    target_path = Path(db_path) if db_path is not None else get_default_database_path()
    ensure_storage_dirs(_infer_data_dir_from_db_path(target_path))
    target_path.parent.mkdir(parents=True, exist_ok=True)

    schema_sql = _get_schema_path().read_text(encoding="utf-8")
    connection = get_connection(target_path)
    try:
        connection.executescript(schema_sql)
        _migrate_existing_database(connection)
        connection.commit()
    finally:
        connection.close()

    return target_path
