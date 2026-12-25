"""Pure Slice 3B action selection; bounded engineering heuristics, no learner truth."""
from __future__ import annotations

from app.services.decision_trace_service import DECISION_BASIS_VERSION, canonical_json
from app.services.evidence_aggregation_service import PROFILE_VERSION
from app.services.retrieval_contract import DIMENSION_BY_TASK_SCOPE, INTERPRETATION_VERSION

POLICY_VERSION = "zhifan_deterministic_policy_v1"
# Policy v1's only executable vertical is the whole-contract probe/review. A
# recognized dimension it cannot execute abstains by name instead of borrowing
# another dimension's action.
NOT_ACTIONABLE = {
    "criterion_text_contract": "criterion_text_contract_not_actionable_under_policy_v1",
    "material_set_contract": "material_set_contract_not_actionable_under_policy_v1",
}


def _text(value: object) -> bool:
    return type(value) is str and bool(value.strip())


def _validate_basis(basis: dict) -> None:
    """Validate the v1 envelope and selection facts, without reinterpreting evidence.

    Input is the trusted service-produced basis, not raw Evidence or Attempts.
    Audit records remain opaque; recording still requires 3A's fresh fingerprint.
    """
    canonical_json(basis)
    if (type(basis) is not dict or set(basis) != {
        "basisVersion", "goalVersion", "objectives", "runtimeContext",
    } or basis["basisVersion"] != DECISION_BASIS_VERSION):
        raise ValueError("Policy requires zhifan_decision_basis_v1")
    goal = basis["goalVersion"]
    if (type(goal) is not dict or set(goal) != {
        "id", "goal_id", "version_no", "outcome_text", "mode", "deadline",
        "scope", "created_at", "sealed_at",
    } or not all(_text(goal[key]) for key in (
        "id", "goal_id", "outcome_text", "created_at", "sealed_at",
    )) or type(goal["version_no"]) is not int or goal["version_no"] < 1
            or goal["mode"] not in ("exam", "mastery")
            or (goal["deadline"] is not None and not _text(goal["deadline"]))
            or type(goal["scope"]) is not dict):
        raise ValueError("Policy requires an exact sealed GoalVersion snapshot")
    runtime = basis["runtimeContext"]
    if (type(runtime) is not dict or set(runtime) != {
        "formatVersion", "currentObjectiveVersionId", "constraints",
    } or type(runtime["formatVersion"]) is not int or runtime["formatVersion"] != 1
            or type(runtime["constraints"]) is not dict
            or (runtime["currentObjectiveVersionId"] is not None
                and not _text(runtime["currentObjectiveVersionId"]))):
        raise ValueError("Policy requires the v1 runtime context")
    if type(basis["objectives"]) is not list:
        raise ValueError("Policy requires the exact bound ObjectiveVersion set")
    version_ids, objective_ids = set(), set()
    for objective in basis["objectives"]:
        if (type(objective) is not dict or set(objective) != {
            "objectiveId", "objectiveVersionId", "claimProfile",
        } or not _text(objective["objectiveId"]) or not _text(objective["objectiveVersionId"])):
            raise ValueError("Policy requires exact Objective identities")
        target = objective["objectiveVersionId"]
        if target in version_ids or objective["objectiveId"] in objective_ids:
            raise ValueError("duplicate bound Objective identity")
        version_ids.add(target)
        objective_ids.add(objective["objectiveId"])
        profile = objective["claimProfile"]
        if (type(profile) is not dict or set(profile) != {
            "objectiveVersionId", "interpretationVersion", "profileVersion", "claimScope",
            "supportingAttemptIds", "counterAttemptIds", "unjudgeableRecords", "excludedRecords",
            "supported", "contested", "relevantUnobserved", "requiredDimensions",
            "unobservedDimensions", "coverageStatus", "coverageReasonCodes", "limitations",
        } or profile["objectiveVersionId"] != target
                or profile["profileVersion"] != PROFILE_VERSION
                or profile["interpretationVersion"] != INTERPRETATION_VERSION
                or type(profile["supported"]) is not bool or type(profile["contested"]) is not bool
                or (profile["relevantUnobserved"] is not None
                    and type(profile["relevantUnobserved"]) is not bool)
                or profile["coverageStatus"] not in ("observed", "unobserved", "unknown")
                or not all(type(profile[key]) is list for key in (
                    "supportingAttemptIds", "counterAttemptIds", "unjudgeableRecords",
                    "excludedRecords", "coverageReasonCodes", "limitations",
                ))
                or not all(profile[key] is None or type(profile[key]) is list
                           for key in ("requiredDimensions", "unobservedDimensions"))
                or (profile["claimScope"] is not None and type(profile["claimScope"]) is not dict)):
            raise ValueError("Policy requires an exact v1 Warranted Claim Profile")
        scope = profile["claimScope"]
        if scope is not None and scope.get("objectiveVersionId") != target:
            raise ValueError("Claim scope must retain the exact ObjectiveVersion identity")
    current = runtime["currentObjectiveVersionId"]
    if current is not None and current not in version_ids:
        raise ValueError("current focus is outside the exact GoalVersion")


def _classify(profile: dict) -> tuple[str | None, str]:
    """Consume Claim facts; unknown/inconsistent bounded coverage never means BUILD."""
    if profile["relevantUnobserved"] is None or profile["coverageStatus"] == "unknown":
        return None, "coverage_unknown_under_policy_v1"
    scope = profile["claimScope"]
    observed = profile["supported"] or profile["contested"]
    dimension = None if scope is None else DIMENSION_BY_TASK_SCOPE.get(scope.get("taskScope"))
    if (dimension is None
            or scope.get("criterionType") != "retrieval_text_set_v1"
            or scope.get("observationScope") != "current_instrument_delivery"
            or type(scope.get("condition")) is not dict or not scope["condition"]
            or profile["requiredDimensions"] != [dimension]
            or profile["coverageStatus"] != ("observed" if observed else "unobserved")
            or profile["relevantUnobserved"] is not (not observed)
            or profile["unobservedDimensions"] != ([] if observed else [dimension])):
        return None, "claim_not_classifiable_under_policy_v1"
    if dimension != "whole_contract":
        return None, NOT_ACTIONABLE[dimension]
    if profile["supported"] and profile["contested"]:
        return None, "contested_state_not_resolvable_by_policy_v1"
    if profile["supported"]:
        return None, "bounded_support_requires_no_active_action_under_policy_v1"
    if profile["contested"]:
        return "BUILD", "bounded_counter_without_support"
    return "DIAGNOSE", "relevant_unobserved_requires_probe"


def _candidate(target: str | None, current: str | None, intervention: str | None) -> dict:
    active = intervention is not None
    switch = active and current is not None and current != target
    return {
        "id": f"objective:{target}" if target is not None else "stop",
        "allocation": ("SWITCH" if switch else "SELECT") if active else (
            "DEFER" if target is not None else "STOP"),
        "targetObjectiveVersionId": target,
        "fromObjectiveVersionId": current if switch else None,
        "intervention": intervention,
        "actionSpec": {
            "formatVersion": 1,
            "kind": "review_grounded_material" if intervention == "BUILD" else "retrieval_probe",
            "payload": {"objectiveVersionId": target},
        } if active else None,
    }


def evaluate_policy(basis: dict) -> dict:
    """Decision Basis -> deterministic candidates, selection and reason codes.

    Current actionable focus and BUILD-before-DIAGNOSE are engineering heuristics.
    No I/O, action execution, evidence interpretation, timestamps or random IDs.
    """
    _validate_basis(basis)
    current = basis["runtimeContext"]["currentObjectiveVersionId"]
    stop_reason = "no_defensible_active_action_under_policy_v1"
    candidates = [_candidate(None, current, None)]
    candidate_reasons = {"stop": [stop_reason]}
    for objective in sorted(basis["objectives"], key=lambda item: item["objectiveVersionId"]):
        intervention, reason = _classify(objective["claimProfile"])
        candidate = _candidate(objective["objectiveVersionId"], current, intervention)
        candidates.append(candidate)
        candidate_reasons[candidate["id"]] = [reason]
    candidates.sort(key=lambda item: item["id"])
    active = [item for item in candidates if item["intervention"] is not None]
    selected = next((item for item in active if item["targetObjectiveVersionId"] == current), None)
    selection_reasons = []
    if selected is not None:
        selection_reasons.append("current_actionable_focus_preserved")
    elif active:
        builds = [item for item in active if item["intervention"] == "BUILD"]
        eligible = builds or active
        if builds and len(builds) != len(active):
            selection_reasons.append("build_before_additional_measurement")
        if len(eligible) > 1:
            selection_reasons.append("deterministic_tiebreak")
        selected = min(eligible, key=lambda item: item["targetObjectiveVersionId"])
    else:
        selected = next(item for item in candidates if item["allocation"] == "STOP")
        # Preserve Objective-level abstention explanations in the persisted STOP reasons.
        selection_reasons.extend(reason for reasons in candidate_reasons.values() for reason in reasons)
    return {
        "policyVersion": POLICY_VERSION,
        "goalVersionId": basis["goalVersion"]["id"],
        "candidates": candidates,
        "selectedCandidateId": selected["id"],
        "reasonCodes": sorted(set(candidate_reasons[selected["id"]] + selection_reasons)),
        "candidateReasonCodes": dict(sorted(candidate_reasons.items())),
        "provenance": {
            "formatVersion": 1, "kind": "policy", "producer": "zhifan_deterministic_policy",
            "version": POLICY_VERSION,
        },
    }
