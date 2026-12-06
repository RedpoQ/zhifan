"""Slice 4A: read-only product projection of the existing deterministic Policy."""
from __future__ import annotations

from contextlib import closing
from pathlib import Path

from app.services.decision_trace_service import prepare_decision_basis
# The dimension set Policy cannot execute is Policy's own fact; the projection
# reads it instead of restating the reason codes.
from app.services.deterministic_policy_service import NOT_ACTIONABLE, evaluate_policy
from app.storage.database import get_readonly_connection

PROJECTION_VERSION = "zhifan_learning_loop_projection_v1"
_SUPPORTED_POLICY_VERSION = "zhifan_deterministic_policy_v1"
_STOP_REASON = "no_defensible_active_action_under_policy_v1"
_SUPPORT_REASON = "bounded_support_requires_no_active_action_under_policy_v1"
_ABSTENTION_REASONS = frozenset({
    "coverage_unknown_under_policy_v1",
    "claim_not_classifiable_under_policy_v1",
    "contested_state_not_resolvable_by_policy_v1",
})
# A recognized dimension Policy v1 cannot execute is a bounded answer, not a
# broken contract: it names no action and is not an abstention.
_NOT_ACTIONABLE_REASONS = frozenset(NOT_ACTIONABLE.values())


class ProjectionContractError(ValueError):
    """Policy output cannot be projected under the supported product contract."""


def _product_state(decision: dict, selected: dict) -> str:
    if decision["policyVersion"] != _SUPPORTED_POLICY_VERSION:
        raise ProjectionContractError("unsupported Policy version for product projection")
    if selected["allocation"] in ("SELECT", "SWITCH"):
        return "policy_action"
    reasons = set(decision["reasonCodes"])
    if (selected["allocation"] != "STOP" or _STOP_REASON not in reasons
            or reasons - (_ABSTENTION_REASONS | _NOT_ACTIONABLE_REASONS
                          | {_STOP_REASON, _SUPPORT_REASON})):
        raise ProjectionContractError("Policy output cannot distinguish abstention from no active action")
    return "abstention" if reasons & _ABSTENTION_REASONS else "no_active_action"


def read_learning_loop_projection(
    *, db_path: Path | str, goal_version_id: str,
    current_objective_version_id: str | None = None,
) -> dict:
    """Project a fresh read, never record or execute a decision.

    Labels are read separately from immutable sealed versions using exact IDs.
    The basis snapshot determines all Policy facts; no Claim rules are repeated.
    """
    prepared = prepare_decision_basis(
        db_path=db_path, goal_version_id=goal_version_id,
        runtime_context={"formatVersion": 1,
                         "currentObjectiveVersionId": current_objective_version_id,
                         "constraints": {}},
    )
    basis = prepared["basis"]
    decision = evaluate_policy(basis)
    selected = next(item for item in decision["candidates"]
                    if item["id"] == decision["selectedCandidateId"])
    state = _product_state(decision, selected)
    objectives = []
    candidates = {item["targetObjectiveVersionId"]: item for item in decision["candidates"]}
    with closing(get_readonly_connection(db_path)) as conn:
        for member in basis["objectives"]:
            target = member["objectiveVersionId"]
            row = conn.execute(
                """SELECT objective_id, action_text, content_text FROM objective_versions
                   WHERE id=? AND sealed_at IS NOT NULL""", (target,),
            ).fetchone()
            if row is None or row["objective_id"] != member["objectiveId"]:
                raise ProjectionContractError("exact sealed ObjectiveVersion label not found")
            objectives.append({
                "objectiveId": member["objectiveId"], "objectiveVersionId": target,
                "actionText": row["action_text"], "contentText": row["content_text"],
                "reasonCodes": list(decision["candidateReasonCodes"][candidates[target]["id"]]),
            })
    return {
        "projectionVersion": PROJECTION_VERSION, "policyVersion": decision["policyVersion"],
        "goalId": basis["goalVersion"]["goal_id"], "goalVersionId": decision["goalVersionId"],
        "state": state, "reasonCodes": list(decision["reasonCodes"]),
        "objectives": objectives,
        "action": {
            "allocation": selected["allocation"], "kind": selected["actionSpec"]["kind"],
            "targetObjectiveVersionId": selected["targetObjectiveVersionId"],
            "fromObjectiveVersionId": selected["fromObjectiveVersionId"],
        } if state == "policy_action" else None,
    }
