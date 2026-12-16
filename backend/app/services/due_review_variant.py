"""Explicit, source-grounded transfer questions for one due-card snapshot."""
from __future__ import annotations

import json
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from app.models.question_delivery import judgment_proposition
from app.services import model_access
from app.services.answer_service import is_locally_judgeable_question
from app.services.due_review_submission import (
    TRANSFER_GENERATION_PATH,
    due_review_variant_matches_card,
    select_transfer_anchor,
    variant_question_id,
)
from app.services.question_service import (
    GeneratedQuestion,
    generate_questions_for_learning_unit_result,
    save_questions_in_connection,
)
from app.services.release_projection_service import (
    DueReview,
    ReleaseReviewCardError,
    read_due_review_card,
    review_card_eligible_in_connection,
)
from app.storage import connection, readonly_connection
from app.storage.repositories import get_learning_unit, get_question, list_questions


@dataclass(frozen=True, slots=True)
class DueReviewVariantResult:
    card: DueReview
    question: Any


class DueReviewVariantError(ValueError):
    def __init__(self, kind: Literal["candidate_rejected", "llm_failed"]) -> None:
        super().__init__(kind)
        self.kind = kind


def _json_object(value: object) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if not value:
        return {}
    try:
        parsed = json.loads(str(value))
    except (TypeError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _json_list(value: object) -> list[dict[str, Any]]:
    if not value:
        return []
    try:
        parsed = json.loads(str(value))
    except (TypeError, json.JSONDecodeError):
        return []
    return [item for item in parsed if isinstance(item, dict)] if isinstance(parsed, list) else []


def _normalized_stem(stem: str) -> str:
    return " ".join(stem.split()).casefold()


def _saved_variant(conn: Any, card: DueReview) -> Any | None:
    if card.learning_unit_id is None or card.material_state != "current":
        # A transfer question is generated from one unit's current material. An
        # Objective target that names no unit has no unit grounding to vary, so it
        # never has a saved variant either.
        return None
    row = get_question(conn, variant_question_id(card.card_id, card.due_at))
    if (
        row is None
        or row["learning_unit_id"] != card.learning_unit_id
        or not is_locally_judgeable_question(row)
    ):
        return None
    snapshot = _json_object(row["instrument_snapshot_json"])
    unit = get_learning_unit(conn, card.learning_unit_id)
    if (
        unit is None
        or snapshot.get("documentId") != unit["document_id"]
        or snapshot.get("contentRevisionId") != unit["content_revision_id"]
        or snapshot.get("generation") != {"path": TRANSFER_GENERATION_PATH, "version": "question_generation_v1"}
        or not due_review_variant_matches_card(row, card.card_id, card.due_at)
    ):
        return None
    return row


def read_saved_due_review_variant(conn: Any, card: DueReview) -> Any | None:
    """Read-only reuse for GET; identity and current revision must both match."""
    row = _saved_variant(conn, card)
    if row is None:
        return None
    if not review_card_eligible_in_connection(
        conn, card.card_id, card.learning_unit_id,
        expected_due_at=card.due_at,
        question_objective_version_id=card.objective_version_id,
        now=datetime.now(UTC),
        require_current_material=True,
    ):
        return None
    return row


def _transfer_instruction(anchor: Any | None) -> str:
    anchor_text = "No prior judged question; use the unit's current key points as the knowledge rule."
    if anchor is not None:
        anchor_text = (
            f"Anchor question: {anchor['stem']}\n"
            f"Anchor standard answer: {anchor['answer']}\n"
            "Preserve the anchor's concept or knowledge rule, not its wording or scenario."
        )
    return (
        "Create exactly one binary judgment transfer question. "
        "Put the same knowledge rule in a materially different real-world scenario. "
        "The proposition itself must not contain the words 正确 or 错误, reveal the truth value, "
        "or repeat the anchor stem. Use only the supplied current source grounding. "
        + anchor_text
    )


def _candidate_is_admissible(
    conn: Any,
    candidate: GeneratedQuestion,
    *,
    card: DueReview,
    anchor: Any | None,
) -> bool:
    proposition = judgment_proposition(candidate.stem)
    if candidate.type != "judgment" or proposition is None:
        return False
    if "正确" in proposition or "错误" in proposition:
        return False
    stems = {_normalized_stem(str(row["stem"])) for row in list_questions(conn, card.learning_unit_id)}
    if _normalized_stem(candidate.stem) in stems:
        return False
    if anchor is not None:
        anchor_chunks = {str(ref.get("chunkId")) for ref in _json_list(anchor["source_refs_json"])}
        if anchor_chunks and not anchor_chunks.intersection(ref["chunkId"] for ref in candidate.source_refs):
            return False
    return True


def _require_card(card_id: str, expected_due_at: str, db_path: Path | str) -> DueReview:
    card = read_due_review_card(card_id, db_path=db_path)
    if card is None or card.due_at != expected_due_at:
        raise ReleaseReviewCardError("复查卡片或到期时间已变化。")
    return card


def create_due_review_variant(
    card_id: str,
    expected_due_at: str,
    *,
    db_path: Path | str,
) -> DueReviewVariantResult:
    """Generate outside the write transaction, then recheck and save idempotently."""
    card = _require_card(card_id, expected_due_at, db_path)
    if card.learning_unit_id is None:
        raise ReleaseReviewCardError("无资料目标的复习卡不支持换境题生成。")
    if card.material_state != "current":
        raise ReleaseReviewCardError(
            "资料已重新解析且内容一致；保留修订不支持换境题，请回到当前版本。"
        )
    with readonly_connection(db_path) as conn:
        conn.execute("BEGIN")
        saved = read_saved_due_review_variant(conn, card)
        if saved is not None:
            return DueReviewVariantResult(card, saved)
        anchor = select_transfer_anchor(conn, card.learning_unit_id)

    # No session id: a transfer question is keyed by the review card and built from
    # the card's learning unit, not from any dialogue -- the review session around
    # it is an activity, not a conversation with the model. The client keeps
    # ``provider_headers``' process-wide id (#520).
    client = model_access.require_client()[0]
    generated = generate_questions_for_learning_unit_result(
        card.learning_unit_id,
        db_path=db_path,
        max_questions=1,
        llm_client=client,
        generation_instruction=_transfer_instruction(anchor),
    )
    if not generated.questions:
        raise DueReviewVariantError(
            "candidate_rejected" if generated.strategy == "llm_rejected" else "llm_failed"
        )
    candidate = generated.questions[0]
    criterion = dict(candidate.evaluation)
    criterion["transfer"] = {"cardId": card.card_id, "reviewDueAt": card.due_at}
    candidate = replace(
        candidate,
        id=variant_question_id(card.card_id, card.due_at),
        generation_path=TRANSFER_GENERATION_PATH,
        evaluation=criterion,
    )

    with connection(db_path) as conn:
        try:
            conn.execute("BEGIN IMMEDIATE")
            saved = _saved_variant(conn, card)
            if not review_card_eligible_in_connection(
                conn, card.card_id, card.learning_unit_id,
                expected_due_at=expected_due_at,
                question_objective_version_id=card.objective_version_id,
                now=datetime.now(UTC),
                require_current_material=True,
            ):
                raise ReleaseReviewCardError("复查卡片或到期时间已变化。")
            if saved is not None:
                return DueReviewVariantResult(card, saved)
            if get_question(conn, candidate.id) is not None:
                raise DueReviewVariantError("candidate_rejected")
            if not _candidate_is_admissible(conn, candidate, card=card, anchor=anchor):
                raise DueReviewVariantError("candidate_rejected")
            save_questions_in_connection(conn, [candidate])
            saved = get_question(conn, candidate.id)
            if saved is None:
                raise RuntimeError("transfer question was not persisted")
            return DueReviewVariantResult(card, saved)
        except Exception:
            conn.rollback()
            raise
