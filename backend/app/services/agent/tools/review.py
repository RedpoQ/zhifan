"""Review tools: scoped practice suggestions and the attempt write declaration.

The suggestion is a read through the study-thread owner. ``review.record_attempt``
remains an unwired write until its domain rule lands; accepting an attempt without
that rule would produce evidence nothing verified.
"""

from __future__ import annotations

from collections.abc import Mapping

from app.services.agent.policy_snapshot import THREAD_PRACTICE_TOOL
from app.services.agent.tools.spec import (
    ToolContext,
    ToolGroup,
    ToolNotAllowed,
    ToolResult,
    ToolRisk,
    ToolSpec,
    unwired,
)


def _suggest_thread_practice(
    context: ToolContext, arguments: Mapping[str, object]
) -> ToolResult:
    """Return one verified stored question without starting or recording it.

    The call takes no arguments, and the declared ``input_schema`` says so
    (``properties: {}`` with ``additionalProperties: false``): the execution gate
    refuses any key before this handler runs, so a second check here guarded an
    unreachable branch (contracts §5, #503, G16).
    """

    thread_id = context.authorized_thread_id
    thread_revision = context.authorized_thread_revision
    if not thread_id or thread_revision is None:
        raise ToolNotAllowed(
            "this tool requires the run's authorized study thread and revision",
            detail={"reason": "outside_read_scope"},
        )
    from app.services import study_thread_service

    listing = study_thread_service.list_practice_questions(
        thread_id, db_path=context.db_path
    )
    if listing["threadRevision"] != thread_revision:
        return ToolResult(payload={
            "status": "unavailable",
            "threadId": thread_id,
            "reason": "stale_thread",
            "sourceStatus": listing["sourceStatus"],
        })
    if listing["sourceStatus"] != "ready":
        return ToolResult(payload={
            "status": "unavailable",
            "threadId": thread_id,
            "reason": listing["reason"],
            "sourceStatus": listing["sourceStatus"],
        })
    question = next(
        (
            item for item in listing["questions"]
            if item.get("judgeable") and str(item.get("stem") or "").strip()
        ),
        None,
    )
    if question is None:
        return ToolResult(payload={
            "status": "unavailable",
            "threadId": thread_id,
            "reason": "no_judgeable_practice_question",
            "sourceStatus": "ready",
        })
    return ToolResult(payload={
        "status": "suggested",
        "threadId": thread_id,
        "learningUnitId": listing["learningUnitId"],
        "questionId": question["questionId"],
        "stem": question["stem"],
        "interactionMode": question["interactionMode"],
    })


SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name=THREAD_PRACTICE_TOOL,
        group=ToolGroup.REVIEW,
        risk=ToolRisk.READ,
        description=(
            "Suggest one existing judgeable practice question from the run's "
            "authorized study thread. Takes no arguments and writes nothing."
        ),
        input_schema={
            "type": "object",
            "additionalProperties": False,
            "properties": {},
        },
        handler=_suggest_thread_practice,
    ),
    ToolSpec(
        name="review.record_attempt",
        group=ToolGroup.REVIEW,
        risk=ToolRisk.WRITE,
        description="Record one review attempt for a review scope.",
        input_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["reviewScopeId", "answer"],
            "properties": {
                "reviewScopeId": {"type": "string"},
                "answer": {"type": "string"},
                "hintUsed": {"type": "boolean"},
            },
        },
        requires_grant=True,
        **unwired("review.record_attempt", "W6-02"),
    ),
)

__all__ = ["SPECS"]
