"""Pure, immutable tool policy decisions for one Agent run."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.services.agent.learning_context import MaterialContext
    from app.services.agent.tools.catalog import ToolCatalog
    from app.services.agent.tools.spec import ToolSpec


NATIVE_RUNTIME_KIND = "native"
DSH_RUNTIME_KIND = "dsh"
SCOPED_READ_RUNTIME_KINDS = frozenset({NATIVE_RUNTIME_KIND, DSH_RUNTIME_KIND})
UNIT_READ_TOOL = "document.read_unit"
THREAD_PRACTICE_TOOL = "study_thread.suggest_practice"
ATTEMPT_SEARCH_TOOL = "attempt.search"
ATTEMPT_DETAIL_TOOL = "attempt.detail"
ATTEMPT_READ_TOOLS = frozenset({ATTEMPT_SEARCH_TOOL, ATTEMPT_DETAIL_TOOL})
GRANT_FREE_WRITE_TOOL = "artifact.create"
DSH_NOTE_PROPOSALS = frozenset({"note.create", "note.patch"})


def is_dsh_write_tool(spec: ToolSpec) -> bool:
    if spec.name == GRANT_FREE_WRITE_TOOL:
        return spec.risk == "write" and not spec.requires_grant and spec.joins_dispatch_transaction
    return spec.name in DSH_NOTE_PROPOSALS and spec.native_proposal


class ToolPolicyReason(StrEnum):
    ALLOWED = "allowed"
    NOT_SELECTED = "tool_not_selected"
    UNKNOWN_TOOL = "unknown_tool"
    UNAVAILABLE = "dependency_not_ready"
    MISSING_SNAPSHOT = "tool_policy_missing"
    OUTSIDE_READ_SCOPE = "outside_read_scope"


class LearningScopeKind(StrEnum):
    NONE = "none"
    LOCAL = "local"
    GLOBAL = "global"


@dataclass(frozen=True, slots=True)
class AuthorizedReadScope:
    """The server-frozen learning records one run may read.

    ``global`` is Today's whole-workspace learning scope: the learner's own
    threads, units and records may be queried across thread boundaries.
    ``local`` is only the exact material revision and/or study-thread revision
    frozen into the run. ``none`` authorizes no detail lookup at all.
    """

    kind: LearningScopeKind = LearningScopeKind.NONE
    document_id: str | None = None
    learning_unit_id: str | None = None
    content_revision_id: str | None = None
    thread_id: str | None = None
    thread_revision: int | None = None

    @property
    def is_global(self) -> bool:
        return self.kind is LearningScopeKind.GLOBAL

    @property
    def is_local(self) -> bool:
        return self.kind is LearningScopeKind.LOCAL

    def allows_unit(
        self,
        document_id: str,
        learning_unit_id: str,
        *,
        content_revision_id: str | None = None,
    ) -> bool:
        if not document_id or not learning_unit_id:
            return False
        if self.is_global:
            return True
        if (
            not self.is_local
            or self.document_id is None
            or self.learning_unit_id is None
        ):
            return False
        if (document_id, learning_unit_id) != (
            self.document_id,
            self.learning_unit_id,
        ):
            return False
        if content_revision_id is not None and self.content_revision_id is not None:
            return content_revision_id == self.content_revision_id
        return True

    def allows_thread(self, thread_id: str, *, revision: int | None = None) -> bool:
        if not thread_id:
            return False
        if self.is_global:
            return True
        if not self.is_local or self.thread_id is None:
            return False
        if thread_id != self.thread_id:
            return False
        if revision is not None:
            return self.thread_revision is not None and revision == self.thread_revision
        return True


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
    authorized_thread_id: str | None = None
    authorized_thread_revision: int | None = None
    authorized_learning_scope: LearningScopeKind = LearningScopeKind.NONE

    def to_wire(self) -> dict[str, object]:
        return {
            "allowedTools": sorted(self.allowed_tools),
            "decisions": [
                {
                    "tool": decision.tool_name,
                    "allowed": decision.allowed,
                    "reason": decision.reason.value,
                    "dependsOn": decision.depends_on,
                }
                for decision in self.decisions
            ],
            "source": self.source,
            "runtimeKind": self.runtime_kind,
            "authorizedMaterial": (
                self.authorized_material.to_wire()
                if self.authorized_material is not None else None
            ),
            "authorizedThreadId": self.authorized_thread_id,
            "authorizedThreadRevision": self.authorized_thread_revision,
            "authorizedLearningScope": self.authorized_learning_scope.value,
        }

    def read_scope(self) -> AuthorizedReadScope:
        """The one read-scope value every detail check compares against."""

        material = self.authorized_material
        return AuthorizedReadScope(
            kind=self.authorized_learning_scope,
            document_id=None if material is None else material.document_id,
            learning_unit_id=None if material is None else material.learning_unit_id,
            content_revision_id=(
                None if material is None else material.content_revision_id
            ),
            thread_id=self.authorized_thread_id,
            thread_revision=self.authorized_thread_revision,
        )

    def context_fields(self) -> Mapping[str, object]:
        return {
            "authorized_material": self.authorized_material,
            "authorized_thread_id": self.authorized_thread_id,
            "authorized_thread_revision": self.authorized_thread_revision,
        }

    @classmethod
    def from_wire(cls, value: object) -> ToolPolicySnapshot:
        from app.services.agent.learning_context import (
            MaterialContext,
            MaterialOutlineSegment,
        )

        if not isinstance(value, Mapping):
            raise ValueError("tool policy must be an object")
        allowed = value.get("allowedTools")
        rows = value.get("decisions")
        source = value.get("source")
        runtime_kind = value.get("runtimeKind")
        material_wire = value.get("authorizedMaterial")
        thread_id = value.get("authorizedThreadId")
        thread_revision = value.get("authorizedThreadRevision")
        scope_wire = value.get("authorizedLearningScope")
        if (
            not isinstance(allowed, list)
            or not all(isinstance(item, str) for item in allowed)
            or not isinstance(rows, list)
            or not isinstance(source, str)
            or (runtime_kind is not None and not isinstance(runtime_kind, str))
            or (thread_id is not None and (not isinstance(thread_id, str) or not thread_id.strip()))
            or (thread_revision is not None and (
                isinstance(thread_revision, bool) or not isinstance(thread_revision, int) or thread_revision <= 0
            ))
            or ((thread_id is None) != (thread_revision is None))
        ):
            raise ValueError("tool policy is incomplete")
        decisions: list[ToolPolicyDecision] = []
        for row in rows:
            if not isinstance(row, Mapping):
                raise ValueError("tool policy decision must be an object")
            name = row.get("tool")
            is_allowed = row.get("allowed")
            reason = row.get("reason")
            depends_on = row.get("dependsOn")
            if (
                not isinstance(name, str)
                or not isinstance(is_allowed, bool)
                or not isinstance(reason, str)
                or (depends_on is not None and not isinstance(depends_on, str))
            ):
                raise ValueError("tool policy decision is incomplete")
            decisions.append(ToolPolicyDecision(
                name, is_allowed, ToolPolicyReason(reason), depends_on,
            ))
        material = None
        if material_wire is not None:
            if not isinstance(material_wire, Mapping):
                raise ValueError("authorized material must be an object")
            raw_outline = material_wire.get("outline")
            outline = (
                tuple(
                    MaterialOutlineSegment.from_wire(item)
                    for item in raw_outline
                    if isinstance(item, Mapping)
                )
                if isinstance(raw_outline, (list, tuple))
                else ()
            )
            next_segment = material_wire.get("nextSegment")
            material = MaterialContext(
                document_id=str(material_wire["documentId"]),
                learning_unit_id=str(material_wire["learningUnitId"]),
                content_revision_id=(
                    str(material_wire["contentRevisionId"])
                    if material_wire.get("contentRevisionId") is not None else None
                ),
                document_title=str(material_wire["documentTitle"]),
                unit_title=str(material_wire["unitTitle"]),
                excerpt=str(material_wire["excerpt"]),
                char_count=int(material_wire["charCount"]),
                truncated=bool(material_wire["truncated"]),
                unit_status=str(material_wire["unitStatus"]),
                fingerprint=str(material_wire.get("fingerprint") or ""),
                limitations=tuple(str(item) for item in material_wire.get("limitations", [])),
                segment_index=int(material_wire.get("segmentIndex") or 1),
                segment_count=int(material_wire.get("segmentCount") or 1),
                segment_char_start=int(material_wire.get("segmentCharStart") or 0),
                segment_char_end=int(material_wire.get("segmentCharEnd") or 0),
                total_chars=int(material_wire.get("totalChars") or 0),
                next_segment=(
                    next_segment
                    if isinstance(next_segment, int) and not isinstance(next_segment, bool)
                    else None
                ),
                outline=outline,
            )
        if scope_wire is None:
            learning_scope = (
                LearningScopeKind.LOCAL
                if material is not None or thread_id is not None
                else LearningScopeKind.NONE
            )
        elif isinstance(scope_wire, str):
            try:
                learning_scope = LearningScopeKind(scope_wire)
            except ValueError as exc:
                raise ValueError("tool policy learning scope is invalid") from exc
        else:
            raise ValueError("tool policy learning scope is invalid")
        has_local_identity = material is not None or thread_id is not None
        if learning_scope is LearningScopeKind.GLOBAL and has_local_identity:
            raise ValueError("global learning scope cannot carry local identities")
        if learning_scope is LearningScopeKind.LOCAL and not has_local_identity:
            raise ValueError("local learning scope requires a material or thread")
        if learning_scope is LearningScopeKind.NONE and has_local_identity:
            raise ValueError("learning scope conflicts with authorized identities")
        snapshot = cls(
            frozenset(allowed), tuple(decisions), source, runtime_kind, material,
            thread_id, thread_revision, learning_scope,
        )
        if snapshot.allowed_tools != frozenset(
            decision.tool_name for decision in decisions if decision.allowed
        ):
            raise ValueError("tool policy allowed tools do not match decisions")
        return snapshot

    def decision_for(
        self, tool_name: str, *, arguments: Mapping[str, object] | None = None
    ) -> ToolPolicyDecision:
        for decision in self.decisions:
            if decision.tool_name != tool_name:
                continue
            material = self.authorized_material
            scope = self.read_scope()
            if decision.allowed and arguments is not None:
                if tool_name == UNIT_READ_TOOL and material is not None:
                    if not scope.allows_unit(
                        material.document_id,
                        material.learning_unit_id,
                    ):
                        return ToolPolicyDecision(
                            tool_name, False, ToolPolicyReason.OUTSIDE_READ_SCOPE
                        )
                    allowed_keys = {"documentId", "unitId"}
                    if "segment" in arguments:
                        allowed_keys.add("segment")
                    if set(arguments) != allowed_keys or arguments.get(
                        "documentId"
                    ) != material.document_id or arguments.get(
                        "unitId"
                    ) != material.learning_unit_id:
                        return ToolPolicyDecision(
                            tool_name, False, ToolPolicyReason.OUTSIDE_READ_SCOPE
                        )
                if tool_name == THREAD_PRACTICE_TOOL:
                    if arguments:
                        return ToolPolicyDecision(
                            tool_name, False, ToolPolicyReason.OUTSIDE_READ_SCOPE
                        )
                    if (
                        self.authorized_thread_id is not None
                        and not scope.allows_thread(self.authorized_thread_id)
                    ):
                        return ToolPolicyDecision(
                            tool_name, False, ToolPolicyReason.OUTSIDE_READ_SCOPE
                        )
            return decision
        return ToolPolicyDecision(
            tool_name=tool_name,
            allowed=False,
            reason=ToolPolicyReason.UNKNOWN_TOOL,
        )


def tools_for_turn(catalog: ToolCatalog, *, read_only: bool) -> tuple[str, ...]:
    """Restrict a read-only turn to read tools; the caller owns why."""

    if not read_only:
        return catalog.names()
    from app.services.agent.tools.spec import ToolRisk

    return tuple(
        spec.name
        for spec in catalog.all()
        if spec.risk is ToolRisk.READ and spec.name != THREAD_PRACTICE_TOOL
    )


def create_tool_policy_snapshot(
    catalog: ToolCatalog,
    *,
    selected_tools: tuple[str, ...] | list[str] | frozenset[str],
    source: str,
    runtime_kind: str | None = None,
    authorized_material: MaterialContext | None = None,
    authorized_thread_id: str | None = None,
    authorized_thread_revision: int | None = None,
    authorized_global_scope: bool = False,
) -> ToolPolicySnapshot:
    """Freeze tool selection and the independently confirmed runtime read scope."""

    selected = frozenset(selected_tools)
    scoped_read = runtime_kind in SCOPED_READ_RUNTIME_KINDS
    material = authorized_material if scoped_read else None
    if material is not None and not material.content_revision_id:
        material = None
    thread_id = authorized_thread_id.strip() if authorized_thread_id else None
    thread_id = thread_id or None
    if (thread_id is None) != (authorized_thread_revision is None):
        raise ValueError("authorized thread identity and revision must be provided together")
    if authorized_thread_revision is not None and (
        isinstance(authorized_thread_revision, bool)
        or not isinstance(authorized_thread_revision, int)
        or authorized_thread_revision <= 0
    ):
        raise ValueError("authorized thread revision must be a positive integer")
    if authorized_global_scope and (
        authorized_material is not None or thread_id is not None
    ):
        raise ValueError(
            "global learning scope cannot be combined with a material or thread"
        )
    global_scope = bool(authorized_global_scope and scoped_read)
    if global_scope:
        learning_scope = LearningScopeKind.GLOBAL
    elif material is not None or thread_id is not None:
        learning_scope = LearningScopeKind.LOCAL
    else:
        learning_scope = LearningScopeKind.NONE

    def reason_for(spec: ToolSpec) -> ToolPolicyReason:
        if not spec.available:
            return ToolPolicyReason.UNAVAILABLE
        if runtime_kind in SCOPED_READ_RUNTIME_KINDS and spec.risk != "read" and not is_dsh_write_tool(spec):
            return ToolPolicyReason.NOT_SELECTED
        if spec.name not in selected:
            return ToolPolicyReason.NOT_SELECTED
        if scoped_read and spec.risk == "read":
            if spec.name == UNIT_READ_TOOL:
                return ToolPolicyReason.ALLOWED if material is not None else ToolPolicyReason.OUTSIDE_READ_SCOPE
            if spec.name == THREAD_PRACTICE_TOOL:
                return ToolPolicyReason.ALLOWED if thread_id is not None else ToolPolicyReason.OUTSIDE_READ_SCOPE
            if spec.name in ATTEMPT_READ_TOOLS:
                return (
                    ToolPolicyReason.ALLOWED
                    if learning_scope is not LearningScopeKind.NONE
                    else ToolPolicyReason.OUTSIDE_READ_SCOPE
                )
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
    return ToolPolicySnapshot(
        allowed, tuple(decisions), source, runtime_kind, material, thread_id,
        authorized_thread_revision, learning_scope,
    )


__all__ = [
    "ATTEMPT_DETAIL_TOOL",
    "ATTEMPT_READ_TOOLS",
    "ATTEMPT_SEARCH_TOOL",
    "THREAD_PRACTICE_TOOL",
    "AuthorizedReadScope",
    "LearningScopeKind",
    "ToolPolicyDecision",
    "ToolPolicyReason",
    "ToolPolicySnapshot",
    "create_tool_policy_snapshot",
    "tools_for_turn",
]
