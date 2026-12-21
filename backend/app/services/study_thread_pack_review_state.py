"""Own the needs-review and cleared-independently state machine of pack items.

The state is derived from the append-only learning-observation log: a coach
direct reveal puts an item into ``needs_review``, a retained retest refreshes
its latest exposure, and only a first unaided correct retest variant submission
clears it to ``cleared_independently``. The transition rule lives in
``evaluate_retest_transition`` and nowhere else; the read projection folds the
same committed observations without writing.
"""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.services.hint_state_projection import hint_fingerprint_fields
from app.services.study_thread_common import (
    MAX_ID_LENGTH,
    StudyThreadError,
    load_json,
    now_iso,
    optional_text,
    require_id,
    require_thread,
    writable_thread_connection,
)
from app.services.study_thread_receipts import (
    fingerprint_payload,
    replay_receipt,
    require_key,
    store_receipt,
)
from app.storage.repositories import get_question
from app.storage.study_thread_repository import list_pack_retest_variant_receipts

COACH_REVEAL_METHOD = "practice_pack_coach_reveal"
COACH_REVEAL_TAG = "coach_revealed_needs_review"
HINT_EXPOSURE_METHOD = "practice_pack_hint_exposure"
HINT_EXPOSURE_TAG = "hint_exposed"
PACK_ACTIVITY_PREFIX = "activity-pack-"
RETEST_SUBMIT_METHOD = "practice_pack_retest_variant_submit"
RETEST_SUBMIT_COMMAND = "submit_practice_pack_retest_variant"
REVIEW_STATE_NEEDS_REVIEW = "needs_review"
REVIEW_STATE_CLEARED_INDEPENDENTLY = "cleared_independently"
REVIEW_STATE_NONE = "none"
RETEST_CLEARED_TAG = "independently_cleared"
RETEST_RETAINED_TAG = "needs_review_retained"


@dataclass(frozen=True, slots=True)
class ReviewEvent:
    item_id: str
    outcome: str
    occurred_at: str
    coach_revealed: bool


def pack_activity_id(thread_id: str) -> str:
    """The activity row every practice-pack observation is filed under."""
    return f"{PACK_ACTIVITY_PREFIX}{thread_id}"


def evaluate_retest_transition(
    *, first: bool, unaided: bool, result: str
) -> str:
    """The single transition rule between needs-review and cleared-independently."""
    if first is True and unaided is True and result == "correct":
        return REVIEW_STATE_CLEARED_INDEPENDENTLY
    return REVIEW_STATE_NEEDS_REVIEW


def _details(row: Mapping[str, Any]) -> dict[str, Any] | None:
    try:
        parsed = json.loads(row["details_json"] or "{}")
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _item_id(details: Mapping[str, Any]) -> str | None:
    item_id = details.get("itemId")
    if not isinstance(item_id, str) or not item_id:
        return None
    return item_id


def review_event(row: Mapping[str, Any]) -> ReviewEvent | None:
    """The review-state fact one committed observation states, if it states one."""
    method = str(row["method"] or "")
    details = _details(row)
    if details is None:
        return None
    item_id = _item_id(details)
    if item_id is None:
        return None
    occurred_at = str(row["occurred_at"] or "")
    if method == COACH_REVEAL_METHOD:
        if details.get("independentMastery") is not False:
            return None
        if details.get("answerExposure") != "exposed":
            return None
        return ReviewEvent(
            item_id=item_id,
            outcome=REVIEW_STATE_NEEDS_REVIEW,
            occurred_at=occurred_at,
            coach_revealed=True,
        )
    if method != RETEST_SUBMIT_METHOD:
        return None
    outcome = details.get("reviewState")
    if outcome not in (
        REVIEW_STATE_CLEARED_INDEPENDENTLY,
        REVIEW_STATE_NEEDS_REVIEW,
    ):
        tag = details.get("tag")
        if tag == RETEST_CLEARED_TAG:
            outcome = REVIEW_STATE_CLEARED_INDEPENDENTLY
        elif tag == RETEST_RETAINED_TAG:
            outcome = REVIEW_STATE_NEEDS_REVIEW
        else:
            return None
    return ReviewEvent(
        item_id=item_id,
        outcome=str(outcome),
        occurred_at=occurred_at,
        coach_revealed=False,
    )


def fold_review_states(
    rows: list[sqlite3.Row] | list[Mapping[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Fold committed review observations, oldest first, into item states.

    ``rows`` is the newest-first list the activity owner returns; reversing it
    reproduces append order so a later reveal or clear always wins.
    """
    states: dict[str, dict[str, Any]] = {}
    for row in reversed(list(rows)):
        event = review_event(row)
        if event is None:
            continue
        current = states.get(event.item_id) or {
            "needsReview": False,
            "coachRevealed": False,
            "lastRevealedAt": None,
            "reviewState": REVIEW_STATE_NONE,
        }
        if event.outcome == REVIEW_STATE_CLEARED_INDEPENDENTLY:
            states[event.item_id] = {
                **current,
                "needsReview": False,
                "coachRevealed": False,
                "reviewState": REVIEW_STATE_CLEARED_INDEPENDENTLY,
            }
            continue
        states[event.item_id] = {
            **current,
            "needsReview": True,
            "coachRevealed": bool(current["coachRevealed"]) or event.coach_revealed,
            "lastRevealedAt": event.occurred_at or current["lastRevealedAt"],
            "reviewState": REVIEW_STATE_NEEDS_REVIEW,
        }
    return states


def retest_variant_attempted(
    rows: list[sqlite3.Row] | list[Mapping[str, Any]], variant_id: str
) -> bool:
    """Whether this retest variant already has a committed submission attempt."""
    for row in rows:
        if str(row["method"] or "") != RETEST_SUBMIT_METHOD:
            continue
        details = _details(row)
        if details is None:
            continue
        if details.get("variantId") == variant_id:
            return True
    return False


def _find_variant_receipt(
    conn: sqlite3.Connection,
    *,
    thread_id: str,
    source_item_id: str,
    variant_id: str,
) -> dict[str, Any]:
    for row in list_pack_retest_variant_receipts(
        conn, thread_id=thread_id, item_id=source_item_id
    ):
        result = load_json(row["result_json"], None)
        if (
            isinstance(result, dict)
            and str(result.get("variantId") or "") == variant_id
        ):
            return result
    raise StudyThreadError(
        "RESOURCE_NOT_FOUND",
        "复测题不存在或不属于这道题。",
        404,
        details={
            "threadId": thread_id,
            "itemId": source_item_id,
            "variantId": variant_id,
        },
    )


def _question_options(question_row: sqlite3.Row) -> tuple[dict[str, str], set[str]]:
    try:
        raw_options = json.loads(question_row["options_json"] or "[]")
    except (TypeError, ValueError):
        raw_options = []
    try:
        raw_correct = json.loads(question_row["correct_answers_json"] or "[]")
    except (TypeError, ValueError):
        raw_correct = []
    options: dict[str, str] = {}
    if isinstance(raw_options, list):
        for raw_option in raw_options:
            if not isinstance(raw_option, Mapping):
                continue
            key = str(raw_option.get("key") or "").strip()
            text = str(raw_option.get("text") or "").strip()
            if key and text:
                options[key] = text
    correct = (
        {str(key).strip() for key in raw_correct if str(key).strip()}
        if isinstance(raw_correct, list)
        else set()
    )
    return options, correct


def _variant_judge_item(
    *, variant: Mapping[str, Any], question_row: sqlite3.Row
) -> dict[str, Any]:
    kind = str(variant.get("kind") or "")
    item_id = str(variant.get("itemId") or "")
    question_id = str(variant.get("questionId") or "")
    prompt = str(variant.get("prompt") or "")
    if not kind or not item_id or not question_id or not prompt:
        raise StudyThreadError("RESOURCE_NOT_FOUND", "复测题身份不完整。", 404)
    if str(question_row["id"]) != question_id:
        raise StudyThreadError("RESOURCE_NOT_FOUND", "复测题与标准答案不一致。", 404)
    if kind == "short_answer":
        return {
            "itemId": item_id,
            "questionId": question_id,
            "kind": kind,
            "prompt": prompt,
            "options": [],
            "answer": str(question_row["answer"] or ""),
            "noteTakeaway": None,
        }
    option_texts, correct_keys = _question_options(question_row)
    raw_variant_options = variant.get("options")
    if not isinstance(raw_variant_options, list) or not correct_keys:
        raise StudyThreadError("RESOURCE_NOT_FOUND", "复测题缺少可判定的选项集。", 404)
    explanation = str(question_row["explanation"] or "")
    options: list[dict[str, Any]] = []
    explanation_attached = False
    for raw_option in raw_variant_options:
        if not isinstance(raw_option, Mapping):
            continue
        key = str(raw_option.get("key") or "").strip()
        label = option_texts.get(key) or str(raw_option.get("label") or "").strip()
        if not key or not label:
            continue
        is_correct = key in correct_keys
        option_explanation = ""
        if is_correct and not explanation_attached:
            option_explanation = explanation
            explanation_attached = True
        options.append(
            {
                "key": key,
                "label": label,
                "isCorrect": is_correct,
                "explanation": option_explanation,
            }
        )
    if len(options) < 2 or not any(option["isCorrect"] for option in options):
        raise StudyThreadError("RESOURCE_NOT_FOUND", "复测题选项无法判题。", 404)
    return {
        "itemId": item_id,
        "questionId": question_id,
        "kind": kind,
        "prompt": prompt,
        "options": options,
        "noteTakeaway": None,
    }


def submit_retest_variant(
    thread_id: str,
    item_id: str,
    variant_id: str,
    *,
    db_path: Path | str,
    idempotency_key: str,
    selected_key: str | None = None,
    selected_keys: list[str] | None = None,
    text: str | None = None,
    hint_used: bool | None = None,
) -> dict[str, Any]:
    """Judge one saved retest variant and apply the review-state transition.

    The Attempt, observation, review schedule and command receipt commit in one
    transaction. Only the first unaided correct submission clears the source
    item to ``cleared_independently``; wrong, hinted or repeated attempts retain
    ``needs_review`` and refresh the latest exposure. Any failure rolls the whole
    transaction back, so the source item is never half-cleared.
    """
    from app.services.study_thread_pack_exposure import pack_exposure_index
    from app.services.study_thread_pack_items import (
        PACK_KIND_SHORT_ANSWER,
        submit_pack_answer_in_tx,
    )
    from app.services.study_thread_pack_submission import (
        answered_text,
        pack_group_hint_shown,
        record_observation_in_tx,
        schedule_answer_in_tx,
        submission_facts,
        submission_receipt,
    )
    from app.services.study_thread_practice_pack import (
        find_pack_item,
        load_current_pack,
    )
    from app.storage.activity_repository import list_activity_observations

    identifier = require_id(thread_id, what="学习线程标识")
    source_identifier = require_id(item_id, what="题包题目标识")
    variant_identifier = require_id(variant_id, what="复测题标识")
    key = require_key(idempotency_key)
    single = optional_text(
        selected_key,
        code="INVALID_RESPONSE",
        message="所选选项不能为空。",
        max_length=MAX_ID_LENGTH,
    )
    requested_keys = [
        str(value).strip() for value in (selected_keys or []) if str(value).strip()
    ]
    if single is not None and requested_keys:
        raise StudyThreadError(
            "INVALID_RESPONSE", "所选选项只接受一种提交形状。", 422
        )
    keys = [single] if single is not None else requested_keys
    answer_text = (text or "").strip()
    if not keys and not answer_text:
        raise StudyThreadError(
            "INVALID_RESPONSE", "复测题必须提交所选选项或作答文本。", 422
        )
    fingerprint = fingerprint_payload(
        {
            "op": RETEST_SUBMIT_COMMAND,
            "threadId": identifier,
            "itemId": source_identifier,
            "variantId": variant_identifier,
            "selectedKey": single,
            "selectedKeys": requested_keys,
            "text": answer_text,
            **hint_fingerprint_fields(hint_used),
        }
    )
    timestamp = now_iso()

    with writable_thread_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        replayed = replay_receipt(conn, key, fingerprint)
        if replayed is not None:
            return replayed
        thread = require_thread(conn, identifier)
        target, pack = load_current_pack(conn, thread)
        find_pack_item(pack, source_identifier)
        receipt = _find_variant_receipt(
            conn,
            thread_id=identifier,
            source_item_id=source_identifier,
            variant_id=variant_identifier,
        )
        pack_id = str(pack.get("packId") or "") or None
        source_pack_id = receipt.get("sourcePackId")
        if (
            source_pack_id is not None
            and pack_id is not None
            and str(source_pack_id) != str(pack_id)
        ):
            raise StudyThreadError(
                "RESOURCE_CHANGED", "题包内容已变化，请重新读取后再试。", 409
            )
        exposure = pack_exposure_index(conn, identifier)
        if not exposure.get(source_identifier, {}).get("needsReview"):
            raise StudyThreadError(
                "PRACTICE_PACK_ITEM_NOT_NEEDS_REVIEW",
                "这道题当前不需要回看，不能提交复测核销。",
                409,
                details={"threadId": identifier, "itemId": source_identifier},
            )
        question_id = str(receipt.get("questionId") or "")
        question_row = get_question(conn, question_id) if question_id else None
        if question_row is None:
            raise StudyThreadError(
                "RESOURCE_NOT_FOUND", "复测题的标准答案不存在。", 404
            )
        variant = receipt.get("variant")
        if not isinstance(variant, Mapping):
            raise StudyThreadError("RESOURCE_NOT_FOUND", "复测题内容不完整。", 404)
        judge_item = _variant_judge_item(variant=variant, question_row=question_row)
        is_short = str(judge_item["kind"]) == PACK_KIND_SHORT_ANSWER
        if is_short:
            if keys:
                raise StudyThreadError(
                    "INVALID_RESPONSE", "这道题需要作答文本，不提交选项。", 422
                )
            if not answer_text:
                raise StudyThreadError(
                    "INVALID_RESPONSE", "这道题需要作答文本。", 422
                )
            selected: list[dict[str, Any]] = []
            correct: list[dict[str, Any]] = []
        else:
            if answer_text:
                raise StudyThreadError(
                    "INVALID_RESPONSE", "这道题是选择题，不提交作答文本。", 422
                )
            selected, correct = submission_facts(judge_item, selected_keys=keys)
        effective_hint_used: bool | None = (
            True if pack_group_hint_shown(conn, identifier, pack) else hint_used
        )
        hint = effective_hint_used is True
        first = not retest_variant_attempted(
            list_activity_observations(conn, pack_activity_id(identifier)),
            variant_identifier,
        )
        answer_result = submit_pack_answer_in_tx(
            conn,
            item=judge_item,
            selected_keys=tuple(str(option["key"]) for option in selected),
            text=answer_text,
            hint_used=effective_hint_used,
            sync_weakness=not is_short,
            idempotency_key=key,
            timestamp=timestamp,
        )
        if answer_result is None:
            raise StudyThreadError(
                "RESOURCE_NOT_FOUND", "复测题关联的题目不存在。", 404
            )
        result = answer_result.result
        unaided = effective_hint_used is not True
        transition = evaluate_retest_transition(
            first=first, unaided=unaided, result=result
        )
        wrong_or_hint = (result == "wrong" or hint) and not is_short
        observation_id = record_observation_in_tx(
            conn,
            thread_id=identifier,
            item={
                "itemId": source_identifier,
                "questionId": question_id,
                "kind": str(judge_item["kind"]),
                "prompt": str(judge_item["prompt"]),
            },
            pack_id=pack_id,
            selected_label=answered_text(
                judge_item, selected=selected, text=answer_text
            ),
            hint_used=effective_hint_used,
            idempotency_key=key,
            timestamp=timestamp,
            method=RETEST_SUBMIT_METHOD,
            extra_details={
                "sourceItemId": source_identifier,
                "variantId": variant_identifier,
                "variantItemId": str(judge_item["itemId"]),
                "sourcePackId": pack_id,
                "result": result,
                "judged": not is_short,
                "firstAttempt": first,
                "unaided": unaided,
                "independentMastery": (
                    transition == REVIEW_STATE_CLEARED_INDEPENDENTLY
                ),
                "reviewState": transition,
                "tag": (
                    RETEST_CLEARED_TAG
                    if transition == REVIEW_STATE_CLEARED_INDEPENDENTLY
                    else RETEST_RETAINED_TAG
                ),
            },
        )
        review = None
        if wrong_or_hint:
            review = schedule_answer_in_tx(
                conn,
                unit_id=target.unit_id,
                objective_version_id=target.objective_version_id,
                attempt_id=answer_result.attempt_id,
                hint_used=hint,
                replayed=answer_result.replayed,
            )
        result_payload = submission_receipt(
            item=judge_item,
            thread_id=identifier,
            pack_id=pack_id,
            unit_id=target.unit_id,
            objective_version_id=target.objective_version_id,
            selected=selected,
            correct=correct,
            answer_text=answer_text,
            result=result,
            hint_used=effective_hint_used,
            weakness_item_id=answer_result.weakness_item_id,
            weakness_evidence=answer_result.weakness_evidence,
            observation_id=observation_id,
            attempt_id=answer_result.attempt_id,
            review=review,
        )
        exposure_after = pack_exposure_index(conn, identifier).get(
            source_identifier, {}
        )
        result_payload.update(
            {
                "threadId": identifier,
                "sourceItemId": source_identifier,
                "variantId": variant_identifier,
                "firstAttempt": first,
                "unaided": unaided,
                "reviewState": transition,
                "needsReview": bool(exposure_after.get("needsReview")),
                "coachRevealed": bool(exposure_after.get("coachRevealed")),
                "lastRevealedAt": exposure_after.get("lastRevealedAt"),
            }
        )
        store_receipt(
            conn,
            key=key,
            thread_id=identifier,
            command=RETEST_SUBMIT_COMMAND,
            fingerprint=fingerprint,
            result=result_payload,
            timestamp=timestamp,
        )
        conn.commit()
    return result_payload
