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
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from time import monotonic
from typing import Any

from app.services import model_budget
from app.services.llm_client import (
    LLMClient,
    LLMClientError,
    LLMTruncatedError,
    NotConfiguredLLMClient,
)

logger = logging.getLogger(__name__)

DEFAULT_MAX_QUESTIONS = 3

#: List markers a LearningUnit's difficulty line can arrive with.
_BULLET = re.compile(r"^[-*•·—+–]\s*")


def prompt_items(values: Sequence[object]) -> list[str]:
    """Flatten and de-list one free-text field before it enters a prompt.

    ``learning_units.difficulties_json`` / ``key_points_json`` keep whatever the
    extractor kept, and that includes the source's own Markdown bullets
    (``- 区别在于…``) and blank lines. Joined by ``; `` into one label the model
    reads as prose, a bullet marker reads as formatting to imitate on one line,
    and a newline splits the prompt line instead of joining the item (#524 O3).

    The same rule has two prompt consumers — the question-generation prompt
    (:mod:`app.services.question_llm_service`) and the explainer prompt's
    ``## 要点`` list (:mod:`app.services.interactive_explainer_service`) — and it
    lives here once, because a second implementation is how the two prompts drift
    apart (#524 review O3).

    Why read-only: the prompt is the only consumer that needs this shape, and it
    covers rows written before this change, so the stored value is not rewritten —
    an extractor or a merge that owns the stored shape would need its own
    decision, and neither is part of this fix.
    """

    cleaned: list[str] = []
    for value in values:
        for line in str(value).splitlines():
            text = _BULLET.sub("", line.strip()).strip()
            if text:
                cleaned.append(text)
    return cleaned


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
    #: "generated" | "no_context" | "llm_failed" | "parse_failed" | "truncated"
    #: (``truncated``: the reply stopped at the completion budget, so no complete
    #: JSON existed to parse; ``parse_failed``: a complete reply that did not parse.)
    status: str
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
    key_points_text = "; ".join(prompt_items(key_points)) or "无"
    difficulties_text = "; ".join(prompt_items(difficulties)) or "无"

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


def _elapsed_ms(started: float) -> int:
    return int((monotonic() - started) * 1000)


def _finish_reason(client: LLMClient) -> str | None:
    """The finish reason the adapter observed, when it reports one.

    ``last_response_metadata`` belongs to the adapter, not to the protocol: a
    client that does not report it reads as unknown, not as a failure.
    """

    metadata = getattr(client, "last_response_metadata", None)
    if not isinstance(metadata, dict):
        return None
    value = metadata.get("finishReason")
    return value if isinstance(value, str) else None


def _observed_facts(
    *,
    finish_reason: str | None,
    response_chars: int,
    position: int | None,
    error_text: str = "",
) -> str:
    """The observable facts of a failed reply, as one parenthetical clause.

    ``finish_reason`` and the parse position are what separate a truncated reply
    from a provider-side failure; the wall clock and the prompt do not help and
    are not included.
    """

    parts: list[str] = []
    if finish_reason is not None:
        parts.append(f"finish_reason={finish_reason}")
    parts.append(f"max_tokens={model_budget.QUESTION_GENERATION.max_tokens}")
    parts.append(f"回复 {response_chars} 字符")
    if position is not None:
        parts.append(f"解析停在 char {position}")
    if error_text:
        parts.append(error_text.rstrip("。.； "))
    return f"（{'；'.join(parts)}）"


def _log_failure(
    *,
    status: str,
    finish_reason: str | None,
    response_chars: int,
    position: int | None,
    learning_unit_id: str,
    elapsed_ms: int,
) -> None:
    """One structured record per failed generation; never the prompt or the key."""

    logger.warning(
        "question_generation_failure status=%s finish_reason=%s response_chars=%d "
        "parse_position=%s max_tokens=%d timeout_seconds=%g learning_unit=%s elapsed_ms=%d",
        status,
        finish_reason or "none",
        response_chars,
        "none" if position is None else str(position),
        model_budget.QUESTION_GENERATION.max_tokens,
        model_budget.QUESTION_GENERATION.timeout_seconds,
        learning_unit_id or "none",
        elapsed_ms,
    )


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

    started = monotonic()
    try:
        budget = model_budget.QUESTION_GENERATION
        for attempt in range(1, budget.attempts + 1):
            try:
                raw_content = client.answer_with_context(
                    question=prompt,
                    context=context,
                    budget=model_budget.QUESTION_GENERATION,
                )
                break
            except LLMTruncatedError:
                if attempt == budget.attempts:
                    raise
                prompt += "\n上次输出被截断。重写完整 JSON，精简题干和答案，保留来源。"
    except LLMClientError as exc:
        # The adapter may still have a reply to describe: an empty reply that
        # spent its whole budget on reasoning arrives as an invalid response
        # with ``finish_reason=length``, not as a provider failure (#522).
        cause_finish_reason = _finish_reason(client)
        cut_off = cause_finish_reason == "length"
        response_chars = exc.response_chars if isinstance(exc, LLMTruncatedError) else 0
        position = exc.parse_position if isinstance(exc, LLMTruncatedError) else None
        status = "truncated" if cut_off else "llm_failed"
        _log_failure(
            status=status,
            finish_reason=cause_finish_reason,
            response_chars=response_chars,
            position=position,
            learning_unit_id=learning_unit_id,
            elapsed_ms=_elapsed_ms(started),
        )
        if not cut_off:
            return QuestionLLMResult(
                candidates=[],
                status=status,
                error_message=str(exc),
            )
        return QuestionLLMResult(
            candidates=[],
            status=status,
            error_message="回复在完成预算处被截断" + _observed_facts(
                finish_reason=cause_finish_reason,
                response_chars=response_chars,
                position=position,
                error_text="" if isinstance(exc, LLMTruncatedError) else str(exc),
            ) + "。",
        )

    finish_reason = _finish_reason(client)
    response_chars = len(raw_content) if isinstance(raw_content, str) else 0
    # A reply that stops at the budget is a different failure from a reply that
    # parsed and was rejected: name the first one, so the log and the response
    # say "truncated" instead of the generic "model failed" (#522).
    cut_off = finish_reason == "length"

    if not isinstance(raw_content, str) or not raw_content.strip():
        status = "truncated" if cut_off else "parse_failed"
        _log_failure(
            status=status,
            finish_reason=finish_reason,
            response_chars=response_chars,
            position=None,
            learning_unit_id=learning_unit_id,
            elapsed_ms=_elapsed_ms(started),
        )
        detail = "回复在完成预算处被截断" if cut_off else "LLM 返回空内容"
        return QuestionLLMResult(
            candidates=[],
            status=status,
            error_message=detail + _observed_facts(
                finish_reason=finish_reason,
                response_chars=response_chars,
                position=None,
            ) + "。",
        )

    try:
        candidates = _parse_candidates(
            raw_content,
            learning_unit_id=learning_unit_id,
        )
    except (json.JSONDecodeError, ValueError) as exc:
        position = exc.pos if isinstance(exc, json.JSONDecodeError) else None
        status = "truncated" if cut_off else "parse_failed"
        _log_failure(
            status=status,
            finish_reason=finish_reason,
            response_chars=response_chars,
            position=position,
            learning_unit_id=learning_unit_id,
            elapsed_ms=_elapsed_ms(started),
        )
        detail = "回复在完成预算处被截断" if cut_off else "LLM 返回的 JSON 无法解析"
        return QuestionLLMResult(
            candidates=[],
            status=status,
            error_message=detail + _observed_facts(
                finish_reason=finish_reason,
                response_chars=response_chars,
                position=position,
                error_text=str(exc),
            ) + "。",
        )

    if not candidates:
        return QuestionLLMResult(
            candidates=[],
            status="parse_failed",
            error_message="LLM 返回中没有可用题目" + _observed_facts(
                finish_reason=finish_reason,
                response_chars=response_chars,
                position=None,
            ) + "。",
        )

    return QuestionLLMResult(
        candidates=candidates,
        status="generated",
        error_message=None,
    )
