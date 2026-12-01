"""Answer-time WeaknessItem writes and the one Question scope they need.

A ``weakness_items`` row belongs to a LearningUnit. A material-free Instrument
(#286) names no LearningUnit at all, so it can own no unit-scoped WeaknessItem:
the failed criterion or the hint dependency stays a fact of the Attempt and its
Evidence, and no row is inserted with no owner. Callers branch on
:func:`weakness_scope` instead of letting a NULL identity become the string
``"None"`` or a NOT NULL failure.

Weakness review status, card lifecycle and queue reads stay with their own
domains; this module owns only the two answer-time writes and the scope decision
they share.
"""
from __future__ import annotations

import json
import uuid
from typing import Any

from app.models.answer_submission import EVIDENCE_FAILED_CRITERION
from app.storage.repositories import (
    find_weakness_item_for_question,
    insert_weakness_item,
    update_weakness_item,
    update_weakness_review_status,
)

#: The Question names a LearningUnit, so a WeaknessItem can belong to it.
UNIT_SCOPED = "unit_scoped"
#: Reason: the Question names no LearningUnit (a material-free Instrument), so
#: there is no unit-scoped WeaknessItem for this submission's weakness fact.
NO_UNIT_SCOPE = "no_learning_unit_scope"


def weakness_scope(question_row: Any) -> str:
    """Which WeaknessItem scope this Question can own.

    ``NO_UNIT_SCOPE`` is a definition, not a degraded unit: the instrument was
    designed without material, and inventing a LearningUnit to hold a weakness
    row would be a claim the Objective never made.
    """
    return NO_UNIT_SCOPE if question_row["learning_unit_id"] is None else UNIT_SCOPED


def write_failed_criterion_weakness(
    conn: Any,
    *,
    question_row: Any,
    learning_unit_row: Any,
    attempt_id: str,
    judgment: Any,
    source_refs: list,
    timestamp: str,
) -> str | None:
    """Insert or refresh the failed-criterion row; ``None`` without a unit scope.

    The Attempt is already persisted by the caller. A Question with no unit scope
    keeps that Attempt and its Evidence as the whole record of the failure.
    """
    if weakness_scope(question_row) != UNIT_SCOPED:
        return None
    learning_unit_id = question_row["learning_unit_id"]
    document_id = learning_unit_row["document_id"] if learning_unit_row else ""
    missing_point = judgment.missing_points[0] if judgment.missing_points else ""
    source_refs_json = json.dumps(source_refs, ensure_ascii=False)
    existing = find_weakness_item_for_question(
        conn,
        document_id=document_id,
        learning_unit_id=learning_unit_id,
        question_id=question_row["id"],
    )
    if existing is not None:
        weakness_item_id = existing["id"]
        update_weakness_item(
            conn,
            id=weakness_item_id,
            attempt_id=attempt_id,
            missing_point=missing_point,
            error_reason=judgment.error_reason,
            source_refs_json=source_refs_json,
            updated_at=timestamp,
            evidence_type=EVIDENCE_FAILED_CRITERION,
        )
        update_weakness_review_status(
            conn,
            weakness_item_id=weakness_item_id,
            review_status="pending",
            updated_at=timestamp,
        )
        return weakness_item_id
    weakness_item_id = f"weakness-{uuid.uuid4().hex[:12]}"
    insert_weakness_item(
        conn,
        id=weakness_item_id,
        document_id=document_id,
        learning_unit_id=learning_unit_id,
        question_id=question_row["id"],
        attempt_id=attempt_id,
        concept=question_row["stem"][:100],
        missing_point=missing_point,
        error_reason=judgment.error_reason,
        source_refs_json=source_refs_json,
        review_status="pending",
        created_at=timestamp,
        updated_at=timestamp,
        evidence_type=EVIDENCE_FAILED_CRITERION,
    )
    return weakness_item_id
