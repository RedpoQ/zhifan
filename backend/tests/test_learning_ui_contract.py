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
    PARAM_CONTRACT_ALIGNMENT,
    SUBMISSION_ENTRY,
    SUBMISSION_OWNER,
    SUBMIT_ACTION,
    ActivityIdentity,
    ComponentBinding,
    DeterministicComputation,
    FallbackPlan,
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
from app.services.visual_capability_routing import capability_by_id, resolve_schema_ref

REPO_ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = REPO_ROOT / "backend" / "app" / "services" / "learning_ui_contract.py"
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
        "binding": ComponentBinding(
            source_component_id="slider-a", target_component_id="curve"
        ),
        "answer_component_id": "answer",
    }
    values.update(overrides)
    return build_learning_ui_contract(**values)  # type: ignore[arg-type]


def test_document_carries_the_eight_contract_facts() -> None:
    document = contract_document(build_contract())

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
    assert document["binding"] == {
        "sourceComponentId": "slider-a",
        "targetComponentId": "curve",
        "bindProp": BIND_PROP,
    }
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


def test_one_binding_is_the_only_binding_that_can_be_expressed() -> None:
    assert [field.name for field in fields(ComponentBinding)] == [
        "source_component_id",
        "target_component_id",
    ]
    document = contract_document(build_contract())

    assert "bindings" not in document
    assert isinstance(document["binding"], dict)

    with pytest.raises(LearningUIContractError):
        ComponentBinding(source_component_id="slider-a", target_component_id="slider-a")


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
            binding=ComponentBinding(
                source_component_id="slider-ghost", target_component_id="curve"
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
    document = contract_document(build_contract())
    nested = (
        ("LearningUIContractActivity", set(document["activity"])),
        ("LearningUIContractLocalParameter", set(document["localState"][0])),
        ("LearningUIContractBinding", set(document["binding"])),
        ("LearningUIContractComputation", set(document["computation"])),
        ("LearningUIContractLearnerAction", set(document["learnerAction"])),
        ("LearningUIContractRevision", set(document["revision"])),
        ("LearningUIContractFallback", set(document["fallback"])),
    )

    declared = _declared_type_keys(source, "LearningUIContract")
    assert declared == set(CONTRACT_DOCUMENT_KEYS)
    for type_name, expected in nested:
        assert _declared_type_keys(source, type_name) == expected, type_name
    assert "LEARNING_UI_CONTRACT_VERSION = 'learning_ui_contract_v1'" in source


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
    catalog = FRONTEND_CATALOG.read_text(encoding="utf-8")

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
