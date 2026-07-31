"""LLM question generation service.

Service-level only:
1. Build prompt from learning unit metadata
2. Build context from provided chunks
3. Call injected LLMClient
4. Parse JSON defensively
5. Return normalized candidates + status

This module does NOT write DB rows, does NOT change API contracts,
and does NOT replace the existing rule-based question service.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from app.services.llm_client import LLMClient, LLMClientError, NotConfiguredLLMClient
from app.services.question_types import (
    normalize_question_type,
)

DEFAULT_MAX_QUESTIONS = 3


@dataclass(frozen=True, slots=True)
class LLMContextChunk:
    chunk_id: str
    page: int
    content: str


@dataclass(frozen=True, slots=True)
class LLMQuestionCandidate:
    question: str
    answer: str
    question_type: str
    source_refs: list[dict]


@dataclass(frozen=True, slots=True)
class QuestionLLMResult:
    candidates: list[LLMQuestionCandidate]
    status: str  # "generated" | "no_context" | "llm_failed" | "parse_failed"
    error_message: str | None = None


def _normalize_source_refs(
    raw_refs: object,
    fallback_source_refs: list[dict],
) -> list[dict]:
    if not isinstance(raw_refs, list):
        return fallback_source_refs

    normalized: list[dict] = []
    for ref in raw_refs:
        if not isinstance(ref, dict):
            continue

        chunk_id = str(ref.get("chunkId") or "").strip()
        excerpt = str(ref.get("excerpt") or "").strip()
        page = ref.get("page")

        if not chunk_id or not excerpt:
            continue
        if not isinstance(page, int):
            continue

        normalized.append(
            {
                "page": page,
                "excerpt": excerpt,
                "chunkId": chunk_id,
            }
        )

    return normalized or fallback_source_refs


def _build_prompt(
    *,
    learning_unit_title: str,
    learning_unit_summary: str,
    key_points: list[str],
    difficulties: list[str],
    max_questions: int,
) -> str:
    key_points_text = "; ".join(key_points) or "无"
    difficulties_text = "; ".join(difficulties) or "无"

    return (
        f"Generate up to {max_questions} quiz questions.\n"
        "Return only valid JSON. No Markdown. No explanation.\n"
        "Top-level object: {\"questions\":[...]}\n"
        "Each item: {\"question\":\"string\",\"answer\":\"string\","
        "\"question_type\":\"concept_recall|understanding|application|judgment|single_choice|multiple_choice|evidence_tracing\","
        "\"source_refs\":[{\"page\":int,\"excerpt\":\"string\",\"chunkId\":\"string\"}]}\n"
        f"Title: {learning_unit_title}\n"
        f"Summary: {learning_unit_summary}\n"
        f"Key points: {key_points_text}\n"
        f"Difficulties: {difficulties_text}\n\n"
        "IMPORTANT RULES:\n"
        "1. Questions must be self-contained. Do NOT use pronouns like 'it', 'this', 'that' without explicit referent.\n"
        "2. For concept_recall/understanding questions, include the specific concept name in the question.\n"
        "3. Every non-judgment question, including single_choice, multiple_choice and evidence_tracing, must be a standalone free-response prompt that keeps its own question-level meaning.\n"
        "4. A judgment question must use the exact form 命题：<完整、明确、资料支持、可判断真假的命题>。请只输入“正确”或“错误”。 Its answer must be exactly 正确 or 错误. Do not use titles, noun phrases, fragments or invented fallback claims.\n"
        "5. Do not use choices, options, or wording such as select, which item, which statements, or choose.\n"
        "6. Answers must be learner-supplied text, never option letters, booleans or ChunkIds.\n"
        "7. Avoid vague references like 'the above', 'this concept', 'mentioned earlier'."
    )


def _build_context(chunks: list[LLMContextChunk]) -> str:
    parts: list[str] = []
    for chunk in chunks:
        parts.append(
            f"[chunk_id: {chunk.chunk_id} | page: {chunk.page}]\n{chunk.content}"
        )
    return "\n\n".join(parts)


def _parse_candidates(
    raw_content: str,
    *,
    fallback_source_refs: list[dict],
) -> list[LLMQuestionCandidate]:
    data = json.loads(raw_content)
    if not isinstance(data, dict):
        raise ValueError("LLM 返回 JSON 顶层不是 object。")

    questions = data.get("questions")
    if questions is None:
        raise ValueError("LLM 返回缺少 questions 字段。")
    if not isinstance(questions, list):
        raise ValueError("LLM 返回的 questions 不是 list。")

    candidates: list[LLMQuestionCandidate] = []
    for item in questions:
        if not isinstance(item, dict):
            continue

        question = str(item.get("question") or "").strip()
        answer = str(item.get("answer") or "").strip()
        raw_question_type = item.get("question_type")
        if not question or not answer:
            continue

        candidates.append(
            LLMQuestionCandidate(
                question=question,
                answer=answer,
                question_type=normalize_question_type(
                    raw_question_type if isinstance(raw_question_type, str) else None
                ),
                source_refs=_normalize_source_refs(
                    item.get("source_refs"),
                    fallback_source_refs,
                ),
            )
        )

    return candidates


def generate_question_candidates_with_llm(
    *,
    learning_unit_title: str,
    learning_unit_summary: str,
    key_points: list[str],
    difficulties: list[str],
    chunks: list[LLMContextChunk],
    source_refs: list[dict],
    llm_client: LLMClient | None = None,
    max_questions: int = DEFAULT_MAX_QUESTIONS,
) -> QuestionLLMResult:
    """Generate question candidates via LLM.

    Returns structured status instead of leaking unhandled exceptions.
    """
    non_empty_chunks = [chunk for chunk in chunks if chunk.content.strip()]
    if not non_empty_chunks:
        return QuestionLLMResult(
            candidates=[],
            status="no_context",
            error_message="没有可用于生成题目的上下文内容。",
        )

    prompt = _build_prompt(
        learning_unit_title=learning_unit_title,
        learning_unit_summary=learning_unit_summary,
        key_points=key_points,
        difficulties=difficulties,
        max_questions=max_questions,
    )
    context = _build_context(non_empty_chunks)
    client = llm_client if llm_client is not None else NotConfiguredLLMClient()

    try:
        raw_content = client.answer_with_context(
            question=prompt,
            context=context,
        )
    except LLMClientError as exc:
        return QuestionLLMResult(
            candidates=[],
            status="llm_failed",
            error_message=str(exc),
        )

    if not raw_content.strip():
        return QuestionLLMResult(
            candidates=[],
            status="parse_failed",
            error_message="LLM 返回空内容。",
        )

    try:
        candidates = _parse_candidates(
            raw_content,
            fallback_source_refs=source_refs,
        )
    except (json.JSONDecodeError, ValueError) as exc:
        return QuestionLLMResult(
            candidates=[],
            status="parse_failed",
            error_message=str(exc),
        )

    if not candidates:
        return QuestionLLMResult(
            candidates=[],
            status="parse_failed",
            error_message="LLM 返回中没有可用题目。",
        )

    return QuestionLLMResult(
        candidates=candidates,
        status="generated",
        error_message=None,
    )
