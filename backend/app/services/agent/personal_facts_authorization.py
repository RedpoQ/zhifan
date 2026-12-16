"""Authorization facts for personalized facts, computed from A14 controls.

The basis of every projected fact is read from the long-term-memory control
owner (``memory_control``): the exact run scope, the explicit grants for that
scope and the global revocations. No constant claims an authorization the run
does not have; a source that is not bound to the selected scope and not granted
is reported with the shared ``unknown`` vocabulary value.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from app.services.agent import memory_control, recall_sources
from app.services.agent.recall_vocabulary import (
    AUTHORIZED_BY_EXPLICIT_GRANT,
    AUTHORIZED_BY_SCOPE,
    AUTHORIZED_BY_UNKNOWN,
)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.services.agent.learning_context import LearningContext


@dataclass(frozen=True, slots=True)
class FactAuthorizationPolicy:
    """What this resolved run may say about a fact's authorization."""

    scope: dict[str, object]
    has_goal: bool
    has_material: bool
    has_thread: bool
    granted_refs: frozenset[str]

    @property
    def has_binding(self) -> bool:
        return self.has_goal or self.has_material or self.has_thread

    def _in_scope(self, domain: str) -> bool:
        if domain == "goal_intent_versions":
            return self.has_goal
        if domain == "notes":
            return self.has_binding
        if domain == "study_thread_checkpoints":
            return self.has_thread
        if domain == "answer_attempts":
            return self.has_material
        if domain == "objective_versions":
            return self.has_thread
        # User-reported external practice has no scope binding; no other domain
        # is claimed in scope here.
        return False

    def for_source(self, domain: str, identifier: str) -> dict[str, object]:
        source_ref = f"{domain}:{identifier}"
        in_scope = self._in_scope(domain)
        grantable = domain in memory_control.GRANTABLE_DOMAINS
        if source_ref in self.granted_refs:
            basis = AUTHORIZED_BY_EXPLICIT_GRANT
        elif in_scope:
            basis = AUTHORIZED_BY_SCOPE
        else:
            basis = AUTHORIZED_BY_UNKNOWN
        cross_scope = self.has_binding and not in_scope
        return {
            "basis": basis,
            "scope": dict(self.scope),
            "inScope": in_scope,
            "crossScope": cross_scope,
            "crossScopeRequiresExplicitGrant": cross_scope,
            "revocationApplies": grantable,
        }


def build_policy(
    context: LearningContext, *, db_path: Path | str, read_controls: bool = True
) -> FactAuthorizationPolicy:
    """Resolve this run's scope and control rows through their A14 owners."""

    recall_scope = recall_sources.scope_from_context(context, db_path=db_path)
    granted_refs: frozenset[str] = frozenset()
    if read_controls:
        controls = memory_control.read_control_state(recall_scope, db_path=db_path)
        granted_refs = controls.granted_refs
    return FactAuthorizationPolicy(
        scope=recall_scope.to_wire(),
        has_goal=getattr(context, "goal", None) is not None,
        has_material=getattr(context, "material", None) is not None,
        has_thread=getattr(context, "thread", None) is not None,
        granted_refs=granted_refs,
    )


__all__ = ["FactAuthorizationPolicy", "build_policy"]
