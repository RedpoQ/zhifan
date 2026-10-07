"""Slice 3A: record caller decisions and activity, without choosing actions."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.services.evidence_aggregation_service import claim_profile_in_connection
from app.storage.database import get_connection
from app.storage.goal_objective_repository import (
    get_goal_bindings, get_goal_version, version_set_transaction,
)

DECISION_TRACE_VERSION = "zhifan_decision_trace_v1"
DECISION_BASIS_VERSION = "zhifan_decision_basis_v1"
ACTION_EVENT_VERSION = "zhifan_action_event_v1"


class StaleDecisionBasisError(ValueError):
    """The exact decision-time facts no longer match the prepared basis."""


def canonical_json(value: Any) -> str:
    """Canonical within v1: JSON types, sorted string keys, compact UTF-8 JSON.

    Arrays retain semantic order. No repr, NaN, tuple coercion or non-string keys.
    """
    def validate(item: Any) -> None:
        if type(item) is dict:
            for key, child in item.items():
                if type(key) is not str:
                    raise ValueError("JSON object keys must be strings")
                validate(child)
        elif type(item) is list:
            for child in item:
                validate(child)
        elif item is not None and type(item) not in (str, bool, int, float):
            raise ValueError("value must contain only JSON types")
    validate(value)
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False)


def _text(value: Any, label: str) -> str:
    if type(value) is not str or not value.strip():
        raise ValueError(f"{label} must be nonempty text")
    return value


def _versioned_payload(value: Any, label: str) -> dict:
    if (type(value) is not dict or set(value) != {"formatVersion", "kind", "payload"}
            or type(value["formatVersion"]) is not int or value["formatVersion"] != 1
            or type(value["payload"]) is not dict):
        raise ValueError(f"{label} requires formatVersion=1, kind and an object payload")
    _text(value["kind"], f"{label}.kind")
    return json.loads(canonical_json(value))


def _runtime_context(value: Any) -> dict:
    if (type(value) is not dict
            or set(value) != {"formatVersion", "currentObjectiveVersionId", "constraints"}
            or type(value["formatVersion"]) is not int or value["formatVersion"] != 1
            or type(value["constraints"]) is not dict):
        raise ValueError("runtime context requires v1, explicit current focus (nullable), and constraints")
    if value["currentObjectiveVersionId"] is not None:
        _text(value["currentObjectiveVersionId"], "currentObjectiveVersionId")
    return json.loads(canonical_json(value))


def _provenance(value: Any) -> dict:
    if (type(value) is not dict
            or set(value) != {"formatVersion", "kind", "producer", "version"}
            or type(value["formatVersion"]) is not int or value["formatVersion"] != 1
            or value["kind"] not in ("manual", "test", "policy", "user_override")):
        raise ValueError("producer provenance requires v1, kind, producer and version")
    _text(value["producer"], "producer")
    _text(value["version"], "producer version")
    return json.loads(canonical_json(value))


def _reasons(value: Any) -> list[str]:
    if type(value) is not list:
        raise ValueError("reason codes must be a list")
    return sorted({_text(reason, "reason code") for reason in value})


def _basis_in_connection(conn: sqlite3.Connection, goal_version_id: str, runtime: dict) -> dict:
    goal = get_goal_version(conn, _text(goal_version_id, "goalVersionId"))
    if goal is None:
        raise ValueError("exact sealed GoalVersion not found")
    bindings = sorted(get_goal_bindings(conn, goal_version_id),
                      key=lambda binding: binding["objective_version_id"])
    member_ids = {binding["objective_version_id"] for binding in bindings}
    current = runtime["currentObjectiveVersionId"]
    if current is not None and current not in member_ids:
        raise ValueError("current focus is outside the exact GoalVersion")
    goal_snapshot = dict(goal)
    goal_snapshot["scope"] = json.loads(goal_snapshot.pop("scope_json"))
    return {
        "basisVersion": DECISION_BASIS_VERSION,
        "goalVersion": goal_snapshot, "runtimeContext": runtime,
        "objectives": [{
            "objectiveId": binding["objective_id"],
            "objectiveVersionId": binding["objective_version_id"],
            "claimProfile": claim_profile_in_connection(
                conn, objective_version_id=binding["objective_version_id"]),
        } for binding in bindings],
    }


def _fingerprint(basis: dict) -> str:
    return hashlib.sha256(canonical_json(basis).encode("utf-8")).hexdigest()


def _read_connection(db_path: Path | str) -> sqlite3.Connection:
    conn = sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("BEGIN")
    return conn


def prepare_decision_basis_in_connection(
    conn: sqlite3.Connection, *, goal_version_id: str, runtime_context: dict,
) -> dict:
    """Prepare exact facts using the caller's existing transaction snapshot."""
    if not conn.in_transaction:
        raise ValueError("decision basis requires a transaction")
    basis = _basis_in_connection(conn, goal_version_id, _runtime_context(runtime_context))
    return {"basis": basis, "fingerprint": _fingerprint(basis)}


def prepare_decision_basis(
    *, db_path: Path | str, goal_version_id: str, runtime_context: dict,
) -> dict:
    """Read all exact bound profiles consistently; does not generate candidates."""
    with closing(_read_connection(db_path)) as conn:
        return prepare_decision_basis_in_connection(
            conn, goal_version_id=goal_version_id, runtime_context=runtime_context,
        )


def _candidates(value: Any, basis: dict) -> list[dict]:
    if type(value) is not list or not value:
        raise ValueError("candidate set must be a nonempty list")
    members = {objective["objectiveVersionId"] for objective in basis["objectives"]}
    current = basis["runtimeContext"]["currentObjectiveVersionId"]
    result, ids = [], set()
    for candidate in value:
        if type(candidate) is not dict or set(candidate) != {
            "id", "allocation", "targetObjectiveVersionId", "fromObjectiveVersionId",
            "intervention", "actionSpec",
        }:
            raise ValueError("candidate requires the v1 allocation/action fields")
        candidate = json.loads(canonical_json(candidate))
        identity = _text(candidate["id"], "candidate ID")
        if identity in ids:
            raise ValueError("duplicate candidate ID")
        ids.add(identity)
        allocation = candidate["allocation"]
        target, source = candidate["targetObjectiveVersionId"], candidate["fromObjectiveVersionId"]
        if allocation not in ("SELECT", "SWITCH", "DEFER", "STOP"):
            raise ValueError("unknown allocation")
        for version_id in (target, source):
            if version_id is not None and _text(version_id, "ObjectiveVersion ID") not in members:
                raise ValueError("candidate ObjectiveVersion outside exact GoalVersion")
        if (allocation == "STOP") != (target is None):
            raise ValueError("target required except for STOP")
        if allocation == "SWITCH":
            if source is None or source != current or source == target:
                raise ValueError("SWITCH requires explicit current source and a different target")
        elif source is not None:
            raise ValueError("fromObjectiveVersionId is only valid for SWITCH")
        if allocation in ("SELECT", "SWITCH"):
            if candidate["intervention"] not in ("BUILD", "DIAGNOSE", "VERIFY", "MAINTAIN"):
                raise ValueError("active allocation requires an intervention")
            candidate["actionSpec"] = _versioned_payload(candidate["actionSpec"], "actionSpec")
        elif candidate["intervention"] is not None or candidate["actionSpec"] is not None:
            raise ValueError("DEFER/STOP have no intervention or action")
        result.append(candidate)
    # IDs establish snapshot order, never utility, preference or a winner.
    return sorted(result, key=lambda candidate: candidate["id"])


def _decode_trace(row: sqlite3.Row) -> dict:
    result = dict(row)
    for column, field in (
        ("basis_json", "basis"), ("candidates_json", "candidates"),
        ("action_spec_json", "actionSpec"), ("reason_codes_json", "reasonCodes"),
        ("provenance_json", "provenance"),
    ):
        raw = result.pop(column)
        result[field] = json.loads(raw) if raw is not None else None
    return result


def record_decision(
    *, db_path: Path | str, goal_version_id: str, runtime_context: dict,
    expected_basis_fingerprint: str, candidates: list[dict], selected_candidate_id: str,
    reason_codes: list[str], provenance: dict,
) -> dict:
    """Validate caller selection; reject stale facts within BEGIN IMMEDIATE.

    Only the freshly re-read, matching basis is persisted, never a caller snapshot.
    The database must already be initialized via the normal storage entrypoint.
    """
    with closing(get_connection(db_path)) as conn:
        with version_set_transaction(conn):
            return record_decision_in_connection(
                conn, goal_version_id=goal_version_id, runtime_context=runtime_context,
                expected_basis_fingerprint=expected_basis_fingerprint, candidates=candidates,
                selected_candidate_id=selected_candidate_id, reason_codes=reason_codes,
                provenance=provenance,
            )


def record_decision_in_connection(
    conn: sqlite3.Connection, *, goal_version_id: str, runtime_context: dict,
    expected_basis_fingerprint: str, candidates: list[dict], selected_candidate_id: str,
    reason_codes: list[str], provenance: dict,
) -> dict:
    """Reuse the 3A stale gate within a caller-owned immediate transaction."""
    if not conn.in_transaction:
        raise ValueError("decision write requires a transaction")
    runtime, producer = _runtime_context(runtime_context), _provenance(provenance)
    reasons = _reasons(reason_codes)
    _text(expected_basis_fingerprint, "expected basis fingerprint")
    _text(selected_candidate_id, "selected candidate ID")
    basis = _basis_in_connection(conn, goal_version_id, runtime)
    fingerprint = _fingerprint(basis)
    if fingerprint != expected_basis_fingerprint:
        raise StaleDecisionBasisError("decision basis changed; prepare again")
    candidate_set = _candidates(candidates, basis)
    selected = next((c for c in candidate_set if c["id"] == selected_candidate_id), None)
    if selected is None:
        raise ValueError("selected candidate is missing from candidate set")
    identity = f"decision_{uuid.uuid4().hex}"
    conn.execute(
        """INSERT INTO decision_traces(
           id, trace_version, goal_version_id, basis_json, basis_fingerprint,
           candidates_json, selected_candidate_id, allocation,
           target_objective_version_id, from_objective_version_id, intervention,
           action_spec_json, reason_codes_json, provenance_json, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (identity, DECISION_TRACE_VERSION, goal_version_id, canonical_json(basis),
         fingerprint, canonical_json(candidate_set), selected_candidate_id,
         selected["allocation"], selected["targetObjectiveVersionId"],
         selected["fromObjectiveVersionId"], selected["intervention"],
         canonical_json(selected["actionSpec"]) if selected["actionSpec"] is not None else None,
         canonical_json(reasons), canonical_json(producer), datetime.now(UTC).isoformat()),
    )
    return _decode_trace(conn.execute("SELECT * FROM decision_traces WHERE id=?", (identity,)).fetchone())


def _decode_event(row: sqlite3.Row) -> dict:
    result = dict(row)
    for column, field in (("attempt_ids_json", "attemptIds"),
                          ("reason_codes_json", "reasonCodes"), ("provenance_json", "provenance")):
        result[field] = json.loads(result.pop(column))
    return result


def append_action_event(
    *, db_path: Path | str, decision_trace_id: str, event_type: str,
    attempt_ids: list[str], reason_codes: list[str], provenance: dict,
) -> dict:
    """Append activity facts; never interpret Attempts or update learning state.

    One selected action per trace, one start and at most one terminal event.
    Attempt references are caller attribution, not an effectiveness assertion.
    """
    with closing(get_connection(db_path)) as conn:
        with version_set_transaction(conn):
            return append_action_event_in_connection(
                conn, decision_trace_id=decision_trace_id, event_type=event_type,
                attempt_ids=attempt_ids, reason_codes=reason_codes, provenance=provenance,
            )


def append_action_event_in_connection(
    conn: sqlite3.Connection, *, decision_trace_id: str, event_type: str,
    attempt_ids: list[str], reason_codes: list[str], provenance: dict,
) -> dict:
    """Append through the existing lifecycle guards without committing."""
    if not conn.in_transaction:
        raise ValueError("action event write requires a transaction")
    _text(decision_trace_id, "decision trace ID")
    if event_type not in ("started", "completed", "abandoned"):
        raise ValueError("unknown action event type")
    if type(attempt_ids) is not list:
        raise ValueError("Attempt IDs must be a list")
    attempts = sorted({_text(identity, "Attempt ID") for identity in attempt_ids})
    if len(attempts) != len(attempt_ids) or (event_type == "started" and attempts):
        raise ValueError("Attempt IDs must be distinct and belong to a terminal event")
    producer, reasons = _provenance(provenance), _reasons(reason_codes)
    identity = f"action_event_{uuid.uuid4().hex}"
    conn.execute(
        """INSERT INTO action_events(id, event_version, decision_trace_id, event_type,
           attempt_ids_json, reason_codes_json, provenance_json, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (identity, ACTION_EVENT_VERSION, decision_trace_id, event_type,
         canonical_json(attempts), canonical_json(reasons), canonical_json(producer),
         datetime.now(UTC).isoformat()),
    )
    return _decode_event(conn.execute("SELECT * FROM action_events WHERE id=?", (identity,)).fetchone())


def get_decision_trace(*, db_path: Path | str, decision_trace_id: str) -> dict | None:
    with closing(_read_connection(db_path)) as conn:
        row = conn.execute("SELECT * FROM decision_traces WHERE id=?",
                           (_text(decision_trace_id, "decision trace ID"),)).fetchone()
        return _decode_trace(row) if row is not None else None


def read_decision_history(*, db_path: Path | str, goal_version_id: str) -> list[dict]:
    with closing(_read_connection(db_path)) as conn:
        return [_decode_trace(row) for row in conn.execute(
            "SELECT * FROM decision_traces WHERE goal_version_id=? ORDER BY rowid",
            (_text(goal_version_id, "goalVersionId"),),
        )]


def read_action_events(*, db_path: Path | str, decision_trace_id: str) -> list[dict]:
    with closing(_read_connection(db_path)) as conn:
        return [_decode_event(row) for row in conn.execute(
            "SELECT * FROM action_events WHERE decision_trace_id=? ORDER BY rowid",
            (_text(decision_trace_id, "decision trace ID"),),
        )]
