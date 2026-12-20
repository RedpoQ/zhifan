"""Composed contract for assistance decisions and declarative explainer artifacts.

The existing explainer owner keeps validating its own document bytes, frozen
templates and safety allowlists in ``explainer_document``. This module only adds
a closed ``assistance`` block and a learner-output slot around that document. It
never writes storage, changes a renderer or claims that a frozen template can
enforce a reveal gate on its own.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.services.agent.teaching_decision_types import HelpLevel
from app.services.assistance_policy import (
    RENDERABLE_MEDIA,
    REVEAL_HELP_LEVELS,
    LearnerOutputKind,
    MediaForm,
)
from app.services.explainer_demo_contract import (
    DEMO_SHAPE_STEPS,
    DEMO_SHAPE_SVG,
    DEMO_SHAPES,
)
from app.services.explainer_document import validate_explainer_document

ASSISTANCE_CONTRACT_VERSION = 1
ASSISTANCE_CONTRACT_KEYS = frozenset(
    {
        "formatVersion",
        "policyVersion",
        "mediaForm",
        "helpLevel",
        "learnerOutput",
        "revealEnforcement",
        "withholdAnswer",
        "reasonCodes",
    }
)
SLOT_KEYS = frozenset({"kind", "prompt", "requiredBeforeReveal"})
OUTPUT_KEYS = frozenset({"kind", "text"})
REVEAL_ENFORCEMENTS = frozenset({"host_required", "immediate"})
INTERACTIVE_DEMO_SHAPES = frozenset(
    shape for shape in DEMO_SHAPES if shape not in {DEMO_SHAPE_STEPS, DEMO_SHAPE_SVG}
)
MAX_PROMPT_CHARS = 500
MAX_OUTPUT_CHARS = 2000
MAX_REASON_CODES = 12
MAX_LABEL_CHARS = 80
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


class AssistanceContractError(ValueError):
    """A contract or learner output outside the closed assisted-artifact shape."""


@dataclass(frozen=True, slots=True)
class LearnerOutputSlot:
    kind: LearnerOutputKind
    prompt: str
    required_before_reveal: bool


@dataclass(frozen=True, slots=True)
class LearnerOutputSubmission:
    kind: LearnerOutputKind
    text: str


@dataclass(frozen=True, slots=True)
class AssistanceContract:
    format_version: int
    policy_version: str
    media_form: MediaForm
    help_level: HelpLevel
    learner_output: LearnerOutputSlot | None
    reveal_enforcement: str
    withhold_answer: bool
    reason_codes: tuple[str, ...]


def _mapping(value: Any, field: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise AssistanceContractError(f"{field} must be an object")
    return value


def _exact_keys(value: Mapping[str, Any], expected: frozenset[str], field: str) -> None:
    actual = frozenset(value.keys())
    if actual != expected:
        missing = sorted(expected - actual)
        extra = sorted(actual - expected)
        detail = f"missing={missing} extra={extra}"
        raise AssistanceContractError(f"{field} keys must match closed set: {detail}")


def _bounded_text(value: Any, field: str, limit: int) -> str:
    if not isinstance(value, str):
        raise AssistanceContractError(f"{field} must be a string")
    stripped = value.strip()
    if not stripped:
        raise AssistanceContractError(f"{field} must be non-empty")
    if len(stripped) > limit:
        raise AssistanceContractError(f"{field} exceeds {limit} characters")
    if _CONTROL_RE.search(stripped):
        raise AssistanceContractError(f"{field} contains control characters")
    return stripped


def _bool(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise AssistanceContractError(f"{field} must be a bool")
    return value


def parse_learner_output_slot(raw: Any) -> LearnerOutputSlot:
    value = _mapping(raw, "learnerOutput")
    _exact_keys(value, SLOT_KEYS, "learnerOutput")
    kind_raw = value.get("kind")
    if not isinstance(kind_raw, str):
        raise AssistanceContractError("learnerOutput.kind must be a string")
    try:
        kind = LearnerOutputKind(kind_raw)
    except ValueError as exc:
        raise AssistanceContractError("learnerOutput.kind is unsupported") from exc
    prompt = _bounded_text(
        value.get("prompt"), "learnerOutput.prompt", MAX_PROMPT_CHARS
    )
    required = _bool(
        value.get("requiredBeforeReveal"), "learnerOutput.requiredBeforeReveal"
    )
    return LearnerOutputSlot(kind=kind, prompt=prompt, required_before_reveal=required)


def parse_learner_output_submission(raw: Any) -> LearnerOutputSubmission:
    value = _mapping(raw, "learnerOutputSubmission")
    _exact_keys(value, OUTPUT_KEYS, "learnerOutputSubmission")
    kind_raw = value.get("kind")
    if not isinstance(kind_raw, str):
        raise AssistanceContractError("learnerOutputSubmission.kind must be a string")
    try:
        kind = LearnerOutputKind(kind_raw)
    except ValueError as exc:
        raise AssistanceContractError(
            "learnerOutputSubmission.kind is unsupported"
        ) from exc
    text = _bounded_text(
        value.get("text"), "learnerOutputSubmission.text", MAX_OUTPUT_CHARS
    )
    return LearnerOutputSubmission(kind=kind, text=text)


def validate_learner_output_against_slot(
    slot: LearnerOutputSlot, submission: LearnerOutputSubmission
) -> LearnerOutputSubmission:
    if not isinstance(slot, LearnerOutputSlot) or not isinstance(
        submission, LearnerOutputSubmission
    ):
        raise AssistanceContractError(
            "slot and submission must be parsed contract values"
        )
    if slot.kind is not submission.kind:
        raise AssistanceContractError("learner output kind does not match its slot")
    return submission


def reveal_is_allowed(
    slot: LearnerOutputSlot | None,
    submission: LearnerOutputSubmission | None,
) -> bool:
    if slot is None:
        return True
    if submission is None:
        return not slot.required_before_reveal
    validate_learner_output_against_slot(slot, submission)
    return True


def parse_assistance_contract(raw: Any) -> AssistanceContract:
    value = _mapping(raw, "assistance")
    _exact_keys(value, ASSISTANCE_CONTRACT_KEYS, "assistance")
    version = value.get("formatVersion")
    if isinstance(version, bool) or not isinstance(version, int):
        raise AssistanceContractError("assistance.formatVersion must be an int")
    if version != ASSISTANCE_CONTRACT_VERSION:
        raise AssistanceContractError("assistance.formatVersion is unsupported")
    policy_version = _bounded_text(
        value.get("policyVersion"), "assistance.policyVersion", MAX_LABEL_CHARS
    )
    media_raw = value.get("mediaForm")
    if not isinstance(media_raw, str):
        raise AssistanceContractError("assistance.mediaForm must be a string")
    try:
        media_form = MediaForm(media_raw)
    except ValueError as exc:
        raise AssistanceContractError("assistance.mediaForm is unsupported") from exc
    if media_form not in RENDERABLE_MEDIA:
        raise AssistanceContractError(
            "assistance.mediaForm cannot be attached to an artifact"
        )
    help_raw = value.get("helpLevel")
    if not isinstance(help_raw, str):
        raise AssistanceContractError("assistance.helpLevel must be a string")
    try:
        help_level = HelpLevel(help_raw)
    except ValueError as exc:
        raise AssistanceContractError("assistance.helpLevel is unsupported") from exc
    raw_slot = value.get("learnerOutput")
    slot = None if raw_slot is None else parse_learner_output_slot(raw_slot)
    enforcement = value.get("revealEnforcement")
    if not isinstance(enforcement, str) or enforcement not in REVEAL_ENFORCEMENTS:
        raise AssistanceContractError("assistance.revealEnforcement is unsupported")
    withhold = _bool(value.get("withholdAnswer"), "assistance.withholdAnswer")
    raw_reasons = value.get("reasonCodes")
    if not isinstance(raw_reasons, list) or len(raw_reasons) > MAX_REASON_CODES:
        raise AssistanceContractError("assistance.reasonCodes must be a bounded list")
    reasons: list[str] = []
    for index, item in enumerate(raw_reasons):
        reasons.append(
            _bounded_text(item, f"assistance.reasonCodes[{index}]", MAX_LABEL_CHARS)
        )
    if reasons != sorted(set(reasons)):
        raise AssistanceContractError(
            "assistance.reasonCodes must be sorted and unique"
        )
    has_gate = slot is not None and slot.required_before_reveal
    if has_gate:
        if enforcement != "host_required":
            raise AssistanceContractError(
                "a required learner output needs host_required reveal"
            )
        if not withhold:
            raise AssistanceContractError(
                "a required learner output must withhold the answer"
            )
        if help_level not in REVEAL_HELP_LEVELS:
            raise AssistanceContractError(
                "a learner output gate needs a reveal scaffold"
            )
    elif enforcement != "immediate":
        raise AssistanceContractError(
            "reveal without a required learner output must be immediate"
        )
    return AssistanceContract(
        format_version=version,
        policy_version=policy_version,
        media_form=media_form,
        help_level=help_level,
        learner_output=slot,
        reveal_enforcement=enforcement,
        withhold_answer=withhold,
        reason_codes=tuple(reasons),
    )


def _media_matches_document(document: Mapping[str, Any], media_form: MediaForm) -> bool:
    complexity = document.get("complexity")
    demo_shape = document.get("demoShape")
    visualization = document.get("visualization")
    plan_needed = (
        isinstance(visualization, Mapping) and visualization.get("needed") is True
    )
    if media_form is MediaForm.STATIC_SVG:
        return (
            complexity == "interactive" and demo_shape == DEMO_SHAPE_SVG and plan_needed
        )
    if media_form is MediaForm.INTERACTIVE_DEMO:
        return (
            complexity == "interactive"
            and demo_shape in INTERACTIVE_DEMO_SHAPES
            and plan_needed
        )
    if media_form is MediaForm.STEPS:
        return complexity == "interactive" and demo_shape == DEMO_SHAPE_STEPS
    if media_form is MediaForm.TEXT:
        return complexity == "static_card"
    return False


def validate_assisted_explainer_document(document: Any) -> AssistanceContract:
    validate_explainer_document(document)
    if not isinstance(document, Mapping):
        raise AssistanceContractError("explainer document must be an object")
    if "assistance" not in document:
        raise AssistanceContractError(
            "assisted explainer document is missing assistance"
        )
    contract = parse_assistance_contract(document.get("assistance"))
    if not _media_matches_document(document, contract.media_form):
        raise AssistanceContractError(
            "assistance.mediaForm does not match the validated explainer document"
        )
    return contract


__all__ = [
    "ASSISTANCE_CONTRACT_VERSION",
    "AssistanceContract",
    "AssistanceContractError",
    "INTERACTIVE_DEMO_SHAPES",
    "LearnerOutputSlot",
    "LearnerOutputSubmission",
    "parse_assistance_contract",
    "parse_learner_output_slot",
    "parse_learner_output_submission",
    "reveal_is_allowed",
    "validate_assisted_explainer_document",
    "validate_learner_output_against_slot",
]
