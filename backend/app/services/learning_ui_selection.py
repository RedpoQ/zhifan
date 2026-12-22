"""Choose a Learning UI expression from one unified workspace projection.

This Pure Service answers one question the Agent asks before it renders
anything: given the unified ``LearningWorkspaceProjection`` (read through its
public reader, ``read_learning_workspace_projection``), the current Activity
and Objective, and one explicit learning intent, which *registered* Learning
UI capability expresses that intent, under which renderer, with which fallback
chain and unmet requirements, and why.

What this module owns and what it does not:

* it owns the closed intent vocabulary and the intent-to-need mapping. A
  capability id appears here only as the preferred hint of a need; whether a
  capability exists and is available is always answered by
  ``app.services.visual_capability_routing.route_visual``, the one capability
  registry. There is no second capability table, no hard-coded availability
  list and no renderer code;
* it owns the auditable selection record: workspace identity and revision,
  projection stamp, Activity and Objective references, selected capability,
  renderer and mount, compute owner, fallback chain, unmet requirements and
  the selection reason. ``activityEffect`` stays ``none`` and ``masteryClaim``
  stays ``none``: an Activity completion or a Concept overlay state is never a
  mastery conclusion;
* it refuses a selection that would cross a thread, an Objective version, a
  workspace revision or a source content revision, and it consumes only the
  unified projection (the reader or the Agent's bounded copy of it), never the
  material fields or a second projection;
* it publishes one on-demand Skill document into a run's private skill
  directory, the same way ``openui_catalog.publish`` does, so the selection
  rules are loaded only when a run needs them and the resident system prefix
  stays byte-identical. The Skill body is prose: it performs no computation,
  rendering or storage write, and it replaces neither the capability registry
  nor Activity / Observation facts.

Nothing here writes storage, calls a model, computes an arithmetic result or
renders HTML, CSS, JS or SVG.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.services.learning_ui_renderer import (
    ACTIVITY_EFFECT,
    RENDERER_KINDS,
    RENDERER_MOUNTS,
    renderer_for_capability,
)
from app.services.learning_ui_selection_skill import (
    SKILL_BOUNDARY,
    SKILL_HEADER,
    SKILL_ID,
    SKILL_SUMMARY,
    SKILL_WHEN_RULES,
    publish,
    render_learning_ui_selection_guidance,
)
from app.services.learning_workspace_projection import (
    PROJECTION_VERSION,
    read_learning_workspace_projection,
)
from app.services.visual_capability_routing import (
    RouteDecision,
    VisualRequest,
    capability_by_id,
    route_visual,
)

SELECTION_VERSION = "learning_ui_selection_v1"
EXPRESSION_PLAIN = "plain_explanation"
EXPRESSION_STEPS = "stepwise_explanation"
EXPRESSION_STRUCTURE = "structural_relation"
EXPRESSION_PARAMETER = "parameter_exploration"
EXPRESSION_CODE_TRACE = "code_trace"
EXPRESSION_CONTROLLED_COMPLEX = "controlled_complex_visualization"
EXPRESSION_TEXT_FALLBACK = "text_fallback"
SELECTION_INTENTS: tuple[str, ...] = (
    EXPRESSION_PLAIN,
    EXPRESSION_STEPS,
    EXPRESSION_STRUCTURE,
    EXPRESSION_PARAMETER,
    EXPRESSION_CODE_TRACE,
    EXPRESSION_CONTROLLED_COMPLEX,
    EXPRESSION_TEXT_FALLBACK,
)
MASTERY_CLAIM_NONE = "none"
ERROR_INVALID_PROJECTION = "invalid_projection"
ERROR_UNSUPPORTED_PROJECTION = "unsupported_projection"
ERROR_INVALID_INTENT = "invalid_intent"
ERROR_OBJECTIVE_MISMATCH = "objective_mismatch"
ERROR_REVISION_MISMATCH = "revision_mismatch"
ERROR_SOURCE_REVISION_MISMATCH = "source_revision_mismatch"
ERROR_ACTIVITY_NOT_IN_PROJECTION = "activity_not_in_projection"
ERROR_ACTIVITY_AMBIGUOUS = "activity_ambiguous"
ERROR_THREAD_MISMATCH = "thread_mismatch"
ERROR_INVALID_THREAD = "invalid_thread"


class LearningUISelectionError(ValueError):
    """A selection request or record outside the closed Learning UI contract."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class ExpressionRequest:
    """One learning intent mapped to a representation need and its preferences."""

    intent: str
    label: str
    need: str
    preferred: tuple[str, ...] = ()
    requires_deterministic_compute: bool = False

    def __post_init__(self) -> None:
        if self.intent not in SELECTION_INTENTS:
            raise LearningUISelectionError(
                ERROR_INVALID_INTENT, f"unknown learning intent: {self.intent}"
            )
        if not isinstance(self.label, str) or not self.label.strip():
            raise LearningUISelectionError(
                ERROR_INVALID_INTENT, "expression label must be non-empty"
            )


_EXPRESSION_REQUESTS: tuple[ExpressionRequest, ...] = (
    ExpressionRequest(
        EXPRESSION_PLAIN,
        "普通解释",
        "rich_text",
        ("openui.markdown", "text.markdown"),
    ),
    ExpressionRequest(
        EXPRESSION_STEPS,
        "步骤说明",
        "stepwise_explanation",
        ("openui.steps", "explainer.steps"),
    ),
    ExpressionRequest(
        EXPRESSION_STRUCTURE,
        "结构关系",
        "relationship_diagram",
        ("mermaid.diagram", "openui.diagram"),
    ),
    ExpressionRequest(
        EXPRESSION_PARAMETER,
        "参数探索",
        "parameter_sweep_quadratic",
        ("explainer.param_quadratic",),
        requires_deterministic_compute=True,
    ),
    ExpressionRequest(
        EXPRESSION_CODE_TRACE,
        "代码轨迹",
        "code_trace",
        ("openui.codeTrace", "explainer.generic_trace"),
    ),
    ExpressionRequest(
        EXPRESSION_CONTROLLED_COMPLEX,
        "受控复杂可视化",
        "multibranch_dc_circuit",
        ("explainer.circuit_network",),
        requires_deterministic_compute=True,
    ),
    ExpressionRequest(
        EXPRESSION_TEXT_FALLBACK,
        "文字 fallback",
        "rich_text",
        ("text.markdown", "openui.markdown"),
    ),
)
EXPRESSION_REQUESTS: Mapping[str, ExpressionRequest] = {
    request.intent: request for request in _EXPRESSION_REQUESTS
}
if tuple(EXPRESSION_REQUESTS) != SELECTION_INTENTS:
    raise LearningUISelectionError(
        ERROR_INVALID_INTENT, "learning intent table is incomplete"
    )


@dataclass(frozen=True, slots=True)
class ProjectionBinding:
    """The unified projection identity one selection is bound to."""

    workspace_id: str
    revision: int
    stamp: str
    projection_version: str

    def document(self) -> dict[str, Any]:
        return {
            "workspaceId": self.workspace_id,
            "revision": self.revision,
            "stamp": self.stamp,
            "projectionVersion": self.projection_version,
        }


@dataclass(frozen=True, slots=True)
class ActivityBinding:
    """The Activity this selection serves, copied from the projection."""

    activity_id: str
    title: str | None = None
    activity_kind: str | None = None
    activity_type: str | None = None
    status: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.activity_id, str) or not self.activity_id.strip():
            raise LearningUISelectionError(
                ERROR_INVALID_PROJECTION, "activity id must be non-empty"
            )

    def document(self) -> dict[str, Any]:
        return {
            "activityId": self.activity_id,
            "title": self.title,
            "activityKind": self.activity_kind,
            "activityType": self.activity_type,
            "status": self.status,
        }


@dataclass(frozen=True, slots=True)
class ObjectiveBinding:
    """The Objective version this selection serves, copied from the projection."""

    objective_version_id: str | None
    available: bool = False
    content_text: str | None = None
    action_text: str | None = None
    basis: str | None = None

    def document(self) -> dict[str, Any]:
        return {
            "objectiveVersionId": self.objective_version_id,
            "available": self.available,
            "contentText": self.content_text,
            "actionText": self.action_text,
            "basis": self.basis,
        }


@dataclass(frozen=True, slots=True)
class LearningUISelectionRecord:
    """One auditable answer to "which registered Learning UI expression?"."""

    intent: str
    expression_label: str
    projection: ProjectionBinding
    objective: ObjectiveBinding
    activity: ActivityBinding | None
    source_revision_ids: tuple[str, ...]
    registry_version: str
    need: str
    selected_capability: str | None
    capability_family: str | None
    renderer: str | None
    renderer_mount: str | None
    compute_owner: str | None
    safety_surface: str | None
    interaction: str | None
    fallback_used: bool
    fallback_chain: tuple[str, ...]
    unmet_requirements: tuple[str, ...]
    reason_codes: tuple[str, ...]
    selection_reason: str
    selection_version: str = SELECTION_VERSION
    activity_effect: str = ACTIVITY_EFFECT
    mastery_claim: str = MASTERY_CLAIM_NONE
    read_only: bool = True

    def __post_init__(self) -> None:
        if self.intent not in EXPRESSION_REQUESTS:
            raise LearningUISelectionError(
                ERROR_INVALID_INTENT, f"unknown learning intent: {self.intent}"
            )
        if not isinstance(self.projection, ProjectionBinding):
            raise LearningUISelectionError(
                ERROR_INVALID_PROJECTION, "selection needs a projection binding"
            )
        if not isinstance(self.objective, ObjectiveBinding):
            raise LearningUISelectionError(
                ERROR_INVALID_PROJECTION, "selection needs an objective binding"
            )
        if self.activity is not None and not isinstance(
            self.activity, ActivityBinding
        ):
            raise LearningUISelectionError(
                ERROR_INVALID_PROJECTION, "activity must be an ActivityBinding"
            )
        if self.selected_capability is None:
            if any(
                value is not None
                for value in (
                    self.renderer,
                    self.capability_family,
                    self.renderer_mount,
                    self.compute_owner,
                    self.safety_surface,
                    self.interaction,
                )
            ):
                raise LearningUISelectionError(
                    ERROR_INVALID_PROJECTION,
                    "an unselected capability names no renderer facts",
                )
        else:
            capability = capability_by_id(self.selected_capability)
            if capability is None:
                raise LearningUISelectionError(
                    ERROR_INVALID_PROJECTION,
                    "selection names an unregistered capability: "
                    f"{self.selected_capability}",
                )
            if self.renderer not in RENDERER_KINDS:
                raise LearningUISelectionError(
                    ERROR_INVALID_PROJECTION,
                    "selection names an unregistered renderer",
                )
            if self.capability_family != capability.family:
                raise LearningUISelectionError(
                    ERROR_INVALID_PROJECTION,
                    "selection family does not match the registry entry",
                )
            if self.renderer_mount != RENDERER_MOUNTS[self.renderer]:
                raise LearningUISelectionError(
                    ERROR_INVALID_PROJECTION,
                    "selection mount does not match the renderer",
                )
            if self.compute_owner != capability.compute_owner:
                raise LearningUISelectionError(
                    ERROR_INVALID_PROJECTION,
                    "selection compute owner does not match the registry entry",
                )
            if self.safety_surface != capability.safety_surface:
                raise LearningUISelectionError(
                    ERROR_INVALID_PROJECTION,
                    "selection safety surface does not match the registry entry",
                )
            if self.interaction != capability.interaction:
                raise LearningUISelectionError(
                    ERROR_INVALID_PROJECTION,
                    "selection interaction does not match the registry entry",
                )
        if self.activity_effect != ACTIVITY_EFFECT:
            raise LearningUISelectionError(
                ERROR_INVALID_PROJECTION, "selection may not change an activity"
            )
        if self.mastery_claim != MASTERY_CLAIM_NONE:
            raise LearningUISelectionError(
                ERROR_INVALID_PROJECTION, "selection may not claim mastery"
            )
        if self.read_only is not True:
            raise LearningUISelectionError(
                ERROR_INVALID_PROJECTION, "selection is read-only"
            )
        for label, value in (
            ("fallback chain", self.fallback_chain),
            ("unmet requirements", self.unmet_requirements),
            ("reason codes", self.reason_codes),
        ):
            if not isinstance(value, tuple) or any(
                not isinstance(item, str) or not item for item in value
            ):
                raise LearningUISelectionError(
                    ERROR_INVALID_PROJECTION, f"{label} must be bounded strings"
                )

    def document(self) -> dict[str, Any]:
        return {
            "selectionVersion": self.selection_version,
            "intent": self.intent,
            "expression": self.expression_label,
            "projection": self.projection.document(),
            "objective": self.objective.document(),
            "activity": (
                self.activity.document() if self.activity is not None else None
            ),
            "sourceRevisionIds": list(self.source_revision_ids),
            "registryVersion": self.registry_version,
            "need": self.need,
            "selectedCapability": self.selected_capability,
            "capabilityFamily": self.capability_family,
            "renderer": self.renderer,
            "rendererMount": self.renderer_mount,
            "computeOwner": self.compute_owner,
            "safetySurface": self.safety_surface,
            "interaction": self.interaction,
            "fallbackUsed": self.fallback_used,
            "fallbackChain": list(self.fallback_chain),
            "unmetRequirements": list(self.unmet_requirements),
            "reasonCodes": list(self.reason_codes),
            "selectionReason": self.selection_reason,
            "activityEffect": self.activity_effect,
            "masteryClaim": self.mastery_claim,
            "readOnly": self.read_only,
        }


def _text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def _mapping(value: object) -> Mapping[str, object] | None:
    return value if isinstance(value, Mapping) else None


def _items(value: object) -> list[Mapping[str, object]]:
    if not isinstance(value, list | tuple):
        return []
    return [item for item in value if isinstance(item, Mapping)]


def _int_or_none(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _projection_binding(projection: Mapping[str, object]) -> ProjectionBinding:
    if not isinstance(projection, Mapping):
        raise LearningUISelectionError(
            ERROR_INVALID_PROJECTION, "projection must be a mapping"
        )
    version = _text(projection.get("projectionVersion"))
    if version != PROJECTION_VERSION:
        raise LearningUISelectionError(
            ERROR_UNSUPPORTED_PROJECTION,
            f"projection version must be {PROJECTION_VERSION}",
        )
    if projection.get("readOnly") is not True:
        raise LearningUISelectionError(
            ERROR_INVALID_PROJECTION, "unified projection must be read-only"
        )
    stamp = _text(projection.get("stamp"))
    if stamp is None:
        raise LearningUISelectionError(
            ERROR_INVALID_PROJECTION, "projection stamp is missing"
        )
    workspace = _mapping(projection.get("workspace"))
    identity = (
        _mapping(workspace.get("identity")) if workspace is not None else None
    )
    workspace_id = (
        _text(identity.get("id")) if identity is not None else None
    ) or (
        _text(workspace.get("id")) if workspace is not None else None
    ) or _text(projection.get("workspaceId"))
    revision = (
        _int_or_none(identity.get("revision")) if identity is not None else None
    )
    if revision is None and workspace is not None:
        revision = _int_or_none(workspace.get("revision"))
    if revision is None:
        revision = _int_or_none(projection.get("revision"))
    if workspace_id is None or revision is None or revision < 1:
        raise LearningUISelectionError(
            ERROR_INVALID_PROJECTION, "projection identity is incomplete"
        )
    return ProjectionBinding(workspace_id, revision, stamp, version)


def _objective_binding(projection: Mapping[str, object]) -> ObjectiveBinding:
    raw = _mapping(projection.get("objective"))
    workspace = _mapping(projection.get("workspace"))
    fallback_version = (
        _text(workspace.get("objectiveVersionId"))
        if workspace is not None
        else _text(projection.get("objectiveVersionId"))
    )
    if raw is None:
        return ObjectiveBinding(fallback_version)
    return ObjectiveBinding(
        _text(raw.get("objectiveVersionId")) or fallback_version,
        raw.get("available") is True,
        _text(raw.get("contentText")),
        _text(raw.get("actionText")),
        _text(raw.get("basis")),
    )


def _activity_binding(
    projection: Mapping[str, object], activity_id: str | None
) -> ActivityBinding | None:
    activities: list[ActivityBinding] = []
    for raw in _items(projection.get("activities")):
        identifier = _text(raw.get("activityId")) or _text(raw.get("id"))
        if identifier is None:
            continue
        activities.append(
            ActivityBinding(
                identifier,
                _text(raw.get("title")),
                _text(raw.get("activityKind")),
                _text(raw.get("activityType")),
                _text(raw.get("status")),
            )
        )
    if activity_id is None:
        if not activities:
            return None
        if len(activities) > 1:
            identifiers = "、".join(
                activity.activity_id for activity in activities
            )
            raise LearningUISelectionError(
                ERROR_ACTIVITY_AMBIGUOUS,
                "projection has multiple activities; pass activity_id to choose "
                f"one of: {identifiers}",
            )
        return activities[0]
    for activity in activities:
        if activity.activity_id == activity_id:
            return activity
    raise LearningUISelectionError(
        ERROR_ACTIVITY_NOT_IN_PROJECTION,
        f"activity is not part of this projection: {activity_id}",
    )


def _source_revision_ids(projection: Mapping[str, object]) -> tuple[str, ...]:
    revisions: list[str] = []
    candidates: list[Mapping[str, object]] = list(_items(projection.get("sources")))
    workspace = _mapping(projection.get("workspace"))
    mounts = _mapping(workspace.get("mounts")) if workspace is not None else None
    if mounts is not None:
        candidates.extend(_items(mounts.get("sources")))
    for source in candidates:
        locator = _mapping(source.get("locator")) or {}
        revision_id = _text(source.get("contentRevisionId")) or _text(
            locator.get("contentRevisionId")
        )
        if revision_id is not None and revision_id not in revisions:
            revisions.append(revision_id)
    return tuple(revisions)


def _preferred_chain(preferred: tuple[str, ...]) -> tuple[str, ...]:
    """Preferred order plus each preferred capability's registry fallbacks.

    A capability that is unavailable never reaches ``route_visual``'s
    available list, so its own ``fallback_ids`` would otherwise be dropped from
    the chain. Reading them from the registry entry keeps the chain driven by
    the one capability registry instead of this module's hints.
    """

    chain: list[str] = []
    for capability_id in preferred:
        if capability_id not in chain:
            chain.append(capability_id)
        capability = capability_by_id(capability_id)
        if capability is None:
            continue
        for fallback_id in capability.fallback_ids:
            if fallback_id not in chain:
                chain.append(fallback_id)
    return tuple(chain)


def _selection_reason(
    request: ExpressionRequest, decision: RouteDecision
) -> str:
    chosen = decision.capability_id or "无可用注册能力"
    codes = "、".join(decision.reason_codes) or "none"
    return (
        f"{request.label}（{request.intent}）需要 {request.need}；"
        f"能力注册表 {decision.registry_version} 选中 {chosen}；理由码：{codes}"
    )


def select_learning_ui(
    projection: Mapping[str, object],
    intent: str,
    *,
    activity_id: str | None = None,
    objective_version_id: str | None = None,
    expected_revision: int | None = None,
    expected_stamp: str | None = None,
    source_revision_id: str | None = None,
    available: frozenset[str] | None = None,
) -> LearningUISelectionRecord:
    """Select one registered Learning UI expression for an explicit intent.

    ``projection`` is the unified read-only projection (or the Agent's bounded
    copy of it). Availability is decided by the capability registry through
    ``route_visual``; this function never picks a capability on its own. A
    request that names another Objective version, workspace revision, stamp or
    source content revision is refused instead of silently selecting across
    them. A projection with more than one Activity requires ``activity_id``;
    no first Activity is picked silently.
    """

    request = EXPRESSION_REQUESTS.get(intent) if isinstance(intent, str) else None
    if request is None:
        raise LearningUISelectionError(
            ERROR_INVALID_INTENT, f"unknown learning intent: {intent}"
        )
    binding = _projection_binding(projection)
    if expected_revision is not None and expected_revision != binding.revision:
        raise LearningUISelectionError(
            ERROR_REVISION_MISMATCH,
            f"requested revision {expected_revision} is not the projection "
            f"revision {binding.revision}",
        )
    if expected_stamp is not None and expected_stamp != binding.stamp:
        raise LearningUISelectionError(
            ERROR_REVISION_MISMATCH,
            "requested stamp is not the projection stamp",
        )
    objective = _objective_binding(projection)
    if objective_version_id is not None and (
        objective.objective_version_id != objective_version_id
    ):
        raise LearningUISelectionError(
            ERROR_OBJECTIVE_MISMATCH,
            "requested objective is not the projection objective version",
        )
    revisions = _source_revision_ids(projection)
    if source_revision_id is not None and source_revision_id not in revisions:
        raise LearningUISelectionError(
            ERROR_SOURCE_REVISION_MISMATCH,
            "requested source revision is not part of the projection",
        )
    activity = _activity_binding(projection, activity_id)
    visual_request = VisualRequest(
        need=request.need,
        available=available,
        preferred=_preferred_chain(request.preferred),
        requires_deterministic_compute=request.requires_deterministic_compute,
    )
    decision = route_visual(visual_request)
    capability_id = decision.capability_id
    renderer: str | None = None
    if capability_id is not None:
        renderer = renderer_for_capability(capability_id)
    return LearningUISelectionRecord(
        intent=request.intent,
        expression_label=request.label,
        projection=binding,
        objective=objective,
        activity=activity,
        source_revision_ids=revisions,
        registry_version=decision.registry_version,
        need=request.need,
        selected_capability=capability_id,
        capability_family=decision.family,
        renderer=renderer,
        renderer_mount=(
            RENDERER_MOUNTS[renderer] if renderer is not None else None
        ),
        compute_owner=decision.compute_owner,
        safety_surface=decision.safety_surface,
        interaction=decision.interaction,
        fallback_used=decision.fallback_used,
        fallback_chain=decision.fallback_chain,
        unmet_requirements=decision.unmet_requirements,
        reason_codes=decision.reason_codes,
        selection_reason=_selection_reason(request, decision),
    )


def select_learning_ui_for_thread(
    thread_id: str,
    intent: str,
    *,
    db_path: Path | str,
    activity_id: str | None = None,
    objective_version_id: str | None = None,
    expected_revision: int | None = None,
    expected_stamp: str | None = None,
    source_revision_id: str | None = None,
    available: frozenset[str] | None = None,
) -> LearningUISelectionRecord:
    """Read one thread's unified projection and select for that same thread."""

    identifier = _text(thread_id)
    if identifier is None:
        raise LearningUISelectionError(
            ERROR_INVALID_THREAD, "thread id must be a non-empty string"
        )
    projection = read_learning_workspace_projection(identifier, db_path=db_path)
    workspace = _mapping(projection.get("workspace"))
    identity = (
        _mapping(workspace.get("identity")) if workspace is not None else None
    )
    workspace_id = (
        _text(identity.get("id")) if identity is not None else None
    ) or (
        _text(workspace.get("id")) if workspace is not None else None
    )
    if workspace_id != identifier:
        raise LearningUISelectionError(
            ERROR_THREAD_MISMATCH,
            "projection belongs to another study thread",
        )
    return select_learning_ui(
        projection,
        intent,
        activity_id=activity_id,
        objective_version_id=objective_version_id,
        expected_revision=expected_revision,
        expected_stamp=expected_stamp,
        source_revision_id=source_revision_id,
        available=available,
    )


__all__ = [
    "ActivityBinding",
    "ERROR_ACTIVITY_AMBIGUOUS",
    "ERROR_ACTIVITY_NOT_IN_PROJECTION",
    "ERROR_INVALID_INTENT",
    "ERROR_INVALID_PROJECTION",
    "ERROR_INVALID_THREAD",
    "ERROR_OBJECTIVE_MISMATCH",
    "ERROR_REVISION_MISMATCH",
    "ERROR_SOURCE_REVISION_MISMATCH",
    "ERROR_THREAD_MISMATCH",
    "ERROR_UNSUPPORTED_PROJECTION",
    "EXPRESSION_CODE_TRACE",
    "EXPRESSION_CONTROLLED_COMPLEX",
    "EXPRESSION_PARAMETER",
    "EXPRESSION_PLAIN",
    "EXPRESSION_REQUESTS",
    "EXPRESSION_STEPS",
    "EXPRESSION_STRUCTURE",
    "EXPRESSION_TEXT_FALLBACK",
    "ExpressionRequest",
    "LearningUISelectionError",
    "LearningUISelectionRecord",
    "MASTERY_CLAIM_NONE",
    "ObjectiveBinding",
    "ProjectionBinding",
    "SELECTION_INTENTS",
    "SELECTION_VERSION",
    "SKILL_BOUNDARY",
    "SKILL_HEADER",
    "SKILL_ID",
    "SKILL_SUMMARY",
    "SKILL_WHEN_RULES",
    "publish",
    "render_learning_ui_selection_guidance",
    "select_learning_ui",
    "select_learning_ui_for_thread",
]
