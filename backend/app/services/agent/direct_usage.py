"""Which ``provider_calls.source`` a direct model action writes.

Every call that no Agent run made is still one row in the same ledger, and its
``source`` says which action spent the tokens. The vocabulary is derived from
:mod:`app.services.model_budget` so an action declared there cannot silently go
unaccounted, and the storage CHECK constraint holds the same closed set.

``document_ask`` keeps the value it was published with (#825) while the budget
row it spends is ``document_answer``; a rename would orphan rows already
written. The probe is the one source that is not a learner-facing action, so a
report can keep it apart from their totals.
"""

from __future__ import annotations

from app.services import model_budget

AGENT_RUN_CALL_SOURCE = "agent_run"
DOCUMENT_ASK_CALL_SOURCE = "document_ask"
PROBE_CALL_SOURCE = "chat_probe"

SOURCE_BY_ACTION: dict[str, str] = {
    model_budget.EXPLAINER.action: "explainer",
    model_budget.QUESTION_GENERATION.action: "question_generation",
    model_budget.PRACTICE_PACK.action: "practice_pack",
    model_budget.CHALLENGE_PROMPT.action: "challenge_prompt",
    model_budget.RESPONSE_COMMENTARY.action: "response_commentary",
    model_budget.AI_LEARNING_TASKS.action: "ai_learning_tasks",
    model_budget.DOCUMENT_ANSWER.action: DOCUMENT_ASK_CALL_SOURCE,
    model_budget.CHAT_PROBE.action: PROBE_CALL_SOURCE,
}

DIRECT_CALL_SOURCES = frozenset(SOURCE_BY_ACTION.values())
CALL_SOURCES = frozenset({AGENT_RUN_CALL_SOURCE, *DIRECT_CALL_SOURCES})


def source_for_action(action: str) -> str | None:
    """The direct call source of one declared model action, or ``None``."""

    return SOURCE_BY_ACTION.get(action)


__all__ = [
    "AGENT_RUN_CALL_SOURCE",
    "CALL_SOURCES",
    "DIRECT_CALL_SOURCES",
    "DOCUMENT_ASK_CALL_SOURCE",
    "PROBE_CALL_SOURCE",
    "SOURCE_BY_ACTION",
    "source_for_action",
]
