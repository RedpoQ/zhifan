"""Answer judging and weakness recording service."""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.storage import (
    find_weakness_item_for_question,
    get_connection,
    get_learning_unit,
    get_question,
    insert_answer_attempt,
    insert_weakness_item,
    sync_review_task_source_attempt,
    update_weakness_review_status,
    update_weakness_item,
)
from app.services.question_delivery import has_learner_safe_options


@dataclass(slots=True)
class JudgmentResult:
    result: str  # correct | partial | wrong | unknown
    missing_points: list[str]
    error_reason: str
    evaluation: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class AnswerResult:
    attempt_id: str
    result: str
    missing_points: list[str]
    error_reason: str
    weakness_item_id: str | None
    evaluation: dict[str, Any] = field(default_factory=dict)


def _judge_answer(user_answer: str, standard_answer: str) -> JudgmentResult:
    """规则法判定用户答案。"""
    user = user_answer.strip()
    standard = standard_answer.strip()

    if not user:
        return JudgmentResult(
            result="unknown",
            missing_points=["用户未作答"],
            error_reason="用户表示不知道或未作答。",
            evaluation={"interactionMode": "text", "matchedAnswers": []},
        )

    key_phrases = [
        s.strip()
        for s in re.split(r"[，。；、\n]+", standard)
        if len(s.strip()) > 3
    ]

    if not key_phrases:
        return JudgmentResult(
            result="unknown",
            missing_points=["标准答案过短，无法有效判定"],
            error_reason="无法基于当前标准答案进行有效判定。",
            evaluation={"interactionMode": "text", "matchedAnswers": []},
        )

    matched = []
    unmatched = []
    for phrase in key_phrases:
        snippet = phrase[: min(15, len(phrase))]
        if snippet in user:
            matched.append(phrase)
        else:
            unmatched.append(phrase)

    match_ratio = len(matched) / len(key_phrases)
    evaluation = {
        "interactionMode": "text",
        "matchedAnswers": matched,
        "expectedAnswers": key_phrases,
        "matchRatio": match_ratio,
    }

    if match_ratio >= 0.5:
        return JudgmentResult("correct", [], "", evaluation)

    missing_points = [f"缺少对「{p[:30]}」的说明" for p in unmatched[:3]] if unmatched else []
    if match_ratio > 0:
        return JudgmentResult(
            "partial",
            missing_points,
            "答案部分正确，但有关键内容遗漏。",
            evaluation,
        )

    return JudgmentResult(
        "wrong",
        missing_points if missing_points else ["答案与标准要点不符"],
        "答案未覆盖标准要点中的关键内容。",
        evaluation,
    )


def _json_loads(value: object, fallback: Any) -> Any:
    if not value:
        return fallback
    try:
        return json.loads(str(value))
    except json.JSONDecodeError:
        return fallback


def _normalize_key_list(value: object) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []


def _map_selected_chunk_ids_to_option_keys(
    answer_payload: dict[str, Any],
    question_row: Any | None,
) -> list[str]:
    selected_chunk_ids = _normalize_key_list(answer_payload.get("selectedChunkIds"))
    if not selected_chunk_ids or question_row is None:
        return selected_chunk_ids

    options = _json_loads(question_row["options_json"], [])
    if not isinstance(options, list):
        return selected_chunk_ids

    chunk_id_to_key: dict[str, str] = {}
    for option in options:
        if not isinstance(option, dict):
            continue
        chunk_id = str(option.get("chunkId") or "").strip()
        key = str(option.get("key") or "").strip()
        if chunk_id and key:
            chunk_id_to_key[chunk_id] = key

    mapped = [chunk_id_to_key[chunk_id] for chunk_id in selected_chunk_ids if chunk_id in chunk_id_to_key]
    return mapped or selected_chunk_ids


def _selected_answers_from_payload(
    answer_payload: dict[str, Any],
    interaction_mode: str,
    question_row: Any | None = None,
) -> list[str]:
    if interaction_mode == "judgment":
        raw_judgment = answer_payload.get("judgment")
        if isinstance(raw_judgment, bool):
            return ["true" if raw_judgment else "false"]
        return _normalize_key_list(raw_judgment)
    if interaction_mode == "evidence_tracing":
        return (
            _normalize_key_list(answer_payload.get("selectedEvidenceKeys"))
            or _normalize_key_list(answer_payload.get("selectedOptionKeys"))
            or _map_selected_chunk_ids_to_option_keys(answer_payload, question_row)
        )
    return _normalize_key_list(answer_payload.get("selectedOptionKeys"))


def _payload_to_user_answer(answer_payload: dict[str, Any], fallback_answer: str, interaction_mode: str) -> str:
    if isinstance(answer_payload.get("text"), str):
        return str(answer_payload["text"]).strip()
    if interaction_mode == "text":
        return fallback_answer.strip()
    # Evidence tracing is delivered as an independent-text question.  Never
    # turn submitted option/chunk keys back into an answer: legacy evidence
    # rows often use "A" as their correct key, so doing so would make a
    # client-side key injection look like a correct response.
    if interaction_mode == "evidence_tracing":
        return fallback_answer.strip()
    selected = _selected_answers_from_payload(answer_payload, interaction_mode)
    if selected:
        return ",".join(selected)
    return fallback_answer.strip()


def _standard_text_answer(question_row: Any, standard_answer: str, correct_answers: list[str]) -> str:
    """Use option text, never an old option key, for text-only fallback."""
    options = _json_loads(question_row["options_json"], [])
    if isinstance(options, list) and correct_answers:
        option_text = {
            str(option.get("key") or "").strip(): str(option.get("text") or "").strip()
            for option in options
            if isinstance(option, dict)
        }
        expected = [option_text[key] for key in correct_answers if option_text.get(key)]
        if expected:
            return "\n".join(expected)
    return standard_answer


def _judge_structured_answer(
    *,
    user_answer: str,
    answer_payload: dict[str, Any],
    question_row: Any,
) -> JudgmentResult:
    interaction_mode = str(question_row["interaction_mode"] or "text")
    standard_answer = str(question_row["answer"] or "")
    correct_answers = _normalize_key_list(
        _json_loads(question_row["correct_answers_json"], [])
    )

    # Old rows, LLM candidates, evidence tracing, malformed metadata and any
    # other unproven option source are text-only.  Ignore every structured
    # key/chunk payload and judge against independent answer text.
    if not has_learner_safe_options(question_row):
        return _judge_answer(
            user_answer,
            _standard_text_answer(question_row, standard_answer, correct_answers),
        )

    if interaction_mode == "text" or (not answer_payload and not correct_answers):
        judgment = _judge_answer(user_answer, standard_answer)
        judgment.evaluation = {**judgment.evaluation, "interactionMode": interaction_mode}
        return judgment

    expected = correct_answers or [standard_answer]
    selected_answers = _selected_answers_from_payload(
        answer_payload,
        interaction_mode,
        question_row,
    )
    if not selected_answers and user_answer.strip() == standard_answer.strip():
        selected_answers = expected
    elif not selected_answers and user_answer:
        selected_answers = _normalize_key_list(user_answer)

    selected_set = set(selected_answers)
    expected_set = set(expected)
    matched = [answer for answer in selected_answers if answer in expected_set]
    extra = [answer for answer in selected_answers if answer not in expected_set]
    missing = [answer for answer in expected if answer not in selected_set]
    evaluation = {
        "interactionMode": interaction_mode,
        "matchedAnswers": matched,
        "expectedAnswers": expected,
        "extraAnswers": extra,
        "missingAnswers": missing,
    }

    if selected_set == expected_set:
        return JudgmentResult("correct", [], "", evaluation)
    if matched:
        return JudgmentResult(
            "partial",
            [f"缺少正确选项：{answer}" for answer in missing] or ["存在多余选项"],
            "答案部分正确，但选项不完整或包含干扰项。",
            evaluation,
        )
    return JudgmentResult(
        "wrong",
        ["未选择正确答案"],
        "答案未命中本题正确选项或依据。",
        evaluation,
    )


def submit_answer_in_connection(
    conn: Any,
    question_id: str,
    user_answer: str = "",
    *,
    answer_payload: dict[str, Any] | None = None,
    timestamp: str | None = None,
    attempt_id: str | None = None,
    sync_weakness: bool = True,
) -> AnswerResult | None:
    """Create an AnswerAttempt using an existing caller-owned transaction.

    Review validation owns a specific WeaknessItem through its ReviewTask, so
    it disables the ordinary question-wide weakness synchronization.
    """
    payload = answer_payload or {}
    question_row = get_question(conn, question_id)
    if question_row is None:
        return None
    learning_unit_row = get_learning_unit(conn, question_row["learning_unit_id"])

    interaction_mode = str(question_row["interaction_mode"] or "text")
    delivery_mode = interaction_mode if has_learner_safe_options(question_row) else "text"
    normalized_user_answer = _payload_to_user_answer(payload, user_answer, delivery_mode)
    standard_answer = question_row["answer"]
    judgment = _judge_structured_answer(
        user_answer=normalized_user_answer,
        answer_payload=payload,
        question_row=question_row,
    )

    resolved_timestamp = timestamp or datetime.now(UTC).isoformat(timespec="seconds")
    resolved_attempt_id = attempt_id or f"attempt-{uuid.uuid4().hex[:12]}"
    source_refs = _json_loads(question_row["source_refs_json"], [])
    evaluation = judgment.evaluation or {}
    if "rubric" not in evaluation:
        question_evaluation = _json_loads(question_row["evaluation_json"], {})
        if isinstance(question_evaluation, dict) and question_evaluation.get("rubric"):
            evaluation["rubric"] = question_evaluation["rubric"]

    insert_answer_attempt(
        conn,
        id=resolved_attempt_id,
        question_id=question_id,
        interaction_mode=interaction_mode,
        user_answer=normalized_user_answer,
        answer_payload_json=json.dumps(payload, ensure_ascii=False),
        result=judgment.result,
        missing_points_json=json.dumps(judgment.missing_points, ensure_ascii=False),
        error_reason=judgment.error_reason,
        evaluation_json=json.dumps(evaluation, ensure_ascii=False),
        source_refs_json=json.dumps(source_refs, ensure_ascii=False),
        created_at=resolved_timestamp,
    )

    weakness_item_id = None
    if sync_weakness and judgment.result != "correct":
        lu_id = question_row["learning_unit_id"]
        doc_id = learning_unit_row["document_id"] if learning_unit_row else ""
        missing_point = judgment.missing_points[0] if judgment.missing_points else ""
        source_refs_json = json.dumps(source_refs, ensure_ascii=False)
        existing_weakness = find_weakness_item_for_question(
            conn,
            document_id=doc_id,
            learning_unit_id=lu_id,
            question_id=question_id,
        )

        if existing_weakness is None and judgment.result in ("wrong", "partial"):
            weakness_item_id = f"weakness-{uuid.uuid4().hex[:12]}"
            insert_weakness_item(
                conn,
                id=weakness_item_id,
                document_id=doc_id,
                learning_unit_id=lu_id,
                question_id=question_id,
                attempt_id=resolved_attempt_id,
                concept=question_row["stem"][:100],
                missing_point=missing_point,
                error_reason=judgment.error_reason,
                source_refs_json=source_refs_json,
                review_status="pending",
                created_at=resolved_timestamp,
                updated_at=resolved_timestamp,
            )
        elif existing_weakness is not None:
            weakness_item_id = existing_weakness["id"]
            update_weakness_item(
                conn,
                id=weakness_item_id,
                attempt_id=resolved_attempt_id,
                missing_point=missing_point,
                error_reason=judgment.error_reason,
                source_refs_json=source_refs_json,
                updated_at=resolved_timestamp,
            )
            update_weakness_review_status(
                conn,
                weakness_item_id=weakness_item_id,
                review_status="pending",
                updated_at=resolved_timestamp,
            )
            # ReviewTask V1 is one-to-one with the WeaknessItem and presents
            # that item's current reason/source refs. A new real failure after
            # validation reopens the same long-lived task for another round.
            sync_review_task_source_attempt(
                conn,
                weakness_item_id=weakness_item_id,
                source_attempt_id=resolved_attempt_id,
            )

    return AnswerResult(
        attempt_id=resolved_attempt_id,
        result=judgment.result,
        missing_points=judgment.missing_points,
        error_reason=judgment.error_reason,
        weakness_item_id=weakness_item_id,
        evaluation=evaluation,
    )


def submit_answer(
    question_id: str,
    user_answer: str = "",
    *,
    db_path: Path | str,
    answer_payload: dict[str, Any] | None = None,
) -> AnswerResult | None:
    """Submit an answer and atomically create/update weakness evidence."""
    resolved_db_path = Path(db_path)
    with get_connection(resolved_db_path) as conn:
        try:
            # Acquire the SQLite write reservation before reading. Otherwise a
            # concurrent validation replay can reserve the database between
            # this read and the first write, causing an immediate lock-upgrade
            # failure instead of waiting for the other writer.
            conn.execute("BEGIN IMMEDIATE;")
            result = submit_answer_in_connection(
                conn,
                question_id,
                user_answer,
                answer_payload=answer_payload,
            )
            if result is None:
                conn.rollback()
                return None
            conn.commit()
            return result
        except Exception:
            conn.rollback()
            raise
