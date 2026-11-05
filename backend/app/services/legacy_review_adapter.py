"""Read-only union projection over the two legacy review shapes (W6).

Contract: plan §5.5 / A20, ADR ``.logs/review-compat-adr.md`` §2.

What this module does **not** do, on purpose:

* it does not write. There is no status column copied anywhere, no shadow table,
  no "sync" call: the projection is a pure ``SELECT``;
* it does not generate a new identity. ``identity.reviewTaskId`` is exactly
  ``review_tasks.id``; the same task shows the same identity before and after
  this module exists;
* it does not translate ``validated`` into mastery. The unified view carries
  ``mastery: null`` and a ``verification`` block limited to *this round*.

The two shapes keep their own tags and their own state rules:

* ``legacy_weakness``: ``weakness_item_id IS NOT NULL`` - the WeaknessItem
  backed task owned by ``app/services/review_task_service.py``;
* ``legacy_recall``: ``weakness_item_id IS NULL`` - the source-bound self
  retelling owned by ``app/services/recall_service.py``. Its completion row
  writes ``status = awaiting_validation`` with ``validation_result = unknown``
  because the product does not judge recall semantics; the projection reports
  that verbatim.
"""
from __future__ import annotations

import json
from contextlib import closing
from pathlib import Path
from typing import Any

from app.storage.database import get_readonly_connection
from app.storage.legacy_review_repository import (
    count_legacy_verification_attempts,
    get_legacy_review_task_row,
    get_legacy_source_attempt_summary,
    list_legacy_review_task_rows,
)

LEGACY_WEAKNESS = "legacy_weakness"
LEGACY_RECALL = "legacy_recall"

#: Verbatim legacy statuses. They are never rewritten into the new session
#: lifecycle (``prepared`` / ``active`` / ``completed`` / ``abandoned``).
LEGACY_STATUSES = frozenset({"pending", "in_progress", "awaiting_validation", "validated"})


def _json_list(value: object) -> list[dict[str, Any]]:
    if not value:
        return []
    try:
        parsed = json.loads(str(value))
    except json.JSONDecodeError:
        return []
    return [item for item in parsed if isinstance(item, dict)] if isinstance(parsed, list) else []


def _generation_path(value: object) -> str | None:
    if not value:
        return None
    try:
        parsed = json.loads(str(value))
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict):
        return None
    generation = parsed.get("generation")
    path = generation.get("path") if isinstance(generation, dict) else None
    return path if isinstance(path, str) and path else None


def legacy_shape(row: Any) -> str:
    """Tag the shape from the schema's own discriminator, nothing else."""
    return LEGACY_RECALL if row["weakness_item_id"] is None else LEGACY_WEAKNESS


def _verification(row: Any, attempts: int) -> dict[str, Any]:
    """What this round established - explicitly not a mastery claim."""
    status = str(row["status"])
    if status == "validated":
        round_status = "verified_this_round"
    elif status == "awaiting_validation":
        round_status = "awaiting_this_round_check"
    else:
        round_status = "not_checked_this_round"
    return {
        "roundStatus": round_status,
        "legacyStatus": status,
        "result": row["validation_result"],
        "validationCount": int(row["validation_count"] or 0),
        "verificationAttempts": attempts,
        "validatedAt": row["validated_at"],
        # Plan §5.5: an old `validated` is this round's check result, never a
        # permanent mastery upgrade.
        "scope": "this_round",
        "mastery": None,
    }


def _item(row: Any, attempts: int, source_attempt: Any) -> dict[str, Any]:
    shape = legacy_shape(row)
    identity = {
        "reviewTaskId": str(row["id"]),
        "shape": shape,
        "documentId": str(row["document_id"]),
        "learningUnitId": str(row["learning_unit_id"]),
        "questionId": str(row["question_id"]),
    }
    current = row["learning_unit_revision"] == row["document_current_revision"]
    return {
        "source": shape,
        "identity": identity,
        "reviewTaskId": str(row["id"]),
        "originAttemptId": str(row["source_attempt_id"]),
        "legacyStatus": str(row["status"]),
        "documentId": str(row["document_id"]),
        "documentTitle": row["document_title"],
        "learningUnitId": str(row["learning_unit_id"]),
        "learningUnitTitle": row["learning_unit_title"],
        "questionId": str(row["question_id"]),
        "questionStem": row["question_stem"],
        "concept": row["concept"],
        "missingPoint": row["missing_point"],
        "errorReason": row["error_reason"],
        "sourceRefs": _json_list(row["source_refs_json"]),
        "generationPath": _generation_path(row["instrument_snapshot_json"]),
        "createdAt": row["created_at"],
        "startedAt": row["started_at"],
        "actionCompletedAt": row["action_completed_at"],
        "verification": _verification(row, attempts),
        "mastery": None,
        "capabilityConclusion": None,
        "scopeCurrent": bool(current),
        "readOnly": True,
        # The only legal way to move a legacy task is the original service; the
        # projection hands out the call target instead of performing a write.
        "transform": {
            "owner": "review_task_service" if shape == LEGACY_WEAKNESS else "recall_service",
            "note": "旧任务状态只由原服务更改；此投影不写入、不复制状态。",
        },
        "originAttempt": None
        if source_attempt is None
        else {
            "attemptId": source_attempt["id"],
            "result": source_attempt["result"],
            "createdAt": source_attempt["created_at"],
        },
    }


def list_legacy_review_items(
    *, db_path: Path | str, document_id: str | None = None, limit: int = 100
) -> dict[str, Any]:
    """Both legacy shapes in one read-only list. Nothing is written."""
    with closing(get_readonly_connection(db_path)) as conn:
        conn.execute("BEGIN;")
        rows = list_legacy_review_task_rows(
            conn, document_id=document_id, limit=max(1, min(int(limit), 200))
        )
        items = [
            _item(
                row,
                count_legacy_verification_attempts(conn, str(row["id"])),
                get_legacy_source_attempt_summary(conn, str(row["source_attempt_id"])),
            )
            for row in rows
        ]
    counts = {LEGACY_WEAKNESS: 0, LEGACY_RECALL: 0}
    for item in items:
        counts[item["source"]] += 1
    return {
        "items": items,
        "counts": counts,
        "readOnly": True,
        # `review_tasks` stays the single owner of legacy state; the union view
        # keeps no second copy, so a state change needs no synchronization.
        "copiedState": False,
        "legacyStatuses": sorted(LEGACY_STATUSES),
        "mastery": None,
    }


def get_legacy_review_item(*, review_task_id: str, db_path: Path | str) -> dict[str, Any] | None:
    with closing(get_readonly_connection(db_path)) as conn:
        conn.execute("BEGIN;")
        row = get_legacy_review_task_row(conn, review_task_id)
        if row is None:
            return None
        return _item(
            row,
            count_legacy_verification_attempts(conn, review_task_id),
            get_legacy_source_attempt_summary(conn, str(row["source_attempt_id"])),
        )


__all__ = [
    "LEGACY_RECALL",
    "LEGACY_STATUSES",
    "LEGACY_WEAKNESS",
    "get_legacy_review_item",
    "legacy_shape",
    "list_legacy_review_items",
]
