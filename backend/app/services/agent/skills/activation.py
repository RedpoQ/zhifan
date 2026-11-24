"""Native's run-local capability for activating one packaged teaching method."""

from __future__ import annotations

from collections.abc import Callable, Mapping

from app.services.agent.skills.catalog import CATALOG
from app.services.agent.skills.loader import skill_body
from app.services.agent.skills.routing import IN_RUN_SELECTION
from app.services.agent.teaching import COMPATIBLE_SKILLS, TeachingMode
from app.services.agent.tools import ToolContext, ToolGroup, ToolNotAllowed, ToolResult, ToolRisk, ToolSpec

ACTIVATE_SKILL = "activate_skill"


def activation_tool(
    teaching: object, *, activate: Callable[[str], None],
) -> ToolSpec | None:
    if not isinstance(teaching, Mapping):
        return None
    route = teaching.get("route")
    if not isinstance(route, Mapping) or route.get("semanticSelection") != IN_RUN_SELECTION:
        return None
    candidates = route.get("candidates")
    versions = route.get("versions")
    if not isinstance(candidates, list) or not isinstance(versions, Mapping):
        return None
    try:
        compatible = COMPATIBLE_SKILLS[TeachingMode(teaching.get("mode"))]
    except (ValueError, TypeError):
        return None
    allowed = {
        skill_id: CATALOG[skill_id].version for skill_id in compatible
        if skill_id in candidates and versions.get(skill_id) == CATALOG[skill_id].version
    }
    if not allowed:
        return None

    def handler(_context: ToolContext, args: Mapping[str, object]) -> ToolResult:
        skill_id = args.get("skillId")
        version = args.get("version")
        if (
            set(args) != {"skillId", "version"}
            or not isinstance(skill_id, str)
            or not isinstance(version, str)
            or allowed.get(skill_id) != version
        ):
            raise ToolNotAllowed("Teaching skill and version must match a candidate in this run.")
        activate(f"Active teaching method ({skill_id}, v{version}):\n{skill_body(skill_id)}")
        return ToolResult(payload={"skillId": skill_id, "version": version, "status": "activated"})

    return ToolSpec(
        name=ACTIVATE_SKILL,
        group=ToolGroup.QUERY,
        risk=ToolRisk.READ,
        description=(
            "Activate or replace the teaching method for this run. "
            "The chosen method is applied in the next turn. Skip this tool if no method is needed."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "skillId": {"type": "string", "enum": sorted(allowed)},
                "version": {"type": "string"},
            },
            "required": ["skillId", "version"],
            "additionalProperties": False,
        },
        handler=handler,
    )
