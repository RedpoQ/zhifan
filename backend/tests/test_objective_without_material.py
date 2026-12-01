"""0285: the Python side stops requiring material for an Objective.

Behaviour contract: ``prepare_objective(sources=())`` is a valid definition, the
captured grounding snapshot says ``sourceMode: "no_material"`` instead of leaving
an empty list to be guessed at, freshness reports ``not_applicable`` for it while
``unknown`` stays reserved for material it cannot judge, and a NULL LearningUnit
never reaches a ``TypeError`` on the instrument or startup path.
"""
from __future__ import annotations

import hashlib
import json
from contextlib import closing

import pytest

from app.services import goal_objective_service as service
from app.storage import database, history
from app.storage.repositories import insert_question
from tests.test_goal_objective_model import candidate, db  # noqa: F401

MATERIAL_TEXT = "资料 d1 中的原始定义 1，需要完整历史保存。"


def no_material_candidate():
    return service.prepare_objective(
        action_text="回忆", content_text="三个必要条件",
        condition={"sourceAccess": "closed"}, criterion={"required": ["三个必要条件"]},
        sources=(),
    )


def material_free_objective(path, *, objective_id=None):
    return service.create_objective_version(
        no_material_candidate(), db_path=path, objective_id=objective_id,
    )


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


def test_an_empty_selection_tuple_is_a_complete_definition(db):
    prepared = no_material_candidate()
    assert prepared.sources == ()
    version = service.create_objective_version(prepared, db_path=db)
    assert version["sealed_at"] is not None
    snapshot = json.loads(version["grounding_snapshot_json"])
    assert snapshot["sourceMode"] == "no_material"
    assert snapshot["sources"] == []
    assert snapshot["limitations"] == [
        "bounded_definition_grounding_only", "no_material_scope",
    ]
    with closing(database.get_connection(db)) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM objective_learning_unit_bindings WHERE objective_version_id = ?",
            (version["id"],),
        ).fetchone()[0] == 0


def test_freshness_separates_not_applicable_from_unknown(db):
    version = material_free_objective(db)
    snapshot = json.loads(version["grounding_snapshot_json"])
    with closing(database.get_connection(db)) as conn:
        assert service.grounding_freshness(conn, snapshot) == {
            "sources": [], "overall": "not_applicable",
        }
        # A pre-0285 snapshot has no discriminator and must keep reading as material.
        assert service.grounding_freshness(conn, {"sources": []})["overall"] == "unknown"
        assert service.grounding_freshness(
            conn, {"sourceMode": "material", "sources": []}
        )["overall"] == "unknown"
        assert service.grounding_freshness(
            conn, {"sources": [{"documentId": "missing", "contentRevisionId": "r1"}]}
        )["overall"] == "unavailable"


def test_material_grounding_snapshot_is_unchanged_byte_for_byte(db):
    version = service.create_objective_version(candidate(), db_path=db)
    with closing(database.get_connection(db)) as conn:
        stored = conn.execute(
            "SELECT grounding_snapshot_json FROM objective_versions WHERE id = ?", (version["id"],)
        ).fetchone()[0]
    expected_source = {
        "documentId": "d1", "contentRevisionId": "r1", "documentTitle": "资料",
        "fileName": "notes.md", "learningUnitId": "d1-u1", "chunkId": "d1-c1",
        "pageStart": 1, "pageEnd": 1, "section": "定义", "text": MATERIAL_TEXT,
        "completeness": "full_selected_chunk", "sourceFingerprint": "a" * 64,
        "textFingerprint": hashlib.sha256(MATERIAL_TEXT.encode("utf-8")).hexdigest(),
        "provenance": {"capture": "current_ready_material", "parser": None},
    }
    expected = {
        "formatVersion": 1, "capturedAt": json.loads(stored)["capturedAt"],
        "limitations": ["bounded_definition_grounding_only", "parser_provenance_unknown"],
        "sources": [expected_source],
    }
    # The material path must not grow the discriminator: its absence is what makes a
    # pre-0285 snapshot and a new one indistinguishable to every reader.
    assert stored == json.dumps(expected, ensure_ascii=False, allow_nan=False)


def test_material_free_bound_question_gets_a_snapshot_without_material_identity(db):
    version = material_free_objective(db)
    with closing(database.get_connection(db)) as conn, conn:
        conn.execute(
            """INSERT INTO questions(id, learning_unit_id, type, interaction_mode, stem, answer,
                 instrument_snapshot_json, objective_version_id, created_at)
               VALUES ('free-1', NULL, 'retrieval', 'text', '说出三个必要条件', 'a', ?, ?, 't')""",
            (json.dumps(material_free_snapshot("free-1", version)), version["id"]),
        )
        row = conn.execute("SELECT * FROM questions WHERE id='free-1'").fetchone()
        snapshot = history.ensure_instrument_snapshot(conn, row)
        assert snapshot["objectiveTarget"]["objectiveVersionId"] == version["id"]
        assert (snapshot["documentId"], snapshot["learningUnitId"], snapshot["contentRevisionId"]) == (
            None, None, None,
        )


def test_instrument_snapshot_names_no_material_identity_for_a_null_unit_question(db):
    with closing(database.get_connection(db)) as conn, conn:
        insert_question(
            conn, id="free-generic", learning_unit_id=None, type="concept_recall",
            stem="请回忆三个必要条件。", answer="三个必要条件。", explanation="",
            source_refs_json="[]", difficulty=None, created_at="t",
        )
        row = conn.execute("SELECT * FROM questions WHERE id='free-generic'").fetchone()
        assert row["learning_unit_id"] is None
        snapshot = history.ensure_instrument_snapshot(conn, row)
        assert (snapshot["documentId"], snapshot["learningUnitId"], snapshot["contentRevisionId"]) == (
            None, None, None,
        )
        assert "no_material_scope" in snapshot["limitations"]
        assert "learningUnitContext" not in snapshot
        assert snapshot["context"] == []
        forged = dict(snapshot, documentId="d1")
        with pytest.raises(ValueError, match="material identity"):
            history._validate_instrument_snapshot(conn, row, forged)


def test_null_unit_question_without_a_snapshot_starts_and_is_not_backfilled(tmp_path):
    path = tmp_path / "data" / "index" / "history.sqlite3"
    database.init_database(path)
    with closing(database.get_connection(path)) as conn, conn:
        conn.execute(
            """INSERT INTO questions(id, learning_unit_id, type, stem, answer, created_at)
               VALUES ('legacy-free', NULL, 'concept_recall', '问题', '答案', 't')"""
        )
        conn.execute(
            """INSERT INTO answer_attempts(id, question_id, user_answer, result, created_at)
               VALUES ('legacy-free-attempt', 'legacy-free', '答案', 'correct', 't')"""
        )
    for _ in range(2):
        database.init_database(path)
    with closing(database.get_connection(path)) as conn:
        row = conn.execute("SELECT * FROM questions WHERE id='legacy-free'").fetchone()
        assert row is not None
        # No fabricated snapshot, and no fabricated observation context either.
        assert row["instrument_snapshot_json"] is None
        assert conn.execute(
            "SELECT observation_context_json FROM answer_attempts WHERE id='legacy-free-attempt'"
        ).fetchone()[0] is None
        assert history.require_current_question(conn, "legacy-free") is not None
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
