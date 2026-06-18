"""基于规则法的最小 Question 生成服务。

从 LearningUnit 的 key_points 生成回忆题，不依赖 LLM。
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from app.services.llm_client import (
    LLMClient,
    LLMConfigurationError,
    NotConfiguredLLMClient,
    create_llm_client_from_env,
)
from app.services.question_llm_service import (
    LLMContextChunk,
    generate_question_candidates_with_llm,
)
from app.services.question_types import normalize_question_type
from app.storage import (
    get_connection,
    get_learning_unit,
    insert_question,
    list_chunks,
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


@dataclass(slots=True)
class QuestionGenerationResult:
    questions: list[GeneratedQuestion]
    strategy: str
    llm_status: str | None = None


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


def create_question_llm_client() -> LLMClient:
    try:
        return create_llm_client_from_env().client
    except LLMConfigurationError:
        return NotConfiguredLLMClient()


def _build_llm_context_chunks(
    conn: sqlite3.Connection,
    *,
    document_id: str,
    source_refs: list[dict],
) -> list[LLMContextChunk]:
    if not source_refs:
        return []

    chunk_rows = list_chunks(conn, document_id)
    chunk_map = {row["id"]: row for row in chunk_rows}
    context_chunks: list[LLMContextChunk] = []
    seen_chunk_ids: set[str] = set()

    for ref in source_refs:
        chunk_id = str(ref.get("chunkId") or "").strip()
        if not chunk_id or chunk_id in seen_chunk_ids:
            continue

        chunk_row = chunk_map.get(chunk_id)
        if chunk_row is None:
            continue

        content = str(chunk_row["content"] or "").strip()
        if not content:
            continue

        seen_chunk_ids.add(chunk_id)
        context_chunks.append(
            LLMContextChunk(
                chunk_id=chunk_id,
                page=int(ref.get("page") or chunk_row["page_start"] or 0),
                content=content,
            )
        )

    return context_chunks


def _build_generated_questions_from_llm_candidates(
    *,
    learning_unit_id: str,
    unit_title: str,
    candidates: list,
) -> list[GeneratedQuestion]:
    questions: list[GeneratedQuestion] = []
    for idx, candidate in enumerate(candidates, start=1):
        questions.append(
            GeneratedQuestion(
                id=f"{learning_unit_id}-q-{idx:04d}",
                learning_unit_id=learning_unit_id,
                type=candidate.question_type,
                stem=candidate.question,
                answer=candidate.answer,
                explanation=_build_explanation(candidate.answer, unit_title),
                source_refs=candidate.source_refs,
            )
        )
    return questions


def _try_generate_questions_with_llm(
    *,
    conn: sqlite3.Connection,
    learning_unit_id: str,
    unit_row: sqlite3.Row,
    key_points: list[str],
    difficulties: list[str],
    source_refs: list[dict],
    llm_client: LLMClient | None,
    max_questions: int,
) -> QuestionGenerationResult:
    context_chunks = _build_llm_context_chunks(
        conn,
        document_id=unit_row["document_id"],
        source_refs=source_refs,
    )
    client = llm_client if llm_client is not None else create_question_llm_client()
    result = generate_question_candidates_with_llm(
        learning_unit_title=unit_row["title"],
        learning_unit_summary=unit_row["summary"] or "",
        key_points=key_points,
        difficulties=difficulties,
        chunks=context_chunks,
        source_refs=source_refs,
        llm_client=client,
        max_questions=max_questions,
    )
    if isinstance(client, NotConfiguredLLMClient):
        return QuestionGenerationResult(
            questions=[],
            strategy="fallback_not_configured",
            llm_status=result.status,
        )
    if result.status != "generated":
        return QuestionGenerationResult(
            questions=[],
            strategy=_fallback_strategy_from_llm_status(result.status),
            llm_status=result.status,
        )
    if not result.candidates:
        return QuestionGenerationResult(
            questions=[],
            strategy="fallback_empty_candidates",
            llm_status=result.status,
        )

    return QuestionGenerationResult(
        questions=_build_generated_questions_from_llm_candidates(
            learning_unit_id=learning_unit_id,
            unit_title=unit_row["title"],
            candidates=result.candidates,
        ),
        strategy="llm_generated",
        llm_status=result.status,
    )


def _fallback_strategy_from_llm_status(status: str | None) -> str:
    if status == "no_context":
        return "fallback_no_context"
    if status == "llm_failed":
        return "fallback_llm_failed"
    if status == "parse_failed":
        return "fallback_parse_failed"
    return "fallback_rule_only"


def _build_rule_based_questions(
    *,
    learning_unit_id: str,
    key_points: list[str],
    unit_title: str,
    source_refs: list[dict],
    max_questions: int,
) -> list[GeneratedQuestion]:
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


def _generate_questions_for_learning_unit_result(
    learning_unit_id: str,
    *,
    db_path: Path | str,
    max_questions: int = 2,
    llm_client: LLMClient | None = None,
) -> QuestionGenerationResult:
    """生成题目并返回内部策略 metadata。"""
    resolved_db_path = Path(db_path)

    conn = get_connection(resolved_db_path)
    try:
        unit_row = get_learning_unit(conn, learning_unit_id)
        if unit_row is None:
            return QuestionGenerationResult(questions=[], strategy="fallback_rule_only")
        key_points_json = unit_row["key_points_json"]
        key_points = json.loads(key_points_json) if key_points_json else []
        difficulties_json = unit_row["difficulties_json"]
        difficulties = json.loads(difficulties_json) if difficulties_json else []
        source_refs_json = unit_row["source_refs_json"]
        source_refs = json.loads(source_refs_json) if source_refs_json else []

        llm_generated = _try_generate_questions_with_llm(
            conn=conn,
            learning_unit_id=learning_unit_id,
            unit_row=unit_row,
            key_points=key_points,
            difficulties=difficulties,
            source_refs=source_refs,
            llm_client=llm_client,
            max_questions=max_questions,
        )
        if llm_generated.questions:
            return llm_generated

        if not key_points:
            return QuestionGenerationResult(questions=[], strategy=llm_generated.strategy, llm_status=llm_generated.llm_status)

        return QuestionGenerationResult(
            questions=_build_rule_based_questions(
                learning_unit_id=learning_unit_id,
                key_points=key_points,
                unit_title=unit_row["title"],
                source_refs=source_refs,
                max_questions=max_questions,
            ),
            strategy=llm_generated.strategy,
            llm_status=llm_generated.llm_status,
        )
    finally:
        conn.close()

    return QuestionGenerationResult(questions=[], strategy="fallback_rule_only")


def generate_questions_for_learning_unit(
    learning_unit_id: str,
    *,
    db_path: Path | str,
    max_questions: int = 2,
    llm_client: LLMClient | None = None,
) -> list[GeneratedQuestion]:
    """为指定学习单元生成检查题。

    规则法：从 key_points 中取前 max_questions 个，改写为回忆题。
    """
    return _generate_questions_for_learning_unit_result(
        learning_unit_id,
        db_path=db_path,
        max_questions=max_questions,
        llm_client=llm_client,
    ).questions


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
