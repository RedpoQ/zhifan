"""Turn-level teaching guidance assembled from an already-projected learning context.

This module is a pure adapter between the Agent learning-context projection and
``app.services.assistance_policy.evaluate_assistance_policy``. It owns one
small dataclass skeleton (``TeachingTurnGuidance``) that carries the policy
decision plus the visual route negotiated through the existing capability
registry. It never parses learner language, reads or writes storage, calls a
model, or decides a teaching rule of its own: attempts come verbatim from the
projected learning state, and every assistance choice is returned by the
existing policy owner.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from app.services.agent.teaching_decision_types import (
    BlockageCause,
    HelpLevel,
    ImmediateIntent,
)
from app.services.assistance_policy import (
    DEFAULT_POLICY_CONFIG,
    MAX_ATTEMPTS,
    RENDERABLE_MEDIA,
    AssistanceBasis,
    AssistanceCondition,
    AssistancePolicyConfig,
    AttemptEvidence,
    AttemptResult,
    LearnerOutputKind,
    MediaForm,
    evaluate_assistance_policy,
)
from app.services.visual_capability_routing import (
    RouteDecision,
    VisualRequest,
    route_visual,
)

GUIDANCE_SCHEMA = "teaching-turn-guidance/v1"
GUIDANCE_SOURCE = "app.services.agent.learning_context.LearningContext.to_wire"
GUIDANCE_POLICY_OWNER = "app.services.assistance_policy.evaluate_assistance_policy"
DEFAULT_RENDERABLE_MEDIA = frozenset({MediaForm.TEXT})

_VISUAL_REQUEST_BY_MEDIA: Mapping[MediaForm, tuple[str, tuple[str, ...], bool]] = {
    MediaForm.TEXT: ("rich_text", ("text.markdown",), False),
    MediaForm.STEPS: ("stepwise_explanation", ("explainer.steps",), False),
    MediaForm.STATIC_SVG: ("static_schematic", ("explainer.static_svg",), False),
    MediaForm.INTERACTIVE_DEMO: (
        "process_sequence",
        ("explainer.mechanism",),
        True,
    ),
}

_RESULT_BY_NAME: Mapping[str, AttemptResult] = {
    "correct": AttemptResult.CORRECT,
    "wrong": AttemptResult.WRONG,
    "partial": AttemptResult.PARTIAL,
    "unknown": AttemptResult.UNKNOWN,
    "skipped": AttemptResult.SKIPPED,
}
_CONDITION_BY_HINT_STATE: Mapping[str, AssistanceCondition] = {
    "shown": AssistanceCondition.RECORDED_HELP_SHOWN,
    "not_recorded": AssistanceCondition.RECORDED_NO_HINT,
}


@dataclass(frozen=True, slots=True)
class AssistanceBasisReferences:
    """Read-only identities behind one assembled assistance basis.

    Attempts projected by ``learning_state_projection`` are referenced by their
    own attempt id; the legacy fallback through ``recentObservations`` is
    referenced by observation id. ``prior_activity_id`` names the Activity the
    newest projected observation belongs to, when one is present.
    """

    attempt_ids: tuple[str, ...]
    observation_ids: tuple[str, ...]
    prior_activity_id: str | None
    source: str

    def to_wire(self) -> dict[str, object]:
        return {
            "source": self.source,
            "basisAttemptIds": list(self.attempt_ids),
            "basisObservationIds": list(self.observation_ids),
            "priorActivityId": self.prior_activity_id,
        }


@dataclass(frozen=True, slots=True)
class _BasisAttemptEntry:
    occurred_at: str
    identifier: str
    evidence: AttemptEvidence
    attempt_id: str | None = None
    observation_id: str | None = None


@dataclass(frozen=True, slots=True)
class TeachingTurnGuidance:
    """Decision skeleton one Adaptive turn exposes without changing the prompt."""

    schema: str
    policy_version: str
    help_level: HelpLevel
    media_form: MediaForm
    learner_output_kind: LearnerOutputKind | None
    require_output_before_reveal: bool
    withhold_answer: bool
    media_fallback: bool
    independence_claimed: bool
    reason_codes: tuple[str, ...]
    visual_route: Mapping[str, object] | None = None
    basis_references: AssistanceBasisReferences | None = None

    def to_wire(self) -> dict[str, object]:
        return {
            "schema": self.schema,
            "policyVersion": self.policy_version,
            "helpLevel": self.help_level.value,
            "mediaForm": self.media_form.value,
            "learnerOutputKind": (
                None
                if self.learner_output_kind is None
                else self.learner_output_kind.value
            ),
            "requireOutputBeforeReveal": self.require_output_before_reveal,
            "withholdAnswer": self.withhold_answer,
            "mediaFallback": self.media_fallback,
            "independenceClaimed": self.independence_claimed,
            "reasonCodes": list(self.reason_codes),
            "visualRoute": (
                None if self.visual_route is None else dict(self.visual_route)
            ),
        }


def _mapping(value: object) -> Mapping[str, object] | None:
    return value if isinstance(value, Mapping) else None


def _text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def _condition_from_hint(value: object) -> AssistanceCondition:
    hint = _mapping(value)
    state = None if hint is None else _text(hint.get("state"))
    if state is None:
        return AssistanceCondition.UNKNOWN
    return _CONDITION_BY_HINT_STATE.get(state, AssistanceCondition.UNKNOWN)


def _result_from_attempt_item(item: Mapping[str, object]) -> AttemptResult:
    submission_kind = _text(item.get("submissionKind"))
    if submission_kind == "skipped":
        return AttemptResult.SKIPPED
    result = _text(item.get("result"))
    if result is None:
        return AttemptResult.UNKNOWN
    return _RESULT_BY_NAME.get(result, AttemptResult.UNKNOWN)


def _entry_from_projected_item(
    item: Mapping[str, object],
) -> _BasisAttemptEntry:
    occurred = _text(item.get("occurredAt")) or ""
    identifier = _text(item.get("attemptId")) or ""
    evidence = AttemptEvidence(
        result=_result_from_attempt_item(item),
        assistance=_condition_from_hint(item.get("hintState")),
    )
    return _BasisAttemptEntry(
        occurred_at=occurred,
        identifier=identifier,
        evidence=evidence,
        attempt_id=identifier or None,
    )


def _entry_from_observation(
    item: Mapping[str, object],
) -> _BasisAttemptEntry | None:
    details = _mapping(item.get("details"))
    if details is None:
        return None
    result_name = _text(details.get("result"))
    if result_name not in _RESULT_BY_NAME:
        return None
    if details.get("judged") is False:
        result = AttemptResult.UNKNOWN
    else:
        result = _RESULT_BY_NAME[result_name]
    hint_used = item.get("hintUsed")
    if hint_used is True:
        condition = AssistanceCondition.RECORDED_HELP_SHOWN
    elif hint_used is False:
        condition = AssistanceCondition.RECORDED_NO_HINT
    else:
        condition = AssistanceCondition.UNKNOWN
    occurred = _text(item.get("occurredAt")) or ""
    identifier = _text(item.get("id")) or ""
    return _BasisAttemptEntry(
        occurred_at=occurred,
        identifier=identifier,
        evidence=AttemptEvidence(result=result, assistance=condition),
        observation_id=identifier or None,
    )


def _recent_attempt_items(
    learning_context: Mapping[str, object],
) -> list[Mapping[str, object]]:
    state = _mapping(learning_context.get("learningState"))
    observed = None if state is None else _mapping(state.get("observed"))
    recent = None if observed is None else _mapping(observed.get("recentAttempts"))
    raw_items = None if recent is None else recent.get("items")
    if not isinstance(raw_items, list):
        return []
    return [item for item in raw_items if isinstance(item, Mapping)]


def _recent_observation_items(
    learning_context: Mapping[str, object],
) -> list[Mapping[str, object]]:
    recent = _mapping(learning_context.get("recentObservations"))
    if recent is None or _text(recent.get("state")) != "records":
        return []
    raw_items = recent.get("items")
    if not isinstance(raw_items, list):
        return []
    return [item for item in raw_items if isinstance(item, Mapping)]


def _collect_basis_entries(
    learning_context: Mapping[str, object] | None,
    *,
    include_newer_observations: bool = False,
) -> tuple[tuple[_BasisAttemptEntry, ...], str]:
    context = learning_context if isinstance(learning_context, Mapping) else {}
    projected = _recent_attempt_items(context)
    observations = [
        entry
        for item in _recent_observation_items(context)
        if (entry := _entry_from_observation(item)) is not None
    ]
    if projected:
        ordered = [_entry_from_projected_item(item) for item in projected]
        source = "learningState.observed.recentAttempts"
        if include_newer_observations and observations:
            latest_attempt = max(entry.occurred_at for entry in ordered)
            newer = [
                entry
                for entry in observations
                if entry.occurred_at > latest_attempt
            ]
            if newer:
                ordered = newer
                source = "recentObservations"
    else:
        ordered = observations
        source = "recentObservations" if ordered else "none"
    ordered.sort(key=lambda entry: (entry.occurred_at, entry.identifier))
    return tuple(ordered[-MAX_ATTEMPTS:]), source


def _prior_activity_id(
    learning_context: Mapping[str, object] | None,
) -> str | None:
    context = learning_context if isinstance(learning_context, Mapping) else {}
    items = _recent_observation_items(context)
    if not items:
        return None
    ordered = sorted(
        items,
        key=lambda item: (
            str(item.get("occurredAt") or ""),
            str(item.get("id") or ""),
        ),
        reverse=True,
    )
    for item in ordered:
        activity_id = _text(item.get("activityId"))
        if activity_id:
            return activity_id
    return None


def _assemble_basis_and_references(
    learning_context: Mapping[str, object] | None,
    *,
    intent: ImmediateIntent = ImmediateIntent.DEFAULT,
    blockage_reviewed: bool = False,
    blockage_cause: BlockageCause | None = None,
    renderable_media: frozenset[MediaForm] = DEFAULT_RENDERABLE_MEDIA,
    plan_declared_media: MediaForm | None = None,
    include_newer_observations: bool = False,
) -> tuple[AssistanceBasis, AssistanceBasisReferences]:
    entries, source = _collect_basis_entries(
        learning_context,
        include_newer_observations=include_newer_observations,
    )
    basis = AssistanceBasis(
        intent=intent,
        attempts=tuple(entry.evidence for entry in entries),
        blockage_reviewed=blockage_reviewed,
        blockage_cause=blockage_cause,
        renderable_media=renderable_media,
        plan_declared_media=plan_declared_media,
    )
    references = AssistanceBasisReferences(
        attempt_ids=tuple(
            entry.attempt_id for entry in entries if entry.attempt_id is not None
        ),
        observation_ids=tuple(
            entry.observation_id
            for entry in entries
            if entry.observation_id is not None
        ),
        prior_activity_id=_prior_activity_id(learning_context),
        source=source,
    )
    return basis, references


def guidance_media_forms(
    blockage_reviewed: bool, blockage_cause: BlockageCause | None
) -> frozenset[MediaForm]:
    """Declare structured media renderable only for a diagnosed blockage."""

    if blockage_reviewed and blockage_cause is not None:
        return RENDERABLE_MEDIA
    return DEFAULT_RENDERABLE_MEDIA


def assistance_basis_from_learning_context(
    learning_context: Mapping[str, object] | None,
    *,
    intent: ImmediateIntent = ImmediateIntent.DEFAULT,
    blockage_reviewed: bool = False,
    blockage_cause: BlockageCause | None = None,
    renderable_media: frozenset[MediaForm] = DEFAULT_RENDERABLE_MEDIA,
    plan_declared_media: MediaForm | None = None,
    include_newer_observations: bool = False,
) -> AssistanceBasis:
    """Assemble the frozen policy basis from projected context facts only.

    Attempts are read from ``learningState.observed.recentAttempts`` and ordered
    oldest to newest because the policy evaluates the latest attempt last. When
    that projection carries no attempt items, judged results already present in
    ``recentObservations`` are used as a read-only fallback. Hint visibility is
    mapped three-way; an unknown hint state never becomes an unaided claim.
    """

    context = learning_context if isinstance(learning_context, Mapping) else None
    basis, _ = _assemble_basis_and_references(
        context,
        intent=intent,
        blockage_reviewed=blockage_reviewed,
        blockage_cause=blockage_cause,
        renderable_media=renderable_media,
        plan_declared_media=plan_declared_media,
        include_newer_observations=include_newer_observations,
    )
    return basis


def assistance_basis_references(
    learning_context: Mapping[str, object] | None,
    *,
    intent: ImmediateIntent = ImmediateIntent.DEFAULT,
    blockage_reviewed: bool = False,
    blockage_cause: BlockageCause | None = None,
    renderable_media: frozenset[MediaForm] = DEFAULT_RENDERABLE_MEDIA,
    plan_declared_media: MediaForm | None = None,
    include_newer_observations: bool = False,
) -> AssistanceBasisReferences:
    """Return the read-only ids the assembled basis was derived from."""

    _, references = _assemble_basis_and_references(
        learning_context,
        intent=intent,
        blockage_reviewed=blockage_reviewed,
        blockage_cause=blockage_cause,
        renderable_media=renderable_media,
        plan_declared_media=plan_declared_media,
        include_newer_observations=include_newer_observations,
    )
    return references


def build_visual_request(
    media_form: MediaForm,
    learner_output_kind: LearnerOutputKind | None = None,
) -> VisualRequest | None:
    """Map one policy media form and learner output kind to a visual request."""

    if not isinstance(media_form, MediaForm):
        raise TypeError("media_form must be a MediaForm")
    if learner_output_kind is not None and not isinstance(
        learner_output_kind, LearnerOutputKind
    ):
        raise TypeError("learner_output_kind must be LearnerOutputKind or None")
    spec = _VISUAL_REQUEST_BY_MEDIA.get(media_form)
    if spec is None:
        return None
    need, preferred, requires_interaction = spec
    return VisualRequest(
        need=need,
        preferred=preferred,
        requires_interaction=requires_interaction,
        learner_output_kind=(
            None if learner_output_kind is None else learner_output_kind.value
        ),
    )


def _route_wire(
    decision: RouteDecision, request: VisualRequest
) -> dict[str, object]:
    return {
        "registryVersion": decision.registry_version,
        "capabilityId": decision.capability_id,
        "family": decision.family,
        "renderer": decision.renderer,
        "interaction": decision.interaction,
        "computeOwner": decision.compute_owner,
        "safetySurface": decision.safety_surface,
        "fallbackUsed": decision.fallback_used,
        "fallbackChain": list(decision.fallback_chain),
        "unmetRequirements": list(decision.unmet_requirements),
        "reasonCodes": list(decision.reason_codes),
        "learnerOutputKind": request.learner_output_kind,
    }


def build_teaching_turn_guidance(
    learning_context: Mapping[str, object] | None,
    *,
    intent: ImmediateIntent = ImmediateIntent.DEFAULT,
    blockage_reviewed: bool = False,
    blockage_cause: BlockageCause | None = None,
    renderable_media: frozenset[MediaForm] = DEFAULT_RENDERABLE_MEDIA,
    plan_declared_media: MediaForm | None = None,
    include_newer_observations: bool = False,
    config: AssistancePolicyConfig = DEFAULT_POLICY_CONFIG,
    visual_router: Callable[[VisualRequest], RouteDecision] | None = None,
) -> TeachingTurnGuidance:
    """Call the existing assistance policy and wrap its decision for one turn."""

    router = route_visual if visual_router is None else visual_router
    basis, references = _assemble_basis_and_references(
        learning_context if isinstance(learning_context, Mapping) else None,
        intent=intent,
        blockage_reviewed=blockage_reviewed,
        blockage_cause=blockage_cause,
        renderable_media=renderable_media,
        plan_declared_media=plan_declared_media,
        include_newer_observations=include_newer_observations,
    )
    decision = evaluate_assistance_policy(basis, config)
    request = build_visual_request(decision.media_form, decision.learner_output_kind)
    visual_route = (
        None if request is None else _route_wire(router(request), request)
    )
    return TeachingTurnGuidance(
        schema=GUIDANCE_SCHEMA,
        policy_version=decision.policy_version,
        help_level=decision.help_level,
        media_form=decision.media_form,
        learner_output_kind=decision.learner_output_kind,
        require_output_before_reveal=decision.require_output_before_reveal,
        withhold_answer=decision.withhold_answer,
        media_fallback=decision.media_fallback,
        independence_claimed=decision.independence_claimed,
        reason_codes=decision.reason_codes,
        visual_route=visual_route,
        basis_references=references,
    )


__all__ = [
    "DEFAULT_RENDERABLE_MEDIA",
    "GUIDANCE_POLICY_OWNER",
    "GUIDANCE_SCHEMA",
    "GUIDANCE_SOURCE",
    "AssistanceBasisReferences",
    "TeachingTurnGuidance",
    "assistance_basis_from_learning_context",
    "assistance_basis_references",
    "build_teaching_turn_guidance",
    "build_visual_request",
    "guidance_media_forms",
]
