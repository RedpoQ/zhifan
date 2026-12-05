"""The explainer's model call: one attempt, with its own budget.

Kept out of ``interactive_explainer_service`` because the call budget is a
different responsibility from the prompt and the content rules, and because
that module sits at its registered size ceiling (G11 1571 lines).

Why the explainer needs a budget of its own, measured by the #438 soak:

* of 11 real explainer generations, 6 came back with ``finish_reason=length`` —
  1518 of 2400 completion tokens went to reasoning before any JSON was emitted,
  and the answer stopped mid-string;
* 17 more died at exactly 30.1s, the client default, while a direct replay of
  the same prompt took 31.4s.

Both are budget bugs, not content bugs: give the call room and it answers.
"""

from __future__ import annotations

from typing import Any, Callable

from app.services.llm_client import LLMClientError, LLMRequestError, LLMResponseError

#: The explainer answer is long and structured; the generic default truncates it.
EXPLAINER_MAX_TOKENS = 6000
#: 30s was measured to be short by 1.4s on a real replay; 120s is the margin.
EXPLAINER_TIMEOUT_SECONDS = 120.0


class ProviderFailure(Exception):
    """A client-side provider failure, carried so the cause reaches the log."""

    def __init__(self, cause: BaseException) -> None:
        super().__init__(str(cause))
        self.cause = cause


def generate(
    client: Any,
    prompt: str,
    context: str,
    parse: Callable[[str], dict[str, Any]],
) -> dict[str, Any]:
    """One explainer attempt: ask with the explainer budget, then parse.

    ``parse`` is passed in so this module needs no knowledge of the response
    schema, and so a failed parse surfaces exactly as the service defines it.
    """
    try:
        raw = client.answer_with_context(
            question=prompt,
            context=context,
            max_tokens=EXPLAINER_MAX_TOKENS,
            timeout_seconds=EXPLAINER_TIMEOUT_SECONDS,
        )
    except (LLMRequestError, LLMResponseError, LLMClientError) as exc:
        raise ProviderFailure(exc) from exc
    return parse(raw)
