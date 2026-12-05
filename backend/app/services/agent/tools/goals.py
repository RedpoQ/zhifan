"""Goal tools: ``goal.create`` / ``plan.propose`` / ``plan.apply``.

All three are declarations (contracts §7 first batch stops at the note and
activity tools, so the goal slice is still W5). They stay visible with their
dependency so the model and the UI can say what is missing; none of them claims
a save. ``plan.propose`` announces nothing and needs no grant — a proposal
writes nothing until it is applied.
"""

from __future__ import annotations

from app.services.agent.tools.spec import ToolGroup, ToolRisk, ToolSpec, unwired

SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="goal.create",
        group=ToolGroup.GOAL,
        risk=ToolRisk.WRITE,
        description="Create a product goal with the intent the user stated.",
        input_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["intent"],
            "properties": {
                "intent": {"type": "string"},
                "title": {"type": "string"},
                "targetDate": {"type": "string"},
            },
        },
        requires_grant=True,
        **unwired("goal.create", "W5-01"),
    ),
    ToolSpec(
        name="plan.propose",
        group=ToolGroup.GOAL,
        risk=ToolRisk.PROPOSE,
        description="Propose a plan version for the user to accept; writes nothing.",
        input_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["goalId", "tasks"],
            "properties": {
                "goalId": {"type": "string"},
                # The task fields are the ones the plan owner reads when this
                # slice is wired (``goal_intent_service._normalize_task_input``),
                # stated here so the model is shown the shape instead of a bare
                # ``object`` that accepts anything (#479).
                "tasks": {
                    "type": "array",
                    "minItems": 1,
                    "items": {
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
                    },
                },
            },
        },
        requires_grant=False,
        **unwired("plan.propose", "W5-03"),
    ),
    ToolSpec(
        name="plan.apply",
        group=ToolGroup.GOAL,
        risk=ToolRisk.WRITE,
        description="Apply one accepted plan proposal.",
        input_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["goalId", "proposalId", "expectedRevision"],
            "properties": {
                "goalId": {"type": "string"},
                "proposalId": {"type": "string"},
                "expectedRevision": {"type": "integer", "minimum": 1},
            },
        },
        requires_grant=True,
        **unwired("plan.apply", "W5-03"),
    ),
)

__all__ = ["SPECS"]
