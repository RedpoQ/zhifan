"""Generate one same-concept retest variant for a needs-review pack item.

The retest variant is a new frozen Question built from the active pack item's
core concept: it reuses the pack's admission rules, one-retry generation policy,
receipt idempotency and the Question save owner. The association to the source
thread, pack, item and variant is committed with the receipt so a later
verification state machine can read it.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from app.models.question_delivery import LearnerTextContractError
from app.services import question_service
from app.services.study_thread_common import (
    APPLIED,
    StudyThreadError,
    now_iso,
    readable_thread_connection,
    require_id,
    require_thread,
    writable_thread_connection,
)
from app.services.study_thread_pack_exposure import pack_exposure_index
from app.services.study_thread_pack_generation import (
    generate_compliant_pack,
    generate_retest_variant_from_model,
)
from app.services.study_thread_pack_items import (
    normalize_transfer_item,
    pack_to_questions,
)
from app.services.study_thread_pack_target import (
    MAX_PACK_SOURCE_CHARS,
    read_explainer_context,
    read_pack_inputs,
    require_pack_target,
)
from app.services.study_thread_practice_pack import (
    MAX_PACK_NOTE_CHARS,
    find_pack_item,
    load_current_pack,
)
from app.services.study_thread_receipts import (
    fingerprint_payload,
    replay_receipt,
    require_key,
    store_receipt,
)
from app.storage.repositories import get_question

PACK_RETEST_VARIANT_COMMAND = "generate_practice_pack_retest_variant"
PACK_RETEST_VARIANT_GENERATION_PATH = "practice_pack_retest_variant"
PACK_RETEST_VARIANT_FOCUS_HINT = (
    "为标记为需回看的原题生成 1 道同概念、换条件的独立复测变体题。"
)
PRACTICE_PACK_ITEM_NOT_NEEDS_REVIEW = "PRACTICE_PACK_ITEM_NOT_NEEDS_REVIEW"


def _normalized_stem(stem: str) -> str:
    return " ".join(stem.split()).casefold()


def retest_variant_learner_delivery(item: Mapping[str, Any]) -> dict[str, Any]:
    """Enumerate the learner-visible retest variant fields, never the answer.

    The variant travels with its identity, kind, stem and option
    ``key``/``label`` only. Correctness flags, explanations and the takeaway stay
    in the frozen Question row for judging, exactly like the pack read path.
    """
    return {
        "itemId": str(item["itemId"]),
        "questionId": str(item["questionId"]),
        "kind": str(item["kind"]),
        "prompt": str(item["prompt"]),
        "options": [
            {"key": str(option["key"]), "label": str(option["label"])}
            for option in item.get("options") or []
        ],
    }


def _variant_identity(key: str, request_fingerprint: str) -> str:
    return "retest-variant-" + fingerprint_payload(
        {
            "op": "practice_pack_retest_variant_identity",
            "key": key,
            "requestFingerprint": request_fingerprint,
        }
    )[:16]


def _original_item_context(item: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "kind": str(item["kind"]),
        "prompt": str(item["prompt"]),
        "answer": None if item.get("answer") is None else str(item.get("answer")),
        "noteTakeaway": (
            None if item.get("noteTakeaway") is None else str(item.get("noteTakeaway"))
        ),
        "options": [
            {
                "key": str(option["key"]),
                "label": str(option["label"]),
                "isCorrect": bool(option.get("isCorrect")),
                "explanation": str(option.get("explanation") or ""),
            }
            for option in item.get("options") or []
        ],
    }


def _require_needs_review(
    conn: Any, thread_id: str, item_id: str
) -> None:
    exposure = pack_exposure_index(conn, thread_id)
    if exposure.get(item_id, {}).get("needsReview"):
        return
    raise StudyThreadError(
        PRACTICE_PACK_ITEM_NOT_NEEDS_REVIEW,
        "这道题还没有「需回看」记录，不需要重新独立复测。",
        409,
        details={"threadId": thread_id, "itemId": item_id},
    )


def _validate_candidate(
    raw: Mapping[str, Any],
    *,
    original_prompt: str,
    pack_prompts: list[str],
    item_id: str,
    question_id: str,
) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise StudyThreadError(
            "MODEL_GENERATION_FAILED", "模型返回的复测题必须是一个对象。", 503
        )
    items = raw.get("items")
    if not isinstance(items, list) or len(items) != 1:
        raise StudyThreadError(
            "MODEL_GENERATION_FAILED", "独立复测题必须恰好包含 1 道题。", 503
        )
    candidate = normalize_transfer_item(
        items[0], item_id=item_id, question_id=question_id
    )
    stem = _normalized_stem(candidate["prompt"])
    if stem == _normalized_stem(original_prompt):
        raise StudyThreadError(
            "MODEL_GENERATION_FAILED", "复测题题干不能与原题相同。", 503
        )
    if stem in {_normalized_stem(prompt) for prompt in pack_prompts}:
        raise StudyThreadError(
            "MODEL_GENERATION_FAILED", "复测题不能复用当前题包里的题目。", 503
        )
    return candidate


def generate_pack_retest_variant(
    thread_id: str,
    item_id: str,
    *,
    db_path: Path | str,
    idempotency_key: str,
    generate: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Generate and persist one retest variant for a needs-review pack item.

    The model call happens outside the write transaction. A missing model, a
    provider failure or an invalid candidate returns an explicit study-thread
    error and writes nothing -- the original item is never reused as a fallback.
    The same ``idempotencyKey`` replays the committed variant without a second
    model call or a second Question save; the same key with a different payload
    is ``IDEMPOTENCY_CONFLICT``.
    """
    identifier = require_id(thread_id, what="学习线程标识")
    item_identifier = require_id(item_id, what="题包题目标识")
    key = require_key(idempotency_key)
    fingerprint = fingerprint_payload(
        {
            "op": PACK_RETEST_VARIANT_COMMAND,
            "threadId": identifier,
            "itemId": item_identifier,
        }
    )

    with readable_thread_connection(db_path) as conn:
        thread = require_thread(conn, identifier)
        replayed = replay_receipt(conn, key, fingerprint)
        if replayed is not None:
            return replayed
        target = require_pack_target(conn, thread)
        _target, pack = load_current_pack(conn, thread)
        item = find_pack_item(pack, item_identifier)
        _require_needs_review(conn, identifier, item_identifier)
        pack_id = str(pack.get("packId") or "")
        original_prompt = str(item["prompt"])
        pack_prompts = [str(entry["prompt"]) for entry in pack.get("items") or []]
        _, source_text, note = read_pack_inputs(conn, thread)
        explainer = target.explainer or read_explainer_context(
            thread_id=identifier, db_path=db_path
        )
        note_markdown = (
            ""
            if note is None or note.get("deletedAt") is not None
            else str(note.get("bodyMarkdown") or "")
        )
        snapshot = {
            "task": str(thread["problem_statement"] or "")[:1000],
            "sourceText": source_text[:MAX_PACK_SOURCE_CHARS],
            "noteDraft": note_markdown[:MAX_PACK_NOTE_CHARS],
            "explainer": None if explainer is None else explainer.prompt_payload(),
            "originalItem": _original_item_context(item),
        }
        conversation_id = thread["conversation_id"]

    variant_id = _variant_identity(key, fingerprint)
    variant_item_id = f"{variant_id}-item-1"
    variant_question_id = f"{variant_id}-q-1"
    generator = generate_retest_variant_from_model if generate is None else generate
    normalized_item = generate_compliant_pack(
        snapshot,
        focus_hint=PACK_RETEST_VARIANT_FOCUS_HINT,
        generate=generator,
        validate=lambda raw: _validate_candidate(
            raw,
            original_prompt=original_prompt,
            pack_prompts=pack_prompts,
            item_id=variant_item_id,
            question_id=variant_question_id,
        ),
        conversation_id=conversation_id,
    )
    timestamp = now_iso()

    with writable_thread_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        replayed = replay_receipt(conn, key, fingerprint)
        if replayed is not None:
            return replayed
        thread = require_thread(conn, identifier)
        target_now = require_pack_target(conn, thread)
        _target_now, pack_now = load_current_pack(conn, thread)
        item_now = find_pack_item(pack_now, item_identifier)
        _require_needs_review(conn, identifier, item_identifier)
        if (
            str(pack_now.get("packId") or "") != pack_id
            or str(item_now["prompt"]) != original_prompt
        ):
            raise StudyThreadError(
                "RESOURCE_CHANGED", "题包内容已变化，请重新读取后再试。", 409
            )
        try:
            questions = pack_to_questions(
                {"packId": variant_id, "items": [normalized_item]},
                unit_id=target_now.unit_id,
                content_revision_id=(
                    None
                    if target_now.is_explainer
                    else (target_now.content_revision_id or None)
                ),
                generation_path=PACK_RETEST_VARIANT_GENERATION_PATH,
            )
            question_service.save_questions_in_connection(conn, questions)
        except (LearnerTextContractError, ValueError) as exc:
            raise StudyThreadError(
                "MODEL_GENERATION_FAILED",
                "模型返回的复测题面无法形成可判题的契约，请稍后重试。",
                503,
            ) from exc
        if get_question(conn, variant_question_id) is None:
            raise RuntimeError("retest variant question was not persisted")
        result: dict[str, Any] = {
            "status": APPLIED,
            "threadId": identifier,
            "sourcePackId": pack_id or None,
            "sourceItemId": item_identifier,
            "sourceQuestionId": str(item_now["questionId"]),
            "variantId": variant_id,
            "itemId": variant_item_id,
            "questionId": variant_question_id,
            "generatedAt": timestamp,
            "idempotencyKey": key,
            "variant": retest_variant_learner_delivery(normalized_item),
        }
        store_receipt(
            conn,
            key=key,
            thread_id=identifier,
            command=PACK_RETEST_VARIANT_COMMAND,
            fingerprint=fingerprint,
            result=result,
            timestamp=timestamp,
        )
        conn.commit()
    return result
