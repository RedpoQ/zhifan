"""基于规则法的最小 Question 生成服务。

从 LearningUnit 的 key_points 生成回忆题，不依赖 LLM。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from app.services.question_types import normalize_question_type
from app.storage import (
    get_connection,
    get_learning_unit,
    insert_question,
    list_questions,
)


@dataclass(slots=True)
class GeneratedQuestion:
    id: str
    learning_unit_id: str
    type: str
    stem: str
    answer: str
    explanation: str
    source_refs: list[dict]


def _rephrase_as_question(key_point: str) -> str:
    """将核心要点改写为回忆题题干。

    策略：
    - 如果句子包含"是"或"指"，提取主语作为提问对象
    - 否则，用"请回忆"前缀 + 截断句尾
    """
    # 尝试提取主语
    match = re.match(r"^(.{2,20})(是|指|属于|称为|来源于|来自)", key_point)
    if match:
        subject = match.group(1).strip()
        return f"请回忆：{subject}的定义或特点是什么？"

    # 尝试提取动词短语
    match = re.match(r"^(.{2,30})(可以|能够|需要|应该|必须)", key_point)
    if match:
        subject = match.group(1).strip()
        return f"请回忆：{subject}应该如何理解？"

    # 通用回退：截取前 30 字符作为提示
    short = key_point[:30].strip()
    if len(key_point) > 30:
        # 在标点处截断
        for sep in ["。", "，", "、", "；"]:
            idx = short.find(sep)
            if idx > 5:
                short = short[:idx]
                break
    return f"请回忆以下内容的含义：「{short}」"


def _build_explanation(key_point: str, unit_title: str) -> str:
    """构建题目解析。"""
    return f"标准要点：{key_point}\n来源：{unit_title}"


def generate_questions_for_learning_unit(
    learning_unit_id: str,
    *,
    db_path: Path | str,
    max_questions: int = 2,
) -> list[GeneratedQuestion]:
    """为指定学习单元生成检查题。

    规则法：从 key_points 中取前 max_questions 个，改写为回忆题。
    """
    resolved_db_path = Path(db_path)

    with get_connection(resolved_db_path) as conn:
        unit_row = get_learning_unit(conn, learning_unit_id)
        if unit_row is None:
            return []

    key_points_json = unit_row["key_points_json"]
    key_points = json.loads(key_points_json) if key_points_json else []
    if not key_points:
        return []

    source_refs_json = unit_row["source_refs_json"]
    source_refs = json.loads(source_refs_json) if source_refs_json else []

    unit_title = unit_row["title"]
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")

    questions: list[GeneratedQuestion] = []
    for idx, point in enumerate(key_points[:max_questions]):
        q_id = f"{learning_unit_id}-q-{idx + 1:04d}"
        stem = _rephrase_as_question(point)

        questions.append(
            GeneratedQuestion(
                id=q_id,
                learning_unit_id=learning_unit_id,
                type="回忆题",
                stem=stem,
                answer=point,
                explanation=_build_explanation(point, unit_title),
                source_refs=source_refs,
            )
        )

    return questions


def save_questions(
    questions: list[GeneratedQuestion],
    *,
    db_path: Path | str,
) -> None:
    """将生成的 questions 写入数据库。"""
    resolved_db_path = Path(db_path)
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")

    with get_connection(resolved_db_path) as conn:
        try:
            conn.execute("BEGIN;")
            for q in questions:
                insert_question(
                    conn,
                    id=q.id,
                    learning_unit_id=q.learning_unit_id,
                    type=normalize_question_type(q.type),
                    stem=q.stem,
                    answer=q.answer,
                    explanation=q.explanation,
                    source_refs_json=json.dumps(q.source_refs, ensure_ascii=False),
                    difficulty=None,
                    created_at=timestamp,
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
