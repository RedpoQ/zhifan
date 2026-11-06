from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from . import migrations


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


def infer_data_dir_from_db_path(db_path: Path) -> Path:
    """The data root that owns ``db_path`` (``<root>/index/zhifan.sqlite3``).

    Public because backup/restore has to copy the sibling file resources from the
    same root; it is a path rule, not a second source of truth for the layout.
    """
    if db_path.parent.name == "index":
        return db_path.parent.parent
    return db_path.parent


def _get_schema_path() -> Path:
    return Path(__file__).resolve().with_name("schema.sql")


#: How long a connection waits for a competing writer before failing. Passed as
#: ``sqlite3.connect``'s ``timeout`` argument, in the two factories below and
#: nowhere else: repositories must not re-issue it (§3.10 of
#: `docs/architecture/DESKTOP_V1_CONTRACTS.md`). It is deliberately not a PRAGMA:
#: the read path is guarded by a test that authorises only
#: SELECT/READ/FUNCTION/TRANSACTION, so a statement there is refused outright.
BUSY_TIMEOUT_SECONDS = 5.0


def get_connection(db_path: Path | None = None) -> sqlite3.Connection:
    target_path = Path(db_path) if db_path is not None else get_default_database_path()
    connection = sqlite3.connect(target_path, timeout=BUSY_TIMEOUT_SECONDS)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON;")
    return connection


def get_readonly_connection(db_path: Path | str | None = None) -> sqlite3.Connection:
    """Open read-only: reads must never create or migrate the database.

    A missing file is an error (``sqlite3.OperationalError``) instead of an
    implicitly created empty database. The busy timeout is a property of the
    connection, so it arrives through the ``timeout`` argument and this function
    issues no statement at all: a ``mode=ro`` connection must not even try the
    PRAGMAs a writable connection is allowed, and the read path is checked by an
    authorizer that denies everything except reads.
    """
    target_path = Path(db_path) if db_path is not None else get_default_database_path()
    connection = sqlite3.connect(
        target_path.resolve().as_uri() + "?mode=ro",
        uri=True,
        timeout=BUSY_TIMEOUT_SECONDS,
    )
    connection.row_factory = sqlite3.Row
    return connection


@contextmanager
def connection(db_path: Path | str | None = None) -> Iterator[sqlite3.Connection]:
    """Yield a writable connection that commits, rolls back, and always closes.

    ``with conn:`` keeps sqlite3's own commit-on-success / rollback-on-error
    behaviour that callers already rely on; this wrapper only adds the
    ``close()`` that ``with get_connection(...)`` never performed. Wrapping
    ``get_connection`` in ``contextlib.closing`` instead would silently drop
    those commit/rollback semantics.

    ``get_connection`` is looked up on the module at call time so tests that
    monkeypatch ``app.storage.database.get_connection`` keep working.
    """
    conn = get_connection(Path(db_path) if db_path is not None else None)
    try:
        with conn:
            yield conn
    finally:
        conn.close()


@contextmanager
def readonly_connection(
    db_path: Path | str | None = None,
) -> Iterator[sqlite3.Connection]:
    """Yield a read-only connection and always close it on the way out."""
    conn = get_readonly_connection(db_path)
    try:
        yield conn
    finally:
        conn.close()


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


def _upgrade_optional_review_weakness(connection: sqlite3.Connection) -> None:
    """Manual recall reviews must not manufacture a WeaknessItem."""
    columns = connection.execute("PRAGMA table_info(review_tasks)").fetchall()
    if not any(row['name'] == 'weakness_item_id' and row['notnull'] for row in columns):
        return
    connection.commit()
    connection.execute("PRAGMA foreign_keys = OFF")
    try:
        connection.execute("BEGIN IMMEDIATE")
        sql = connection.execute("SELECT sql FROM sqlite_master WHERE name = 'review_tasks'").fetchone()[0]
        sql = 'CREATE TABLE review_tasks_optional (' + sql.partition('(')[2]
        sql = sql.replace('weakness_item_id TEXT NOT NULL UNIQUE', 'weakness_item_id TEXT UNIQUE', 1)
        connection.execute(sql)
        connection.execute("INSERT INTO review_tasks_optional SELECT * FROM review_tasks")
        connection.execute("DROP TABLE review_tasks")
        connection.execute("ALTER TABLE review_tasks_optional RENAME TO review_tasks")
        connection.execute("CREATE INDEX idx_review_tasks_document_id ON review_tasks(document_id)")
        connection.execute("CREATE INDEX idx_review_tasks_status ON review_tasks(status)")
        if connection.execute("PRAGMA foreign_key_check").fetchall():
            raise ValueError("review migration broke foreign keys")
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.execute("PRAGMA foreign_keys = ON")


def _migrate_existing_database(connection: sqlite3.Connection) -> None:
    _upgrade_review_tasks_for_validation(connection)
    _upgrade_optional_review_weakness(connection)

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
    _add_column_if_missing(
        connection,
        table_name="questions",
        column_name="objective_version_id",
        column_sql="objective_version_id TEXT REFERENCES objective_versions(id) ON DELETE RESTRICT ON UPDATE RESTRICT",
    )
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
    from .history import ensure_instrument_snapshot, observation_context
    for question in connection.execute("SELECT * FROM questions WHERE instrument_snapshot_json IS NULL").fetchall():
        ensure_instrument_snapshot(connection, question)
    for attempt in connection.execute("SELECT * FROM answer_attempts WHERE observation_context_json IS NULL").fetchall():
        question = connection.execute("SELECT * FROM questions WHERE id = ?", (attempt["question_id"],)).fetchone()
        snapshot = ensure_instrument_snapshot(connection, question)
        connection.execute("UPDATE answer_attempts SET observation_context_json = ? WHERE id = ?",
                           (json.dumps(observation_context(snapshot, legacy=True)), attempt["id"]))
    connection.execute("CREATE INDEX IF NOT EXISTS idx_learning_units_revision ON learning_units(document_id, content_revision_id)")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_questions_objective_version_id ON questions(objective_version_id)")
    connection.execute("""CREATE TRIGGER IF NOT EXISTS immutable_instrument_snapshot
        BEFORE UPDATE OF instrument_snapshot_json ON questions
        WHEN OLD.instrument_snapshot_json IS NOT NULL AND NEW.instrument_snapshot_json IS NOT OLD.instrument_snapshot_json
        BEGIN SELECT RAISE(ABORT, 'instrument snapshot is immutable'); END""")
    connection.execute("""CREATE TRIGGER IF NOT EXISTS questions_reject_id_replace
        BEFORE INSERT ON questions
        WHEN EXISTS (SELECT 1 FROM questions WHERE id = NEW.id)
        BEGIN SELECT RAISE(ABORT, 'question id already exists'); END""")
    connection.execute("""CREATE TRIGGER IF NOT EXISTS questions_objective_binding_insert_guard
        BEFORE INSERT ON questions
        WHEN NEW.objective_version_id IS NOT NULL AND NOT EXISTS (
          SELECT 1
          FROM objective_versions ov
          JOIN objective_learning_unit_bindings b
            ON b.objective_version_id = ov.id
          JOIN learning_units lu ON lu.id = b.learning_unit_id
          JOIN documents d ON d.id = lu.document_id
          WHERE ov.id = NEW.objective_version_id
            AND ov.sealed_at IS NOT NULL
            AND b.learning_unit_id = NEW.learning_unit_id
            AND b.document_id = lu.document_id
            AND b.content_revision_id = lu.content_revision_id
            AND lu.content_revision_id = d.current_content_revision_id
            AND json_valid(NEW.instrument_snapshot_json)
            AND json_extract(NEW.instrument_snapshot_json, '$.formatVersion') = 2
            AND json_extract(NEW.instrument_snapshot_json, '$.id') = 'instrument:' || NEW.id || ':v2'
            AND json_extract(NEW.instrument_snapshot_json, '$.questionId') = NEW.id
            AND json_extract(NEW.instrument_snapshot_json, '$.learningUnitId') = NEW.learning_unit_id
            AND json_extract(NEW.instrument_snapshot_json, '$.documentId') = b.document_id
            AND json_extract(NEW.instrument_snapshot_json, '$.contentRevisionId') = b.content_revision_id
            AND json_type(NEW.instrument_snapshot_json, '$.objectiveTarget') = 'object'
            AND (SELECT COUNT(*) FROM json_each(NEW.instrument_snapshot_json, '$.objectiveTarget')) = 4
            AND json_extract(NEW.instrument_snapshot_json, '$.objectiveTarget.objectiveId') = ov.objective_id
            AND json_extract(NEW.instrument_snapshot_json, '$.objectiveTarget.objectiveVersionId') = ov.id
            AND json_extract(NEW.instrument_snapshot_json, '$.objectiveTarget.constructFamily') = ov.construct_family
            AND json_extract(NEW.instrument_snapshot_json, '$.objectiveTarget.bindingSemantics') = 'designed_to_observe'
        )
        BEGIN SELECT RAISE(ABORT, 'bound question requires a sealed objective and matching v2 snapshot'); END""")
    connection.execute("""CREATE TRIGGER IF NOT EXISTS questions_objective_binding_immutable
        BEFORE UPDATE ON questions
        WHEN OLD.objective_version_id IS NOT NEW.objective_version_id
          OR (OLD.objective_version_id IS NOT NULL AND (
            OLD.id IS NOT NEW.id
            OR OLD.learning_unit_id IS NOT NEW.learning_unit_id
            OR OLD.type IS NOT NEW.type
            OR OLD.interaction_mode IS NOT NEW.interaction_mode
            OR OLD.stem IS NOT NEW.stem
            OR OLD.answer IS NOT NEW.answer
            OR OLD.explanation IS NOT NEW.explanation
            OR OLD.options_json IS NOT NEW.options_json
            OR OLD.correct_answers_json IS NOT NEW.correct_answers_json
            OR OLD.distractors_json IS NOT NEW.distractors_json
            OR OLD.evaluation_json IS NOT NEW.evaluation_json
            OR OLD.source_refs_json IS NOT NEW.source_refs_json
            OR OLD.difficulty IS NOT NEW.difficulty
            OR OLD.instrument_snapshot_json IS NOT NEW.instrument_snapshot_json
            OR OLD.created_at IS NOT NEW.created_at
          ))
        BEGIN SELECT RAISE(ABORT, 'objective-bound question is immutable'); END""")
    connection.execute("""CREATE TRIGGER IF NOT EXISTS questions_reject_id_update_replace
        BEFORE UPDATE OF id ON questions
        WHEN OLD.id IS NOT NEW.id AND EXISTS (SELECT 1 FROM questions WHERE id = NEW.id)
        BEGIN SELECT RAISE(ABORT, 'question id already exists'); END""")
    connection.execute("""CREATE TRIGGER IF NOT EXISTS questions_objective_binding_immutable_delete
        BEFORE DELETE ON questions
        WHEN OLD.objective_version_id IS NOT NULL
        BEGIN SELECT RAISE(ABORT, 'objective-bound question is immutable'); END""")


def _now_utc() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _stamp_baseline_if_unversioned(connection: sqlite3.Connection) -> None:
    """Record ``0001_baseline`` once, without replaying the historical patches.

    By the time this runs, ``schema.sql`` and ``_migrate_existing_database`` have
    already brought *any* database - brand new or legacy - to the baseline
    structure. An empty ledger therefore means "everything up to the baseline is
    in place", which is exactly what the baseline row records. Historical
    patches stay where they are and are never replayed from the ledger.
    """
    connection.execute("BEGIN IMMEDIATE")
    try:
        count = int(connection.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0])
        if count == 0:
            connection.execute(
                "INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                (migrations.BASELINE_VERSION, _now_utc()),
            )
        connection.commit()
    except BaseException:
        connection.rollback()
        raise


def _applied_versions(connection: sqlite3.Connection) -> set[str]:
    rows = connection.execute("SELECT version FROM schema_migrations").fetchall()
    return {str(row[0]) for row in rows}


def _expected_checksums(schema_source: bytes) -> dict[str, str]:
    """version -> checksum this build expects every ledger row to carry.

    Registered steps own their own module source. The baseline has no module: it
    is the frozen `schema.sql` plus the historical idempotent patches, so its
    checksum is the sha256 of the `schema.sql` bytes this start actually ran.
    Hashing that file means appending DDL to it is a breaking change, which is
    the point: post-baseline DDL belongs in a migration step.
    """
    expected = {migration.version: migration.checksum for migration in migrations.registered()}
    expected[migrations.BASELINE_VERSION] = migrations.checksum_of(schema_source)
    return expected


def _ensure_ledger_checksum_column(connection: sqlite3.Connection) -> None:
    """Databases stamped before checksums existed gain the column on first start.

    The check-then-ALTER runs inside ``BEGIN IMMEDIATE`` so two processes opening
    the same file for the first time serialise here: the loser re-reads the schema
    after the winner committed instead of failing on a duplicate column.
    """
    connection.execute("BEGIN IMMEDIATE")
    try:
        _add_column_if_missing(
            connection,
            table_name="schema_migrations",
            column_name="checksum",
            column_sql="checksum TEXT",
        )
        connection.commit()
    except BaseException:
        connection.rollback()
        raise


def _backfill_ledger_checksums(
    connection: sqlite3.Connection, expected: dict[str, str]
) -> int:
    """Fill ``checksum`` for rows that predate it. The only automatic write.

    It is not a repair: a row is filled only while it is NULL, with the checksum
    of the code that is on disk right now, and only when that version is still
    registered. A version this build does not know is left NULL for
    `_verify_ledger` to reject. Nothing is ever rewritten after the first fill,
    so a later start on an up-to-date database performs no write at all.

    Known limit: a row whose checksum was replaced with NULL by hand is
    indistinguishable from a pre-checksum row and gets backfilled.
    """
    connection.execute("BEGIN IMMEDIATE")
    try:
        filled = 0
        rows = connection.execute(
            "SELECT version FROM schema_migrations WHERE checksum IS NULL ORDER BY version"
        ).fetchall()
        for row in rows:
            version = str(row["version"])
            current = expected.get(version)
            if current is None:
                continue
            filled += connection.execute(
                "UPDATE schema_migrations SET checksum = ? WHERE version = ? AND checksum IS NULL",
                (current, version),
            ).rowcount
        connection.commit()
        return filled
    except BaseException:
        connection.rollback()
        raise


def _verify_ledger(connection: sqlite3.Connection, expected: dict[str, str]) -> None:
    """Refuse to migrate a database that was written by different code (§3.9).

    Nothing is repaired here: a mismatch means the ledger and the code disagree,
    and guessing which side is wrong is how a database silently loses migrations.
    """
    mismatches: list[migrations.LedgerMismatch] = []
    rows = connection.execute(
        "SELECT version, checksum FROM schema_migrations ORDER BY version"
    ).fetchall()
    for row in rows:
        version = str(row["version"])
        recorded = row["checksum"]
        recorded_text = None if recorded is None else str(recorded)
        current = expected.get(version)
        if current is None:
            mismatches.append(
                migrations.LedgerMismatch(
                    version=version,
                    recorded=recorded_text,
                    current=None,
                    detail="applied version is not in this build's registry",
                )
            )
        elif recorded_text is not None and recorded_text != current:
            mismatches.append(
                migrations.LedgerMismatch(
                    version=version,
                    recorded=recorded_text,
                    current=current,
                    detail="source changed after the step was applied",
                )
            )
    if mismatches:
        raise migrations.LedgerDrift(mismatches)


def _run_migration_step(
    connection: sqlite3.Connection, migration: migrations.Migration
) -> None:
    """Apply one step inside its own ``BEGIN IMMEDIATE`` and record it.

    The step must not commit (``executescript`` does) - a step that ends the
    transaction is treated as a failure rather than silently losing atomicity.
    ``PRAGMA foreign_key_check`` runs before the ledger row is written, so a
    step that breaks references is rolled back and never recorded as applied.
    """
    connection.execute("BEGIN IMMEDIATE")
    try:
        migration.apply(connection)
        if not connection.in_transaction:
            raise migrations.MigrationFailed(
                migration.version, "step ended its transaction; do not commit inside a step"
            )
        violations = connection.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            tables = ", ".join(sorted({str(row[0]) for row in violations}))
            raise migrations.MigrationFailed(
                migration.version, f"foreign_key_check reported violations in: {tables}"
            )
        connection.execute(
            "INSERT INTO schema_migrations(version, applied_at, checksum) VALUES (?, ?, ?)",
            (migration.version, _now_utc(), migration.checksum),
        )
        connection.commit()
    except migrations.MigrationFailed:
        connection.rollback()
        raise
    except Exception as exc:  # noqa: BLE001 - re-raised as a migration failure
        connection.rollback()
        raise migrations.MigrationFailed(
            migration.version, f"{type(exc).__name__}: {exc}", cause=exc
        ) from exc


def _apply_schema_migrations(
    connection: sqlite3.Connection, schema_source: bytes | None = None
) -> None:
    """Stamp the baseline, check the ledger, then apply every missing step.

    Order matters: the ledger is verified *before* any step runs, so a database
    that was written by different code is refused instead of migrated halfway.
    """
    if connection.in_transaction:
        raise RuntimeError("schema migrations require a connection without a pending transaction")
    if schema_source is None:
        schema_source = _get_schema_path().read_bytes()
    expected = _expected_checksums(schema_source)
    _ensure_ledger_checksum_column(connection)
    _stamp_baseline_if_unversioned(connection)
    _backfill_ledger_checksums(connection, expected)
    _verify_ledger(connection, expected)
    applied = _applied_versions(connection)
    for migration in migrations.registered():
        if migration.version in applied:
            continue
        _run_migration_step(connection, migration)


def init_database(db_path: Path | None = None) -> Path:
    target_path = Path(db_path) if db_path is not None else get_default_database_path()
    ensure_storage_dirs(infer_data_dir_from_db_path(target_path))
    target_path.parent.mkdir(parents=True, exist_ok=True)

    schema_source = _get_schema_path().read_bytes()
    connection = get_connection(target_path)
    try:
        connection.executescript(schema_source.decode("utf-8"))
        # 0001_baseline: the historical idempotent patches stay exactly as they
        # are; the ledger is stamped after them and never replays them.
        _migrate_existing_database(connection)
        connection.commit()
        _apply_schema_migrations(connection, schema_source)
    finally:
        connection.close()

    return target_path
