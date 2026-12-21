"""Deterministic assistance policy prototype over existing evidence projections.

This module is a pure decision function: it reads a frozen basis assembled from
facts whose owners remain unchanged, and returns a bounded description of how
much help and which media form to offer. It does not parse learner language,
inspect attempts, call a model, read or write storage, or claim independence.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from app.services.agent.teaching_decision_types import (
    BlockageCause,
    HelpLevel,
    ImmediateIntent,
)

POLICY_VERSION = "zhifan_assistance_policy_v1"
MAX_ATTEMPTS = 16
MAX_REASON_CODES = 12


class AttemptResult(StrEnum):
    CORRECT = "correct"
    WRONG = "wrong"
    PARTIAL = "partial"
    UNKNOWN = "unknown"
    SKIPPED = "skipped"


class AssistanceCondition(StrEnum):
    CONFIRMED_UNAIDED = "confirmed_unaided"
    CONFIRMED_ASSISTED = "confirmed_assisted"
    RECORDED_HELP_SHOWN = "recorded_help_shown"
    RECORDED_NO_HINT = "recorded_no_hint"
    UNKNOWN = "unknown"


class MediaForm(StrEnum):
    NONE = "none"
    TEXT = "text"
    STEPS = "steps"
    STATIC_SVG = "static_svg"
    INTERACTIVE_DEMO = "interactive_demo"


class LearnerOutputKind(StrEnum):
    PREDICTION = "prediction"
    SELF_EXPLANATION = "self_explanation"


RENDERABLE_MEDIA = frozenset(
    {
        MediaForm.TEXT,
        MediaForm.STEPS,
        MediaForm.STATIC_SVG,
        MediaForm.INTERACTIVE_DEMO,
    }
)
VISUAL_MEDIA = frozenset({MediaForm.STATIC_SVG, MediaForm.INTERACTIVE_DEMO})
REVEAL_HELP_LEVELS = frozenset(
    {
        HelpLevel.KEY_KNOWLEDGE,
        HelpLevel.PARTIAL_DEMONSTRATION,
        HelpLevel.FULL_DEMONSTRATION,
    }
)


@dataclass(frozen=True, slots=True)
class AttemptEvidence:
    result: AttemptResult
    assistance: AssistanceCondition = AssistanceCondition.UNKNOWN


@dataclass(frozen=True, slots=True)
class AssistanceBasis:
    intent: ImmediateIntent = ImmediateIntent.DEFAULT
    attempts: tuple[AttemptEvidence, ...] = ()
    blockage_reviewed: bool = False
    blockage_cause: BlockageCause | None = None
    renderable_media: frozenset[MediaForm] = frozenset({MediaForm.TEXT})
    plan_declared_media: MediaForm | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.intent, ImmediateIntent):
            raise ValueError("intent must be an ImmediateIntent")
        if not isinstance(self.attempts, tuple) or len(self.attempts) > MAX_ATTEMPTS:
            raise ValueError("attempts must be a bounded tuple")
        if any(not isinstance(attempt, AttemptEvidence) for attempt in self.attempts):
            raise ValueError("each attempt must be AttemptEvidence")
        if not isinstance(self.blockage_reviewed, bool):
            raise ValueError("blockage_reviewed must be a bool")
        if self.blockage_cause is not None and not isinstance(
            self.blockage_cause, BlockageCause
        ):
            raise ValueError("blockage_cause must be BlockageCause or None")
        if (
            not isinstance(self.renderable_media, frozenset)
            or not self.renderable_media
        ):
            raise ValueError("renderable_media must be a non-empty frozenset")
        if not self.renderable_media <= RENDERABLE_MEDIA:
            raise ValueError("renderable_media contains an unsupported form")
        if self.plan_declared_media is not None and not isinstance(
            self.plan_declared_media, MediaForm
        ):
            raise ValueError("plan_declared_media must be MediaForm or None")


@dataclass(frozen=True, slots=True)
class AssistancePolicyConfig:
    policy_version: str = POLICY_VERSION
    medium_preference: tuple[MediaForm, ...] = (
        MediaForm.STATIC_SVG,
        MediaForm.STEPS,
        MediaForm.INTERACTIVE_DEMO,
        MediaForm.TEXT,
    )
    require_prediction_before_reveal: bool = True
    fade_on_evidence: bool = True
    require_media_consistency: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.policy_version, str) or not self.policy_version.strip():
            raise ValueError("policy_version must be non-empty")
        if not self.medium_preference:
            raise ValueError("medium_preference must be non-empty")
        if len(set(self.medium_preference)) != len(self.medium_preference):
            raise ValueError("medium_preference must not contain duplicates")
        if any(item not in RENDERABLE_MEDIA for item in self.medium_preference):
            raise ValueError("medium_preference must name renderable media forms")
        if any(
            not isinstance(value, bool)
            for value in (
                self.require_prediction_before_reveal,
                self.fade_on_evidence,
                self.require_media_consistency,
            )
        ):
            raise ValueError("policy switches must be bool")


DEFAULT_POLICY_CONFIG = AssistancePolicyConfig()


@dataclass(frozen=True, slots=True)
class AssistanceDecision:
    policy_version: str
    help_level: HelpLevel
    media_form: MediaForm
    learner_output_kind: LearnerOutputKind | None
    require_output_before_reveal: bool
    withhold_answer: bool
    media_fallback: bool
    independence_claimed: bool
    reason_codes: tuple[str, ...]


def _reason_tuple(codes: set[str]) -> tuple[str, ...]:
    ordered = tuple(sorted(codes))
    if len(ordered) > MAX_REASON_CODES:
        raise ValueError("too many reason codes")
    return ordered


def _choose_media(
    basis: AssistanceBasis,
    config: AssistancePolicyConfig,
    reasons: set[str],
    *,
    order: Sequence[MediaForm] | None = None,
) -> tuple[MediaForm, bool]:
    preference = tuple(order or config.medium_preference)
    if not config.require_media_consistency:
        chosen = next(
            (item for item in preference if item in RENDERABLE_MEDIA), MediaForm.TEXT
        )
        reasons.add("media_consistency_gate_disabled")
        return chosen, chosen != preference[0]
    for form in preference:
        if form not in basis.renderable_media:
            continue
        if basis.plan_declared_media is not None and form != basis.plan_declared_media:
            continue
        reasons.add("media_consistency_gate_applied")
        return form, form != preference[0]
    declared = basis.plan_declared_media
    if (
        declared in preference
        and declared in RENDERABLE_MEDIA
        and declared in basis.renderable_media
    ):
        reasons.add("media_consistency_gate_applied")
        reasons.add("media_fallback_to_declared")
        return declared, True
    reasons.add("media_fallback_text")
    return MediaForm.TEXT, True


def _effective_order(
    config: AssistancePolicyConfig, help_level: HelpLevel
) -> tuple[MediaForm, ...]:
    if help_level in REVEAL_HELP_LEVELS:
        return config.medium_preference
    return (MediaForm.STEPS, MediaForm.TEXT)


def _basis_attempt_reasons(basis: AssistanceBasis, reasons: set[str]) -> None:
    if basis.attempts:
        reasons.add("app_record_only_not_independence_proof")


def evaluate_assistance_policy(
    basis: AssistanceBasis,
    config: AssistancePolicyConfig = DEFAULT_POLICY_CONFIG,
) -> AssistanceDecision:
    """Select one scaffold tier and media form from a validated basis."""
    if not isinstance(basis, AssistanceBasis):
        raise TypeError("basis must be AssistanceBasis")
    if not isinstance(config, AssistancePolicyConfig):
        raise TypeError("config must be AssistancePolicyConfig")

    reasons: set[str] = set()
    _basis_attempt_reasons(basis, reasons)
    intent = basis.intent
    help_level: HelpLevel
    media_form: MediaForm
    media_fallback = False
    explicit_request = intent is not ImmediateIntent.DEFAULT

    if intent in {ImmediateIntent.PAUSE_OR_STOP, ImmediateIntent.DECLINE}:
        reasons.add("explicit_pause_or_decline")
        help_level = HelpLevel.WAIT
        media_form = MediaForm.NONE
    elif intent in {ImmediateIntent.SELF_ATTEMPT_FIRST, ImmediateIntent.NO_HINTS}:
        reasons.add("explicit_independent_attempt_preserved")
        if intent is ImmediateIntent.NO_HINTS:
            reasons.add("explicit_no_hints")
        help_level = HelpLevel.WAIT
        media_form = MediaForm.NONE
    elif intent is ImmediateIntent.DIRECT_ANSWER:
        reasons.add("explicit_direct_answer")
        reasons.add("no_forced_prediction_on_explicit_request")
        help_level = HelpLevel.FULL_DEMONSTRATION
        media_form, media_fallback = _choose_media(
            basis, config, reasons, order=_effective_order(config, help_level)
        )
    elif intent is ImmediateIntent.HINT_ONLY:
        reasons.add("explicit_hint_only")
        reasons.add("no_forced_prediction_on_explicit_request")
        help_level = HelpLevel.DIRECTIONAL_HINT
        media_form = MediaForm.TEXT
    elif intent is ImmediateIntent.STEP_BY_STEP:
        reasons.add("explicit_step_by_step")
        reasons.add("no_forced_prediction_on_explicit_request")
        help_level = HelpLevel.PARTIAL_DEMONSTRATION
        media_form, media_fallback = _choose_media(
            basis, config, reasons, order=_effective_order(config, help_level)
        )
    elif intent in {ImmediateIntent.ADVICE_ONLY, ImmediateIntent.NO_PRACTICE}:
        reasons.add("explicit_advice_or_no_practice")
        reasons.add("no_forced_prediction_on_explicit_request")
        help_level = HelpLevel.KEY_KNOWLEDGE
        media_form, media_fallback = _choose_media(
            basis, config, reasons, order=_effective_order(config, help_level)
        )
    else:
        help_level, reasons = _evidence_help_level(basis, config, reasons)
        if help_level is HelpLevel.WAIT:
            media_form = MediaForm.NONE
        else:
            media_form, media_fallback = _choose_media(
                basis,
                config,
                reasons,
                order=_effective_order(config, help_level),
            )

    gate = (
        config.require_prediction_before_reveal
        and not explicit_request
        and help_level in REVEAL_HELP_LEVELS
        and media_form
        in {MediaForm.STATIC_SVG, MediaForm.INTERACTIVE_DEMO, MediaForm.STEPS}
    )
    learner_output_kind: LearnerOutputKind | None
    if gate:
        reasons.add("learner_output_required_before_reveal")
        learner_output_kind = (
            LearnerOutputKind.PREDICTION
            if media_form in VISUAL_MEDIA
            else LearnerOutputKind.SELF_EXPLANATION
        )
    else:
        learner_output_kind = None
        if media_form is MediaForm.NONE and help_level is HelpLevel.WAIT:
            reasons.add("no_reveal")
        elif (
            config.require_prediction_before_reveal
            and explicit_request
            and help_level in REVEAL_HELP_LEVELS
        ):
            reasons.add("prediction_gate_not_applied_to_explicit_request")
        else:
            reasons.add("immediate_reveal")

    return AssistanceDecision(
        policy_version=config.policy_version,
        help_level=help_level,
        media_form=media_form,
        learner_output_kind=learner_output_kind,
        require_output_before_reveal=gate,
        withhold_answer=help_level is not HelpLevel.FULL_DEMONSTRATION,
        media_fallback=media_fallback,
        independence_claimed=False,
        reason_codes=_reason_tuple(reasons),
    )


def _evidence_help_level(
    basis: AssistanceBasis,
    config: AssistancePolicyConfig,
    reasons: set[str],
) -> tuple[HelpLevel, set[str]]:
    if not basis.attempts:
        reasons.add("no_attempt_evidence")
        reasons.add("preserve_independent_attempt")
        return HelpLevel.WAIT, reasons

    last = basis.attempts[-1]
    if last.result is AttemptResult.CORRECT:
        if not config.fade_on_evidence:
            reasons.add("fixed_support_no_fade")
            return HelpLevel.GUIDED_OBSERVATION, reasons
        if last.assistance in {
            AssistanceCondition.CONFIRMED_UNAIDED,
            AssistanceCondition.RECORDED_NO_HINT,
        }:
            reasons.add("fade_after_correct_unaided_or_no_hint")
            return HelpLevel.WAIT, reasons
        reasons.add("reduce_support_without_independence_claim")
        return HelpLevel.GUIDED_OBSERVATION, reasons
    if last.result in {AttemptResult.UNKNOWN, AttemptResult.SKIPPED}:
        reasons.add("unknown_or_skipped_result_preserved")
        reasons.add("preserve_independent_attempt")
        return HelpLevel.WAIT, reasons
    if not basis.blockage_reviewed:
        reasons.add("single_or_unreviewed_wrong_insufficient")
        reasons.add("preserve_independent_attempt")
        return HelpLevel.WAIT, reasons
    if basis.blockage_cause is None:
        reasons.add("blockage_reviewed_cause_unknown")
        return HelpLevel.GUIDED_OBSERVATION, reasons
    if basis.blockage_cause in {
        BlockageCause.PROBLEM_STATEMENT,
        BlockageCause.RETRIEVAL,
    }:
        reasons.add("blockage_cause_observation")
        return HelpLevel.GUIDED_OBSERVATION, reasons
    if basis.blockage_cause is BlockageCause.UNDERSTANDING:
        reasons.add("blockage_cause_key_knowledge")
        return HelpLevel.KEY_KNOWLEDGE, reasons
    reasons.add("blockage_cause_partial_demonstration")
    return HelpLevel.PARTIAL_DEMONSTRATION, reasons


__all__ = [
    "AttemptEvidence",
    "AttemptResult",
    "AssistanceBasis",
    "AssistanceCondition",
    "AssistanceDecision",
    "AssistancePolicyConfig",
    "DEFAULT_POLICY_CONFIG",
    "LearnerOutputKind",
    "MediaForm",
    "POLICY_VERSION",
    "RENDERABLE_MEDIA",
    "REVEAL_HELP_LEVELS",
    "VISUAL_MEDIA",
    "evaluate_assistance_policy",
]
