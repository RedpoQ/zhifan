"""Read-only, exact-version Warranted Claim Profile from trusted interpretations."""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from pathlib import Path

from app.services.evidence_interpretation_service import evidence_ledger_in_connection
from app.services.retrieval_contract import (
    APP_CONDITION,
    DIMENSION_BY_TASK_SCOPE,
    INTERPRETATION_VERSION,
    claim_scope,
    material_free_grounding,
    retrieval_task,
)
from app.storage.database import get_readonly_connection
from app.storage.goal_objective_repository import get_objective_version

PROFILE_VERSION = "zhifan_warranted_claim_profile_v1"
# A material-set Instrument names a revision per source, so it is the one family
# whose coverage can be stale now. Historical evidence stays readable; it simply
# supplies no current conclusion.
STALE_MATERIAL_SET = "material_set_source_revision_stale"
NO_EXECUTABLE_INSTRUMENT = "no_executable_instrument"


def _bounded_scope(objective: dict) -> tuple[dict | None, list[str]]:
    """Enumerate only the one dimension this exact contract can execute.

    Compile from frozen facts even with no Attempts. This is not a second
    evaluator: retrieval_task owns criterion/grounding representability, and a
    material-free Objective that cannot compile one has no instrument at all.
    """
    try:
        task = retrieval_task(objective)
        condition = json.loads(objective["condition_json"])
    except (ValueError, TypeError, KeyError):
        try:
            grounding = json.loads(objective["grounding_snapshot_json"])
        except (KeyError, TypeError, ValueError):
            grounding = None
        if material_free_grounding(grounding):
            return None, [NO_EXECUTABLE_INSTRUMENT]
        return None, ["frozen_retrieval_contract_unrepresentable"]
    if (not isinstance(condition, dict) or not condition
            or any(key not in APP_CONDITION or value != APP_CONDITION[key]
                   for key, value in condition.items())):
        return None, ["condition_contract_unsupported"]
    return claim_scope(objective, task), []


def _stale_dimensions(conn: sqlite3.Connection, objective: dict, scope: dict | None) -> set[str]:
    """Only the material-set family promises a still-current per-source revision."""
    if scope is None or DIMENSION_BY_TASK_SCOPE.get(scope["taskScope"]) != "material_set_contract":
        return set()
    try:
        sources = json.loads(objective["grounding_snapshot_json"])["sources"]
    except (KeyError, TypeError, ValueError):
        return {"material_set_contract"}
    for source in sources:
        row = conn.execute(
            "SELECT current_content_revision_id FROM documents WHERE id = ?",
            (source["documentId"],),
        ).fetchone()
        if row is None or row[0] != source["contentRevisionId"]:
            return {"material_set_contract"}
    return set()


def aggregate_evidence(
    *, objective: dict, interpretations: Iterable[dict], stale_dimensions: Iterable[str] = (),
) -> dict:
    """Aggregate trusted interpretation results; ignore other exact-version targets.

    Stable Attempt PKs deduplicate semantic projections, excluding scorer audit.
    Contradictory projections for one PK are invalid input, never ordered votes.
    """
    target = objective.get("id")
    if not isinstance(target, str) or not target.strip() or not objective.get("sealed_at"):
        raise ValueError("profile requires an exact sealed ObjectiveVersion")
    scope, coverage_reasons = _bounded_scope(objective)
    dimension = None if scope is None else DIMENSION_BY_TASK_SCOPE[scope["taskScope"]]
    stale = dimension is not None and dimension in set(stale_dimensions)
    records = {}
    for interpretation in interpretations:
        if interpretation.get("objectiveVersionId") != target:
            continue
        attempt_id = interpretation.get("attemptId")
        contribution = interpretation.get("contribution")
        if (interpretation.get("interpretationVersion") != INTERPRETATION_VERSION
                or not isinstance(attempt_id, str) or not attempt_id.strip()
                or contribution not in {"supporting", "counter", "unjudgeable", "excluded"}):
            raise ValueError("unsupported interpretation version, Attempt identity or contribution")
        record = {
            "attemptId": attempt_id, "contribution": contribution,
            "claimScope": json.loads(json.dumps(interpretation["claimScope"], sort_keys=True)),
            "reasonCodes": sorted(set(interpretation["reasonCodes"])),
            "limitations": sorted(set(interpretation["limitations"]) - {"per_attempt_only"}),
        }
        if attempt_id in records and records[attempt_id] != record:
            raise ValueError(f"conflicting Attempt interpretation: {attempt_id}")
        records[attempt_id] = record
    # Validate scope after duplicate checking so conflicting identities never
    # acquire a first/last winner. Contributions are not recomputed here.
    for record in records.values():
        if record["contribution"] in {"supporting", "counter"} and (
            scope is None or record["claimScope"] != scope
        ):
            raise ValueError("judgeable contribution exceeds the bounded ObjectiveVersion scope")
    ordered = [records[attempt_id] for attempt_id in sorted(records)]
    supporting = [r["attemptId"] for r in ordered if r["contribution"] == "supporting"]
    counter = [r["attemptId"] for r in ordered if r["contribution"] == "counter"]
    observed = bool(supporting or counter)
    limitations = {"external_resources_unknown", "other_app_surfaces_and_prior_exposure_unknown"}
    limitations.add(f"{dimension}_observation_only" if dimension is not None else "required_dimensions_unknown")
    for record in ordered:
        limitations.update(record["limitations"])
    bounded = scope is not None and not stale
    return {
        "objectiveVersionId": target, "interpretationVersion": INTERPRETATION_VERSION,
        "profileVersion": PROFILE_VERSION, "claimScope": scope,
        "supportingAttemptIds": supporting, "counterAttemptIds": counter,
        "unjudgeableRecords": [r for r in ordered if r["contribution"] == "unjudgeable"],
        "excludedRecords": [r for r in ordered if r["contribution"] == "excluded"],
        "supported": bool(supporting), "contested": bool(counter),
        "relevantUnobserved": (not observed) if bounded else None,
        "requiredDimensions": [dimension] if bounded else None,
        "unobservedDimensions": ([] if observed else [dimension]) if bounded else None,
        "coverageStatus": ("observed" if observed else "unobserved") if bounded else "unknown",
        "coverageReasonCodes": [STALE_MATERIAL_SET] if stale else coverage_reasons,
        "limitations": sorted(limitations),
    }


def claim_profile_in_connection(conn: sqlite3.Connection, *, objective_version_id: str) -> dict:
    """SELECT-only helper; caller owns a consistent read transaction."""
    if not isinstance(objective_version_id, str) or not objective_version_id.strip():
        raise ValueError("profile requires an explicit ObjectiveVersion ID")
    objective = get_objective_version(conn, objective_version_id)
    if objective is None:
        raise ValueError("exact sealed ObjectiveVersion not found")
    scope, _ = _bounded_scope(dict(objective))
    return aggregate_evidence(
        objective=dict(objective),
        interpretations=evidence_ledger_in_connection(conn, objective_version_id=objective_version_id),
        stale_dimensions=_stale_dimensions(conn, dict(objective), scope),
    )


def read_claim_profile(*, db_path: Path | str, objective_version_id: str) -> dict:
    """Read existing frozen facts and interpretations in one read-only transaction."""
    with closing(get_readonly_connection(db_path)) as conn:
        conn.execute("BEGIN")
        return claim_profile_in_connection(conn, objective_version_id=objective_version_id)
