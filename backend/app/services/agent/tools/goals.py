"""Goal tools: ``goal.create`` / ``plan.propose`` / ``plan.apply``.

All three delegate to ``goal_intent_service`` (contracts §9). Nothing here
owns goal, plan or capability state: the domain service validates, appends the
immutable intent/plan versions and returns the stored rows.

``plan.propose`` is the only grant-free write: it persists a proposal revision
and changes nothing else until its ``plan.apply`` is confirmed. ``goal.create``
and ``plan.apply`` are ordinary writes that need a one-shot grant; their
repeated commands replay through the dispatcher receipt. No tool announces an
event (contracts §9.5).
"""

from __future__ import annotations

from collections.abc import Mapping

from app.services import goal_intent_service
from app.services.agent.tools.spec import (
    ToolContext,
    ToolGroup,
    ToolResult,
    ToolRisk,
    ToolSpec,
    require_argument,
    string_argument,
)


def _goal_create(context: ToolContext, arguments: Mapping[str, object]) -> ToolResult:
    """Create a product goal from the user's stated intent (contracts §9.2)."""
    title = require_argument(arguments, "title")
    intent = string_argument(arguments, "intent")
    kind = arguments.get("kind")
    goal = goal_intent_service.create_goal(
        db_path=context.db_path,
        name=title,
        goal_kind="open_learning" if kind is None else str(kind),
        description=intent,
        deadline=arguments.get("targetDate"),
    )
    goal_id = str(goal["id"])
    return ToolResult(
        payload={"goal": goal},
        resource_ids=(goal_id,),
        revisions={goal_id: 1},
    )


def _current_goal_name(context: ToolContext, goal_id: str) -> str:
    detail = goal_intent_service.get_goal(goal_id, db_path=context.db_path)
    intent = detail.get("intent")
    name = None if not isinstance(intent, Mapping) else intent.get("name")
    if not isinstance(name, str) or not name.strip():
        raise goal_intent_service.GoalError(
            "MIGRATION_REQUIRED", "该目标还没有产品意图版本，需先迁移。", 409
        )
    return name


def _plan_propose(context: ToolContext, arguments: Mapping[str, object]) -> ToolResult:
    """Persist a plan proposal without accepting it (contracts §9.3)."""
    goal_id = require_argument(arguments, "goalId").strip()
    title = arguments.get("title")
    if title is None:
        title = _current_goal_name(context, goal_id)
    tasks = arguments["tasks"]
    write = goal_intent_service.propose_plan(
        goal_id,
        db_path=context.db_path,
        title=str(title),
        tasks=tasks,
    )
    proposal_id = str(write["proposal"]["id"])
    return ToolResult(
        payload={"status": write["status"], "proposal": write["proposal"]},
        resource_ids=(proposal_id,),
        revisions={},
    )


def _plan_apply(context: ToolContext, arguments: Mapping[str, object]) -> ToolResult:
    """Accept one proposal by its revision id (contracts §9.4)."""
    goal_id = require_argument(arguments, "goalId").strip()
    proposal_id = require_argument(arguments, "proposalId").strip()
    write = goal_intent_service.accept_plan(
        goal_id,
        db_path=context.db_path,
        proposal_revision_id=proposal_id,
    )
    revision = write["revision"]
    revision_id = str(revision["id"])
    revision_no = int(revision["revisionNo"])
    return ToolResult(
        payload={"status": write["status"], "revision": revision},
        resource_ids=(revision_id,),
        revisions={goal_id: revision_no},
    )


_TASK_SCHEMA: Mapping[str, object] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["title"],
    "properties": {
        "title": {"type": "string", "minLength": 1},
        "description": {"type": "string"},
        "phaseId": {"type": "string"},
        "capabilityId": {"type": "string"},
        "dueOn": {"type": "string"},
        "estimatedMinutes": {"type": "integer", "minimum": 1},
        "sortOrder": {"type": "integer"},
    },
}

SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="goal.create",
        group=ToolGroup.GOAL,
        risk=ToolRisk.WRITE,
        description=(
            "Create a product goal from the learner's explicit title and intent. "
            "The goal is a product intent, not a sealed capability target."
        ),
        input_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["title", "intent"],
            "properties": {
                "title": {"type": "string", "minLength": 1, "maxLength": 200},
                "intent": {"type": "string", "maxLength": 4000},
                "targetDate": {"type": "string", "maxLength": 10},
                "kind": {
                    "type": "string",
                    "enum": ["exam", "project", "open_learning"],
                    "default": "open_learning",
                },
            },
        },
        handler=_goal_create,
        requires_grant=True,
    ),
    ToolSpec(
        name="plan.propose",
        group=ToolGroup.GOAL,
        risk=ToolRisk.PROPOSE,
        description=(
            "Propose a plan revision for the user to accept; writes only the "
            "proposal and changes no goal or active plan."
        ),
        input_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["goalId", "tasks"],
            "properties": {
                "goalId": {"type": "string", "minLength": 1, "maxLength": 200},
                "title": {"type": "string", "minLength": 1, "maxLength": 200},
                "tasks": {
                    "type": "array",
                    "minItems": 1,
                    "items": _TASK_SCHEMA,
                },
            },
        },
        handler=_plan_propose,
        requires_grant=False,
    ),
    ToolSpec(
        name="plan.apply",
        group=ToolGroup.GOAL,
        risk=ToolRisk.WRITE,
        description=(
            "Accept one plan proposal; a repeated accept returns the same revision."
        ),
        input_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["goalId", "proposalId"],
            "properties": {
                "goalId": {"type": "string", "minLength": 1, "maxLength": 200},
                "proposalId": {"type": "string", "minLength": 1, "maxLength": 200},
            },
        },
        handler=_plan_apply,
        requires_grant=True,
    ),
)

__all__ = ["SPECS"]
