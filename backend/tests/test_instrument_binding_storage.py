"""Persistence invariants for Objective-bound Instruments."""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing

import pytest

from app.services import instrument_objective_service, question_service
from app.storage import database
from app.storage.repositories import insert_question
from tests.test_goal_objective_model import db, objective


def test_question_binding_column_has_restrictive_objective_version_foreign_key(db):
    with closing(database.get_connection(db)) as conn:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(questions)")}
        assert "objective_version_id" in columns
        foreign_keys = [row for row in conn.execute("PRAGMA foreign_key_list(questions)")
                        if row["from"] == "objective_version_id"]
        assert len(foreign_keys) == 1
        assert foreign_keys[0]["table"] == "objective_versions"
        assert foreign_keys[0]["on_delete"] == "RESTRICT"
        assert foreign_keys[0]["on_update"] == "RESTRICT"


def test_new_generic_question_is_v2_with_explicit_null_target(db):
    with closing(database.get_connection(db)) as conn, conn:
        insert_question(
            conn, id="generic-v2", learning_unit_id="d1-u1", type="concept_recall",
            stem="请回忆资料中的完整定义。", answer="资料中的完整定义。",
            explanation="", source_refs_json="[]", difficulty=None, created_at="t",
        )
        row = conn.execute("SELECT * FROM questions WHERE id='generic-v2'").fetchone()
        snapshot = json.loads(row["instrument_snapshot_json"])
        assert row["objective_version_id"] is None
        assert snapshot["formatVersion"] == 2
        assert snapshot["id"] == "instrument:generic-v2:v2"
        assert snapshot["objectiveTarget"] is None


@pytest.mark.parametrize(("column", "replacement"), [
    ("id", "renamed"), ("learning_unit_id", "d1-u2"),
    ("type", "judgment"), ("interaction_mode", "voice"),
    ("stem", "changed"), ("answer", "changed"), ("explanation", "changed"),
    ("options_json", '[{"text":"changed"}]'), ("correct_answers_json", "[]"),
    ("distractors_json", '["changed"]'), ("evaluation_json", "{}"),
    ("source_refs_json", "[]"), ("difficulty", "L9"),
    ("instrument_snapshot_json", "{}"), ("created_at", "later"),
])
def test_bound_question_rejects_every_frozen_field_mutation(db, column, replacement):
    from app.services.instrument_objective_service import generate_questions_for_objective

    version = objective(db)
    generated = generate_questions_for_objective(version["id"], "d1-u1", db_path=db)[0]
    question_service.save_questions([generated], db_path=db)
    with closing(database.get_connection(db)) as conn, conn:
        row = conn.execute("SELECT * FROM questions WHERE id=?", (generated.id,)).fetchone()
        assert json.loads(row["instrument_snapshot_json"])["formatVersion"] == 2
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(f"UPDATE questions SET {column}=? WHERE id=?", (replacement, generated.id))
        conn.rollback()
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE questions SET objective_version_id=NULL WHERE id=?", (generated.id,))
        conn.rollback()
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("DELETE FROM questions WHERE id=?", (generated.id,))
        conn.rollback()
        with pytest.raises(sqlite3.IntegrityError, match="already exists"):
            conn.execute(
                "INSERT OR REPLACE INTO questions(id, learning_unit_id, type, stem, answer, created_at) "
                "VALUES (?, 'd1-u1', 'concept_recall', 'replacement', 'answer', 't')",
                (generated.id,),
            )


@pytest.mark.parametrize("with_snapshot", [False, True])
def test_unbound_question_cannot_be_bound_after_insert(db, with_snapshot):
    version = objective(db)
    with closing(database.get_connection(db)) as conn, conn:
        if with_snapshot:
            insert_question(
                conn, id="generic-to-bound", learning_unit_id="d1-u1", type="concept_recall",
                stem="请回忆资料中的完整定义。", answer="资料中的完整定义。",
                explanation="", source_refs_json="[]", difficulty=None, created_at="t",
            )
        else:
            conn.execute(
                "INSERT INTO questions(id, learning_unit_id, type, stem, answer, created_at) "
                "VALUES ('generic-to-bound', 'd1-u1', 'concept_recall', '问题', '答案', 't')",
            )
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            conn.execute("UPDATE questions SET objective_version_id=? WHERE id='generic-to-bound'", (version["id"],))


def test_bound_objective_version_cannot_change_to_another_or_missing_target(db):
    from app.services.instrument_objective_service import generate_questions_for_objective

    first = objective(db)
    second = objective(db, objective_id=first["objective_id"])
    question = generate_questions_for_objective(first["id"], "d1-u1", db_path=db)[0]
    question_service.save_questions([question], db_path=db)
    with closing(database.get_connection(db)) as conn, conn:
        for target in (second["id"], "missing-objective-version"):
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute("UPDATE questions SET objective_version_id=? WHERE id=?", (target, question.id))
            conn.rollback()


def test_generic_replace_collision_and_update_replace_to_bound_are_rejected(db):
    version = objective(db)
    from app.services.instrument_objective_service import generate_questions_for_objective
    bound = generate_questions_for_objective(version["id"], "d1-u1", db_path=db)[0]
    question_service.save_questions([bound], db_path=db)
    with closing(database.get_connection(db)) as conn, conn:
        insert_question(
            conn, id="replace-source", learning_unit_id="d1-u1", type="concept_recall",
            stem="请回忆资料中的完整定义。", answer="资料中的完整定义。",
            explanation="", source_refs_json="[]", difficulty=None, created_at="t",
        )
        with pytest.raises(sqlite3.IntegrityError, match="already exists"):
            conn.execute(
                "INSERT OR REPLACE INTO questions(id, learning_unit_id, type, stem, answer, created_at) "
                "VALUES ('replace-source', 'd1-u1', 'concept_recall', 'new', 'answer', 't')",
            )
        with pytest.raises(sqlite3.IntegrityError, match="already exists"):
            conn.execute("UPDATE OR REPLACE questions SET id=? WHERE id='replace-source'", (bound.id,))


def test_reader_accepts_legacy_v1_and_rejects_inconsistent_v2_target(db):
    from app.storage.history import ensure_instrument_snapshot

    with closing(database.get_connection(db)) as conn, conn:
        conn.execute(
            """INSERT INTO questions(id, learning_unit_id, type, stem, answer, created_at,
                 instrument_snapshot_json) VALUES ('legacy-v1', 'd1-u1', 'concept_recall',
                 '问题', '答案', 't', ?)""",
            ('{ "id": "instrument:legacy-v1:v1", "formatVersion": 1, "context": [] }',),
        )
        assert ensure_instrument_snapshot(conn, conn.execute(
            "SELECT * FROM questions WHERE id='legacy-v1'",
        ).fetchone())["formatVersion"] == 1
        insert_question(
            conn, id="bad-v2", learning_unit_id="d1-u1", type="concept_recall",
            stem="请回忆资料中的完整定义。", answer="资料中的完整定义。",
            explanation="", source_refs_json="[]", difficulty=None, created_at="t",
        )
        conn.execute("DROP TRIGGER immutable_instrument_snapshot")
        snapshot = json.loads(conn.execute(
            "SELECT instrument_snapshot_json FROM questions WHERE id='bad-v2'",
        ).fetchone()[0])
        snapshot["objectiveTarget"] = {"objectiveVersionId": "forged"}
        conn.execute("UPDATE questions SET instrument_snapshot_json=? WHERE id='bad-v2'",
                     (json.dumps(snapshot),))
        with pytest.raises(ValueError, match="objective target"):
            ensure_instrument_snapshot(conn, conn.execute(
                "SELECT * FROM questions WHERE id='bad-v2'",
            ).fetchone())


def test_raw_bound_insert_requires_matching_v2_snapshot(db):
    version = objective(db)
    question = instrument_objective_service.generate_questions_for_objective(
        version["id"], "d1-u1", db_path=db,
    )[0]
    values = question_service._serialized_question_values(question)
    with closing(database.get_connection(db)) as conn, conn:
        with pytest.raises(sqlite3.IntegrityError, match="sealed objective"):
            conn.execute(
                """INSERT INTO questions(
                     id, learning_unit_id, type, interaction_mode, stem, answer, explanation,
                     options_json, correct_answers_json, distractors_json, evaluation_json,
                     source_refs_json, difficulty, instrument_snapshot_json,
                     objective_version_id, created_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '{}', ?, 't')""",
                (question.id, values["learning_unit_id"], values["type"], values["interaction_mode"],
                 values["stem"], values["answer"], values["explanation"], values["options_json"],
                 values["correct_answers_json"], values["distractors_json"], values["evaluation_json"],
                 values["source_refs_json"], values["difficulty"], version["id"]),
            )


def test_raw_bound_insert_rejects_mismatched_or_unsealed_snapshot_target(db):
    from app.services.instrument_objective_service import generate_questions_for_objective

    sealed = objective(db)
    bound = generate_questions_for_objective(sealed["id"], "d1-u1", db_path=db)[0]
    question_service.save_questions([bound], db_path=db)
    with closing(database.get_connection(db)) as conn, conn:
        source = dict(conn.execute("SELECT * FROM questions WHERE id=?", (bound.id,)).fetchone())
        snapshot = json.loads(source["instrument_snapshot_json"])
        snapshot["id"] = "instrument:raw-mismatch:v2"
        snapshot["questionId"] = "raw-mismatch"
        snapshot["objectiveTarget"]["objectiveVersionId"] = "another-version"
        with pytest.raises(sqlite3.IntegrityError, match="sealed objective"):
            conn.execute(
                """INSERT INTO questions(
                     id, learning_unit_id, type, interaction_mode, stem, answer, explanation,
                     options_json, correct_answers_json, distractors_json, evaluation_json,
                     source_refs_json, difficulty, instrument_snapshot_json,
                     objective_version_id, created_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                ("raw-mismatch", source["learning_unit_id"], source["type"], source["interaction_mode"],
                 source["stem"], source["answer"], source["explanation"], source["options_json"],
                 source["correct_answers_json"], source["distractors_json"], source["evaluation_json"],
                 source["source_refs_json"], source["difficulty"], json.dumps(snapshot), sealed["id"], "t"),
            )
        conn.rollback()

        conn.execute("INSERT INTO objectives(id, created_at) VALUES ('unsealed-objective', 't')")
        conn.execute(
            """INSERT INTO objective_versions(
                 id, objective_id, version_no, action_text, content_text, condition_json,
                 criterion_json, construct_family, grounding_snapshot_json, created_at
               ) VALUES ('unsealed-version', 'unsealed-objective', 1, '回忆', '定义', '{}', '{}',
                         'retrieval_access', '{}', 't')""",
        )
        conn.execute(
            """INSERT INTO objective_learning_unit_bindings(
                 objective_version_id, learning_unit_id, document_id, content_revision_id
               ) VALUES ('unsealed-version', 'd1-u1', 'd1', 'r1')""",
        )
        snapshot = json.loads(source["instrument_snapshot_json"])
        snapshot["id"] = "instrument:raw-unsealed:v2"
        snapshot["questionId"] = "raw-unsealed"
        snapshot["objectiveTarget"] = {
            "objectiveId": "unsealed-objective", "objectiveVersionId": "unsealed-version",
            "constructFamily": "retrieval_access", "bindingSemantics": "designed_to_observe",
        }
        with pytest.raises(sqlite3.IntegrityError, match="sealed objective"):
            conn.execute(
                """INSERT INTO questions(
                     id, learning_unit_id, type, interaction_mode, stem, answer, explanation,
                     options_json, correct_answers_json, distractors_json, evaluation_json,
                     source_refs_json, difficulty, instrument_snapshot_json,
                     objective_version_id, created_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                ("raw-unsealed", source["learning_unit_id"], source["type"], source["interaction_mode"],
                 source["stem"], source["answer"], source["explanation"], source["options_json"],
                 source["correct_answers_json"], source["distractors_json"], source["evaluation_json"],
                 source["source_refs_json"], source["difficulty"], json.dumps(snapshot),
                 "unsealed-version", "t"),
            )


def test_additive_binding_migration_is_idempotent_and_preserves_snapshot_bytes(tmp_path):
    path = tmp_path / "legacy.sqlite3"
    schema = database._get_schema_path().read_text(encoding="utf-8")
    schema = schema.replace(
        "  objective_version_id TEXT REFERENCES objective_versions(id) ON DELETE RESTRICT ON UPDATE RESTRICT,\n",
        "",
    )
    with sqlite3.connect(path) as conn:
        conn.executescript(schema)
        conn.execute("""INSERT INTO documents(id, title, file_name, file_path, status,
                     created_at, updated_at, current_content_revision_id)
                   VALUES ('d1', '资料', 'notes.md', 'notes.md', 'ready', 't', 't', 'r1')""")
        conn.execute("""INSERT INTO learning_units(id, document_id, title, content_revision_id, created_at, updated_at)
                   VALUES ('d1-u1', 'd1', '单元', 'r1', 't', 't')""")
        snapshot_bytes = '{ "id": "instrument:pre-binding:v1", "formatVersion": 1, "context": [] }'
        context_v1_bytes = '{"formatVersion":1,"observationKind":"answer_submission"}'
        context_v2_bytes = '{"formatVersion":2,"observationKind":"performance"}'
        conn.execute("""INSERT INTO questions(id, learning_unit_id, type, stem, answer, created_at,
                     instrument_snapshot_json) VALUES ('pre-binding', 'd1-u1', 'concept_recall',
                     '问题', '答案', 't', ?)""", (snapshot_bytes,))
        for attempt_id, context_bytes in (("old-v1", context_v1_bytes), ("old-v2", context_v2_bytes)):
            conn.execute("""INSERT INTO answer_attempts(id, question_id, user_answer, result, created_at,
                         observation_context_json) VALUES (?, 'pre-binding', '答案', 'correct', 't', ?)""",
                         (attempt_id, context_bytes))
    for _ in range(2):
        database.init_database(path)
        with closing(database.get_connection(path)) as conn:
            row = conn.execute("SELECT objective_version_id, instrument_snapshot_json FROM questions WHERE id='pre-binding'").fetchone()
            assert row["objective_version_id"] is None
            assert row["instrument_snapshot_json"] == snapshot_bytes
            contexts = {row["id"]: row["observation_context_json"] for row in conn.execute(
                "SELECT id, observation_context_json FROM answer_attempts ORDER BY id",
            )}
            assert contexts == {"old-v1": context_v1_bytes, "old-v2": context_v2_bytes}
            assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
