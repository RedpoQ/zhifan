"""Slice 3B frozen rules, using real 2B profiles and the unchanged 3A writer."""
from __future__ import annotations

import copy
import itertools
import json

import pytest

from app.services import decision_trace_service as traces
from app.services import deterministic_policy_service as policy
from app.services.answer_service import submit_answer
from tests.historical_performance import seed_historical_performance
from tests.test_decision_trace import facts, prepare, question, runtime
from tests.test_evidence_interpretation import typed_objective
from tests.test_goal_objective_model import db, goal, objective


@pytest.fixture
def make_basis(db):
    def make(*states, current=None):
        versions = []
        for state in states:
            ov = objective(db) if state == "unknown" else typed_objective(db)
            versions.append(ov)
            if state in ("supported", "counter", "contested"):
                q = question(db, ov)
                if state in ("counter", "contested"):
                    seed_historical_performance(q.id, "无关", db_path=db)
                if state in ("supported", "contested"):
                    seed_historical_performance(q.id, q.answer, db_path=db)
        gv = goal(db, *versions)
        context = runtime(versions[current]["id"] if current is not None else None)
        return gv, versions, prepare(db, gv, context)
    return make


def selected(result):
    return next(c for c in result["candidates"] if c["id"] == result["selectedCandidateId"])


def target_candidate(result, ov):
    return next(c for c in result["candidates"] if c["targetObjectiveVersionId"] == ov["id"])


def record_policy(db, prepared, result):
    return traces.record_decision(
        db_path=db, goal_version_id=result["goalVersionId"],
        runtime_context=prepared["basis"]["runtimeContext"],
        expected_basis_fingerprint=prepared["fingerprint"], candidates=result["candidates"],
        selected_candidate_id=result["selectedCandidateId"], reason_codes=result["reasonCodes"],
        provenance=result["provenance"],
    )


@pytest.mark.parametrize("state,intervention,kind,reason", [
    ("unobserved", "DIAGNOSE", "retrieval_probe", "relevant_unobserved_requires_probe"),
    ("counter", "BUILD", "review_grounded_material", "bounded_counter_without_support"),
    ("supported", None, None, "bounded_support_requires_no_active_action_under_policy_v1"),
    ("contested", None, None, "contested_state_not_resolvable_by_policy_v1"),
    ("unknown", None, None, "coverage_unknown_under_policy_v1"),
])
def test_single_objective_rules_and_exact_3a_candidate_shape(make_basis, state, intervention, kind, reason):
    gv, (ov,), prepared = make_basis(state)
    result = policy.evaluate_policy(prepared["basis"])
    candidate = target_candidate(result, ov)
    assert result["policyVersion"] == "zhifan_deterministic_policy_v1"
    assert result["goalVersionId"] == gv["id"]
    assert candidate == {
        "id": f"objective:{ov['id']}", "allocation": "SELECT" if intervention else "DEFER",
        "targetObjectiveVersionId": ov["id"], "fromObjectiveVersionId": None,
        "intervention": intervention,
        "actionSpec": {"formatVersion": 1, "kind": kind,
                       "payload": {"objectiveVersionId": ov["id"]}} if intervention else None,
    }
    assert result["candidateReasonCodes"][candidate["id"]] == [reason]
    assert reason in result["reasonCodes"]
    stop = next(c for c in result["candidates"] if c["allocation"] == "STOP")
    assert stop == {"id": "stop", "allocation": "STOP", "targetObjectiveVersionId": None,
                    "fromObjectiveVersionId": None, "intervention": None, "actionSpec": None}
    assert selected(result) == (candidate if intervention else stop)


@pytest.mark.parametrize("current_state", ["unobserved", "counter"])
@pytest.mark.parametrize("other_state", ["unobserved", "counter"])
def test_current_actionable_focus_precedes_family_and_lexical_order(make_basis, current_state, other_state):
    _, versions, prepared = make_basis(current_state, other_state)
    # Use the lexically larger target as current focus, irrespective of family.
    larger = max(versions, key=lambda ov: ov["id"])
    prepared["basis"]["runtimeContext"] = runtime(larger["id"])
    result = policy.evaluate_policy(prepared["basis"])
    assert selected(result)["targetObjectiveVersionId"] == larger["id"]
    assert selected(result)["allocation"] == "SELECT"
    assert "current_actionable_focus_preserved" in result["reasonCodes"]
    assert "build_before_additional_measurement" not in result["reasonCodes"]
    assert "deterministic_tiebreak" not in result["reasonCodes"]


def test_current_diagnose_is_preserved_over_another_build(make_basis):
    _, (current, other), prepared = make_basis("unobserved", "counter", current=0)
    result = policy.evaluate_policy(prepared["basis"])
    assert selected(result) == target_candidate(result, current)
    assert selected(result)["intervention"] == "DIAGNOSE"
    assert target_candidate(result, other)["allocation"] == "SWITCH"
    assert target_candidate(result, other)["fromObjectiveVersionId"] == current["id"]


@pytest.mark.parametrize("inactive", ["supported", "contested", "unknown"])
@pytest.mark.parametrize("active,family", [("counter", "BUILD"), ("unobserved", "DIAGNOSE")])
def test_non_actionable_focus_switches_to_defensible_action(make_basis, inactive, active, family):
    _, (current, target), prepared = make_basis(inactive, active, current=0)
    result = policy.evaluate_policy(prepared["basis"])
    assert selected(result)["allocation"] == "SWITCH"
    assert selected(result)["fromObjectiveVersionId"] == current["id"]
    assert selected(result)["targetObjectiveVersionId"] == target["id"]
    assert selected(result)["intervention"] == family
    assert target_candidate(result, current)["allocation"] == "DEFER"


@pytest.mark.parametrize("current", [None, 0])
def test_build_before_diagnose_without_actionable_current_focus(make_basis, current):
    _, (_, probe, build), prepared = make_basis("supported", "unobserved", "counter", current=current)
    result = policy.evaluate_policy(prepared["basis"])
    assert selected(result)["targetObjectiveVersionId"] == build["id"]
    assert selected(result)["intervention"] == "BUILD"
    assert target_candidate(result, probe)["intervention"] == "DIAGNOSE"
    assert "build_before_additional_measurement" in result["reasonCodes"]


@pytest.mark.parametrize("state", ["counter", "unobserved"])
def test_lexical_tiebreak_and_input_order_never_supply_preference(make_basis, state):
    _, versions, prepared = make_basis(state, state, state)
    basis = prepared["basis"]
    expected = policy.evaluate_policy(basis)
    assert selected(expected)["targetObjectiveVersionId"] == min(ov["id"] for ov in versions)
    assert "deterministic_tiebreak" in expected["reasonCodes"]
    for order in itertools.permutations(basis["objectives"]):
        changed = copy.deepcopy(basis)
        changed["objectives"] = list(order)
        # Recursively reverse dictionary insertion order as well.
        changed = json.loads(json.dumps(changed), object_pairs_hook=lambda pairs: dict(reversed(pairs)))
        assert policy.evaluate_policy(changed) == expected
        assert json.dumps(policy.evaluate_policy(changed)) == json.dumps(expected)


@pytest.mark.parametrize("states", [(), ("supported", "contested", "unknown")])
def test_no_defensible_action_selects_stop_without_completion_claim(make_basis, states):
    _, _, prepared = make_basis(*states)
    result = policy.evaluate_policy(prepared["basis"])
    assert selected(result)["allocation"] == "STOP"
    assert "no_defensible_active_action_under_policy_v1" in result["reasonCodes"]
    assert all(c["allocation"] in ("STOP", "DEFER") for c in result["candidates"])
    assert not {"mastered", "verified", "goalComplete"} & result.keys()


def test_more_support_preserves_cumulative_contestation_and_historical_selection(db, make_basis):
    gv, (ov,), prepared = make_basis("contested")
    before = policy.evaluate_policy(prepared["basis"])
    trace = record_policy(db, prepared, before)
    q = question(db, ov)
    for _ in range(3):
        seed_historical_performance(q.id, q.answer, db_path=db)
    updated = prepare(db, gv)
    profile = updated["basis"]["objectives"][0]["claimProfile"]
    assert profile["supported"] and profile["contested"]
    assert len(profile["supportingAttemptIds"]) == 4 and len(profile["counterAttemptIds"]) == 1
    assert policy.evaluate_policy(updated["basis"]) == before
    assert traces.get_decision_trace(db_path=db, decision_trace_id=trace["id"]) == trace


@pytest.mark.parametrize("field,value", [
    ("mode", "mastery"), ("deadline", None), ("deadline", "2000-01-01"),
    ("deadline", "2099-12-31"), ("created_at", "2099-01-01"), ("sealed_at", "later"),
])
def test_goal_mode_deadline_and_timestamps_are_not_selection_active(make_basis, field, value):
    _, _, prepared = make_basis("unobserved", "counter")
    basis = prepared["basis"]
    before = policy.evaluate_policy(basis)
    basis["goalVersion"][field] = value
    assert policy.evaluate_policy(basis) == before


@pytest.mark.parametrize("constraints", [
    {}, {"availableMinutes": 0}, {"preferredObjective": "unknown", "weights": [100, -100]},
    {"history": [{"intervention": "BUILD", "status": "abandoned"}]},
])
def test_opaque_constraints_do_not_invent_policy_semantics(make_basis, constraints):
    _, _, prepared = make_basis("counter", "unobserved")
    basis = prepared["basis"]
    before = policy.evaluate_policy(basis)
    basis["runtimeContext"]["constraints"] = constraints
    assert policy.evaluate_policy(basis) == before


@pytest.mark.parametrize("states,current", [
    (("unobserved",), None), (("counter",), 0), (("supported",), None),
    (("contested",), None), (("unknown",), None),
    (("supported", "counter", "unobserved", "unknown"), 0),
])
def test_output_records_directly_with_3a_and_pure_evaluation_changes_no_facts(db, make_basis, states, current):
    gv, versions, prepared = make_basis(*states, current=current)
    basis = copy.deepcopy(prepared["basis"])
    original_db = db.read_bytes()
    result = policy.evaluate_policy(basis)
    assert basis == prepared["basis"] and db.read_bytes() == original_db
    truth = facts(db)
    trace = record_policy(db, prepared, result)
    assert facts(db) == truth
    assert trace["goal_version_id"] == gv["id"] == result["goalVersionId"]
    assert trace["basis"] == basis and trace["basis_fingerprint"] == prepared["fingerprint"]
    assert trace["candidates"] == result["candidates"]
    assert trace["selected_candidate_id"] == result["selectedCandidateId"]
    assert trace["reasonCodes"] == result["reasonCodes"]
    assert trace["provenance"]["kind"] == "policy"
    assert trace["provenance"]["version"] == policy.POLICY_VERSION
    assert {c["targetObjectiveVersionId"] for c in result["candidates"]} == {
        None, *(ov["id"] for ov in versions),
    }
    assert all(c["intervention"] in (None, "BUILD", "DIAGNOSE") for c in result["candidates"])


def test_policy_output_keeps_existing_stale_basis_gate(db, make_basis):
    gv, (_, alternative), prepared = make_basis("counter", "unobserved")
    result = policy.evaluate_policy(prepared["basis"])
    q = question(db, alternative)
    submit_answer(q.id, "", action="skip", db_path=db)
    with pytest.raises(traces.StaleDecisionBasisError):
        record_policy(db, prepared, result)
    assert traces.read_decision_history(db_path=db, goal_version_id=gv["id"]) == []
    fresh = prepare(db, gv)
    assert policy.evaluate_policy(fresh["basis"]) == result
    record_policy(db, fresh, result)


def test_completed_abandoned_activity_has_no_policy_effect(db, make_basis):
    _, _, prepared = make_basis("counter")
    result = policy.evaluate_policy(prepared["basis"])
    for terminal in ("completed", "abandoned"):
        trace = record_policy(db, prepared, result)
        for event in ("started", terminal):
            traces.append_action_event(db_path=db, decision_trace_id=trace["id"], event_type=event,
                attempt_ids=[], reason_codes=[], provenance=result["provenance"])
    fresh = traces.prepare_decision_basis(db_path=db, goal_version_id=result["goalVersionId"],
                                         runtime_context=prepared["basis"]["runtimeContext"])
    assert fresh == prepared and policy.evaluate_policy(fresh["basis"]) == result


@pytest.mark.parametrize("field,value", [
    ("relevantUnobserved", None), ("coverageStatus", "unknown"), ("claimScope", None),
    ("requiredDimensions", None), ("requiredDimensions", ["new_dimension"]),
    ("unobservedDimensions", []), ("coverageStatus", "observed"),
    ("relevantUnobserved", False), ("supported", True), ("contested", True),
])
def test_unknown_or_inconsistent_bounded_projection_abstains_without_rewriting(make_basis, field, value):
    _, (ov,), prepared = make_basis("unobserved")
    basis = prepared["basis"]
    basis["objectives"][0]["claimProfile"][field] = value
    original = copy.deepcopy(basis)
    result = policy.evaluate_policy(basis)
    assert basis == original
    assert selected(result)["allocation"] == "STOP"
    candidate = target_candidate(result, ov)
    assert candidate["allocation"] == "DEFER"
    assert result["candidateReasonCodes"][candidate["id"]] == [
        "coverage_unknown_under_policy_v1" if field == "relevantUnobserved" and value is None
        or field == "coverageStatus" and value == "unknown" else "claim_not_classifiable_under_policy_v1",
    ]


@pytest.mark.parametrize("state", ["counter", "supported", "contested"])
@pytest.mark.parametrize("field,value", [("relevantUnobserved", None), ("coverageStatus", "unknown")])
def test_unknown_coverage_precedes_positive_and_counter_flags(make_basis, state, field, value):
    _, _, prepared = make_basis(state)
    prepared["basis"]["objectives"][0]["claimProfile"][field] = value
    result = policy.evaluate_policy(prepared["basis"])
    assert selected(result)["allocation"] == "STOP"
    assert "coverage_unknown_under_policy_v1" in result["reasonCodes"]
    assert all(c["intervention"] is None for c in result["candidates"])


@pytest.mark.parametrize("field,value", [
    ("taskScope", "partial_text"), ("criterionType", "future_criterion"),
    ("observationScope", "verified_independence"), ("condition", {}),
])
def test_unclassifiable_scope_abstains(make_basis, field, value):
    _, _, prepared = make_basis("counter")
    prepared["basis"]["objectives"][0]["claimProfile"]["claimScope"][field] = value
    result = policy.evaluate_policy(prepared["basis"])
    assert selected(result)["allocation"] == "STOP"
    assert "claim_not_classifiable_under_policy_v1" in result["reasonCodes"]


@pytest.mark.parametrize("path,value", [
    (("basisVersion",), "future"), (("basisVersion",), None), (("objectives",), {}),
    (("goalVersion", "id"), ""), (("goalVersion", "sealed_at"), None),
    (("goalVersion", "version_no"), True), (("goalVersion", "mode"), "other"),
    (("runtimeContext", "formatVersion"), 2), (("runtimeContext", "formatVersion"), True),
    (("runtimeContext", "constraints"), []), (("runtimeContext", "constraints"), {"x": float("nan")}),
    (("runtimeContext", "currentObjectiveVersionId"), "outside"),
    (("objectives", 0, "objectiveVersionId"), ""), (("objectives", 0, "objectiveId"), None),
    (("objectives", 0, "claimProfile", "objectiveVersionId"), "another-version"),
    (("objectives", 0, "claimProfile", "profileVersion"), "future"),
    (("objectives", 0, "claimProfile", "interpretationVersion"), "future"),
    (("objectives", 0, "claimProfile", "supported"), 1),
    (("objectives", 0, "claimProfile", "contested"), "false"),
    (("objectives", 0, "claimProfile", "relevantUnobserved"), 1),
    (("objectives", 0, "claimProfile", "coverageStatus"), "future"),
    (("objectives", 0, "claimProfile", "claimScope", "objectiveVersionId"), "another-version"),
])
def test_malformed_or_unsupported_basis_rejects_rather_than_guesses(make_basis, path, value):
    _, _, prepared = make_basis("unobserved")
    basis = prepared["basis"]
    parent = basis
    for key in path[:-1]:
        parent = parent[key]
    parent[path[-1]] = value
    with pytest.raises(ValueError):
        policy.evaluate_policy(basis)


@pytest.mark.parametrize("mutation", ["missing_field", "extra_history", "duplicate_version", "duplicate_objective"])
def test_exact_basis_shape_and_binding_set_required(make_basis, mutation):
    _, _, prepared = make_basis("unobserved", "counter")
    basis = prepared["basis"]
    if mutation == "missing_field":
        del basis["objectives"][0]["claimProfile"]["supported"]
    elif mutation == "extra_history":
        basis["actionHistory"] = []
    elif mutation == "duplicate_version":
        basis["objectives"].append(copy.deepcopy(basis["objectives"][0]))
    else:
        basis["objectives"][1]["objectiveId"] = basis["objectives"][0]["objectiveId"]
    with pytest.raises(ValueError):
        policy.evaluate_policy(basis)


@pytest.mark.parametrize("value", [None, [], {}, {"basisVersion": "zhifan_decision_basis_v1"}])
def test_missing_basis_envelope_rejected(value):
    with pytest.raises(ValueError):
        policy.evaluate_policy(value)
