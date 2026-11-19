"""Pure, immutable tool policy decisions for one Agent run."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.services.agent.tools.catalog import ToolCatalog


class ToolPolicyReason(StrEnum):
    ALLOWED = "allowed"
    NOT_SELECTED = "tool_not_selected"
    UNKNOWN_TOOL = "unknown_tool"
    UNAVAILABLE = "dependency_not_ready"
    MISSING_SNAPSHOT = "tool_policy_missing"


@dataclass(frozen=True, slots=True)
class ToolPolicyDecision:
    tool_name: str
    allowed: bool
    reason: ToolPolicyReason
    depends_on: str | None = None


@dataclass(frozen=True, slots=True)
class ToolPolicySnapshot:
    allowed_tools: frozenset[str]
    decisions: tuple[ToolPolicyDecision, ...]
    source: str

    def decision_for(self, tool_name: str) -> ToolPolicyDecision:
        for decision in self.decisions:
            if decision.tool_name == tool_name:
                return decision
        return ToolPolicyDecision(
            tool_name=tool_name,
            allowed=False,
            reason=ToolPolicyReason.UNKNOWN_TOOL,
        )


def create_tool_policy_snapshot(
    catalog: ToolCatalog,
    *,
    selected_tools: tuple[str, ...] | list[str] | frozenset[str],
    source: str,
) -> ToolPolicySnapshot:
    """Resolve explicit per-run tool selection against the read-only catalog."""

    selected = frozenset(selected_tools)
    decisions = tuple(
        ToolPolicyDecision(
            tool_name=spec.name,
            allowed=(spec.name in selected and spec.available),
            reason=(
                ToolPolicyReason.UNAVAILABLE
                if not spec.available
                else ToolPolicyReason.ALLOWED
                if spec.name in selected
                else ToolPolicyReason.NOT_SELECTED
            ),
            depends_on=spec.depends_on,
        )
        for spec in catalog.all()
    )
    known = frozenset(decision.tool_name for decision in decisions)
    decisions += tuple(
        ToolPolicyDecision(
            tool_name=name,
            allowed=False,
            reason=ToolPolicyReason.UNKNOWN_TOOL,
        )
        for name in sorted(selected - known)
    )
    allowed = frozenset(decision.tool_name for decision in decisions if decision.allowed)
    return ToolPolicySnapshot(allowed_tools=allowed, decisions=decisions, source=source)


__all__ = [
    "ToolPolicyDecision",
    "ToolPolicyReason",
    "ToolPolicySnapshot",
    "create_tool_policy_snapshot",
]
