"""#286: one profile declares exactly the dimension its Instrument executes.

Behaviour contract: coverage dimensions are derived from the compiled task scope
and matched exactly. Policy v1 keeps its `whole_contract` rules unchanged, and a
recognized dimension it cannot execute abstains by name instead of borrowing
another dimension's action.
"""
from __future__ import annotations

import json
from contextlib import closing

import pytest

from app.services import deterministic_policy_service as policy
from app.services import instrument_objective_service as instruments
from app.services.evidence_aggregation_service import aggregate_evidence, read_claim_profile
from app.services.evidence_interpretation_service import interpret_attempt, read_evidence_ledger
from app.services.retrieval_contract import (
    DIMENSION_BY_TASK_SCOPE, INTERPRETATION_VERSION, retrieval_task,
)
from app.storage import database
from tests.test_criterion_text_instrument import (
    FROZEN_TEXT, answer, material_free_objective, material_free_question, snapshot_of,
)
from tests.test_deterministic_policy import make_basis, selected, target_candidate  # noqa: F401
from tests.test_evidence_interpretation import criterion, event, typed_objective  # noqa: F401
from tests.test_goal_objective_model import db  # noqa: F401 - shared fixture
from tests.test_material_set_instrument import material_texts, multi_source_objective


def as_criterion_text(profile):
    """Reuse a real profile, swapping only the dimension-bearing fields."""
    profile["claimScope"] = {**profile["claimScope"], "taskScope": "frozen_criterion_text"}
    profile["requiredDimensions"] = ["criterion_text_contract"]
    profile["unobservedDimensions"] = [] if profile["coverageStatus"] == "observed" else [
        "criterion_text_contract",
    ]
    return profile


def test_dimension_mapping_is_owned_in_one_place():
    assert DIMENSION_BY_TASK_SCOPE == {
        "whole_grounded_text_single_lu": "whole_contract",
        "frozen_criterion_text": "criterion_text_contract",
        "whole_grounded_text_material_set": "material_set_contract",
    }


def test_criterion_text_dimension_is_declared_alone(db):
    ov = material_free_objective(db)
    profile = read_claim_profile(db_path=db, objective_version_id=ov["id"])
    assert profile["claimScope"]["taskScope"] == "frozen_criterion_text"
    assert profile["requiredDimensions"] == ["criterion_text_contract"]
    assert profile["unobservedDimensions"] == ["criterion_text_contract"]
    assert profile["coverageStatus"] == "unobserved"
    assert "criterion_text_contract_observation_only" in profile["limitations"]
    assert "whole_contract_observation_only" not in profile["limitations"]


@pytest.mark.parametrize("state", ["unobserved", "counter", "supported"])
def test_criterion_text_dimension_abstains_by_name(make_basis, state):
    _, (ov,), prepared = make_basis(state)
    as_criterion_text(prepared["basis"]["objectives"][0]["claimProfile"])
    result = policy.evaluate_policy(prepared["basis"])
    candidate = target_candidate(result, ov)
    assert candidate["intervention"] is None and candidate["allocation"] == "DEFER"
    assert result["candidateReasonCodes"][candidate["id"]] == [
        "criterion_text_contract_not_actionable_under_policy_v1",
    ]
    assert selected(result)["allocation"] == "STOP"
    assert "criterion_text_contract_not_actionable_under_policy_v1" in result["reasonCodes"]


@pytest.mark.parametrize("dimension", [
    ["whole_contract"], ["criterion_text_contract", "whole_contract"], ["new_dimension"], [],
])
def test_a_dimension_must_match_the_scope_and_be_named_alone(make_basis, dimension):
    _, _, prepared = make_basis("unobserved")
    profile = as_criterion_text(prepared["basis"]["objectives"][0]["claimProfile"])
    profile["requiredDimensions"] = dimension
    result = policy.evaluate_policy(prepared["basis"])
    assert selected(result)["allocation"] == "STOP"
    assert "claim_not_classifiable_under_policy_v1" in result["reasonCodes"]
    assert "criterion_text_contract_not_actionable_under_policy_v1" not in result["reasonCodes"]


def test_cross_dimension_scope_never_borrows_whole_contract_rules(make_basis):
    """A criterion-text dimension over a whole-contract scope is unclassifiable."""
    _, _, prepared = make_basis("counter")
    profile = prepared["basis"]["objectives"][0]["claimProfile"]
    profile["requiredDimensions"] = ["criterion_text_contract"]
    result = policy.evaluate_policy(prepared["basis"])
    assert selected(result)["allocation"] == "STOP"
    assert "claim_not_classifiable_under_policy_v1" in result["reasonCodes"]


def test_whole_contract_dimension_keeps_its_rules(make_basis):
    _, (ov,), prepared = make_basis("counter")
    result = policy.evaluate_policy(prepared["basis"])
    assert target_candidate(result, ov)["intervention"] == "BUILD"
    assert selected(result)["targetObjectiveVersionId"] == ov["id"]


# ---------------------------------------------------------------------------
# #286 范围第 5 条的四条红例与第 7 条的无仪器目标红例。
# 每条都在本票实现之前失败，实现在同一提交里给出通过版本。
# ---------------------------------------------------------------------------


def test_red_case_no_executable_criterion_is_refused_and_has_no_evidence(db):
    """红例 1：无资料目标 + 判据不可执行 → 不落库、不产生 Evidence、policy abstain。"""
    legacy = material_free_objective(db, criterion_value={"required": ["三个必要条件"]})
    with pytest.raises(ValueError):
        instruments.generate_questions_for_objective(legacy["id"], None, db_path=db)
    with closing(database.get_connection(db)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0] == 0
    assert read_evidence_ledger(db_path=db, objective_version_id=legacy["id"]) == []
    profile = read_claim_profile(db_path=db, objective_version_id=legacy["id"])
    assert profile["coverageReasonCodes"] == ["no_executable_instrument"]
    assert profile["coverageStatus"] == "unknown"
    assert profile["requiredDimensions"] is None and profile["relevantUnobserved"] is None


def test_red_case_no_instrument_objective_cannot_supply_a_capability_conclusion(db, make_basis):
    """红例（第 7 条）：目标存在且可读，但没有任何可执行仪器。

    解释层拒绝任何投影，账本条目为 0，claim profile 显式报
    ``no_executable_instrument``，policy 对该 profile 只能 abstain。
    """
    legacy = material_free_objective(db, criterion_value={"required": ["三个必要条件"]})
    profile = read_claim_profile(db_path=db, objective_version_id=legacy["id"])
    question = {
        "id": "hand-built", "learning_unit_id": None, "objective_version_id": legacy["id"],
        "instrument_snapshot_json": json.dumps({
            "formatVersion": 3, "id": "instrument:hand-built:v3", "questionId": "hand-built",
            "learningUnitId": None, "documentId": None, "contentRevisionId": None,
            "instrumentFamily": "criterion_text_v1",
            "objectiveTarget": {
                "objectiveId": legacy["objective_id"], "objectiveVersionId": legacy["id"],
                "constructFamily": legacy["construct_family"],
                "bindingSemantics": "designed_to_observe",
            },
        }),
    }
    attempt = {
        "id": "hand-built-attempt", "question_id": "hand-built", "user_answer": "三个必要条件",
        "observation_context_json": json.dumps({
            "formatVersion": 2, "observationKind": "performance", "legacyReconstruction": False,
            "instrumentSnapshotId": "instrument:hand-built:v3",
            "rawSubmission": {"answer": "三个必要条件", "answerPayload": {}, "action": "answer"},
        }),
        "result": "correct",
    }
    rejected = interpret_attempt(objective=legacy, question=question, attempt=attempt)
    assert rejected["contribution"] in ("excluded", "unjudgeable")
    assert rejected["contribution"] != "supporting"
    assert read_evidence_ledger(db_path=db, objective_version_id=legacy["id"]) == []

    _, (ov,), prepared = make_basis("unobserved")
    prepared["basis"]["objectives"][0]["claimProfile"] = profile
    prepared["basis"]["objectives"][0]["objectiveVersionId"] = profile["objectiveVersionId"]
    prepared["basis"]["objectives"][0]["objectiveId"] = legacy["objective_id"]
    result = policy.evaluate_policy(prepared["basis"])
    assert selected(result)["allocation"] == "STOP"
    assert "coverage_unknown_under_policy_v1" in result["reasonCodes"]
    assert all(candidate["intervention"] is None for candidate in result["candidates"])


def test_red_case_stale_material_set_never_reuses_old_evidence_for_a_conclusion(db):
    """红例 2：多来源目标任一来源 revision 变化 → 旧证据不得自动用于新结论。"""
    ov = multi_source_objective(db)
    scope = read_claim_profile(db_path=db, objective_version_id=ov["id"])["claimScope"]
    record = {
        "attemptId": "attempt-old", "objectiveVersionId": ov["id"], "contribution": "supporting",
        "interpretationVersion": INTERPRETATION_VERSION,
        "claimScope": scope, "reasonCodes": ["retrieval_response_satisfied"],
        "limitations": ["external_resources_unknown"],
    }
    fresh = aggregate_evidence(objective=ov, interpretations=[record])
    assert fresh["supported"] is True and fresh["coverageStatus"] == "observed"
    with closing(database.get_connection(db)) as conn, conn:
        conn.execute("UPDATE documents SET current_content_revision_id = 'r3' WHERE id = 'd1'")
    stale = read_claim_profile(db_path=db, objective_version_id=ov["id"])
    assert stale["coverageReasonCodes"] == ["material_set_source_revision_stale"]
    assert stale["coverageStatus"] == "unknown"
    assert stale["requiredDimensions"] is None and stale["relevantUnobserved"] is None
    # The historical fact is retained, not erased, and it is not a conclusion.
    stale_pure = aggregate_evidence(
        objective=ov, interpretations=[record], stale_dimensions={"material_set_contract"},
    )
    assert stale_pure["supportingAttemptIds"] == ["attempt-old"]
    assert stale_pure["coverageStatus"] == "unknown"
    assert stale_pure["requiredDimensions"] is None
    assert stale_pure["relevantUnobserved"] is None


def test_red_case_contradictory_projections_for_one_attempt_are_invalid(db, event):
    """红例 3：同一 Attempt 被两个解释投影引用且结论相反 → 输入非法，不按顺序投票。"""
    record = interpret_attempt(**event)
    assert record["contribution"] == "supporting"
    conflicting = {**record, "contribution": "counter"}
    for order in ([record, conflicting], [conflicting, record]):
        with pytest.raises(ValueError, match="conflicting Attempt"):
            aggregate_evidence(objective=event["objective"], interpretations=order)
    # The identical projection twice is one record, not two votes.
    assert aggregate_evidence(
        objective=event["objective"], interpretations=[record, record],
    ) == read_claim_profile(db_path=db, objective_version_id=event["objective"]["id"])


def test_red_case_criterion_text_that_disagrees_with_material_stays_coverage_unproven(db, event):
    """红例 4：判据文本与素材不符 → coverage_unproven 保持既有行为。"""
    single = dict(event["objective"])
    single["criterion_json"] = json.dumps(criterion("只有一部分素材"))
    with pytest.raises(ValueError, match="coverage_unproven"):
        retrieval_task(single)
    unjudgeable = interpret_attempt(**{"objective": single, **{
        key: event[key] for key in ("question", "attempt")}})
    assert unjudgeable["contribution"] == "unjudgeable"
    assert "instrument_alignment_unproven" in unjudgeable["reasonCodes"]

    multi = multi_source_objective(db)
    texts = material_texts(db)
    partial = dict(multi)
    partial["criterion_json"] = json.dumps(criterion(texts["d1-u1"]))
    with pytest.raises(ValueError, match="coverage_unproven"):
        retrieval_task(partial)


def test_v3_snapshot_over_material_grounding_is_excluded(db):
    """A v3 snapshot cannot claim a material-free Instrument over material grounding."""
    _, generated = material_free_question(db)
    material = typed_objective(db)
    snapshot = snapshot_of(db, generated.id)
    snapshot["objectiveTarget"] = {
        "objectiveId": material["objective_id"], "objectiveVersionId": material["id"],
        "constructFamily": material["construct_family"],
        "bindingSemantics": "designed_to_observe",
    }
    result = interpret_attempt(
        objective=material,
        question={"id": generated.id, "learning_unit_id": None,
                  "objective_version_id": material["id"],
                  "instrument_snapshot_json": json.dumps(snapshot)},
        attempt={"id": "a-1", "question_id": generated.id, "user_answer": FROZEN_TEXT,
                 "observation_context_json": json.dumps({
                     "formatVersion": 2, "observationKind": "performance",
                     "legacyReconstruction": False,
                     "instrumentSnapshotId": f"instrument:{generated.id}:v3",
                 })},
    )
    assert result["contribution"] == "excluded"
    assert "objective_grounding_malformed" in result["reasonCodes"]


def test_v2_material_free_snapshot_stays_unjudgeable(db):
    """Regression: v2 keeps its exact meaning; only v3 may judge a material-free Instrument."""
    ov, generated = material_free_question(db)
    answer(db, generated.id, FROZEN_TEXT)
    with closing(database.get_connection(db)) as conn:
        question = dict(conn.execute("SELECT * FROM questions WHERE id = ?", (generated.id,)).fetchone())
        attempt = dict(conn.execute(
            "SELECT * FROM answer_attempts WHERE question_id = ?", (generated.id,)).fetchone())
    snapshot = json.loads(question["instrument_snapshot_json"])
    snapshot["formatVersion"] = 2
    snapshot["id"] = f"instrument:{generated.id}:v2"
    snapshot.pop("instrumentFamily")
    question["instrument_snapshot_json"] = json.dumps(snapshot)
    result = interpret_attempt(objective=ov, question=question, attempt=attempt)
    assert result["contribution"] == "excluded"
    assert "objective_grounding_malformed" in result["reasonCodes"]
