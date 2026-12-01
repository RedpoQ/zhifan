"""0285: the schema step that unbinds an Objective from material.

Behaviour contract: ``questions.learning_unit_id`` becomes nullable, the binding
guard splits by whether the target Objective version has material bindings, the
material branch keeps its baseline predicate and message, and the rollback
restores the strict guard without deleting or inventing a row.

The guard is a database rule, so these tests drive it through SQL: a sealed
Objective version with no bindings is what the schema must accept after 0285,
independently of which service wrote it.
"""
from __future__ import annotations

import ast
import importlib.util
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app.storage import database, history, migrations
from app.storage.migrations import m0285_objective_unbound_questions as m0285
from tests.test_goal_objective_model import db, objective  # noqa: F401

SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "scripts"
    / "rollback_m0285_objective_unbound_questions.py"
)
BOUND_MESSAGE = "bound question requires a sealed objective and matching v2 snapshot"
UNTOUCHED_TABLES = (
    "objective_learning_unit_bindings",
    "fsrs_cards",
    "weakness_items",
    "review_tasks",
)
QUESTION_TRIGGERS = {
    "immutable_instrument_snapshot",
    "questions_reject_id_replace",
    "questions_objective_binding_insert_guard",
    "questions_objective_binding_immutable",
    "questions_reject_id_update_replace",
    "questions_objective_binding_immutable_delete",
}
QUESTION_INDEXES = {"idx_questions_learning_unit_id", "idx_questions_objective_version_id"}


def sealed_material_free_version(conn, *, version_id="free-version", objective_id="free-objective"):
    """A sealed Objective version with no LearningUnit binding, via SQL only."""
    conn.execute("INSERT INTO objectives(id, created_at) VALUES (?, 't')", (objective_id,))
    conn.execute(
        """INSERT INTO objective_versions(
             id, objective_id, version_no, action_text, content_text, condition_json,
             criterion_json, construct_family, grounding_snapshot_json, created_at
           ) VALUES (?, ?, 1, '回忆', '三个必要条件', '{}', '{}', 'retrieval_access',
                     '{"formatVersion":1,"sources":[]}', 't')""",
        (version_id, objective_id),
    )
    conn.execute("UPDATE objective_versions SET sealed_at = 't' WHERE id = ?", (version_id,))
    return {"id": version_id, "objective_id": objective_id, "construct_family": "retrieval_access"}


def material_free_snapshot(question_id: str, version) -> dict:
    return {
        "formatVersion": 2, "id": f"instrument:{question_id}:v2", "questionId": question_id,
        "learningUnitId": None, "documentId": None, "contentRevisionId": None,
        "objectiveTarget": {
            "objectiveId": version["objective_id"], "objectiveVersionId": version["id"],
            "constructFamily": version["construct_family"],
            "bindingSemantics": "designed_to_observe",
        },
    }


def insert_bound_question(conn, question_id, version, snapshot, *, learning_unit_id=None):
    conn.execute(
        """INSERT INTO questions(id, learning_unit_id, type, interaction_mode, stem, answer,
             instrument_snapshot_json, objective_version_id, created_at)
           VALUES (?, ?, 'retrieval', 'text', '说出三个必要条件', 'a', ?, ?, 't')""",
        (question_id, learning_unit_id, json.dumps(snapshot), version["id"]),
    )


def table_ddl(conn: sqlite3.Connection, name: str) -> str:
    return conn.execute("SELECT sql FROM sqlite_master WHERE name = ?", (name,)).fetchone()[0]


def normalized(sql: str) -> str:
    return " ".join(sql.split())


def stored_form(ddl: str) -> str:
    """sqlite_master keeps the statement but drops IF NOT EXISTS."""
    return normalized(ddl.replace("IF NOT EXISTS ", "", 1))


def baseline_guard_ddl() -> str:
    """The strict guard exactly as ``database.py`` creates it in the 0001 baseline."""
    source = Path(database.__file__).with_name("database.py").read_text(encoding="utf-8")
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        if node.func.attr != "execute":
            continue
        for argument in node.args:
            if (
                isinstance(argument, ast.Constant)
                and isinstance(argument.value, str)
                and argument.value.startswith(
                    "CREATE TRIGGER IF NOT EXISTS questions_objective_binding_insert_guard"
                )
            ):
                return argument.value
    raise AssertionError("database.py no longer creates the strict binding guard")


def rollback_module():
    spec = importlib.util.spec_from_file_location("rollback_m0285", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def build_pre_0285_database(path: Path) -> None:
    """Every registered step except 0285, so baseline DDL can be compared."""
    connection = database.get_connection(path)
    try:
        connection.executescript(database._get_schema_path().read_text(encoding="utf-8"))
        database._migrate_existing_database(connection)
        connection.commit()
        connection.execute("BEGIN IMMEDIATE")
        for migration in migrations.registered():
            if migration.version != m0285.VERSION:
                migration.apply(connection)
        connection.commit()
    finally:
        connection.close()


def test_migration_relaxes_only_questions_and_leaves_the_other_tables_byte_identical(db, tmp_path):
    pre_0285 = tmp_path / "pre0285.sqlite3"
    build_pre_0285_database(pre_0285)
    with closing(database.get_connection(pre_0285)) as before, closing(
        database.get_connection(db)
    ) as after:
        assert "learning_unit_id TEXT NOT NULL" in table_ddl(before, "questions")
        assert "learning_unit_id TEXT NOT NULL" not in table_ddl(after, "questions")
        columns = {row["name"]: row["notnull"] for row in after.execute("PRAGMA table_info(questions)")}
        assert columns["learning_unit_id"] == 0
        for table in UNTOUCHED_TABLES:
            assert table_ddl(after, table) == table_ddl(before, table), table


def test_migration_keeps_question_indexes_triggers_and_child_references(db):
    with closing(database.get_connection(db)) as conn:
        indexes = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='questions' AND sql IS NOT NULL"
            )
        }
        triggers = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")
        }
        assert indexes == QUESTION_INDEXES
        assert QUESTION_TRIGGERS <= triggers
        assert conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE name = ?", (m0285.REBUILD_TABLE,)
        ).fetchone()[0] == 0
        for table in ("answer_attempts", "weakness_items", "review_tasks", "recall_submissions"):
            references = {
                (row["table"], row["from"]) for row in conn.execute(f"PRAGMA foreign_key_list({table})")
            }
            assert ("questions", "question_id") in references, table
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert m0285.VERSION in {row[0] for row in conn.execute("SELECT version FROM schema_migrations")}


def test_material_free_question_is_accepted_and_read_back_without_a_unit(db):
    with closing(database.get_connection(db)) as conn, conn:
        version = sealed_material_free_version(conn)
        insert_bound_question(conn, "free-1", version, material_free_snapshot("free-1", version))
        row = conn.execute("SELECT * FROM questions WHERE id='free-1'").fetchone()
        assert row["learning_unit_id"] is None
        assert json.loads(row["instrument_snapshot_json"])["objectiveTarget"]["objectiveVersionId"] == version["id"]
        assert history.require_current_question(conn, "free-1") is not None


@pytest.mark.parametrize(
    ("field", "value"),
    [("learningUnitId", "d1-u1"), ("documentId", "d1"), ("contentRevisionId", "r1")],
)
def test_material_free_guard_rejects_a_snapshot_that_declares_material_identity(db, field, value):
    with closing(database.get_connection(db)) as conn, conn:
        version = sealed_material_free_version(conn)
        snapshot = material_free_snapshot("free-declared", version)
        snapshot[field] = value
        with pytest.raises(sqlite3.IntegrityError, match="sealed objective"):
            insert_bound_question(conn, "free-declared", version, snapshot)
        conn.rollback()


def test_material_free_guard_rejects_a_non_null_learning_unit_id(db):
    with closing(database.get_connection(db)) as conn, conn:
        version = sealed_material_free_version(conn)
        with pytest.raises(sqlite3.IntegrityError, match="sealed objective"):
            insert_bound_question(
                conn, "free-with-unit", version,
                material_free_snapshot("free-with-unit", version), learning_unit_id="d1-u1",
            )
        conn.rollback()


def test_material_free_guard_rejects_an_unsealed_target(db):
    with closing(database.get_connection(db)) as conn, conn:
        conn.execute("INSERT INTO objectives(id, created_at) VALUES ('free-objective', 't')")
        conn.execute(
            """INSERT INTO objective_versions(
                 id, objective_id, version_no, action_text, content_text, condition_json,
                 criterion_json, construct_family, grounding_snapshot_json, created_at
               ) VALUES ('free-version', 'free-objective', 1, '回忆', '三个必要条件', '{}', '{}',
                         'retrieval_access', '{}', 't')"""
        )
        version = {"id": "free-version", "objective_id": "free-objective",
                   "construct_family": "retrieval_access"}
        with pytest.raises(sqlite3.IntegrityError, match="sealed objective"):
            insert_bound_question(conn, "free-unsealed", version, material_free_snapshot("free-unsealed", version))
        conn.rollback()


def test_material_objective_guard_keeps_the_baseline_error_and_predicate(db):
    version = objective(db)
    assert version["sealed_at"] is not None
    with closing(database.get_connection(db)) as conn, conn:
        bindings = conn.execute(
            "SELECT COUNT(*) FROM objective_learning_unit_bindings WHERE objective_version_id = ?",
            (version["id"],),
        ).fetchone()[0]
        assert bindings == 1, "fixture objective must stay material-bound"
        # A material objective still refuses a material-free question, with the
        # baseline message, and still refuses a mismatched LearningUnit.
        with pytest.raises(sqlite3.IntegrityError, match=BOUND_MESSAGE):
            insert_bound_question(conn, "bound-null", version, material_free_snapshot("bound-null", version))
        conn.rollback()
        mismatch = material_free_snapshot("bound-mismatch", version)
        mismatch.update({"learningUnitId": "d1-u1", "documentId": "d1", "contentRevisionId": "r1"})
        with pytest.raises(sqlite3.IntegrityError, match=BOUND_MESSAGE):
            insert_bound_question(conn, "bound-mismatch", version, mismatch, learning_unit_id="d1-u2")
        conn.rollback()


def test_rollback_restores_the_baseline_guard_keeps_rows_and_stays_readable(db):
    with closing(database.get_connection(db)) as conn, conn:
        version = sealed_material_free_version(conn)
        insert_bound_question(conn, "free-kept", version, material_free_snapshot("free-kept", version))
        before = conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0]

    result = rollback_module().rollback(db)
    assert result["ledgerRowsRemoved"] == 1
    assert result["questionsPreserved"] == before
    assert result["materialFreeQuestionsPreserved"] == 1
    assert result["learningUnitIdNullable"] is True
    assert result["guardRestored"] is True

    with closing(database.get_connection(db)) as conn:
        assert table_ddl(conn, m0285.GUARD) == baseline_guard_ddl().replace("IF NOT EXISTS ", "", 1)
        assert m0285.VERSION not in {row[0] for row in conn.execute("SELECT version FROM schema_migrations")}
        assert {row["name"]: row["notnull"] for row in conn.execute("PRAGMA table_info(questions)")}[
            "learning_unit_id"
        ] == 0
        row = conn.execute("SELECT * FROM questions WHERE id='free-kept'").fetchone()
        assert row is not None and row["learning_unit_id"] is None
        assert history.require_current_question(conn, "free-kept") is not None

    # The build that owns the migration re-applies it, and the row survives again.
    database.init_database(db)
    with closing(database.get_connection(db)) as conn:
        assert m0285.VERSION in {row[0] for row in conn.execute("SELECT version FROM schema_migrations")}
        assert normalized(table_ddl(conn, m0285.GUARD)) == stored_form(m0285.GUARD_DDL)
        assert conn.execute("SELECT COUNT(*) FROM questions WHERE id='free-kept'").fetchone()[0] == 1


def test_rollback_refuses_to_tighten_the_column_and_leaves_the_database_alone(db, capsys):
    module = rollback_module()
    with closing(database.get_connection(db)) as conn:
        before = (table_ddl(conn, m0285.GUARD), conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0])
    # Named explicitly: a refusal list that silently lost an entry would otherwise
    # leave this test looping over nothing and passing.
    for flag in ("--restore-not-null", "--tighten", "--delete-null-unit-rows",
                 "--backfill-learning-unit"):
        assert flag in module.REFUSED_REASONS
        assert module.main(["--db", str(db), flag]) == 3
        message = capsys.readouterr().err
        assert flag in message
        assert "never deletes a row" in message
        assert "stays nullable on purpose" in message
    with closing(database.get_connection(db)) as conn:
        assert (table_ddl(conn, m0285.GUARD), conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0]) == before
        assert m0285.VERSION in {row[0] for row in conn.execute("SELECT version FROM schema_migrations")}


def test_rollback_guard_text_matches_the_frozen_baseline_source():
    module = rollback_module()
    assert module.STRICT_GUARD_DDL == baseline_guard_ddl()
    assert module.STRICT_GUARD_DDL != m0285.GUARD_DDL.strip()
