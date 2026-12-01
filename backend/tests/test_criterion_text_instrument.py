"""#286 P1: a material-free Objective gets one executable, frozen criterion.

Behaviour contract: an Objective that froze ``sourceMode: "no_material"`` compiles
a ``criterion_text_v1`` Instrument whose whole target is the frozen
``retrieval_text_set_v1`` text. The chain 目标 → 仪器 → 作答 → 解释 → 证据 then
produces ordinary Evidence, the v3 snapshot names no material identity at all,
and every v2 snapshot keeps its exact bytes.
"""
from __future__ import annotations

import hashlib
import json
from contextlib import closing

import pytest

from app.services import goal_objective_service as objectives
from app.services import instrument_objective_service as instruments, question_service
from app.services.answer_service import submit_answer, submit_answer_in_connection
from app.services.evidence_aggregation_service import read_claim_profile
from app.services.evidence_interpretation_service import read_evidence_ledger
from app.services.retrieval_contract import (
    APP_CONDITION, MAX_CRITERION_TEXT_CHARS, evaluate_text, retrieval_task,
)
from app.storage import database, history
from tests.test_evidence_interpretation import criterion, typed_objective
from tests.test_goal_objective_model import db  # noqa: F401 - shared fixture

FROZEN_TEXT = "三个必要条件：定义域、对应法则、值域。"


def frozen_criterion(text=FROZEN_TEXT, *aliases):
    return criterion(text, *aliases)


def material_free_objective(path, *, criterion_value=None, objective_id=None, content_text="函数定义的三个必要条件"):
    prepared = objectives.prepare_objective(
        action_text="回忆并写出", content_text=content_text,
        condition=APP_CONDITION, criterion=criterion_value or frozen_criterion(), sources=(),
    )
    return objectives.create_objective_version(prepared, db_path=path, objective_id=objective_id)


def material_free_question(path, ov=None):
    ov = ov or material_free_objective(path)
    generated = instruments.generate_questions_for_objective(ov["id"], None, db_path=path)[0]
    question_service.save_questions([generated], db_path=path)
    return ov, generated


def snapshot_of(path, question_id):
    with closing(database.get_connection(path)) as conn:
        return json.loads(conn.execute(
            "SELECT instrument_snapshot_json FROM questions WHERE id = ?", (question_id,)
        ).fetchone()[0])


def answer(path, question_id, text, *, sync_weakness=True):
    with closing(database.get_connection(path)) as conn, conn:
        return submit_answer_in_connection(conn, question_id, text, sync_weakness=sync_weakness)


def test_material_free_chain_reaches_supporting_evidence(db):
    ov = material_free_objective(db)
    task = retrieval_task(dict(ov))
    assert task["taskScope"] == "frozen_criterion_text"
    assert task["materialScope"] == []
    assert task["criterion"]["requiredElements"][0]["acceptedTexts"] == [FROZEN_TEXT]

    ov, generated = material_free_question(db, ov)
    assert generated.learning_unit_id is None
    assert generated.source_refs == []
    assert generated.answer == FROZEN_TEXT

    assert answer(db, generated.id, FROZEN_TEXT).result == "correct"
    ledger = read_evidence_ledger(db_path=db, objective_version_id=ov["id"])
    assert len(ledger) == 1
    assert ledger[0]["mappingStatus"] == "exact_bound_v3"
    assert ledger[0]["adapterStatus"] == "retrieval_text_set_v1"
    assert ledger[0]["conditionStatus"] == "matched"
    assert ledger[0]["criterionResult"] == "satisfied"
    assert ledger[0]["contribution"] == "supporting"
    assert ledger[0]["claimScope"]["taskScope"] == "frozen_criterion_text"

    profile = read_claim_profile(db_path=db, objective_version_id=ov["id"])
    assert profile["supported"] is True and profile["contested"] is False
    assert profile["requiredDimensions"] == ["criterion_text_contract"]
    assert profile["unobservedDimensions"] == []
    assert profile["coverageStatus"] == "observed"
    assert profile["relevantUnobserved"] is False
    assert profile["coverageReasonCodes"] == []
    assert "criterion_text_contract_observation_only" in profile["limitations"]


def counts(path):
    with closing(database.get_connection(path)) as conn:
        return {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("answer_attempts", "weakness_items", "questions",
                          "fsrs_cards", "release_review_attempts")
        }


def test_wrong_answer_is_counter_evidence_and_never_claims_material(db):
    """The ordinary learner path: default parameters, no internal switch."""
    ov, generated = material_free_question(db)
    before = counts(db)
    result = submit_answer(generated.id, "完全不同的答案", db_path=db)
    assert result is not None and result.result == "wrong"
    # A material-free Instrument owns no unit-scoped WeaknessItem: the Attempt and
    # its Evidence are the whole evidence record. Since #289 it does own a review
    # card, and that card names the exact Objective version rather than inventing
    # a LearningUnit the Objective never named.
    assert result.weakness_item_id is None and result.weakness_evidence is None
    after = counts(db)
    assert after["answer_attempts"] == before["answer_attempts"] + 1
    assert after["weakness_items"] == before["weakness_items"] == 0
    assert after["fsrs_cards"] == before["fsrs_cards"] + 1
    assert after["release_review_attempts"] == before["release_review_attempts"] == 0
    with closing(database.get_connection(db)) as conn:
        card = conn.execute("SELECT * FROM fsrs_cards").fetchone()
        assert (card["objective_version_id"], card["learning_unit_id"]) == (ov["id"], None)
    record = read_evidence_ledger(db_path=db, objective_version_id=ov["id"])[0]
    assert record["criterionResult"] == "not_met"
    assert record["contribution"] == "counter"


def test_wrong_answer_with_weakness_sync_disabled_is_the_same_evidence(db):
    """The Evidence path never depends on whether a weakness row was written."""
    ov, generated = material_free_question(db)
    assert answer(db, generated.id, "完全不同的答案", sync_weakness=False).result == "wrong"
    assert counts(db)["weakness_items"] == 0
    assert read_evidence_ledger(db_path=db, objective_version_id=ov["id"])[0][
        "contribution"] == "counter"


def test_hint_on_a_material_free_instrument_writes_no_unit_scoped_weakness(db):
    ov, generated = material_free_question(db)
    with closing(database.get_connection(db)) as conn, conn:
        result = submit_answer_in_connection(conn, generated.id, FROZEN_TEXT, hint_used=True)
    assert result.result == "correct"
    assert result.weakness_item_id is None and result.weakness_evidence is None
    assert counts(db)["weakness_items"] == 0
    record = read_evidence_ledger(db_path=db, objective_version_id=ov["id"])[0]
    assert record["conditionStatus"] == "mismatched"
    assert record["contribution"] == "unjudgeable"


def test_a_unit_scoped_question_still_writes_its_failed_criterion_weakness(db):
    """Control: the guard above must not disable the ordinary weakness write."""
    ov = typed_objective(db)
    generated = instruments.generate_questions_for_objective(ov["id"], "d1-u1", db_path=db)[0]
    question_service.save_questions([generated], db_path=db)
    result = answer(db, generated.id, "完全不同的答案")
    assert result.result == "wrong"
    assert result.weakness_item_id is not None
    assert result.weakness_evidence == "failed_criterion"
    assert counts(db)["weakness_items"] == 1


def test_v3_snapshot_names_no_material_identity(db):
    _, generated = material_free_question(db)
    snapshot = snapshot_of(db, generated.id)
    assert snapshot["formatVersion"] == 3
    assert snapshot["id"] == f"instrument:{generated.id}:v3"
    assert snapshot["instrumentFamily"] == "criterion_text_v1"
    assert (snapshot["learningUnitId"], snapshot["documentId"], snapshot["contentRevisionId"]) == (
        None, None, None,
    )
    assert snapshot["context"] == [] and snapshot["sourceRefs"] == []
    assert snapshot["contextFingerprint"] == hashlib.sha256(b"[]").hexdigest()
    assert "learningUnitContext" not in snapshot
    assert "no_material_scope" in snapshot["limitations"]


@pytest.mark.parametrize("forgery", ["documentId", "learningUnitId", "contentRevisionId", "instrumentFamily"])
def test_v3_snapshot_rejects_any_material_or_foreign_family_claim(db, forgery):
    _, generated = material_free_question(db)
    with closing(database.get_connection(db)) as conn:
        row = conn.execute("SELECT * FROM questions WHERE id = ?", (generated.id,)).fetchone()
        forged = snapshot_of(db, generated.id)
        forged[forgery] = "criterion_text_v2" if forgery == "instrumentFamily" else "d1"
        with pytest.raises(ValueError):
            history._validate_instrument_snapshot(conn, row, forged)


def test_v2_snapshot_key_set_is_unchanged(db):
    """Regression: a material Instrument must not grow the v3 family marker."""
    ov = typed_objective(db)
    generated = instruments.generate_questions_for_objective(ov["id"], "d1-u1", db_path=db)[0]
    question_service.save_questions([generated], db_path=db)
    snapshot = snapshot_of(db, generated.id)
    assert snapshot["formatVersion"] == 2
    assert snapshot["id"] == f"instrument:{generated.id}:v2"
    assert "instrumentFamily" not in snapshot
    assert set(snapshot) == {
        "formatVersion", "id", "capturedAt", "legacyReconstruction", "questionId", "documentId",
        "learningUnitId", "contentRevisionId", "delivery", "declaredInteractionMode", "type",
        "answer", "standardTextAnswer", "correctAnswers", "declaredOptions", "explanation",
        "evaluationCriterion", "sourceRefs", "context", "sourceFingerprint",
        "contextFingerprint", "generation", "completeness", "limitations", "objectiveTarget",
    }


def test_material_free_objective_without_a_frozen_criterion_is_refused(db):
    legacy = material_free_objective(db, criterion_value={"required": ["三个必要条件"]})
    with pytest.raises(ValueError, match="no executable criterion"):
        instruments.generate_questions_for_objective(legacy["id"], None, db_path=db)
    with closing(database.get_connection(db)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0] == 0
    assert read_evidence_ledger(db_path=db, objective_version_id=legacy["id"]) == []
    profile = read_claim_profile(db_path=db, objective_version_id=legacy["id"])
    assert profile["coverageStatus"] == "unknown"
    assert profile["coverageReasonCodes"] == ["no_executable_instrument"]
    assert profile["requiredDimensions"] is None and profile["relevantUnobserved"] is None


def test_material_free_generation_never_takes_a_learning_unit(db):
    ov = material_free_objective(db)
    with pytest.raises(ValueError, match="no LearningUnit scope"):
        instruments.generate_questions_for_objective(ov["id"], "d1-u1", db_path=db)


def test_material_free_question_cannot_declare_material(db):
    ov = material_free_objective(db)
    generated = instruments.generate_questions_for_objective(ov["id"], None, db_path=db)[0]
    generated.source_refs = [{"chunkId": "d1-c1", "page": 1, "excerpt": "资料"}]
    with pytest.raises(ValueError, match="alignment"):
        question_service.save_questions([generated], db_path=db)
    generated.source_refs = []
    generated.evaluation["expectedEvidenceChunkIds"] = ["d1-c1"]
    with pytest.raises(ValueError, match="alignment"):
        question_service.save_questions([generated], db_path=db)
    with closing(database.get_connection(db)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0] == 0


def test_prompt_never_exposes_the_frozen_criterion(db):
    exposed = material_free_objective(db, content_text=FROZEN_TEXT)
    with pytest.raises(ValueError, match="exposes"):
        retrieval_task(dict(exposed))


def test_unsupported_condition_stays_unobserved(db):
    prepared = objectives.prepare_objective(
        action_text="回忆并写出", content_text="函数定义的三个必要条件",
        condition={"sourceAccess": "closed"}, criterion=frozen_criterion(), sources=(),
    )
    ov = objectives.create_objective_version(prepared, db_path=db)
    profile = read_claim_profile(db_path=db, objective_version_id=ov["id"])
    assert profile["coverageStatus"] == "unknown"
    assert profile["coverageReasonCodes"] == ["condition_contract_unsupported"]
    assert profile["requiredDimensions"] is None


def test_criterion_text_bound_is_the_objective_grounding_bound():
    assert MAX_CRITERION_TEXT_CHARS == objectives.MAX_GROUNDING_TEXT_CHARS


def test_criterion_text_stays_exact_equality():
    value = frozen_criterion()
    assert evaluate_text(FROZEN_TEXT, value) == "satisfied"
    assert evaluate_text(" " + FROZEN_TEXT + "\r\n", value) == "satisfied"
    assert evaluate_text(FROZEN_TEXT[:-1], value) == "not_met"
    assert evaluate_text("定义域、对应法则、值域", value) == "not_met"
