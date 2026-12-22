"""Learning UI Contract: one activity described as data, proven against its owners.

What this file proves:

* the document carries all eight facts the contract is for — activity identity,
  objective reference, local state, one component binding, deterministic
  computation, learner action, revision and fallback;
* every one of those facts is *referenced*, not copied: the capability registry
  owns the compute owner and the fallback chain, the demo contract owns the
  family's parameter ids, the OpenUI catalog v2 owns the two bound components,
  the activity service owns the activity kinds, and the existing submission
  entry is the only writer this contract names;
* the shape the browser decodes is the same shape: the TypeScript declaration in
  ``frontend/src/lib/workspace/openui/contract.ts`` is parsed here and must name
  every document key, and it must consume ``state.ts`` instead of restating the
  state protocol.

What it does not prove: that a card rendered through this contract looks right.
That needs the frontend loop (``contract.test.ts``) and, for a user path, the
desktop check.
"""

from __future__ import annotations

import ast
import importlib
import inspect
import re
from dataclasses import fields, replace
from pathlib import Path
from types import MappingProxyType

import pytest

from app.services.artifact_revision_validation import SUBMITTABLE_COMPONENT_KINDS
from app.services.artifact_service import submit_artifact_answer
from app.services.explainer_demo_contract import FAMILY_PARAM_IDS
from app.services.explainer_param_demo import quadratic_readings
from app.services.learning_ui_contract import (
    ANSWER_SCHEMA_REF,
    BIND_PROP,
    CONTRACT_DOCUMENT_KEYS,
    CONTRACT_VERSION,
    CONTROL_SCHEMA_REF,
    DISPLAY_SCHEMA_REF,
    MAX_BINDINGS,
    MAX_CONDITIONAL_RULES,
    MAX_DERIVATIONS,
    MAX_LOCAL_PARAMETERS,
    PARAM_CONTRACT_ALIGNMENT,
    SUBMISSION_ENTRY,
    SUBMISSION_OWNER,
    SUBMIT_ACTION,
    ActivityIdentity,
    ComponentBinding,
    DerivedComputation,
    DeterministicComputation,
    FallbackPlan,
    LearningUIContract,
    LearningUIContractError,
    LocalParameter,
    ParamContractAlignment,
    build_learning_ui_contract,
    contract_document,
    param_contract_alignment,
    submit_component_schemas,
    validate_learning_ui_contract,
    validate_param_contract_alignment,
)
from app.services.learning_ui_runtime import (
    CONDITION_COMPARISONS,
    DERIVED_COMPUTATION_REGISTRY,
    RUNTIME_FAULT_REASONS,
    RUNTIME_VERSION,
    TRACE_DOCUMENT_KEYS,
    ConditionalRule,
    DerivedComputationRegistration,
    LearningUIRuntimeError,
    LearningUIRuntimeTrace,
    StateCondition,
    bindable_display_kind,
    evaluate_conditional_rules,
    validate_derivation_registry,
)
from app.services.visual_capability_routing import capability_by_id, resolve_schema_ref

REPO_ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = REPO_ROOT / "backend" / "app" / "services" / "learning_ui_contract.py"
RUNTIME_PATH = REPO_ROOT / "backend" / "app" / "services" / "learning_ui_runtime.py"
FRONTEND_CONTRACT = (
    REPO_ROOT / "frontend" / "src" / "lib" / "workspace" / "openui" / "contract.ts"
)
FRONTEND_CATALOG = (
    REPO_ROOT / "frontend" / "src" / "lib" / "workspace" / "openui" / "catalog.ts"
)


def activity_identity(**overrides: object) -> ActivityIdentity:
    values: dict[str, object] = {
        "activity_id": "act_1",
        "activity_kind": "practice",
        "objective_id": "obj_1",
    }
    values.update(overrides)
    return ActivityIdentity(**values)  # type: ignore[arg-type]


def local_parameters() -> tuple[LocalParameter, ...]:
    return (
        LocalParameter(
            component_id="slider-a",
            parameter_id="a",
            minimum=-2.0,
            maximum=2.0,
            value=1.0,
            step=0.1,
        ),
        LocalParameter(
            component_id="slider-h",
            parameter_id="h",
            minimum=-4.0,
            maximum=4.0,
            value=0.0,
            step=0.1,
        ),
        LocalParameter(
            component_id="slider-k",
            parameter_id="k",
            minimum=-4.0,
            maximum=4.0,
            value=0.0,
            step=0.1,
        ),
    )


def build_contract(**overrides: object):
    values: dict[str, object] = {
        "activity": activity_identity(),
        "artifact_id": "art_1",
        "revision": 3,
        "local_state": local_parameters(),
        "bindings": (
            ComponentBinding(
                source_component_id="slider-a", target_component_id="curve"
            ),
        ),
        "answer_component_id": "answer",
    }
    values.update(overrides)
    return build_learning_ui_contract(**values)  # type: ignore[arg-type]


def two_bindings() -> tuple[ComponentBinding, ...]:
    return (
        ComponentBinding(source_component_id="slider-a", target_component_id="curve"),
        ComponentBinding(source_component_id="slider-a", target_component_id="roots"),
    )


def quadratic_derivations() -> tuple[DerivedComputation, ...]:
    return (
        DerivedComputation(derivation_id="quadratic.readings", component_id="curve"),
        DerivedComputation(derivation_id="quadratic.roots", component_id="roots"),
    )


def gated_answer() -> tuple[ConditionalRule, ...]:
    return (
        ConditionalRule(
            component_id="answer",
            effect="disable",
            when=StateCondition(parameter_id="a", comparison="eq", operand=0.0),
        ),
        ConditionalRule(
            component_id="curve",
            effect="reveal",
            when=StateCondition(parameter_id="h", comparison="ne", operand=0.0),
        ),
    )


def test_document_carries_every_contract_fact() -> None:
    document = contract_document(
        build_contract(
            bindings=two_bindings(),
            derivations=quadratic_derivations(),
            conditions=gated_answer(),
        )
    )

    assert tuple(document) == CONTRACT_DOCUMENT_KEYS
    assert document["contractVersion"] == CONTRACT_VERSION
    assert document["capabilityId"] == "explainer.param_quadratic"
    assert document["activity"] == {
        "activityId": "act_1",
        "activityKind": "practice",
        "objectiveId": "obj_1",
    }
    assert [entry["parameterId"] for entry in document["localState"]] == ["a", "h", "k"]
    assert document["localState"][0] == {
        "componentId": "slider-a",
        "parameterId": "a",
        "minimum": -2.0,
        "maximum": 2.0,
        "value": 1.0,
        "step": 0.1,
    }
    assert document["bindings"] == [
        {
            "sourceComponentId": "slider-a",
            "targetComponentId": "curve",
            "targetSchemaRef": DISPLAY_SCHEMA_REF,
            "bindProp": BIND_PROP,
        },
        {
            "sourceComponentId": "slider-a",
            "targetComponentId": "roots",
            "targetSchemaRef": DISPLAY_SCHEMA_REF,
            "bindProp": BIND_PROP,
        },
    ]
    assert document["derivations"] == [
        {"derivationId": "quadratic.readings", "componentId": "curve"},
        {"derivationId": "quadratic.roots", "componentId": "roots"},
    ]
    assert document["conditions"] == [
        {
            "componentId": "answer",
            "effect": "disable",
            "parameterId": "a",
            "comparison": "eq",
            "operand": 0.0,
        },
        {
            "componentId": "curve",
            "effect": "reveal",
            "parameterId": "h",
            "comparison": "ne",
            "operand": 0.0,
        },
    ]
    assert document["computation"] == {
        "family": "quadratic",
        "computeOwner": "app.services.explainer_param_demo",
        "entryPoint": "quadratic_readings",
    }
    assert document["learnerAction"] == {
        "action": SUBMIT_ACTION,
        "componentId": "answer",
        "componentSchemaRef": ANSWER_SCHEMA_REF,
        "submissionOwner": SUBMISSION_OWNER,
        "submissionEntry": SUBMISSION_ENTRY,
    }
    assert document["revision"] == {"artifactId": "art_1", "revision": 3}
    assert document["fallback"] == {
        "capabilityIds": ["explainer.generic_relation", "openui.plot"],
        "textCapabilityId": "text.markdown",
    }


def test_one_link_is_still_one_record_inside_a_bounded_collection() -> None:
    assert [field.name for field in fields(ComponentBinding)] == [
        "source_component_id",
        "target_component_id",
        "target_schema_ref",
    ]
    assert len(two_bindings()) <= MAX_BINDINGS
    document = contract_document(build_contract(bindings=two_bindings()))

    assert isinstance(document["bindings"], list)
    assert len(document["bindings"]) == 2
    assert all(isinstance(entry, dict) for entry in document["bindings"])

    with pytest.raises(LearningUIContractError):
        ComponentBinding(source_component_id="slider-a", target_component_id="slider-a")


def test_binding_collection_ceiling_is_refused_not_trimmed() -> None:
    targets = tuple(f"display-{index}" for index in range(MAX_BINDINGS + 1))
    too_many = tuple(
        ComponentBinding(
            source_component_id="slider-a",
            target_component_id=target,
            target_schema_ref="openui:catalog_v2:codeTrace",
        )
        for target in targets
    )
    with pytest.raises(LearningUIContractError, match="bindings"):
        build_contract(bindings=too_many)

    with pytest.raises(LearningUIContractError, match="display component"):
        build_contract(
            bindings=(
                ComponentBinding(
                    source_component_id="slider-a", target_component_id="readout"
                ),
                ComponentBinding(
                    source_component_id="slider-h", target_component_id="readout"
                ),
            )
        )

    with pytest.raises(LearningUIContractError, match="local parameter"):
        build_contract(
            bindings=(
                ComponentBinding(
                    source_component_id="slider-ghost", target_component_id="curve"
                ),
            )
        )

    with pytest.raises(LearningUIContractError, match="slider cannot also"):
        build_contract(
            bindings=(
                ComponentBinding(
                    source_component_id="slider-a", target_component_id="slider-h"
                ),
            )
        )


def test_binding_target_must_be_a_display_that_follows_a_slider() -> None:
    assert bindable_display_kind(DISPLAY_SCHEMA_REF) == "plot"
    assert bindable_display_kind("openui:catalog_v2:codeTrace") == "codeTrace"

    for moved in (
        "openui:catalog_v2:slider",
        "openui:catalog_v2:shortAnswer",
        "openui:catalog_v2:markdown",
        "openui:catalog_v2:notRegistered",
    ):
        with pytest.raises(LearningUIContractError):
            ComponentBinding(
                source_component_id="slider-a",
                target_component_id="curve",
                target_schema_ref=moved,
            )
    with pytest.raises(LearningUIRuntimeError, match="follow a slider"):
        bindable_display_kind("openui:catalog_v2:markdown")


def test_local_state_ceiling_is_refused_not_trimmed() -> None:
    assert len(local_parameters()) <= MAX_LOCAL_PARAMETERS
    overflowing = tuple(
        LocalParameter(
            component_id=f"slider-{index}",
            parameter_id=f"p{index}",
            minimum=-1.0,
            maximum=1.0,
            value=0.0,
            step=0.1,
        )
        for index in range(MAX_LOCAL_PARAMETERS + 1)
    )
    with pytest.raises(LearningUIContractError, match="local parameters"):
        LearningUIContract(
            contract_version=CONTRACT_VERSION,
            capability_id="explainer.param_quadratic",
            activity=activity_identity(),
            local_state=overflowing,
            bindings=(ComponentBinding("slider-a", "curve"),),
            derivations=(),
            conditions=(),
            computation=DeterministicComputation(
                family="quadratic",
                compute_owner="app.services.explainer_param_demo",
                entry_point="quadratic_readings",
            ),
            learner_action=build_contract().learner_action,
            revision=build_contract().revision,
            fallback=build_contract().fallback,
        )


def test_registry_owns_the_computation_and_the_fallback_chain() -> None:
    contract = build_contract()
    capability = capability_by_id(contract.capability_id)
    assert capability is not None
    assert contract.computation.compute_owner == capability.compute_owner
    assert contract.fallback.capability_ids == capability.fallback_ids

    owner = importlib.import_module(contract.computation.compute_owner)
    entry = getattr(owner, contract.computation.entry_point)
    assert entry is quadratic_readings


def test_bound_components_are_the_catalog_v2_slider_and_plot() -> None:
    control = resolve_schema_ref(CONTROL_SCHEMA_REF)
    display = resolve_schema_ref(DISPLAY_SCHEMA_REF)

    assert control.variant == "slider"
    assert display.variant == "plot"
    assert control.schema_ref == "openui:catalog_v2:slider"
    assert display.schema_ref == "openui:catalog_v2:plot"


def test_param_alignment_covers_every_implemented_family() -> None:
    assert set(PARAM_CONTRACT_ALIGNMENT) == set(FAMILY_PARAM_IDS)
    for family, row in PARAM_CONTRACT_ALIGNMENT.items():
        capability = capability_by_id(row.capability_id)
        assert capability is not None, family
        assert capability.interaction == "local"
        assert capability.compute_owner is not None
        owner = importlib.import_module(capability.compute_owner)
        assert callable(getattr(owner, row.entry_point, None))
        assert param_contract_alignment(family) is row

    with pytest.raises(LearningUIContractError):
        param_contract_alignment("cubic")
    with pytest.raises(LearningUIContractError, match="missing entry point"):
        validate_param_contract_alignment(
            (
                ParamContractAlignment(
                    family="quadratic",
                    capability_id="explainer.param_quadratic",
                    entry_point="quadratic_ghost",
                ),
            )
        )
    with pytest.raises(LearningUIContractError):
        validate_param_contract_alignment(
            (
                ParamContractAlignment(
                    family="quadratic",
                    capability_id="openui.slider",
                    entry_point="quadratic_readings",
                ),
            )
        )
    with pytest.raises(LearningUIContractError):
        validate_param_contract_alignment(
            (
                ParamContractAlignment(
                    family="quadratic",
                    capability_id="explainer.param_quadratic",
                    entry_point="quadratic_readings",
                ),
                ParamContractAlignment(
                    family="quadratic",
                    capability_id="explainer.param_quadratic",
                    entry_point="quadratic_readings",
                ),
            )
        )


def test_local_state_must_be_the_family_parameters() -> None:
    with pytest.raises(LearningUIContractError):
        build_contract(local_state=local_parameters()[:2])

    duplicated = (
        LocalParameter(
            component_id="slider-a",
            parameter_id="a",
            minimum=0.0,
            maximum=1.0,
            value=0.5,
            step=0.1,
        ),
        LocalParameter(
            component_id="slider-a",
            parameter_id="h",
            minimum=0.0,
            maximum=1.0,
            value=0.5,
            step=0.1,
        ),
        LocalParameter(
            component_id="slider-k",
            parameter_id="k",
            minimum=0.0,
            maximum=1.0,
            value=0.5,
            step=0.1,
        ),
    )
    with pytest.raises(LearningUIContractError):
        build_contract(local_state=duplicated)


def test_local_parameter_range_is_enforced() -> None:
    with pytest.raises(LearningUIContractError):
        LocalParameter(
            component_id="slider-a",
            parameter_id="a",
            minimum=2.0,
            maximum=2.0,
            value=2.0,
            step=0.1,
        )
    with pytest.raises(LearningUIContractError):
        LocalParameter(
            component_id="slider-a",
            parameter_id="a",
            minimum=-1.0,
            maximum=1.0,
            value=3.0,
            step=0.1,
        )
    with pytest.raises(LearningUIContractError):
        LocalParameter(
            component_id="slider-a",
            parameter_id="a",
            minimum=-1.0,
            maximum=1.0,
            value=0.0,
            step=0.0,
        )


def test_binding_source_must_be_a_declared_parameter() -> None:
    with pytest.raises(LearningUIContractError):
        build_contract(
            bindings=(
                ComponentBinding(
                    source_component_id="slider-ghost", target_component_id="curve"
                ),
            )
        )


def test_answer_component_cannot_be_a_slider_or_the_bound_display() -> None:
    with pytest.raises(LearningUIContractError):
        build_contract(answer_component_id="curve")
    for parameter_id in ("slider-a", "slider-h", "slider-k"):
        with pytest.raises(LearningUIContractError):
            build_contract(answer_component_id=parameter_id)


def test_answer_component_kind_must_be_a_catalog_v2_submit_component() -> None:
    assert submit_component_schemas() == {
        "openui:catalog_v2:shortAnswer",
        "openui:catalog_v2:choice",
    }
    assert build_contract().learner_action.component_schema_ref == ANSWER_SCHEMA_REF
    chosen = build_contract(answer_schema_ref="openui:catalog_v2:choice")
    assert chosen.learner_action.component_schema_ref == "openui:catalog_v2:choice"

    for moved in (
        "openui:catalog_v2:slider",
        "openui:catalog_v2:plot",
        "openui:catalog_v2:notRegistered",
    ):
        with pytest.raises(LearningUIContractError):
            build_contract(answer_schema_ref=moved)


def test_submit_capability_matches_the_submission_gate() -> None:
    catalog_components = {
        schema_ref.removeprefix("openui:catalog_v2:")
        for schema_ref in submit_component_schemas()
    }
    gate_components = frozenset(SUBMITTABLE_COMPONENT_KINDS)
    catalog_only = sorted(catalog_components - gate_components)
    gate_only = sorted(gate_components - catalog_components)

    assert catalog_components == gate_components, (
        "catalog v2 submit capability and artifact_revision_validation disagree: "
        f"catalog submits but the gate does not {catalog_only}; "
        f"the gate submits but the catalog does not {gate_only}"
    )


def test_activity_kind_must_be_a_registered_activity_kind() -> None:
    with pytest.raises(LearningUIContractError):
        build_contract(activity=activity_identity(activity_kind="exploring"))


def test_submission_names_the_existing_entry_and_its_revision_guard() -> None:
    contract = build_contract()
    signature = inspect.signature(submit_artifact_answer)
    parameters = signature.parameters

    assert contract.learner_action.submission_owner == SUBMISSION_OWNER
    assert contract.learner_action.submission_entry == SUBMISSION_ENTRY
    assert SUBMISSION_ENTRY == submit_artifact_answer.__name__
    for required in ("artifact_id", "expected_revision", "component_id", "answer"):
        assert required in parameters, required
    assert contract.revision.revision == 3


def test_contract_module_cannot_reach_storage_api_or_a_model() -> None:
    tree = ast.parse(MODULE_PATH.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported.add(node.module)

    forbidden = {
        module
        for module in imported
        if module == "sqlite3"
        or module.startswith("app.storage")
        or module.startswith("app.api")
    }
    assert forbidden == set()
    assert "app.services.artifact_service" not in imported


def test_frontend_contract_declares_the_same_document_keys() -> None:
    source = FRONTEND_CONTRACT.read_text(encoding="utf-8")
    document = contract_document(
        build_contract(
            bindings=two_bindings(),
            derivations=quadratic_derivations(),
            conditions=gated_answer(),
        )
    )
    nested = (
        ("LearningUIContractActivity", set(document["activity"])),
        ("LearningUIContractLocalParameter", set(document["localState"][0])),
        ("LearningUIContractBinding", set(document["bindings"][0])),
        ("LearningUIContractDerivation", set(document["derivations"][0])),
        ("LearningUIContractCondition", set(document["conditions"][0])),
        ("LearningUIContractComputation", set(document["computation"])),
        ("LearningUIContractLearnerAction", set(document["learnerAction"])),
        ("LearningUIContractRevision", set(document["revision"])),
        ("LearningUIContractFallback", set(document["fallback"])),
        (
            "LearningUIContractTrace",
            set(LearningUIRuntimeTrace("act_1", "art_1", 3, 3, None).to_document()),
        ),
    )

    declared = _declared_type_keys(source, "LearningUIContract")
    assert declared == set(CONTRACT_DOCUMENT_KEYS)
    for type_name, expected in nested:
        assert _declared_type_keys(source, type_name) == expected, type_name
    assert "LEARNING_UI_CONTRACT_VERSION = 'learning_ui_contract_v1'" in source
    trace = LearningUIRuntimeTrace("act_1", "art_1", 3, 3, None).to_document()
    assert tuple(trace) == TRACE_DOCUMENT_KEYS
    assert document["conditions"][0]["comparison"] in CONDITION_COMPARISONS


def _declared_type_keys(source: str, type_name: str) -> set[str]:
    declaration = re.search(
        rf"export type {type_name} = \{{(?P<body>.*?)\n\}}", source, re.DOTALL
    )
    assert declaration is not None, f"contract.ts must declare {type_name}"
    return set(re.findall(r"^\s{2}(\w+):", declaration.group("body"), re.MULTILINE))


def test_frontend_consumes_the_state_owner_instead_of_restating_it() -> None:
    source = FRONTEND_CONTRACT.read_text(encoding="utf-8")
    state_import = re.search(r"import \{([^}]*)\} from '\./state'", source, re.DOTALL)
    assert state_import is not None, "contract.ts must import from ./state"

    names = {
        name.strip().split(" as ")[-1] for name in state_import.group(1).split(",")
    }
    for required in (
        "applyOpenUIInteraction",
        "boundSliderReading",
        "isStateCurrent",
        "restoreOpenUIState",
    ):
        assert required in names, required
    assert "export type OpenUIInteractiveState" not in source
    assert "export type OpenUIStateInvalidation" not in source


def test_bind_prop_matches_the_catalog_v2_property_name() -> None:
    from app.services.learning_ui_runtime import CATALOG_BIND_PROP

    catalog = FRONTEND_CATALOG.read_text(encoding="utf-8")

    assert CATALOG_BIND_PROP == BIND_PROP
    assert f"OPENUI_BIND_SLIDER_PROP = '{BIND_PROP}'" in catalog
    assert f'"{BIND_PROP}":' in (
        REPO_ROOT / "backend" / "app" / "services" / "agent" / "openui_catalog.py"
    ).read_text(encoding="utf-8")


def test_validation_refuses_a_contract_that_repoints_an_owner() -> None:
    contract = build_contract()
    foreign_compute = replace(
        contract,
        computation=DeterministicComputation(
            family="quadratic",
            compute_owner="app.services.explainer_svg_visualization",
            entry_point="quadratic_readings",
        ),
    )
    foreign_entry = replace(
        contract,
        computation=DeterministicComputation(
            family="quadratic",
            compute_owner="app.services.explainer_param_demo",
            entry_point="build_param_svg",
        ),
    )
    foreign_capability = replace(contract, capability_id="openui.plot")
    foreign_fallback = replace(
        contract,
        fallback=FallbackPlan(
            capability_ids=("openui.markdown",), text_capability_id="text.markdown"
        ),
    )
    non_text_fallback = replace(
        contract,
        fallback=FallbackPlan(
            capability_ids=contract.fallback.capability_ids,
            text_capability_id="openui.plot",
        ),
    )
    foreign_submit = replace(
        contract,
        learner_action=replace(
            contract.learner_action, submission_owner="app.api.artifacts"
        ),
    )
    unsupported_version = replace(contract, contract_version="learning_ui_contract_v0")

    for candidate in (
        foreign_compute,
        foreign_entry,
        foreign_capability,
        foreign_fallback,
        non_text_fallback,
        foreign_submit,
        unsupported_version,
    ):
        with pytest.raises(LearningUIContractError):
            validate_learning_ui_contract(candidate)


def test_derivations_come_from_the_registered_registry() -> None:
    assert {"quadratic.readings", "quadratic.roots"} <= set(
        DERIVED_COMPUTATION_REGISTRY
    )
    document = contract_document(
        build_contract(bindings=two_bindings(), derivations=quadratic_derivations())
    )
    assert [entry["derivationId"] for entry in document["derivations"]] == [
        "quadratic.readings",
        "quadratic.roots",
    ]

    with pytest.raises(LearningUIContractError, match="not registered"):
        build_contract(derivations=(DerivedComputation("quadratic.ghost", "curve"),))
    with pytest.raises(LearningUIContractError, match="role"):
        build_contract(
            bindings=(
                ComponentBinding(
                    source_component_id="slider-a",
                    target_component_id="trace",
                    target_schema_ref="openui:catalog_v2:codeTrace",
                ),
            ),
            derivations=(DerivedComputation("quadratic.readings", "trace"),),
        )
    with pytest.raises(LearningUIContractError, match="unbound"):
        build_contract(
            derivations=(DerivedComputation("quadratic.readings", "answer"),)
        )
    with pytest.raises(LearningUIContractError, match="two derivations"):
        build_contract(
            derivations=(
                DerivedComputation("quadratic.readings", "curve"),
                DerivedComputation("quadratic.readings", "curve"),
            )
        )
    with pytest.raises(LearningUIContractError, match="two derivations"):
        build_contract(
            bindings=two_bindings(),
            derivations=(
                DerivedComputation("quadratic.readings", "curve"),
                DerivedComputation("quadratic.roots", "curve"),
            ),
        )


def test_derivation_registry_proves_every_capability_and_kernel() -> None:
    from app.services.compute_kernel_registry import kernel_by_id

    for row in DERIVED_COMPUTATION_REGISTRY.values():
        if row.source == "kernel":
            assert kernel_by_id(str(row.kernel_id)) is not None
            assert row.capability_id is None
            continue
        capability = capability_by_id(str(row.capability_id))
        assert capability is not None and capability.compute_owner is not None
        alignment = next(
            entry
            for entry in PARAM_CONTRACT_ALIGNMENT.values()
            if entry.capability_id == row.capability_id
        )
        owner = importlib.import_module(capability.compute_owner)
        assert callable(getattr(owner, alignment.entry_point))

    with pytest.raises(LearningUIRuntimeError, match="unregistered kernel"):
        validate_derivation_registry(
            (
                DerivedComputationRegistration(
                    "ghost.kernel", "kernel", "plot", kernel_id="numeric.ghost"
                ),
            )
        )
    with pytest.raises(LearningUIRuntimeError, match="no owner"):
        validate_derivation_registry(
            (
                DerivedComputationRegistration(
                    "ghost.capability",
                    "capability",
                    "plot",
                    capability_id="openui.plot",
                ),
            )
        )
    with pytest.raises(LearningUIRuntimeError, match="catalog"):
        validate_derivation_registry(
            (
                DerivedComputationRegistration(
                    "ghost.kind", "kernel", "notAComponent", kernel_id="symbolic.solve"
                ),
            )
        )
    with pytest.raises(LearningUIRuntimeError, match="also name a kernel"):
        validate_derivation_registry(
            (
                DerivedComputationRegistration(
                    "ghost.mixed",
                    "capability",
                    "plot",
                    capability_id="explainer.param_quadratic",
                    kernel_id="symbolic.solve",
                ),
            )
        )
    with pytest.raises(LearningUIRuntimeError, match="also name a capability"):
        validate_derivation_registry(
            (
                DerivedComputationRegistration(
                    "ghost.kernel.capability",
                    "kernel",
                    "plot",
                    capability_id="explainer.param_quadratic",
                    kernel_id="symbolic.solve",
                ),
            )
        )


def test_the_derivation_table_does_not_restate_the_aligned_entry_point() -> None:
    """只有一个真源：派生表说「哪个能力」，所有者与入口点归 alignment。

    派生表曾经把 `app.services.explainer_param_demo` 与 `quadratic_readings` 抄了
    一遍；owner 会被 `capability_by_id` 纠偏，入口点不会。现在两边只能有一个写它。
    """

    runtime_source = RUNTIME_PATH.read_text(encoding="utf-8")
    alignment = param_contract_alignment("quadratic")
    capability = capability_by_id(alignment.capability_id)
    assert capability is not None and capability.compute_owner is not None

    assert alignment.entry_point not in runtime_source
    assert capability.compute_owner not in runtime_source
    document = contract_document(
        build_contract(bindings=two_bindings(), derivations=quadratic_derivations())
    )
    assert document["computation"]["entryPoint"] == alignment.entry_point
    for row in DERIVED_COMPUTATION_REGISTRY.values():
        if row.source != "capability":
            continue
        assert any(
            entry.capability_id == row.capability_id
            for entry in PARAM_CONTRACT_ALIGNMENT.values()
        ), row.derivation_id


def test_a_derivation_from_another_capability_is_refused(monkeypatch) -> None:
    # 借用另一个真实注册的能力造一行「别家的」派生，证明族不一致会被拒。
    foreign = DerivedComputationRegistration(
        "foreign.readings",
        "capability",
        "plot",
        capability_id="explainer.generic_vector",
    )
    validate_derivation_registry((foreign,))
    monkeypatch.setattr(
        "app.services.learning_ui_runtime.DERIVED_COMPUTATION_REGISTRY",
        MappingProxyType({"foreign.readings": foreign}),
    )

    with pytest.raises(LearningUIContractError, match="does not own"):
        build_contract(derivations=(DerivedComputation("foreign.readings", "curve"),))


def test_conditions_are_decided_from_local_state_alone() -> None:
    means_zero = ConditionalRule(
        component_id="answer",
        effect="disable",
        when=StateCondition(parameter_id="a", comparison="eq", operand=0.0),
    )
    reveal_offset = ConditionalRule(
        component_id="curve",
        effect="reveal",
        when=StateCondition(parameter_id="h", comparison="ne", operand=0.0),
    )

    assert evaluate_conditional_rules((means_zero,), {"a": 0.0}).disabled == ("answer",)
    assert evaluate_conditional_rules((means_zero,), {"a": 1.0}).disabled == ()
    undecided = evaluate_conditional_rules((means_zero,), {})
    assert undecided.disabled == () and undecided.undetermined == ("answer",)
    assert evaluate_conditional_rules((reveal_offset,), {"h": 0.0}).hidden == ("curve",)
    assert evaluate_conditional_rules((reveal_offset,), {"h": -1.0}).hidden == ()

    table = (
        ("eq", 0.0, 0.0, True),
        ("eq", 0.0, 1.0, False),
        ("ne", 0.0, 1.0, True),
        ("lt", 0.0, -1.0, True),
        ("lte", 0.0, 0.0, True),
        ("gt", 0.0, 1.0, True),
        ("gte", 0.0, 0.0, True),
        ("gte", 0.0, -0.1, False),
    )
    for comparison, operand, value, expected in table:
        condition = StateCondition("a", comparison, operand)
        assert condition.holds(value) is expected, comparison
    assert set(CONDITION_COMPARISONS) == {row[0] for row in table}


def test_a_condition_cannot_carry_an_expression() -> None:
    for comparison in ("a > 0", "eval", "", "__import__", "eq "):
        with pytest.raises(LearningUIRuntimeError, match="not registered"):
            StateCondition(parameter_id="a", comparison=comparison, operand=0.0)
    with pytest.raises(LearningUIRuntimeError, match="operand"):
        StateCondition(parameter_id="a", comparison="eq", operand=float("nan"))
    with pytest.raises(LearningUIRuntimeError, match="effect"):
        ConditionalRule(
            component_id="answer", effect="call", when=StateCondition("a", "eq", 0.0)
        )
    for path in (MODULE_PATH, RUNTIME_PATH):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        used = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
        assert not used & {"eval", "exec", "compile"}, path.name


def test_conditions_may_only_name_what_the_document_declares() -> None:
    assert len(gated_answer()) <= MAX_CONDITIONAL_RULES
    answer_rule = ConditionalRule(
        component_id="answer",
        effect="disable",
        when=StateCondition(parameter_id="a", comparison="eq", operand=0.0),
    )

    with pytest.raises(LearningUIContractError, match="accepts the answer"):
        build_contract(
            conditions=(
                ConditionalRule(
                    component_id="curve",
                    effect="disable",
                    when=StateCondition("a", "eq", 0.0),
                ),
            )
        )
    with pytest.raises(LearningUIContractError, match="declares"):
        build_contract(
            conditions=(
                ConditionalRule(
                    component_id="ghost",
                    effect="reveal",
                    when=StateCondition("a", "eq", 0.0),
                ),
            )
        )
    with pytest.raises(LearningUIContractError, match="parameter"):
        build_contract(
            conditions=(
                ConditionalRule(
                    component_id="answer",
                    effect="disable",
                    when=StateCondition("b", "eq", 0.0),
                ),
            )
        )
    with pytest.raises(LearningUIContractError, match="one component and effect"):
        build_contract(conditions=(answer_rule, answer_rule))
    with pytest.raises(LearningUIContractError, match="conditions"):
        build_contract(conditions=(answer_rule,) * (MAX_CONDITIONAL_RULES + 1))


def test_runtime_trace_carries_both_revisions_and_a_registered_fault() -> None:
    contract = build_contract()
    trace = LearningUIRuntimeTrace(
        activity_id=contract.activity.activity_id,
        artifact_id=contract.revision.artifact_id,
        contract_revision=contract.revision.revision,
        state_revision=None,
        fault="contract-revision-mismatch",
    )
    document = trace.to_document()
    assert tuple(document) == TRACE_DOCUMENT_KEYS
    assert document["traceVersion"] == RUNTIME_VERSION
    assert document["stateRevision"] is None
    assert document["fault"] in RUNTIME_FAULT_REASONS

    for fault in RUNTIME_FAULT_REASONS:
        assert LearningUIRuntimeTrace("act_1", "art_1", 3, 3, fault).fault == fault
    with pytest.raises(LearningUIRuntimeError, match="not registered"):
        LearningUIRuntimeTrace("act_1", "art_1", 3, 3, "renderer crashed")
    with pytest.raises(LearningUIRuntimeError, match="state revision"):
        LearningUIRuntimeTrace("act_1", "art_1", 3, -1, None)


def test_frontend_declares_the_same_runtime_faults_and_bounds() -> None:
    source = FRONTEND_CONTRACT.read_text(encoding="utf-8")
    faults = re.search(
        r"export const LEARNING_UI_RUNTIME_FAULTS = \[(?P<body>.*?)\] as const",
        source,
        re.DOTALL,
    )
    assert faults is not None, "contract.ts must declare LEARNING_UI_RUNTIME_FAULTS"
    declared = set(re.findall(r"'([a-z-]+)'", faults.group("body")))
    assert declared == set(RUNTIME_FAULT_REASONS)
    assert f"export const LEARNING_UI_RUNTIME_VERSION = '{RUNTIME_VERSION}'" in source
    for name, value in (
        ("MAX_CONTRACT_LOCAL_PARAMETERS", MAX_LOCAL_PARAMETERS),
        ("MAX_CONTRACT_BINDINGS", MAX_BINDINGS),
        ("MAX_CONTRACT_DERIVATIONS", MAX_DERIVATIONS),
        ("MAX_CONTRACT_CONDITIONS", MAX_CONDITIONAL_RULES),
    ):
        declared = re.search(rf"export const {name} = (\d+)", source)
        assert declared is not None, f"contract.ts must declare {name}"
        assert int(declared.group(1)) == value, name
