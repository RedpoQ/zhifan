"""Derived per-Attempt Evidence Ledger. No writes, latest resolution or aggregation."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from app.models.instrument_snapshot import read_instrument_snapshot
from app.services.retrieval_contract import (
    APP_CONDITION, DELIVERY_FACTS, DIMENSION_BY_TASK_SCOPE, INTERPRETATION_VERSION,
    claim_scope, evaluate_text, retrieval_task, validate_criterion,
)
from app.storage.database import get_readonly_connection


NON_PERFORMANCE_REASON = {
    "skip": "non_performance_skip",
    "self_report": "non_performance_self_report",
    "unknown_declared": "non_performance_unknown_declared",
}


def _json(value: Any, expected: type) -> Any:
    try:
        parsed = json.loads(value)
        return parsed if isinstance(parsed, expected) else None
    except (ValueError, TypeError):
        return None


def _conditions(condition: dict, context: dict) -> tuple[str, list[dict]]:
    facts = context.get("appDeliveryFacts")
    valid_facts = (isinstance(facts, dict)
                   and facts.get("version") == DELIVERY_FACTS["version"]
                   and facts.get("scope") == DELIVERY_FACTS["scope"])
    details = []
    for key, expected in sorted(condition.items()):
        supported = key in APP_CONDITION and expected == APP_CONDITION[key]
        fact_key = {"appDeliverySourceExposure": "sourceExposure", "appDeliveryAssistance": "assistance"}.get(key)
        observed = facts.get(fact_key) if supported and valid_facts else None
        if key == "appDeliveryAssistance" and supported and valid_facts:
            exposure = facts.get("answerExposure")
            if exposure == "exposed_before_submission":
                observed = "answer"
            elif exposure != "none_before_submission":
                observed = None
        status = "unknown" if observed in (None, "unknown") else "matched" if observed == expected else "mismatched"
        details.append({"predicate": key, "expected": expected, "observed": observed,
                        "status": status, "predicateSupported": supported})
    status = ("mismatched" if any(d["status"] == "mismatched" for d in details)
              else "unknown" if not details or any(d["status"] == "unknown" for d in details)
              else "matched")
    return status, details


def interpret_attempt(*, objective: dict | None, question: dict, attempt: dict) -> dict:
    """Pure interpretation of detached frozen facts; never calls repair helpers."""
    context = _json(attempt.get("observation_context_json"), dict)
    snapshot_read = read_instrument_snapshot(question.get("instrument_snapshot_json"))
    snapshot = snapshot_read.data if snapshot_read.ok else None
    target_id = question.get("objective_version_id")
    kind = context.get("observationKind") if (
        context and type(context.get("formatVersion")) is int and context["formatVersion"] == 2
        and context.get("legacyReconstruction") is False
    ) else "unknown"
    if not isinstance(kind, str) or kind not in {"performance", *NON_PERFORMANCE_REASON}:
        kind = "unknown"
    output = {
        "attemptId": attempt["id"], "objectiveVersionId": target_id,
        "instrumentSnapshotId": snapshot.get("id") if snapshot else None,
        "interpretationVersion": INTERPRETATION_VERSION,
        "mappingStatus": "unbound", "observationStatus": kind, "adapterStatus": "not_applied",
        "conditionStatus": "unknown", "conditionDetails": [],
        "criterionResult": "unjudgeable", "contribution": "excluded",
        "claimScope": None, "reasonCodes": [],
        "limitations": ["per_attempt_only", "external_resources_unknown", "other_app_surfaces_and_prior_exposure_unknown"],
        "historicalScorer": {
            "result": attempt.get("result"),
            "performanceResult": context.get("performanceResult") if context else None,
            "evaluation": _json(attempt.get("evaluation_json"), dict),
            "missingPoints": _json(attempt.get("missing_points_json"), list),
            "errorReason": attempt.get("error_reason"),
            "scorer": context.get("scorer") if context else None,
            "provenance": context.get("provenance") if context else None,
        },
    }

    def stop(reason: str, *, excluded: bool = True) -> dict:
        output["reasonCodes"].append(reason)
        output["contribution"] = "excluded" if excluded else "unjudgeable"
        return output

    if not target_id:
        return stop("no_explicit_objective_target")
    output["mappingStatus"] = "invalid"
    if snapshot is None:
        if snapshot_read.state == "missing":
            return stop("snapshot_missing")
        return stop("snapshot_malformed")
    if snapshot.get("formatVersion") == 1:
        return stop("legacy_instrument_unsupported")
    version = snapshot.get("formatVersion")
    if type(version) is not int or version not in (2, 3):
        return stop("snapshot_format_unsupported")
    if (attempt.get("question_id") != question["id"]
            or snapshot.get("id") != f"instrument:{question['id']}:v{version}"
            or snapshot.get("questionId") != question["id"]
            or snapshot.get("learningUnitId") != question.get("learning_unit_id")):
        return stop("snapshot_identity_inconsistent")
    if version == 3 and (
        snapshot.get("instrumentFamily") != "criterion_text_v1"
        or question.get("learning_unit_id") is not None
        or snapshot.get("documentId") is not None
        or snapshot.get("contentRevisionId") is not None
    ):
        return stop("snapshot_material_identity_inconsistent")
    if objective is None or objective.get("id") != target_id or not objective.get("sealed_at"):
        return stop("exact_sealed_objective_missing")
    expected_target = {"objectiveId": objective["objective_id"], "objectiveVersionId": target_id,
                       "constructFamily": objective["construct_family"], "bindingSemantics": "designed_to_observe"}
    if snapshot.get("objectiveTarget") != expected_target:
        return stop("snapshot_target_inconsistent")
    delivery = snapshot.get("delivery")
    if (not isinstance(delivery, dict)
            or not isinstance(delivery.get("stem"), str) or not delivery["stem"].strip()
            or not isinstance(delivery.get("mode"), str)
            or not isinstance(delivery.get("visibleOptions"), list)
            or any(not isinstance(snapshot.get(k), str) for k in (
                "type", "declaredInteractionMode", "answer", "standardTextAnswer",
            ))
            or not isinstance(snapshot.get("evaluationCriterion"), dict)):
        return stop("snapshot_delivery_malformed")
    grounding = _json(objective.get("grounding_snapshot_json"), dict)
    sources = grounding.get("sources") if grounding else None
    material_free = version == 3
    if material_free:
        # The Objective itself must still say it has no material. A v3 snapshot
        # over material grounding is inconsistent, not a lenient match.
        if grounding is None or grounding.get("sourceMode") != "no_material" or sources != []:
            return stop("objective_grounding_malformed")
    elif not isinstance(sources, list) or not sources or any(not isinstance(s, dict) for s in sources):
        return stop("objective_grounding_malformed")
    if not material_free and any(any(not isinstance(s.get(k), str) or not s[k] for k in (
        "documentId", "contentRevisionId", "learningUnitId", "chunkId", "text",
    )) for s in sources):
        return stop("objective_grounding_malformed")
    identity = (snapshot.get("learningUnitId"), snapshot.get("documentId"), snapshot.get("contentRevisionId"))
    if not material_free and (
            any(not isinstance(v, str) or not v for v in identity)
            or identity not in [(s.get("learningUnitId"), s.get("documentId"), s.get("contentRevisionId")) for s in sources]):
        return stop("snapshot_material_identity_inconsistent")
    captured = snapshot.get("context")
    # v2 keeps its exact requirement; only the material-free family may describe
    # its declared no-material limitation instead of a full capture.
    completeness = ({"bounded_capture", "recoverable_subset"} if material_free
                    else {"bounded_capture"})
    if (snapshot.get("legacyReconstruction") is not False
            or snapshot.get("completeness") not in completeness
            or not isinstance(captured, list) or (not captured and not material_free)
            or any(not isinstance(s, dict) for s in captured)
            or snapshot.get("contextFingerprint") != hashlib.sha256(
                json.dumps(captured, ensure_ascii=False, sort_keys=True).encode()).hexdigest()):
        return stop("snapshot_integrity_inconsistent")
    output["mappingStatus"] = "exact_bound_v3" if material_free else "exact_bound_v2"
    if (context is None or type(context.get("formatVersion")) is not int or context["formatVersion"] != 2
            or context.get("legacyReconstruction") is not False):
        return stop("observation_unknown")
    if context.get("instrumentSnapshotId") != snapshot["id"]:
        return stop("observation_snapshot_identity_inconsistent")
    if kind != "performance":
        return stop(NON_PERFORMANCE_REASON.get(kind, "observation_unknown"))
    raw = context.get("rawSubmission")
    if not isinstance(raw, dict):
        return stop("raw_submission_missing")
    payload = raw.get("answerPayload")
    response = payload.get("text") if isinstance(payload, dict) and isinstance(payload.get("text"), str) else raw.get("answer")
    # Persisted normalization is strip only, before the separately version-owned
    # criterion normalization. Empty payload text deliberately never falls back.
    if not isinstance(response, str) or response.strip() != attempt.get("user_answer") or raw.get("action") != "answer":
        return stop("raw_submission_inconsistent")
    output["contribution"] = "unjudgeable"
    condition = _json(objective.get("condition_json"), dict)
    output["conditionStatus"], output["conditionDetails"] = _conditions(condition or {}, context)
    if condition is None or not condition or any(not d["predicateSupported"] for d in output["conditionDetails"]):
        output["reasonCodes"].append("condition_contract_unsupported")
    if output["conditionStatus"] != "matched":
        output["reasonCodes"].append("condition_mismatch" if output["conditionStatus"] == "mismatched" else "condition_unknown")
    criterion = _json(objective.get("criterion_json"), dict)
    try:
        if objective["construct_family"] != "retrieval_access":
            raise ValueError("unsupported adapter")
        validate_criterion(criterion)
    except ValueError:
        output["adapterStatus"] = "unsupported"
        return stop("criterion_unsupported", excluded=False)
    output["adapterStatus"] = "retrieval_text_set_v1"
    if len(criterion["requiredElements"]) != 1:
        return stop("response_representation_unsupported", excluded=False)
    # Compare all frozen grounding, not current Chunks or current LU freshness.
    if not material_free and len({s.get("learningUnitId") for s in sources}) != 1:
        return stop("coverage_unproven", excluded=False)
    expected_context = [] if material_free else [
        {k: s.get(k) for k in ("chunkId", "pageStart", "pageEnd", "section", "text")} for s in sources]
    refs = snapshot.get("sourceRefs")
    if (captured != expected_context or not isinstance(refs, list)
            or any(not isinstance(r, dict) or not isinstance(r.get("chunkId"), str) for r in refs)
            or {r["chunkId"] for r in refs} != {s["chunkId"] for s in sources}):
        return stop("coverage_unproven", excluded=False)
    try:
        task = retrieval_task(objective)
    except (ValueError, TypeError, KeyError):
        return stop("instrument_alignment_unproven", excluded=False)
    evaluation = snapshot.get("evaluationCriterion")
    if (not isinstance(evaluation, dict) or evaluation.get("retrievalTask") != task
            or delivery != {"mode": "text", "visibleOptions": [], "stem": task["prompt"]}
            or context.get("deliveredInstrument") != delivery
            or snapshot.get("type") != "concept_recall"
            or snapshot.get("declaredInteractionMode") != "text"
            or snapshot.get("answer") != criterion["requiredElements"][0]["acceptedTexts"][0]
            or snapshot.get("standardTextAnswer") != snapshot["answer"].strip()):
        return stop("instrument_alignment_unproven", excluded=False)
    output["claimScope"] = claim_scope(objective, task)
    if DIMENSION_BY_TASK_SCOPE[task["taskScope"]] != (
            "criterion_text_contract" if material_free else "whole_contract"):
        return stop("instrument_alignment_unproven", excluded=False)
    if not response.strip():
        return stop("retrieval_response_empty", excluded=False)
    output["criterionResult"] = evaluate_text(response, criterion)
    output["reasonCodes"].append("retrieval_response_satisfied" if output["criterionResult"] == "satisfied" else "retrieval_response_not_met")
    if output["conditionStatus"] == "matched":
        output["contribution"] = "supporting" if output["criterionResult"] == "satisfied" else "counter"
    return output


def evidence_ledger_in_connection(conn: sqlite3.Connection, *, objective_version_id: str | None = None) -> list[dict]:
    """SELECT-only helper. One record per PK, preserving every Attempt, never latest-wins."""
    query = """SELECT a.*, q.id AS qid, q.learning_unit_id, q.objective_version_id,
                      q.instrument_snapshot_json
               FROM answer_attempts a JOIN questions q ON q.id = a.question_id"""
    args = ()
    if objective_version_id is not None:
        query += " WHERE q.objective_version_id = ?"
        args = (objective_version_id,)
    query += " ORDER BY a.rowid"
    rows = conn.execute(query, args).fetchall()
    objectives = {}
    results = []
    for row in rows:
        target = row["objective_version_id"]
        if target is not None and target not in objectives:
            found = conn.execute("SELECT * FROM objective_versions WHERE id = ? AND sealed_at IS NOT NULL", (target,)).fetchone()
            objectives[target] = dict(found) if found else None
        question = {"id": row["qid"], "learning_unit_id": row["learning_unit_id"],
                    "objective_version_id": target, "instrument_snapshot_json": row["instrument_snapshot_json"]}
        results.append(interpret_attempt(objective=objectives.get(target), question=question, attempt=dict(row)))
    return results


def read_evidence_ledger(*, db_path: Path | str, objective_version_id: str | None = None) -> list[dict]:
    """Read an existing DB through SQLite's read-only URI, in one consistent read transaction."""
    with closing(get_readonly_connection(db_path)) as conn:
        conn.execute("BEGIN")
        return evidence_ledger_in_connection(conn, objective_version_id=objective_version_id)
