"""What a Learning UI contract may do with local state, expressed as data.

Why this module exists next to ``app.services.learning_ui_contract``: three of
that document's facts are vocabularies rather than shapes — the closed set of
comparisons a conditional display may use, the closed table of registered
deterministic derivations, and the closed list of runtime fault reasons that may
reach a trace. Keeping them here keeps "what a predicate is allowed to say"
apart from "how a document is assembled", and keeps the contract module under
the G11 ceiling.

The rule this module enforces: nothing here evaluates code a model wrote. A
condition is one comparison drawn from :data:`CONDITION_COMPARISONS` applied to
one declared parameter's current local value, decided by
:func:`evaluate_conditional_rules` — a pure function over local state. A
derivation is a row of :data:`DERIVED_COMPUTATION_REGISTRY` whose owner and entry
point already exist (proved callable at import time) or whose kernel id is
already registered in :mod:`app.services.compute_kernel_registry`. A contract
that names anything else is refused.

No storage import, no connection, no HTTP, no model call, no arithmetic of its
own: the only numbers produced here are comparisons of values the caller already
holds.
"""

from __future__ import annotations

import importlib
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from app.services.compute_kernel_registry import kernel_by_id
from app.services.visual_capability_routing import (
    VisualCapabilityError,
    capability_by_id,
    resolve_schema_ref,
)

RUNTIME_VERSION = "learning_ui_runtime_v1"
CATALOG_REF_PREFIX = "openui:catalog_v2:"
CATALOG_BIND_PROP = "bindSliderId"
CONDITION_EFFECTS: tuple[str, ...] = ("reveal", "disable")
CONDITION_COMPARISONS: tuple[str, ...] = ("eq", "ne", "lt", "lte", "gt", "gte")
DERIVATION_SOURCES: tuple[str, ...] = ("capability", "kernel")
RUNTIME_FAULT_REASONS: tuple[str, ...] = (
    "contract-revision-mismatch",
    "state-stale",
    "binding-target-missing",
    "binding-unresolved",
    "binding-mismatch",
    "parameter-missing",
    "parameter-range-mismatch",
    "condition-target-missing",
    "condition-parameter-missing",
    "unsupported-version",
    "invalid-document",
)
MAX_REFERENCE_LENGTH = 80
MAX_IDENTIFIER_LENGTH = 64
TRACE_DOCUMENT_KEYS: tuple[str, ...] = (
    "traceVersion",
    "activityId",
    "artifactId",
    "contractRevision",
    "stateRevision",
    "fault",
)


class LearningUIRuntimeError(ValueError):
    """A rule, derivation or fault outside the closed runtime vocabulary."""


def _reference(value: Any, label: str, limit: int = MAX_REFERENCE_LENGTH) -> str:
    if not isinstance(value, str) or not value.strip():
        raise LearningUIRuntimeError(f"{label} must be a non-empty reference")
    if len(value) > limit:
        raise LearningUIRuntimeError(f"{label} must be at most {limit} characters")
    if any(character in value for character in "\n\r\t"):
        raise LearningUIRuntimeError(f"{label} must not contain control characters")
    return value


def _number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LearningUIRuntimeError(f"{label} must be a number")
    if not math.isfinite(float(value)):
        raise LearningUIRuntimeError(f"{label} must be finite")
    return float(value)


def _revision(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise LearningUIRuntimeError(f"{label} must be a non-negative int")
    return value


def _callable_attribute(module: str, attribute: str) -> None:
    resolved = importlib.import_module(module)
    if not callable(getattr(resolved, attribute, None)):
        raise LearningUIRuntimeError(
            f"derivation references a missing entry point: {module}.{attribute}"
        )


@dataclass(frozen=True, slots=True)
class StateCondition:
    """One comparison over one declared parameter's current local value.

    ``comparison`` is an index into :data:`CONDITION_COMPARISONS`, so a contract
    can only ask for relations this module already knows how to decide. Nothing
    here accepts an expression, a callable name or a string of code.
    """

    parameter_id: str
    comparison: str
    operand: float

    def __post_init__(self) -> None:
        _reference(self.parameter_id, "condition parameter", MAX_IDENTIFIER_LENGTH)
        if self.comparison not in CONDITION_COMPARISONS:
            raise LearningUIRuntimeError(
                f"condition comparison is not registered: {self.comparison}"
            )
        _number(self.operand, "condition operand")

    def holds(self, value: Any) -> bool:
        """Decide one comparison. Pure: no state, no request, no fallback."""

        current = _number(value, "condition value")
        if self.comparison == "eq":
            return current == self.operand
        if self.comparison == "ne":
            return current != self.operand
        if self.comparison == "lt":
            return current < self.operand
        if self.comparison == "lte":
            return current <= self.operand
        if self.comparison == "gt":
            return current > self.operand
        return current >= self.operand


def evaluate_condition(
    condition: StateCondition, values: Mapping[str, Any]
) -> bool | None:
    """Whether ``condition`` holds now, or ``None`` when local state has no value."""

    if not isinstance(condition, StateCondition):
        raise LearningUIRuntimeError("condition must be a StateCondition")
    if not isinstance(values, Mapping):
        raise LearningUIRuntimeError("conditions need a mapping of local values")
    raw = values.get(condition.parameter_id)
    if raw is None:
        return None
    return condition.holds(raw)


@dataclass(frozen=True, slots=True)
class ConditionalRule:
    """A declared consequence on one component: reveal it, or disable it."""

    component_id: str
    effect: str
    when: StateCondition

    def __post_init__(self) -> None:
        _reference(self.component_id, "conditional component", MAX_IDENTIFIER_LENGTH)
        if self.effect not in CONDITION_EFFECTS:
            raise LearningUIRuntimeError(
                f"conditional effect is not registered: {self.effect}"
            )
        if not isinstance(self.when, StateCondition):
            raise LearningUIRuntimeError("conditional rule needs a StateCondition")


@dataclass(frozen=True, slots=True)
class ConditionalOutcome:
    """What one local state reading decides, for the renderer and for a trace."""

    hidden: tuple[str, ...]
    disabled: tuple[str, ...]
    undetermined: tuple[str, ...]


def validate_condition_targets(
    rules: Sequence[ConditionalRule],
    *,
    answer_component_id: str,
    declared_components: Sequence[str],
    parameter_ids: Sequence[str],
) -> None:
    """Refuse a rule that names something its document does not contain.

    ``disable`` only means something on the component that accepts the answer,
    ``reveal`` on a component the contract declares, and a rule may only read a
    declared parameter. A rule outside those needs would be a predicate no state
    could ever decide, so it is refused where it is declared.
    """

    _reference(answer_component_id, "answer component", MAX_IDENTIFIER_LENGTH)
    seen: set[tuple[str, str]] = set()
    for rule in rules:
        if not isinstance(rule, ConditionalRule):
            raise LearningUIRuntimeError("conditional rules must be ConditionalRule")
        if rule.effect == "disable" and rule.component_id != answer_component_id:
            raise LearningUIRuntimeError(
                "conditional disable must name the component that accepts the answer"
            )
        if rule.effect == "reveal" and rule.component_id not in declared_components:
            raise LearningUIRuntimeError(
                "conditional reveal must name a component this contract declares"
            )
        if rule.when.parameter_id not in parameter_ids:
            raise LearningUIRuntimeError(
                "condition reads a parameter this contract does not declare"
            )
        key = (rule.component_id, rule.effect)
        if key in seen:
            raise LearningUIRuntimeError(
                "two conditions cannot share one component and effect"
            )
        seen.add(key)


def evaluate_conditional_rules(
    rules: Sequence[ConditionalRule], values: Mapping[str, Any]
) -> ConditionalOutcome:
    """Decide every declared rule from local values alone.

    ``undetermined`` names the rules whose parameter has no local value yet: the
    renderer keeps its default there instead of guessing, and a trace can record
    that the decision had not been made. Declaring rules is the only expressive
    power a contract has — this function is the single interpreter of them.
    """

    if not isinstance(values, Mapping):
        raise LearningUIRuntimeError("conditions need a mapping of local values")
    hidden: list[str] = []
    disabled: list[str] = []
    undetermined: list[str] = []
    for rule in rules:
        if not isinstance(rule, ConditionalRule):
            raise LearningUIRuntimeError("conditional rules must be ConditionalRule")
        held = evaluate_condition(rule.when, values)
        if held is None:
            undetermined.append(rule.component_id)
        elif rule.effect == "reveal" and not held:
            hidden.append(rule.component_id)
        elif rule.effect == "disable" and held:
            disabled.append(rule.component_id)
    return ConditionalOutcome(
        hidden=tuple(dict.fromkeys(hidden)),
        disabled=tuple(dict.fromkeys(disabled)),
        undetermined=tuple(dict.fromkeys(undetermined)),
    )


def bindable_display_kind(schema_ref: str) -> str:
    """The catalog variant if a slider may drive it, and an error if it may not.

    "Display" is not enough: a component only follows a slider when the catalog
    gives it the bind property. That is the catalogue's fact, read here instead
    of restated, so a binding can never name a card that cannot move.
    """

    from app.services.agent.openui_catalog import OPENUI_CATALOG_V2_SPEC

    try:
        target = resolve_schema_ref(schema_ref)
    except VisualCapabilityError as error:
        raise LearningUIRuntimeError(
            f"binding target is not a catalog v2 component: {schema_ref}"
        ) from error
    spec = OPENUI_CATALOG_V2_SPEC.get(target.variant)
    if spec is None or spec.capability != "display":
        raise LearningUIRuntimeError(
            f"binding target is not a display component: {schema_ref}"
        )
    if CATALOG_BIND_PROP not in spec.props:
        raise LearningUIRuntimeError(
            f"binding target cannot follow a slider: {schema_ref}"
        )
    return target.variant


@dataclass(frozen=True, slots=True)
class DerivedComputationRegistration:
    """One registered deterministic derivation a contract may point a component at.

    Either ``capability``-sourced — a registered capability's own owner plus an
    entry point that is callable in it — or ``kernel``-sourced, naming a row of
    the existing compute kernel registry. Both cases are proved to exist while
    this module imports, so a contract cannot name a derivation that computes
    nothing.
    """

    derivation_id: str
    source: str
    component_kind: str
    capability_id: str | None = None
    compute_owner: str | None = None
    entry_point: str | None = None
    kernel_id: str | None = None


def validate_derivation_registry(
    rows: Sequence[DerivedComputationRegistration],
) -> Mapping[str, DerivedComputationRegistration]:
    """Refuse a derivation table that names an owner, entry or kernel that is gone."""

    registered: dict[str, DerivedComputationRegistration] = {}
    for row in rows:
        if not isinstance(row, DerivedComputationRegistration):
            raise LearningUIRuntimeError(
                "derivation registry rows must be DerivedComputationRegistration"
            )
        _reference(row.derivation_id, "derivation id", MAX_IDENTIFIER_LENGTH)
        if row.derivation_id in registered:
            raise LearningUIRuntimeError(
                f"duplicate derivation id: {row.derivation_id}"
            )
        if row.source not in DERIVATION_SOURCES:
            raise LearningUIRuntimeError(
                f"derivation source is not registered: {row.source}"
            )
        _reference(
            row.component_kind, "derivation component kind", MAX_IDENTIFIER_LENGTH
        )
        bindable_display_kind(f"{CATALOG_REF_PREFIX}{row.component_kind}")
        if row.source == "capability":
            if row.kernel_id is not None:
                raise LearningUIRuntimeError(
                    "a capability derivation cannot also name a kernel"
                )
            _reference(
                row.capability_id, "derivation capability", MAX_IDENTIFIER_LENGTH
            )
            capability = capability_by_id(str(row.capability_id))
            if capability is None or capability.compute_owner is None:
                raise LearningUIRuntimeError(
                    f"derivation capability has no owner: {row.capability_id}"
                )
            if row.compute_owner != capability.compute_owner:
                raise LearningUIRuntimeError(
                    f"derivation owner is not the capability owner: {row.derivation_id}"
                )
            _reference(
                row.entry_point, "derivation entry point", MAX_IDENTIFIER_LENGTH
            )
            _callable_attribute(str(row.compute_owner), str(row.entry_point))
        else:
            if row.capability_id is not None or row.compute_owner is not None:
                raise LearningUIRuntimeError(
                    "a kernel derivation cannot also name a capability owner"
                )
            if row.entry_point is not None:
                raise LearningUIRuntimeError(
                    "a kernel derivation is named by kernel id, not by entry point"
                )
            _reference(row.kernel_id, "derivation kernel", MAX_IDENTIFIER_LENGTH)
            if kernel_by_id(str(row.kernel_id)) is None:
                raise LearningUIRuntimeError(
                    f"derivation names an unregistered kernel: {row.kernel_id}"
                )
        registered[row.derivation_id] = row
    if not registered:
        raise LearningUIRuntimeError("derivation registry must not be empty")
    return MappingProxyType(registered)


DERIVED_COMPUTATION_REGISTRY: Mapping[str, DerivedComputationRegistration] = (
    validate_derivation_registry(
        (
            DerivedComputationRegistration(
                derivation_id="quadratic.readings",
                source="capability",
                component_kind="plot",
                capability_id="explainer.param_quadratic",
                compute_owner="app.services.explainer_param_demo",
                entry_point="quadratic_readings",
            ),
            DerivedComputationRegistration(
                derivation_id="quadratic.roots",
                source="kernel",
                component_kind="plot",
                kernel_id="symbolic.solve",
            ),
        )
    )
)


def derivation_registration(derivation_id: str) -> DerivedComputationRegistration:
    """The registered derivation with this id; an unknown id is an error."""

    if not isinstance(derivation_id, str):
        raise LearningUIRuntimeError("derivation id must be a string")
    row = DERIVED_COMPUTATION_REGISTRY.get(derivation_id)
    if row is None:
        raise LearningUIRuntimeError(
            f"derivation is not registered: {derivation_id}"
        )
    return row


@dataclass(frozen=True, slots=True)
class LearningUIRuntimeTrace:
    """One runtime reading, including why it failed — never a learning fact.

    Carries the two revisions the reading was made against and, when something
    refused to work, the fault reason from :data:`RUNTIME_FAULT_REASONS`. It
    records that a renderer could not follow the contract; it does not record
    that a learner learned anything.
    """

    activity_id: str
    artifact_id: str
    contract_revision: int
    state_revision: int | None
    fault: str | None

    def __post_init__(self) -> None:
        _reference(self.activity_id, "trace activity")
        _reference(self.artifact_id, "trace artifact")
        _revision(self.contract_revision, "trace contract revision")
        if self.state_revision is not None:
            _revision(self.state_revision, "trace state revision")
        if self.fault is not None and self.fault not in RUNTIME_FAULT_REASONS:
            raise LearningUIRuntimeError(
                f"runtime fault is not registered: {self.fault}"
            )

    def to_document(self) -> dict[str, Any]:
        return {
            "traceVersion": RUNTIME_VERSION,
            "activityId": self.activity_id,
            "artifactId": self.artifact_id,
            "contractRevision": self.contract_revision,
            "stateRevision": self.state_revision,
            "fault": self.fault,
        }


__all__ = [
    "CONDITION_COMPARISONS",
    "CONDITION_EFFECTS",
    "DERIVATION_SOURCES",
    "DERIVED_COMPUTATION_REGISTRY",
    "DerivedComputationRegistration",
    "ConditionalOutcome",
    "ConditionalRule",
    "LearningUIRuntimeError",
    "LearningUIRuntimeTrace",
    "RUNTIME_FAULT_REASONS",
    "RUNTIME_VERSION",
    "StateCondition",
    "TRACE_DOCUMENT_KEYS",
    "bindable_display_kind",
    "derivation_registration",
    "evaluate_condition",
    "evaluate_conditional_rules",
    "validate_condition_targets",
    "validate_derivation_registry",
]
