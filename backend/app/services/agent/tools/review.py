"""Review write tools: ``review.record_attempt``.

Still a declaration: recording an attempt is the review slice's write path (W6),
and an attempt that is accepted here without the domain rule behind it would
produce evidence nothing verified. The read side of review lives in
``reads.py`` — the split there is by risk (read vs write), not by domain.
"""

from __future__ import annotations

from app.services.agent.tools.spec import ToolGroup, ToolRisk, ToolSpec, unwired

SPECS: tuple[ToolSpec, ...] = (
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
