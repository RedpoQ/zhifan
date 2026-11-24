"""AGENT-EVIDENCE-01: the frozen whole-text retrieval Instrument is judged.

Why this file exists: the Answer owner's text judge accepted only a binary
``judgment`` Question, so an objective-bound ``concept_recall`` Instrument with a
frozen ``retrieval_text_set_v1`` criterion was stored as ``unknown`` no matter
what the learner submitted. The Evidence interpreter then excluded both the exact
and the wrong answer (``observation_unknown``), so the Policy could never leave
``retrieval_probe``. These tests pin the fixed contract and, just as importantly,
pin what did *not* change: open questions are still not judged, and the verdict
comes from whole-text equality, never from a phrase match ratio.
"""
from __future__ import annotations

import json
from contextlib import closing

import pytest

from app.services import action_session_service as sessions
from app.services.answer_service import _judge_persisted_text_answer, submit_answer_in_connection
from app.services.evidence_interpretation_service import read_evidence_ledger
from app.services.learning_loop_projection_service import read_learning_loop_projection
from app.storage import database
from app.storage.goal_objective_repository import version_set_transaction
from tests.test_decision_trace import prepare
from tests.test_goal_objective_model import db  # noqa: F401 - fixture
from tests.test_deterministic_policy import make_basis  # noqa: F401 - fixture


def _session(path, gv, prepared):
    return sessions.start_action_session(
        db_path=path, goal_version_id=gv["id"], runtime_context=prepare_context(prepared),
        expected_basis_fingerprint=prepared["fingerprint"])


def prepare_context(prepared):
    return prepared["basis"]["runtimeContext"]


def _question(path, session):
    with closing(database.get_readonly_connection(path)) as conn:
        return conn.execute(
            "SELECT * FROM questions WHERE id = ?", (session["question"]["questionId"],)
        ).fetchone()


def _ledger(path, objective_version_id):
    records = read_evidence_ledger(db_path=path, objective_version_id=objective_version_id)
    assert len(records) == 1, records
    return records[0]


def _projection(path, gv):
    return read_learning_loop_projection(db_path=path, goal_version_id=gv["id"])


def test_exact_answer_is_correct_and_becomes_supporting_evidence(db, make_basis):
    gv, (ov,), prepared = make_basis("unobserved")
    session = _session(db, gv, prepared)
    exact = _question(db, session)["answer"]

    result = sessions.submit_retrieval_answer(
        db_path=db, decision_trace_id=session["decisionTraceId"], user_answer=exact)

    assert result["answerResult"].result == "correct"
    item = _ledger(db, ov["id"])
    assert item["observationStatus"] == "performance"
    assert item["conditionStatus"] == "matched"
    assert item["criterionResult"] == "satisfied"
    assert item["contribution"] == "supporting"
    # The frozen criterion is recorded as the criterion, not as similarity.
    assert item["claimScope"]["criterionType"] == "retrieval_text_set_v1"
    assert _projection(db, gv)["state"] == "no_active_action"


def test_wrong_answer_is_counter_evidence_and_never_claims_semantic_error(db, make_basis):
    gv, (ov,), prepared = make_basis("unobserved")
    session = _session(db, gv, prepared)

    result = sessions.submit_retrieval_answer(
        db_path=db, decision_trace_id=session["decisionTraceId"], user_answer="无关答案")

    assert result["answerResult"].result == "wrong"
    # The wording must not turn a text mismatch into a claim about understanding.
    assert "语义" in result["answerResult"].error_reason
    item = _ledger(db, ov["id"])
    assert item["conditionStatus"] == "matched"
    assert item["criterionResult"] == "not_met"
    assert item["contribution"] == "counter"
    assert item["reasonCodes"] == ["retrieval_response_not_met"]
    assert _projection(db, gv)["action"]["kind"] == "review_grounded_material"


def test_phrase_match_ratio_is_not_used_for_the_frozen_instrument(db, make_basis):
    """A long accepted text would match 50% of its phrases under ``_judge_answer``.

    If that scorer were reachable here, a leading-fragment answer would come out
    ``correct``. The frozen criterion is whole-text equality, so it must not.
    """
    gv, (ov,), prepared = make_basis("unobserved")
    session = _session(db, gv, prepared)
    exact = _question(db, session)["answer"]
    fragment = exact[: max(1, len(exact) // 2)]

    result = sessions.submit_retrieval_answer(
        db_path=db, decision_trace_id=session["decisionTraceId"], user_answer=fragment)

    assert result["answerResult"].result == "wrong"
    assert _ledger(db, ov["id"])["contribution"] == "counter"


def test_hint_assisted_success_is_neither_supporting_nor_counter(db, make_basis):
    """A hinted success did not happen under the frozen condition."""
    gv, (ov,), prepared = make_basis("unobserved")
    session = _session(db, gv, prepared)
    question = _question(db, session)

    with closing(database.get_connection(db)) as conn, version_set_transaction(conn):
        result = submit_answer_in_connection(
            conn, question["id"], question["answer"], hint_used=True,
            provenance="retrieval_hint_probe")

    # The Attempt reports what the criterion produced; independence is a separate fact.
    assert result.result == "correct"
    item = _ledger(db, ov["id"])
    assert item["conditionStatus"] == "mismatched"
    assert item["contribution"] == "unjudgeable"
    assert "condition_mismatch" in item["reasonCodes"]
    # The probe stays unresolved, so the Policy does not treat it as support.
    assert _projection(db, gv)["action"]["kind"] == "retrieval_probe"


def test_skip_is_not_performance_evidence(db, make_basis):
    gv, (ov,), prepared = make_basis("unobserved")
    session = _session(db, gv, prepared)

    with closing(database.get_connection(db)) as conn, version_set_transaction(conn):
        submit_answer_in_connection(
            conn, session["question"]["questionId"], "", action="skip", provenance="skip_probe")

    item = _ledger(db, ov["id"])
    assert item["observationStatus"] == "skip"
    assert item["contribution"] == "excluded"
    assert item["reasonCodes"] == ["non_performance_skip"]


def _row(**overrides):
    row = {
        "id": "q-test", "type": "concept_recall", "interaction_mode": "text",
        "objective_version_id": None, "stem": "请回忆完整目标文本。", "answer": "192.168.1.0/26",
        "options_json": "[]", "correct_answers_json": "[]", "evaluation_json": "{}",
        "explanation": "", "source_refs_json": "[]", "instrument_snapshot_json": None,
        "learning_unit_id": "u-1", "document_id": "d-1", "difficulty_level": "L1",
    }
    row.update(overrides)
    return row


@pytest.mark.parametrize("changes", [
    {"objective_version_id": None},          # not bound to an Objective
    {"type": "short_answer"},                # not the retrieval instrument
    {"evaluation_json": json.dumps({})},     # no frozen retrieval task
    {"evaluation_json": json.dumps({"retrievalTask": {"prompt": "别的问题", "criterion": {}}})},
    {"evaluation_json": json.dumps({"retrievalTask": {"prompt": "请回忆完整目标文本。",
                                                      "criterion": {"type": "other"}}})},
    {"answer": "不同的标准文本"},              # accepted text disagrees with the row
])
def test_text_that_matches_but_has_no_frozen_criterion_stays_unknown(changes):
    """Every near-miss shape must keep the old "not judged" outcome."""
    accepted = _row()["answer"]
    result = _judge_persisted_text_answer(
        user_answer=accepted, answer_payload={}, question_row=_row(**changes))

    assert result.result == "unknown"
    assert result.missing_points == []
    assert result.error_reason == ""


def test_valid_frozen_row_is_judged_through_the_same_function():
    """Positive control for the guard above: the criteria are not accidentally off."""
    criterion = {
        "type": "retrieval_text_set_v1", "responseMode": "text",
        "requiredElements": [{"id": "e1", "acceptedTexts": ["192.168.1.0/26"]}],
        "completion": "all_required",
    }
    row = _row(objective_version_id="ov-1", evaluation_json=json.dumps(
        {"retrievalTask": {"prompt": "请回忆完整目标文本。", "criterion": criterion}}))

    assert _judge_persisted_text_answer(
        user_answer="192.168.1.0/26", answer_payload={}, question_row=row).result == "correct"
    assert _judge_persisted_text_answer(
        user_answer="192.168.1.64/26", answer_payload={}, question_row=row).result == "wrong"
