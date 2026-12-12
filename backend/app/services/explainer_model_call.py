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

from collections.abc import Callable
from typing import Any

from app.services import model_budget
from app.services.llm_client import LLMClientError, LLMRequestError, LLMResponseError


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
            budget=model_budget.EXPLAINER,
        )
    except (LLMRequestError, LLMResponseError, LLMClientError) as exc:
        raise ProviderFailure(exc) from exc
    return parse(raw)
