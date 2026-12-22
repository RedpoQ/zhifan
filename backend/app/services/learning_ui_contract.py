"""One interactive learning activity, described as data instead of as a renderer.

Why this module exists: the interactive surfaces already work — catalog v2
components, the quadratic arithmetic owner and artifact revisions — but nothing
states *which* activity a card serves, *which* local state one drag owns, *who*
computes the numbers, *what* a learner can submit and *what* happens when the
artifact is revised. Each surface answered those questions in its own place, so
a second one could answer them differently without anything noticing.

This module is the single place that answers them, for one activity, as a closed
document (:func:`contract_document`). What it owns and what it does not:

* it owns the **shape** and its cross-field rules: a bounded set of
  slider-to-display bindings, a bounded local state, a bounded set of registered
  derivations, a bounded set of conditional rules, one family of parameters, one
  compute owner, one submission owner, one revision; each collection has a named
  ceiling and a contract over it is refused, not trimmed;
* it does **not** own the arithmetic (``app.services.explainer_param_demo``),
  the component catalog (``app.services.agent.openui_catalog``), the capability
  registry (``app.services.visual_capability_routing``), the activity rows
  (``app.services.activity_service``), the submission write
  (``app.services.artifact_service``) or the revision append
  (``app.services.artifact_revision_service``). Every one of those is referenced
  by name and verified to exist; none is copied;
* it writes nothing and serves nothing: no storage import, no connection, no
  HTTP, no model call. A parameter drag is local state by construction — the
  only field that can produce a learning fact is ``learner_action``, and it
  names the existing domain entry rather than performing the write. Conditional
  display and conditional disable are *declarations*: the deciding function is
  :func:`app.services.learning_ui_runtime.evaluate_conditional_rules`, so a
  model that writes the document cannot get an expression of its own executed.

Failure semantics: every rule raises :class:`LearningUIContractError`, never a
half-valid contract. The browser sees the same document and rejects it at its
own boundary, so a shape change has to be made on both ends on purpose.

The fixed values below are part of the document, not of any renderer: the
version the browser refuses when unknown, the one catalog v2 property a display
uses to follow a slider, the slider and plot catalog roles on its two ends, the
single submission action and the owner that records it, and the text family
that replaces a card nothing can draw.

The family-to-capability join (:data:`PARAM_CONTRACT_ALIGNMENT`) also lives
here, not in the registry module: that module is at its 800-line gate ceiling
and registering it would be a new exemption. The registry stays the only owner
of the entries — every fact the join proves is read from ``capability_by_id``.
"""

from __future__ import annotations

import importlib
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from app.services.explainer_demo_contract import FAMILY_PARAM_IDS
from app.services.learning_ui_runtime import (
    ConditionalRule,
    LearningUIRuntimeError,
    bindable_display_kind,
    derivation_registration,
    validate_condition_targets,
)
from app.services.visual_capability_routing import (
    VisualCapabilityError,
    capability_by_id,
    resolve_schema_ref,
)

CONTRACT_VERSION = "learning_ui_contract_v1"
BIND_PROP = "bindSliderId"
CONTROL_SCHEMA_REF = "openui:catalog_v2:slider"
DISPLAY_SCHEMA_REF = "openui:catalog_v2:plot"
SUBMIT_ACTION = "submit-answer"
SUBMISSION_OWNER = "app.services.artifact_service"
SUBMISSION_ENTRY = "submit_artifact_answer"
SUBMIT_CAPABILITY = "submit"
ANSWER_SCHEMA_REF = "openui:catalog_v2:shortAnswer"
TEXT_FALLBACK_ID = "text.markdown"
TEXT_FAMILY = "text"
MAX_REFERENCE_LENGTH = 80
MAX_COMPONENT_ID_LENGTH = 64
MAX_LOCAL_PARAMETERS = 8
MAX_BINDINGS = 4
MAX_DERIVATIONS = 4
MAX_CONDITIONAL_RULES = 6

CONTRACT_DOCUMENT_KEYS: tuple[str, ...] = (
    "contractVersion",
    "capabilityId",
    "activity",
    "localState",
    "bindings",
    "derivations",
    "conditions",
    "computation",
    "learnerAction",
    "revision",
    "fallback",
)


class LearningUIContractError(ValueError):
    """A contract outside the closed Learning UI shape."""


def _reference(value: Any, label: str, limit: int = MAX_REFERENCE_LENGTH) -> str:
    if not isinstance(value, str) or not value.strip():
        raise LearningUIContractError(f"{label} must be a non-empty reference")
    if len(value) > limit:
        raise LearningUIContractError(f"{label} must be at most {limit} characters")
    if any(character in value for character in "\n\r\t"):
        raise LearningUIContractError(f"{label} must not contain control characters")
    return value


def _number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LearningUIContractError(f"{label} must be a number")
    if not math.isfinite(float(value)):
        raise LearningUIContractError(f"{label} must be finite")
    return float(value)


def _callable_attribute(module: str, attribute: str) -> None:
    resolved = importlib.import_module(module)
    if not callable(getattr(resolved, attribute, None)):
        raise LearningUIContractError(
            f"contract references a missing entry point: {module}.{attribute}"
        )


def _catalog_schemas(capability: str) -> frozenset[str]:
    from app.services.agent.openui_catalog import OPENUI_CATALOG_V2_SPEC

    return frozenset(
        f"openui:catalog_v2:{name}"
        for name, spec in OPENUI_CATALOG_V2_SPEC.items()
        if spec.capability == capability
    )


def submit_component_schemas() -> frozenset[str]:
    """The catalog v2 components whose own capability is ``submit``.

    Derived from :data:`OPENUI_CATALOG_V2_SPEC` on every call instead of being
    restated here: adding a submittable component or demoting one is the
    catalog's decision, and this contract must follow it without a second list.
    """

    return _catalog_schemas(SUBMIT_CAPABILITY)


def _submit_schema_ref(schema_ref: str) -> str:
    """Resolve a learner action's component to a real, submittable catalog entry."""

    try:
        target = resolve_schema_ref(schema_ref)
    except VisualCapabilityError as error:
        raise LearningUIContractError(
            f"learner action component is not a catalog v2 component: {schema_ref}"
        ) from error
    if schema_ref not in submit_component_schemas():
        raise LearningUIContractError(
            f"learner action component cannot submit: {schema_ref} "
            f"(catalog kind {target.variant})"
        )
    return schema_ref


@dataclass(frozen=True, slots=True)
class ParamContractAlignment:
    """A parameter family joined to the one registered capability that computes it.

    The join carries no renderer, no needs and no fallback chain: those stay with
    the capability entry in :mod:`app.services.visual_capability_routing`, which
    is still the only registry. This record only says which registered entry a
    family belongs to and which callable inside its owner is the arithmetic.
    """

    family: str
    capability_id: str
    entry_point: str


def validate_param_contract_alignment(
    rows: Sequence[ParamContractAlignment],
) -> Mapping[str, ParamContractAlignment]:
    """Refuse a join whose capability cannot carry a deterministic contract.

    Runs while this module imports, so a renamed or demoted capability, or an
    entry point that no longer exists in its owner, fails the import instead of
    producing a contract that points at nothing. This is the single place that
    proves the entry point callable: derivations only name the capability.
    """

    aligned: dict[str, ParamContractAlignment] = {}
    for row in rows:
        if not isinstance(row, ParamContractAlignment):
            raise LearningUIContractError(
                "param contract alignment rows must be ParamContractAlignment"
            )
        _reference(row.family, "alignment family", MAX_COMPONENT_ID_LENGTH)
        if row.family in aligned:
            raise LearningUIContractError("duplicate param contract alignment family")
        capability = capability_by_id(row.capability_id)
        if capability is None:
            raise LearningUIContractError(
                "unknown capability id in param contract alignment: "
                f"{row.capability_id}"
            )
        if capability.interaction != "local" or capability.compute_owner is None:
            raise LearningUIContractError(
                f"capability {capability.id} cannot carry a param contract: "
                "it needs local interaction and a deterministic compute owner"
            )
        _reference(row.entry_point, "alignment entry point", MAX_COMPONENT_ID_LENGTH)
        _callable_attribute(capability.compute_owner, row.entry_point)
        aligned[row.family] = row
    return MappingProxyType(aligned)


PARAM_CONTRACT_ALIGNMENT: Mapping[str, ParamContractAlignment] = (
    validate_param_contract_alignment(
        (
            ParamContractAlignment(
                family="quadratic",
                capability_id="explainer.param_quadratic",
                entry_point="quadratic_readings",
            ),
        )
    )
)


def param_contract_alignment(family: str) -> ParamContractAlignment:
    """The alignment row for one parameter family; an unknown family is an error."""

    if not isinstance(family, str):
        raise LearningUIContractError("param family must be a string")
    row = PARAM_CONTRACT_ALIGNMENT.get(family)
    if row is None:
        raise LearningUIContractError(
            f"param family has no registered capability: {family}"
        )
    return row


@dataclass(frozen=True, slots=True)
class ActivityIdentity:
    """Which activity a card serves, and which Objective it works toward.

    Both are references. Whether the activity exists, what it observed and how
    far the Objective is mastered stay with the activity, observation and
    interpretation owners; this contract only says which ones it belongs to.
    """

    activity_id: str
    activity_kind: str
    objective_id: str

    def __post_init__(self) -> None:
        _reference(self.activity_id, "activity id")
        _reference(self.activity_kind, "activity kind")
        _reference(self.objective_id, "objective id")


@dataclass(frozen=True, slots=True)
class LocalParameter:
    """One slider's local numeric state: the only thing a drag is allowed to move."""

    component_id: str
    parameter_id: str
    minimum: float
    maximum: float
    value: float
    step: float

    def __post_init__(self) -> None:
        _reference(self.component_id, "parameter component id", MAX_COMPONENT_ID_LENGTH)
        _reference(self.parameter_id, "parameter id", MAX_COMPONENT_ID_LENGTH)
        minimum = _number(self.minimum, "parameter minimum")
        maximum = _number(self.maximum, "parameter maximum")
        value = _number(self.value, "parameter value")
        step = _number(self.step, "parameter step")
        if minimum >= maximum:
            raise LearningUIContractError("parameter range must be increasing")
        if step <= 0:
            raise LearningUIContractError("parameter step must be positive")
        if value < minimum or value > maximum:
            raise LearningUIContractError("parameter value must be inside its range")


@dataclass(frozen=True, slots=True)
class ComponentBinding:
    """One link from one slider to one display component.

    This record is still single-link: a link is one source, one target and the
    catalog role the target plays. Plurality lives in
    :attr:`LearningUIContract.bindings`, a bounded tuple, so a second link is a
    declared contract on purpose rather than a loosened field.
    """

    source_component_id: str
    target_component_id: str
    target_schema_ref: str = DISPLAY_SCHEMA_REF

    def __post_init__(self) -> None:
        _reference(self.source_component_id, "binding source", MAX_COMPONENT_ID_LENGTH)
        _reference(self.target_component_id, "binding target", MAX_COMPONENT_ID_LENGTH)
        if self.source_component_id == self.target_component_id:
            raise LearningUIContractError("a component cannot bind to itself")
        _reference(self.target_schema_ref, "target schema", MAX_COMPONENT_ID_LENGTH)
        try:
            bindable_display_kind(self.target_schema_ref)
        except LearningUIRuntimeError as error:
            raise LearningUIContractError(str(error)) from error

    @property
    def target_kind(self) -> str:
        """The catalog variant the target plays; the catalogue's fact, not a copy."""

        return resolve_schema_ref(self.target_schema_ref).variant


@dataclass(frozen=True, slots=True)
class DerivedComputation:
    """One registered derivation feeding one component of this document.

    Only the id is stored: which owner, entry point or kernel computes it is
    ``DERIVED_COMPUTATION_REGISTRY``'s fact, and validation proves that row
    exists. Nothing here carries arithmetic.
    """

    derivation_id: str
    component_id: str

    def __post_init__(self) -> None:
        _reference(self.derivation_id, "derivation id", MAX_COMPONENT_ID_LENGTH)
        _reference(self.component_id, "derivation component", MAX_COMPONENT_ID_LENGTH)


@dataclass(frozen=True, slots=True)
class DeterministicComputation:
    """Who computes the numbers a reader sees — never this contract, never a model."""

    family: str
    compute_owner: str
    entry_point: str

    def __post_init__(self) -> None:
        _reference(self.family, "computation family", MAX_COMPONENT_ID_LENGTH)
        _reference(self.compute_owner, "compute owner")
        _reference(self.entry_point, "entry point", MAX_COMPONENT_ID_LENGTH)


@dataclass(frozen=True, slots=True)
class LearnerAction:
    """The one interaction that leaves local state, and the owner that records it."""

    action: str
    component_id: str
    component_schema_ref: str
    submission_owner: str
    submission_entry: str

    def __post_init__(self) -> None:
        _reference(self.action, "learner action", MAX_COMPONENT_ID_LENGTH)
        _reference(
            self.component_id, "learner action component", MAX_COMPONENT_ID_LENGTH
        )
        _reference(
            self.component_schema_ref,
            "learner action component schema",
            MAX_COMPONENT_ID_LENGTH,
        )
        _reference(self.submission_owner, "submission owner")
        _reference(self.submission_entry, "submission entry", MAX_COMPONENT_ID_LENGTH)


@dataclass(frozen=True, slots=True)
class RevisionBinding:
    """The artifact revision local state and submissions stay valid at."""

    artifact_id: str
    revision: int

    def __post_init__(self) -> None:
        _reference(self.artifact_id, "artifact id")
        if isinstance(self.revision, bool) or not isinstance(self.revision, int):
            raise LearningUIContractError("artifact revision must be an int")
        if self.revision < 0:
            raise LearningUIContractError("artifact revision must not be negative")


@dataclass(frozen=True, slots=True)
class FallbackPlan:
    """What to render when the bound card cannot be, strongest first."""

    capability_ids: tuple[str, ...]
    text_capability_id: str

    def __post_init__(self) -> None:
        if not isinstance(self.capability_ids, tuple) or not self.capability_ids:
            raise LearningUIContractError("fallback must name at least one capability")
        for capability_id in self.capability_ids:
            _reference(capability_id, "fallback capability", MAX_COMPONENT_ID_LENGTH)
        if len(set(self.capability_ids)) != len(self.capability_ids):
            raise LearningUIContractError("fallback capabilities must be unique")
        _reference(self.text_capability_id, "text fallback", MAX_COMPONENT_ID_LENGTH)


@dataclass(frozen=True, slots=True)
class LearningUIContract:
    """One activity's interaction, revision and failure semantics in one document."""

    contract_version: str
    capability_id: str
    activity: ActivityIdentity
    local_state: tuple[LocalParameter, ...]
    bindings: tuple[ComponentBinding, ...]
    derivations: tuple[DerivedComputation, ...]
    conditions: tuple[ConditionalRule, ...]
    computation: DeterministicComputation
    learner_action: LearnerAction
    revision: RevisionBinding
    fallback: FallbackPlan

    def __post_init__(self) -> None:
        _reference(self.contract_version, "contract version", MAX_COMPONENT_ID_LENGTH)
        _reference(self.capability_id, "capability id", MAX_COMPONENT_ID_LENGTH)
        if not isinstance(self.local_state, tuple) or not self.local_state:
            raise LearningUIContractError("contract must declare its local parameters")
        if len(self.local_state) > MAX_LOCAL_PARAMETERS:
            raise LearningUIContractError(
                f"contract declares more than {MAX_LOCAL_PARAMETERS} local parameters"
            )
        for parameter in self.local_state:
            if not isinstance(parameter, LocalParameter):
                raise LearningUIContractError(
                    "local state entries must be LocalParameter"
                )
        bounded = (
            ("bindings", self.bindings, ComponentBinding, MAX_BINDINGS),
            ("derivations", self.derivations, DerivedComputation, MAX_DERIVATIONS),
            ("conditions", self.conditions, ConditionalRule, MAX_CONDITIONAL_RULES),
        )
        for label, collection, expected, ceiling in bounded:
            if not isinstance(collection, tuple):
                raise LearningUIContractError(f"{label} must be a tuple")
            if len(collection) > ceiling:
                raise LearningUIContractError(f"more than {ceiling} {label} declared")
            for entry in collection:
                if not isinstance(entry, expected):
                    raise LearningUIContractError(f"{label} entries have wrong shape")
        shapes = (
            ("activity", self.activity, ActivityIdentity),
            ("computation", self.computation, DeterministicComputation),
            ("learner action", self.learner_action, LearnerAction),
            ("revision", self.revision, RevisionBinding),
            ("fallback", self.fallback, FallbackPlan),
        )
        for label, value, expected in shapes:
            if not isinstance(value, expected):
                raise LearningUIContractError(f"{label} has the wrong shape")


def validate_learning_ui_contract(contract: LearningUIContract) -> LearningUIContract:
    """The cross-field rules every exported contract must satisfy.

    Each check points at an existing owner: the capability registry for the
    compute owner and the fallback chain, the demo contract for the family's
    parameters, the OpenUI catalog v2 for each bound component's role, and the
    activity service for the activity kind. Reuse is checked, not asserted.
    """

    if not isinstance(contract, LearningUIContract):
        raise LearningUIContractError("contract must be a LearningUIContract")
    if contract.contract_version != CONTRACT_VERSION:
        raise LearningUIContractError("contract version is unsupported")

    from app.services.activity_service import ACTIVITY_KINDS

    if contract.activity.activity_kind not in ACTIVITY_KINDS:
        raise LearningUIContractError("activity kind is not a registered activity kind")

    family = contract.computation.family
    if family not in FAMILY_PARAM_IDS:
        raise LearningUIContractError("computation family has no registered parameters")
    alignment = param_contract_alignment(family)
    if contract.capability_id != alignment.capability_id:
        raise LearningUIContractError(
            "contract names a capability its family does not own"
        )
    capability = capability_by_id(alignment.capability_id)
    if capability is None or capability.compute_owner is None:
        raise LearningUIContractError("aligned capability has no deterministic owner")
    if contract.computation.compute_owner != capability.compute_owner:
        raise LearningUIContractError("compute owner is not the capability's owner")
    if contract.computation.entry_point != alignment.entry_point:
        raise LearningUIContractError("entry point is not the aligned family's entry")
    _callable_attribute(
        contract.computation.compute_owner, contract.computation.entry_point
    )

    control = resolve_schema_ref(CONTROL_SCHEMA_REF)
    display = resolve_schema_ref(DISPLAY_SCHEMA_REF)
    if control.variant != "slider" or display.variant != "plot":
        raise LearningUIContractError(
            "bound components are not the bound catalog roles"
        )

    parameter_ids = tuple(parameter.parameter_id for parameter in contract.local_state)
    if parameter_ids != FAMILY_PARAM_IDS[family]:
        raise LearningUIContractError("local state is not the family's parameter set")
    component_ids = tuple(parameter.component_id for parameter in contract.local_state)
    if len(set(component_ids)) != len(component_ids):
        raise LearningUIContractError("two parameters cannot share one slider")
    if not contract.bindings:
        raise LearningUIContractError("contract must declare at least one binding")
    targets = tuple(binding.target_component_id for binding in contract.bindings)
    if len(set(targets)) != len(targets):
        raise LearningUIContractError("two bindings cannot drive one display component")
    for binding in contract.bindings:
        if binding.source_component_id not in component_ids:
            raise LearningUIContractError("binding source is not a local parameter")
        if binding.target_component_id in component_ids:
            raise LearningUIContractError("a slider cannot also be a bound display")
    answer_id = contract.learner_action.component_id
    if answer_id in component_ids or answer_id in targets:
        raise LearningUIContractError(
            "the answer component cannot be a slider or the display it binds"
        )
    _validate_derivations(contract, targets)
    _validate_conditions(contract)

    if contract.learner_action.action != SUBMIT_ACTION:
        raise LearningUIContractError("learner action must be the submission action")
    _submit_schema_ref(contract.learner_action.component_schema_ref)
    if contract.learner_action.submission_owner != SUBMISSION_OWNER:
        raise LearningUIContractError("submission must go through the existing writer")
    if contract.learner_action.submission_entry != SUBMISSION_ENTRY:
        raise LearningUIContractError("submission entry must be the existing entry")
    _callable_attribute(
        contract.learner_action.submission_owner,
        contract.learner_action.submission_entry,
    )

    if contract.fallback.capability_ids != capability.fallback_ids:
        raise LearningUIContractError("fallback must be the capability's own chain")
    text_capability = capability_by_id(contract.fallback.text_capability_id)
    if text_capability is None or text_capability.family != TEXT_FAMILY:
        raise LearningUIContractError(
            "text fallback must be a registered text capability"
        )
    return contract


def _validate_derivations(
    contract: LearningUIContract, targets: tuple[str, ...]
) -> None:
    """Every derivation is a registered row that computes its bound target.

    Its declared catalog role must be the role the binding says the target plays.
    """

    roles = {
        binding.target_component_id: binding.target_kind
        for binding in contract.bindings
    }
    seen_derivations: set[str] = set()
    seen_components: set[str] = set()
    for derivation in contract.derivations:
        if derivation.derivation_id in seen_derivations:
            raise LearningUIContractError("two derivations cannot share one id")
        if derivation.component_id in seen_components:
            raise LearningUIContractError("one component cannot follow two derivations")
        try:
            registration = derivation_registration(derivation.derivation_id)
        except LearningUIRuntimeError as error:
            raise LearningUIContractError(str(error)) from error
        if (
            registration.capability_id is not None
            and registration.capability_id != contract.capability_id
        ):
            raise LearningUIContractError(
                "derivation belongs to a capability this contract does not own"
            )
        if derivation.component_id not in targets:
            raise LearningUIContractError("derivation feeds an unbound component")
        if roles[derivation.component_id] != registration.component_kind:
            raise LearningUIContractError("derivation does not compute its role")
        seen_derivations.add(derivation.derivation_id)
        seen_components.add(derivation.component_id)


def _validate_conditions(contract: LearningUIContract) -> None:
    """Conditional rules may only name what this document declares.

    The rules themselves are the runtime's vocabulary; what they are allowed to
    name is this document's fact, so the call site supplies the declared
    components and parameters.
    """

    try:
        validate_condition_targets(
            contract.conditions,
            answer_component_id=contract.learner_action.component_id,
            declared_components=tuple(
                binding.target_component_id for binding in contract.bindings
            ),
            parameter_ids=tuple(
                parameter.parameter_id for parameter in contract.local_state
            ),
        )
    except LearningUIRuntimeError as error:
        raise LearningUIContractError(str(error)) from error


def build_learning_ui_contract(
    *,
    activity: ActivityIdentity,
    artifact_id: str,
    revision: int,
    local_state: Sequence[LocalParameter],
    bindings: Sequence[ComponentBinding],
    answer_component_id: str,
    answer_schema_ref: str = ANSWER_SCHEMA_REF,
    derivations: Sequence[DerivedComputation] = (),
    conditions: Sequence[ConditionalRule] = (),
) -> LearningUIContract:
    """Assemble one contract and prove it against every owner it references.

    The family comes from the parameters themselves: ``FAMILY_PARAM_IDS`` is the
    demo contract's fact, so a caller that passes ``a``/``h``/``k`` gets the
    quadratic owner and cannot ask for arithmetic nobody implemented. The
    component that receives the learner's answer is separate from the bound
    displays: a drag is local, the answer is the only thing that leaves.
    """

    parameters = tuple(local_state)
    family = _family_of(parameters)
    alignment = param_contract_alignment(family)
    capability = capability_by_id(alignment.capability_id)
    if capability is None or capability.compute_owner is None:
        raise LearningUIContractError("aligned capability has no deterministic owner")
    contract = LearningUIContract(
        contract_version=CONTRACT_VERSION,
        capability_id=alignment.capability_id,
        activity=activity,
        local_state=parameters,
        bindings=tuple(bindings),
        derivations=tuple(derivations),
        conditions=tuple(conditions),
        computation=DeterministicComputation(
            family=family,
            compute_owner=capability.compute_owner,
            entry_point=alignment.entry_point,
        ),
        learner_action=LearnerAction(
            action=SUBMIT_ACTION,
            component_id=answer_component_id,
            component_schema_ref=answer_schema_ref,
            submission_owner=SUBMISSION_OWNER,
            submission_entry=SUBMISSION_ENTRY,
        ),
        revision=RevisionBinding(artifact_id=artifact_id, revision=revision),
        fallback=FallbackPlan(
            capability_ids=capability.fallback_ids,
            text_capability_id=TEXT_FALLBACK_ID,
        ),
    )
    return validate_learning_ui_contract(contract)


def _family_of(parameters: Sequence[LocalParameter]) -> str:
    parameter_ids = tuple(parameter.parameter_id for parameter in parameters)
    for family, required in FAMILY_PARAM_IDS.items():
        if parameter_ids == required:
            return family
    raise LearningUIContractError("parameters do not match any implemented family")


def contract_document(contract: LearningUIContract) -> dict[str, Any]:
    """The wire shape the browser decodes. Validated first, so it is always whole."""

    checked = validate_learning_ui_contract(contract)
    return {
        "contractVersion": checked.contract_version,
        "capabilityId": checked.capability_id,
        "activity": {
            "activityId": checked.activity.activity_id,
            "activityKind": checked.activity.activity_kind,
            "objectiveId": checked.activity.objective_id,
        },
        "localState": [
            {
                "componentId": parameter.component_id,
                "parameterId": parameter.parameter_id,
                "minimum": parameter.minimum,
                "maximum": parameter.maximum,
                "value": parameter.value,
                "step": parameter.step,
            }
            for parameter in checked.local_state
        ],
        "bindings": [
            {
                "sourceComponentId": binding.source_component_id,
                "targetComponentId": binding.target_component_id,
                "targetSchemaRef": binding.target_schema_ref,
                "bindProp": BIND_PROP,
            }
            for binding in checked.bindings
        ],
        "derivations": [
            {
                "derivationId": derivation.derivation_id,
                "componentId": derivation.component_id,
            }
            for derivation in checked.derivations
        ],
        "conditions": [
            {
                "componentId": rule.component_id,
                "effect": rule.effect,
                "parameterId": rule.when.parameter_id,
                "comparison": rule.when.comparison,
                "operand": rule.when.operand,
            }
            for rule in checked.conditions
        ],
        "computation": {
            "family": checked.computation.family,
            "computeOwner": checked.computation.compute_owner,
            "entryPoint": checked.computation.entry_point,
        },
        "learnerAction": {
            "action": checked.learner_action.action,
            "componentId": checked.learner_action.component_id,
            "componentSchemaRef": checked.learner_action.component_schema_ref,
            "submissionOwner": checked.learner_action.submission_owner,
            "submissionEntry": checked.learner_action.submission_entry,
        },
        "revision": {
            "artifactId": checked.revision.artifact_id,
            "revision": checked.revision.revision,
        },
        "fallback": {
            "capabilityIds": list(checked.fallback.capability_ids),
            "textCapabilityId": checked.fallback.text_capability_id,
        },
    }


__all__ = [
    "BIND_PROP",
    "CONTRACT_DOCUMENT_KEYS",
    "ANSWER_SCHEMA_REF",
    "CONTRACT_VERSION",
    "CONTROL_SCHEMA_REF",
    "DISPLAY_SCHEMA_REF",
    "MAX_BINDINGS",
    "MAX_CONDITIONAL_RULES",
    "MAX_DERIVATIONS",
    "MAX_LOCAL_PARAMETERS",
    "SUBMISSION_ENTRY",
    "SUBMISSION_OWNER",
    "SUBMIT_ACTION",
    "TEXT_FALLBACK_ID",
    "ActivityIdentity",
    "ComponentBinding",
    "DerivedComputation",
    "DeterministicComputation",
    "FallbackPlan",
    "LearnerAction",
    "LearningUIContract",
    "LearningUIContractError",
    "LocalParameter",
    "PARAM_CONTRACT_ALIGNMENT",
    "ParamContractAlignment",
    "RevisionBinding",
    "build_learning_ui_contract",
    "contract_document",
    "param_contract_alignment",
    "submit_component_schemas",
    "validate_learning_ui_contract",
    "validate_param_contract_alignment",
]
