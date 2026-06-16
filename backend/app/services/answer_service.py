"""最小答案判定与未掌握点记录服务。

规则法判定，不依赖 LLM。
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from app.storage import (
    find_weakness_item_for_question,
    get_connection,
    get_learning_unit,
    get_question,
    insert_answer_attempt,
    insert_weakness_item,
    update_weakness_item,
)


@dataclass(slots=True)
class JudgmentResult:
    result: str  # correct | partial | wrong | unknown
    missing_points: list[str]
    error_reason: str


@dataclass(slots=True)
class AnswerResult:
    attempt_id: str
    result: str
    missing_points: list[str]
    error_reason: str
    weakness_item_id: str | None


def _judge_answer(user_answer: str, standard_answer: str) -> JudgmentResult:
    """规则法判定用户答案。

    策略：
    - 提取标准答案中的关键短语
    - 计算用户答案覆盖了多少关键短语
    - correct: 覆盖 >= 70%
    - partial: 覆盖 > 0%
    - wrong: 覆盖 = 0%
    """
    user = user_answer.strip()
    standard = standard_answer.strip()

    if not user:
        return JudgmentResult(
            result="unknown",
            missing_points=["用户未作答"],
            error_reason="用户表示不知道或未作答。",
        )

    # 提取关键短语：按标点分割，取长度 > 3 的片段
    key_phrases = [
        s.strip()
        for s in re.split(r"[，。；、\n]+", standard)
        if len(s.strip()) > 3
    ]

    if not key_phrases:
        # 标准答案太短，无法有效判定
        return JudgmentResult(
            result="unknown",
            missing_points=["标准答案过短，无法有效判定"],
            error_reason="无法基于当前标准答案进行有效判定。",
        )

    # 计算匹配的关键短语数
    matched = []
    unmatched = []
    for phrase in key_phrases:
        # 取短语的前 10 个字符作为匹配片段
        snippet = phrase[: min(15, len(phrase))]
        if snippet in user:
            matched.append(phrase)
        else:
            unmatched.append(phrase)

    match_ratio = len(matched) / len(key_phrases)

    if match_ratio >= 0.5:
        return JudgmentResult(
            result="correct",
            missing_points=[],
            error_reason="",
        )

    missing_points = []
    if unmatched:
        missing_points = [f"缺少对「{p[:30]}」的说明" for p in unmatched[:3]]

    if match_ratio > 0:
        return JudgmentResult(
            result="partial",
            missing_points=missing_points,
            error_reason="答案部分正确，但有关键内容遗漏。",
        )

    return JudgmentResult(
        result="wrong",
        missing_points=missing_points if missing_points else ["答案与标准要点不符"],
        error_reason="答案未覆盖标准要点中的关键内容。",
    )


def submit_answer(
    question_id: str,
    user_answer: str,
    *,
    db_path: Path | str,
) -> AnswerResult | None:
    """提交答案并判定。

    返回 None 如果 question 不存在。
    如果判定为 wrong/partial，自动创建 weakness_item。
    """
    resolved_db_path = Path(db_path)

    with get_connection(resolved_db_path) as conn:
        question_row = get_question(conn, question_id)
        if question_row is None:
            return None

        learning_unit_row = get_learning_unit(conn, question_row["learning_unit_id"])

    standard_answer = question_row["answer"]
    judgment = _judge_answer(user_answer, standard_answer)

    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    attempt_id = f"attempt-{uuid.uuid4().hex[:12]}"

    # 获取 source_refs
    sr_json = question_row["source_refs_json"]
    source_refs = json.loads(sr_json) if sr_json else []

    with get_connection(resolved_db_path) as conn:
        try:
            conn.execute("BEGIN;")
            insert_answer_attempt(
                conn,
                id=attempt_id,
                question_id=question_id,
                user_answer=user_answer,
                result=judgment.result,
                missing_points_json=json.dumps(judgment.missing_points, ensure_ascii=False),
                error_reason=judgment.error_reason,
                source_refs_json=json.dumps(source_refs, ensure_ascii=False),
                created_at=timestamp,
            )

            weakness_item_id = None

            # 如果判定为 wrong 或 partial，创建 weakness_item
            if judgment.result in ("wrong", "partial"):
                # 从 learning_unit 获取 document_id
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

                if existing_weakness is None:
                    weakness_item_id = f"weakness-{uuid.uuid4().hex[:12]}"
                    insert_weakness_item(
                        conn,
                        id=weakness_item_id,
                        document_id=doc_id,
                        learning_unit_id=lu_id,
                        question_id=question_id,
                        attempt_id=attempt_id,
                        concept=question_row["stem"][:100],
                        missing_point=missing_point,
                        error_reason=judgment.error_reason,
                        source_refs_json=source_refs_json,
                        review_status="pending",
                        created_at=timestamp,
                        updated_at=timestamp,
                    )
                else:
                    weakness_item_id = existing_weakness["id"]
                    update_weakness_item(
                        conn,
                        id=weakness_item_id,
                        attempt_id=attempt_id,
                        missing_point=missing_point,
                        error_reason=judgment.error_reason,
                        source_refs_json=source_refs_json,
                        updated_at=timestamp,
                    )

            conn.commit()
        except Exception:
            conn.rollback()
            raise

    return AnswerResult(
        attempt_id=attempt_id,
        result=judgment.result,
        missing_points=judgment.missing_points,
        error_reason=judgment.error_reason,
        weakness_item_id=weakness_item_id,
    )
