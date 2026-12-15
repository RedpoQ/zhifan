"""Bounded exact-version evidence summary for the coach learning snapshot.

The summary is a read-only projection of
``app.services.evidence_aggregation_service.read_claim_profile``. It owns no
judgement rule of its own: supporting and counter Attempts are copied as the
aggregation owner reported them, including both booleans when they coexist,
and an old version is never substituted for the thread's current pointer.
"""

from __future__ import annotations

from pathlib import Path

from app.services import evidence_aggregation_service

SOURCE = "app.services.evidence_aggregation_service.read_claim_profile"
STATE_READY = "ready"
STATE_NOT_PROVIDED = "not_provided"
STATE_MISSING = "missing"
REASON_NO_OBJECTIVE_VERSION = "thread_has_no_objective_version"
REASON_OBJECTIVE_VERSION_UNAVAILABLE = "objective_version_unavailable"
MISSING_OBJECTIVE_VERSION = "objectiveVersionId"
MAX_EVIDENCE_ATTEMPT_IDS = 8


def _summary(
    *,
    as_of: str,
    state: str,
    reason: str | None,
    objective_version_id: str | None,
    missing: list[str],
    limitations: list[str],
) -> dict[str, object]:
    return {
        "source": SOURCE,
        "timestamp": as_of,
        "state": state,
        "reason": reason,
        "objectiveVersionId": objective_version_id,
        "profileVersion": None,
        "interpretationVersion": None,
        "supported": None,
        "contested": None,
        "supportingCount": None,
        "counterCount": None,
        "supportingAttemptIds": [],
        "counterAttemptIds": [],
        "supportingOmitted": None,
        "counterOmitted": None,
        "unjudgeableCount": None,
        "excludedCount": None,
        "coverageStatus": None,
        "relevantUnobserved": None,
        "requiredDimensions": [],
        "unobservedDimensions": [],
        "coverageReasonCodes": [],
        "missing": missing,
        "limitations": limitations,
    }


def project_objective_evidence(
    *,
    db_path: Path | str,
    objective_version_id: str | None,
    as_of: str,
) -> dict[str, object]:
    """Project the exact sealed version's profile, or an explicit missing state."""

    identifier = (
        objective_version_id.strip()
        if isinstance(objective_version_id, str)
        else ""
    )
    if not identifier:
        return _summary(
            as_of=as_of,
            state=STATE_NOT_PROVIDED,
            reason=REASON_NO_OBJECTIVE_VERSION,
            objective_version_id=None,
            missing=[MISSING_OBJECTIVE_VERSION],
            limitations=[],
        )
    try:
        profile = evidence_aggregation_service.read_claim_profile(
            db_path=db_path, objective_version_id=identifier
        )
    except ValueError:
        return _summary(
            as_of=as_of,
            state=STATE_MISSING,
            reason=REASON_OBJECTIVE_VERSION_UNAVAILABLE,
            objective_version_id=identifier,
            missing=[REASON_OBJECTIVE_VERSION_UNAVAILABLE],
            limitations=[REASON_OBJECTIVE_VERSION_UNAVAILABLE],
        )
    supporting = list(profile["supportingAttemptIds"])
    counter = list(profile["counterAttemptIds"])
    unobserved = list(profile["unobservedDimensions"] or [])
    return {
        "source": SOURCE,
        "timestamp": as_of,
        "state": STATE_READY,
        "reason": None,
        "objectiveVersionId": profile["objectiveVersionId"],
        "profileVersion": profile["profileVersion"],
        "interpretationVersion": profile["interpretationVersion"],
        "supported": bool(profile["supported"]),
        "contested": bool(profile["contested"]),
        "supportingCount": len(supporting),
        "counterCount": len(counter),
        "supportingAttemptIds": supporting[:MAX_EVIDENCE_ATTEMPT_IDS],
        "counterAttemptIds": counter[:MAX_EVIDENCE_ATTEMPT_IDS],
        "supportingOmitted": max(0, len(supporting) - MAX_EVIDENCE_ATTEMPT_IDS),
        "counterOmitted": max(0, len(counter) - MAX_EVIDENCE_ATTEMPT_IDS),
        "unjudgeableCount": len(profile["unjudgeableRecords"]),
        "excludedCount": len(profile["excludedRecords"]),
        "coverageStatus": profile["coverageStatus"],
        "relevantUnobserved": profile["relevantUnobserved"],
        "requiredDimensions": list(profile["requiredDimensions"] or []),
        "unobservedDimensions": unobserved,
        "coverageReasonCodes": list(profile["coverageReasonCodes"]),
        "missing": unobserved,
        "limitations": list(profile["limitations"]),
    }


__all__ = [
    "MAX_EVIDENCE_ATTEMPT_IDS",
    "REASON_NO_OBJECTIVE_VERSION",
    "REASON_OBJECTIVE_VERSION_UNAVAILABLE",
    "SOURCE",
    "STATE_MISSING",
    "STATE_NOT_PROVIDED",
    "STATE_READY",
    "project_objective_evidence",
]
