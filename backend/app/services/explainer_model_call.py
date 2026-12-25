"""The explainer's model call: one attempt, with its own budget.

Kept out of ``interactive_explainer_service`` because the call is a different
responsibility from the prompt and the content rules, and because that module
sits at its registered size ceiling (G11 1571 lines).

The budget itself is not here (#527): it is the ``EXPLAINER`` row of
:mod:`app.services.model_budget`, next to every other action's, so an explainer
generation and the frontend window that waits for it cannot drift apart. The
measurement behind the row -- 6 of 11 replies truncated under the generic 2400
and 17 calls dying at the 30 s default -- is recorded on that row.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from app.services import model_budget
from app.services.agent.direct_prefix import direct_system_prefix
from app.services.agent.provider_failures import (
    CALL_REQUEST_FAILED_CODE,
    CALL_REQUEST_FAILED_MESSAGE,
    call_failure,
)
from app.services.llm_client import (
    LLMClientError,
    LLMRequestError,
    LLMResponseError,
    LLMTimeoutError,
    LLMTruncatedError,
)


class ProviderFailure(Exception):
    """A client-side provider failure, carried so the cause reaches the log."""

    def __init__(self, cause: BaseException) -> None:
        super().__init__(str(cause))
        self.cause = cause


def failure(cause: BaseException) -> tuple[str, str, int]:
    """``(code, message, status)`` for an explainer call that failed.

    A request-stage failure is named by its cause (a refused key is not an
    outage); anything else keeps the sentence the explainer already reported,
    because a reply that arrived and could not be parsed is not a provider
    problem (#712).
    """

    if isinstance(cause, LLMTruncatedError):
        return ("INVALID_MODEL_RESPONSE", "讲解达到输出上限，请缩小范围后重试。", 502)
    if isinstance(cause, LLMRequestError):
        return call_failure(cause, timed_out=isinstance(cause, LLMTimeoutError))
    return (CALL_REQUEST_FAILED_CODE, CALL_REQUEST_FAILED_MESSAGE, 502)


def reply_note(client: Any) -> str:
    """The provider's own verdict on its last reply, for a failure line.

    ``finish_reason=length`` is the difference between an answer cut off by the
    completion budget and one the provider refused (#522); the client records it
    before the content is judged, so a caller that failed to parse can print what
    the provider said about its own reply. Empty when the client has no metadata,
    so a scripted client in a test reads the same line without one.
    """
    metadata = getattr(client, "last_response_metadata", None)
    if not isinstance(metadata, Mapping):
        return ""
    usage = metadata.get("tokenUsage")
    tokens = usage.get("completion_tokens") if isinstance(usage, Mapping) else None
    return (
        f", finish_reason={metadata.get('finishReason') or '-'}"
        f", completion_tokens={tokens if isinstance(tokens, int) else '-'}"
    )


def generate(
    client: Any,
    prompt: str,
    context: str,
    parse: Callable[[str], dict[str, Any]],
) -> dict[str, Any]:
    """One explainer attempt: ask with the explainer budget, then parse.

    ``parse`` is passed in so this module needs no knowledge of the response
    schema, and so a failed parse surfaces exactly as the service defines it.

    The client decides the transport shape, not this function: a caller that has
    a watching attempt gets one that reads a streamed reply
    (:func:`app.services.model_access.client_for_attempt`), and every other caller
    gets the plain JSON client (#1230).
    """
    try:
        raw = client.answer_with_context(
            question=prompt,
            context=context,
            budget=model_budget.EXPLAINER,
            system=direct_system_prefix(),
        )
    except (LLMRequestError, LLMResponseError, LLMClientError) as exc:
        raise ProviderFailure(exc) from exc
    return parse(raw)
