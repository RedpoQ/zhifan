"""Pure, immutable tool policy decisions for one Agent run."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Mapping

if TYPE_CHECKING:
    from app.services.agent.learning_context import MaterialContext
    from app.services.agent.tools.catalog import ToolCatalog
    from app.services.agent.tools.spec import ToolSpec


NATIVE_RUNTIME_KIND = "native"
UNIT_READ_TOOL = "document.read_unit"


class ToolPolicyReason(StrEnum):
    ALLOWED = "allowed"
    NOT_SELECTED = "tool_not_selected"
    UNKNOWN_TOOL = "unknown_tool"
    UNAVAILABLE = "dependency_not_ready"
    MISSING_SNAPSHOT = "tool_policy_missing"
    OUTSIDE_READ_SCOPE = "outside_read_scope"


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
    runtime_kind: str | None = None
    authorized_material: MaterialContext | None = None

    def decision_for(
        self, tool_name: str, *, arguments: Mapping[str, object] | None = None
    ) -> ToolPolicyDecision:
        for decision in self.decisions:
            if decision.tool_name != tool_name:
                continue
            material = self.authorized_material
            if (
                decision.allowed
                and tool_name == UNIT_READ_TOOL
                and material is not None
                and arguments is not None
                and arguments != {
                    "documentId": material.document_id,
                    "unitId": material.learning_unit_id,
                }
            ):
                return ToolPolicyDecision(tool_name, False, ToolPolicyReason.OUTSIDE_READ_SCOPE)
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
    runtime_kind: str | None = None,
    authorized_material: MaterialContext | None = None,
) -> ToolPolicySnapshot:
    """Freeze tool selection and the independently confirmed Native read scope."""

    selected = frozenset(selected_tools)
    native = runtime_kind == NATIVE_RUNTIME_KIND
    material = authorized_material if native else None
    if material is not None and not material.content_revision_id:
        material = None

    def reason_for(spec: ToolSpec) -> ToolPolicyReason:
        if not spec.available:
            return ToolPolicyReason.UNAVAILABLE
        if spec.name not in selected:
            return ToolPolicyReason.NOT_SELECTED
        if native and spec.risk == "read" and (spec.name != UNIT_READ_TOOL or material is None):
            return ToolPolicyReason.OUTSIDE_READ_SCOPE
        return ToolPolicyReason.ALLOWED

    decisions = []
    for spec in catalog.all():
        reason = reason_for(spec)
        decisions.append(
            ToolPolicyDecision(spec.name, reason is ToolPolicyReason.ALLOWED, reason, spec.depends_on)
        )
    known = {decision.tool_name for decision in decisions}
    decisions.extend(
        ToolPolicyDecision(name, False, ToolPolicyReason.UNKNOWN_TOOL)
        for name in sorted(selected - known)
    )
    allowed = frozenset(decision.tool_name for decision in decisions if decision.allowed)
    return ToolPolicySnapshot(allowed, tuple(decisions), source, runtime_kind, material)


__all__ = [
    "ToolPolicyDecision",
    "ToolPolicyReason",
    "ToolPolicySnapshot",
    "create_tool_policy_snapshot",
]
