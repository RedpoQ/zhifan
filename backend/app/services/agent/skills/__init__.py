"""Built-in teaching skills: declared metadata, packaged prose, deterministic routing.

The two halves are deliberately separate. :mod:`catalog` and the ``*.md`` bodies
are data that ships with the product; :mod:`routing` is the small rule set that
turns intent plus facts into one selection. Nothing here reads the database, the
network, or a user-writable directory.
"""

from app.services.agent.skills.catalog import CATALOG, SKILL_SPECS, SkillSpec, spec_for
from app.services.agent.skills.loader import (
    SkillBodyUnavailable,
    catalog_versions,
    resolved_body,
    skill_body,
)
from app.services.agent.skills.routing import (
    AGENT_SEMANTIC_SELECTION,
    SkillRoute,
    intent_signals,
    route_skill,
)

__all__ = [
    "AGENT_SEMANTIC_SELECTION", "CATALOG", "SKILL_SPECS", "SkillBodyUnavailable",
    "SkillRoute", "SkillSpec", "catalog_versions", "intent_signals", "resolved_body",
    "route_skill", "skill_body", "spec_for",
]
