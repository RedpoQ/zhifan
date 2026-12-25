"""Authorization facts for personalized facts, computed from memory control facts.

The basis of every projected fact is read from the memory control owners:
the run scope comes from ``recall_sources.scope_from_context`` and the
explicit grants for that exact scope come from ``memory_control.read_control_state``. A source
outside the run's own scope is never reported with the shared ``scope`` value:
it stays ``unknown`` and is declared cross-scope. Checkpoint facts are revoked
through their parent study thread, so their revocation follows ``study_threads``.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from app.services.agent import memory_control, recall_sources
from app.services.agent.recall_sources import RecallScope
from app.services.agent.recall_vocabulary import (
    AUTHORIZED_BY_EXPLICIT_GRANT,
    AUTHORIZED_BY_SCOPE,
    AUTHORIZED_BY_UNKNOWN,
    DOMAIN_THREAD,
)

if TYPE_CHECKING:
    from app.services.agent.learning_context import LearningContext

_CHECKPOINT_DOMAIN = "study_thread_checkpoints"
_REVOCATION_DOMAIN = {_CHECKPOINT_DOMAIN: DOMAIN_THREAD}


@dataclass(frozen=True, slots=True)
class FactAuthorizationPolicy:
    """What this resolved run may say about a fact's authorization."""

    recall_scope: RecallScope
    granted_refs: frozenset[str]

    @property
    def scope(self) -> dict[str, object]:
        return self.recall_scope.to_wire()

    def has_selection(self) -> bool:
        scope = self.recall_scope
        return bool(scope.goal_id or scope.document_id or scope.study_thread_id)

    def _in_scope(self, domain: str) -> bool:
        scope = self.recall_scope
        if domain == "goal_intent_versions":
            return scope.goal_id is not None
        if domain == "notes":
            return scope.authorized()
        if domain == _CHECKPOINT_DOMAIN:
            return scope.study_thread_id is not None
        if domain == "answer_attempts":
            return bool(scope.document_id and scope.learning_unit_id)
        if domain == "objective_versions":
            return scope.study_thread_id is not None
        return False

    def _revocation_applies(self, domain: str) -> bool:
        revocation_domain = _REVOCATION_DOMAIN.get(domain, domain)
        return revocation_domain in memory_control.GRANTABLE_DOMAINS

    def for_source(self, domain: str, identifier: str) -> dict[str, object]:
        source_ref = f"{domain}:{identifier}"
        in_scope = self._in_scope(domain)
        if source_ref in self.granted_refs:
            basis = AUTHORIZED_BY_EXPLICIT_GRANT
        elif in_scope:
            basis = AUTHORIZED_BY_SCOPE
        else:
            basis = AUTHORIZED_BY_UNKNOWN
        cross_scope = not in_scope and self.has_selection()
        return {
            "basis": basis,
            "scope": self.scope,
            "inScope": in_scope,
            "crossScope": cross_scope,
            "crossScopeRequiresExplicitGrant": cross_scope,
            "revocationApplies": self._revocation_applies(domain),
        }


def build_policy(
    context: LearningContext, *, db_path: Path | str, read_controls: bool = True
) -> FactAuthorizationPolicy:
    """Resolve this run's scope and control rows through their control owners."""

    recall_scope = recall_sources.scope_from_context(context, db_path=db_path)
    granted_refs: frozenset[str] = frozenset()
    if read_controls:
        controls = memory_control.read_control_state(recall_scope, db_path=db_path)
        granted_refs = controls.granted_refs
    return FactAuthorizationPolicy(
        recall_scope=recall_scope, granted_refs=granted_refs
    )


__all__ = ["FactAuthorizationPolicy", "build_policy"]
