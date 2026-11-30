"""LLM question generation service.

This module owns only the transport/envelope boundary.  The payload of each
question is deliberately kept raw and is validated by ``question_service``
against the current LearningUnit evidence scope before it can become a
``GeneratedQuestion``.

This module does NOT write DB rows, does NOT change API contracts,
and does NOT replace the existing rule-based question service.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from app.services.llm_client import LLMClient, LLMClientError, NotConfiguredLLMClient

DEFAULT_MAX_QUESTIONS = 3


@dataclass(frozen=True, slots=True)
class LLMContextChunk:
    chunk_id: str
    page: int
    content: str


@dataclass(frozen=True, slots=True)
class LLMQuestionCandidate:
    """One untrusted item from the LLM response.

    Keeping the item as an opaque payload is intentional.  Coercing values,
    dropping malformed items, normalizing aliases, or filling missing
    ``source_refs`` here would make the later trust boundary impossible to
    audit.
    """

    payload: object


@dataclass(frozen=True, slots=True)
class QuestionLLMResult:
    candidates: list[LLMQuestionCandidate]
    status: str  # "generated" | "no_context" | "llm_failed" | "parse_failed"
    error_message: str | None = None


def _build_prompt(
    *,
    learning_unit_title: str,
    learning_unit_summary: str,
    key_points: list[str],
    difficulties: list[str],
    max_questions: int,
    generation_instruction: str | None,
) -> str:
    key_points_text = "; ".join(key_points) or "无"
    difficulties_text = "; ".join(difficulties) or "无"

    prompt = (
        f"Generate up to {max_questions} quiz questions.\n"
        "Return only valid JSON. No Markdown. No explanation.\n"
        "Top-level object: {\"questions\":[...]}\n"
        "Each item: {\"question\":\"string\","
        "\"question_type\":\"concept_recall|understanding|application|judgment|single_choice|multiple_choice|evidence_tracing\","
        "\"options\":[{\"key\":\"string\",\"text\":\"string\"}],"
        "\"correct_answers\":[\"string\"],"
        "\"source_refs\":[{\"page\":int,\"excerpt\":\"string\",\"chunkId\":\"string\"}]}\n"
        f"Title: {learning_unit_title}\n"
        f"Summary: {learning_unit_summary}\n"
        f"Key points: {key_points_text}\n"
        f"Difficulties: {difficulties_text}\n\n"
        "IMPORTANT RULES:\n"
        "1. Use only the seven exact canonical question_type values shown above; do not use aliases.\n"
        "2. Every question must be self-contained and grounded in the provided context.\n"
        "3. Every item must explicitly provide options, correct_answers, and source_refs; never omit them or invent fallbacks.\n"
        "4. For concept_recall/understanding/application, options must be [] and correct_answers must contain exactly one learner-supplied text answer.\n"
        "5. For judgment, options must be [{\"key\":\"true\",\"text\":\"正确\"},{\"key\":\"false\",\"text\":\"错误\"}] and correct_answers must contain exactly one key.\n"
        "6. For single_choice/multiple_choice, provide unique key/text options and correct_answers as existing option keys.\n"
        "7. For evidence_tracing, provide 2-4 unique complete verbatim evidence sentences, each with its exact chunkId/page locator; correct_answers must contain exactly one option key and source_refs must cite that same sentence.\n"
        "8. Do not use vague references, raw IDs, answer text in the stem, or the legacy answer field."
    )
    if generation_instruction:
        prompt += "\nAdditional task contract:\n" + generation_instruction
    return prompt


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
    learning_unit_id: str = "",
) -> list[LLMQuestionCandidate]:
    data = json.loads(raw_content)
    if not isinstance(data, dict):
        raise ValueError("LLM 返回 JSON 顶层不是 object。")

    questions = data.get("questions")
    if questions is None:
        raise ValueError("LLM 返回缺少 questions 字段。")
    if not isinstance(questions, list):
        raise ValueError("LLM 返回的 questions 不是 list。")

    # Do not inspect or coerce item fields here.  A list item may be any JSON
    # value; the downstream candidate validator must see the exact raw shape.
    del learning_unit_id
    return [LLMQuestionCandidate(payload=item) for item in questions]


def generate_question_candidates_with_llm(
    *,
    learning_unit_id: str = "",
    learning_unit_title: str,
    learning_unit_summary: str,
    key_points: list[str],
    difficulties: list[str],
    chunks: list[LLMContextChunk],
    source_refs: list[dict],
    llm_client: LLMClient | None = None,
    max_questions: int = DEFAULT_MAX_QUESTIONS,
    objective_contract: dict[str, Any] | None = None,
    generation_instruction: str | None = None,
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
        generation_instruction=generation_instruction,
    )
    if objective_contract is not None:
        prompt += (
            "\nExact Objective contract: " + json.dumps(objective_contract, ensure_ascii=False)
            + "\nDesign only concept_recall questions to observe this retrieval_access contract."
              " Use only the supplied selected grounding. Do not supply Objective IDs."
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

    if not isinstance(raw_content, str) or not raw_content.strip():
        return QuestionLLMResult(
            candidates=[],
            status="parse_failed",
            error_message="LLM 返回空内容。",
        )

    try:
        candidates = _parse_candidates(
            raw_content,
            learning_unit_id=learning_unit_id,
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
