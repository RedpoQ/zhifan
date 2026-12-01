"""#286: one profile declares exactly the dimension its Instrument executes.

Behaviour contract: coverage dimensions are derived from the compiled task scope
and matched exactly. Policy v1 keeps its `whole_contract` rules unchanged, and a
recognized dimension it cannot execute abstains by name instead of borrowing
another dimension's action.
"""
from __future__ import annotations

import pytest

from app.services import deterministic_policy_service as policy
from app.services.evidence_aggregation_service import read_claim_profile
from app.services.retrieval_contract import DIMENSION_BY_TASK_SCOPE
from tests.test_criterion_text_instrument import material_free_objective
from tests.test_deterministic_policy import make_basis, selected, target_candidate  # noqa: F401
from tests.test_goal_objective_model import db  # noqa: F401 - shared fixture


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
