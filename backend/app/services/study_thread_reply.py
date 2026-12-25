"""Shared structured-reply helpers for study-thread direct model calls."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from app.services import model_budget, model_call_record
from app.services.llm_client import LLMResponseError


def strip_code_fence(text: str) -> str:
    """Accept a model reply wrapped in a ```json ... ``` fence."""
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if lines and lines[0].strip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        stripped = "\n".join(lines).strip()
    return stripped


def pack_error(
    message: str,
    position: str = model_call_record.POSITION_RESPONSE,
    rule: str | None = None,
) -> LLMResponseError:
    return LLMResponseError(message, position=position, rule=rule)


def nonempty_output(
    text: str,
    *,
    limit: int,
    position: str = model_call_record.POSITION_RESPONSE,
) -> str:
    result = text.strip()
    if not result:
        raise LLMResponseError(
            "模型返回的内容为空。",
            position=position,
            rule=model_call_record.RULE_REPLY_EMPTY,
        )
    if len(result) > limit:
        raise LLMResponseError(
            "模型返回的内容超出长度限制。",
            position=position,
            rule=model_call_record.RULE_REPLY_TOO_LONG,
        )
    return result


@dataclass(frozen=True)
class ReplyCallContext:
    client: object
    budget: model_budget.Budget
    started_at: datetime


class CommentaryResult(tuple):
    call: ReplyCallContext | None

    def __new__(
        cls,
        body: str,
        provider: str,
        call: ReplyCallContext | None = None,
    ) -> CommentaryResult:
        result = super().__new__(cls, (body, provider))
        result.call = call
        return result


def record_reply_rejection(client, *, budget, started_at, error) -> None:
    recorder = getattr(client, "record_reply_rejection", None)
    if callable(recorder):
        recorder(budget=budget, started_at=started_at, error=error)
