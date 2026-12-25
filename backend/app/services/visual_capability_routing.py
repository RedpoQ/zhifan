"""Deterministic capability registry and content-negotiation prototype.

The router consumes an explicit representation need and runtime capability
availability, then selects one bounded renderer capability or a declared
fallback. It never inspects subject keywords, learner messages, storage or a
model response. Registry entries describe the renderer contracts that already
exist; they do not add a renderer, script, schema or product route.
"""

from __future__ import annotations

import importlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

REGISTRY_VERSION = "visual_capability_registry_v1"
MAX_ID_LENGTH = 80
INTERACTIONS = frozenset({"none", "local", "submit"})
FAMILIES = frozenset(
    {
        "explainer_template",
        "mermaid_diagram",
        "openui_component",
        "static_svg",
        "text",
        "computed_result",
    }
)
IDENTIFIER_RE = re.compile(r"^[a-z][A-Za-z0-9_.-]{1,79}$")
NEED_RE = re.compile(r"^[a-z][a-z0-9_.-]{1,79}$")
DEFAULT_FALLBACK_IDS = (
    "openui.markdown",
    "explainer.steps",
    "text.markdown",
)


class VisualCapabilityError(ValueError):
    """A request or registry outside the closed capability contract."""


@dataclass(frozen=True, slots=True)
class SchemaRefValidator:
    module: str
    attribute: str


@dataclass(frozen=True, slots=True)
class SchemaRefTarget:
    schema_ref: str
    validators: tuple[SchemaRefValidator, ...]
    variant: str | None = None


_OPENUI_SCHEMA_PREFIX = "openui:catalog_v2:"
_OPENUI_VALIDATOR = SchemaRefValidator(
    "app.services.agent.openui_catalog", "validate_openui_component_props"
)
def _compute_schema_target(suffix: str, validator: str) -> SchemaRefTarget:
    schema_ref = f"compute_kernel:{suffix}"
    return SchemaRefTarget(
        schema_ref,
        (SchemaRefValidator("app.services.compute_kernel_registry", validator),),
    )


def _validator_target(
    schema_ref: str, module: str, attribute: str, variant: str | None = None
) -> SchemaRefTarget:
    return SchemaRefTarget(
        schema_ref, (SchemaRefValidator(module, attribute),), variant=variant
    )


_SCHEMA_REF_VALIDATORS: Mapping[str, SchemaRefTarget] = {
    "explainer_visualization_plan+svg_allowlist": SchemaRefTarget(
        "explainer_visualization_plan+svg_allowlist",
        (
            SchemaRefValidator(
                "app.services.explainer_visualization_plan",
                "validate_visualization_plan",
            ),
            SchemaRefValidator(
                "app.services.explainer_svg_visualization", "validate_inline_svg"
            ),
        ),
    ),
    "explainer_document": _validator_target(
        "explainer_document",
        "app.services.explainer_document",
        "validate_explainer_document",
    ),
    "explainer_demo_contract": _validator_target(
        "explainer_demo_contract",
        "app.services.explainer_demo_contract",
        "validate_data_demo",
    ),
    "explainer_demo_contract:param:quadratic": _validator_target(
        "explainer_demo_contract:param:quadratic",
        "app.services.explainer_demo_contract",
        "parse_param_demo",
        variant="quadratic",
    ),
    "explainer_generic_contract:process": _validator_target(
        "explainer_generic_contract:process",
        "app.services.explainer_generic_contract",
        "parse_generic_scene",
        variant="process",
    ),
    "explainer_generic_contract:trace": _validator_target(
        "explainer_generic_contract:trace",
        "app.services.explainer_generic_contract",
        "parse_generic_scene",
        variant="trace",
    ),
    "explainer_generic_plot_contract:relation": _validator_target(
        "explainer_generic_plot_contract:relation",
        "app.services.explainer_generic_plot_contract",
        "parse_relation_scene",
        variant="relation",
    ),
    "explainer_generic_plot_contract:vector": _validator_target(
        "explainer_generic_plot_contract:vector",
        "app.services.explainer_generic_plot_contract",
        "parse_vector_scene",
        variant="vector",
    ),
    "controlled_circuit_input_v1": _validator_target(
        "controlled_circuit_input_v1",
        "app.services.controlled_circuit_template",
        "validate_controlled_circuit_input",
    ),
    "markdown_text_only_no_html_links": SchemaRefTarget(
        "markdown_text_only_no_html_links", (_OPENUI_VALIDATOR,), variant="markdown"
    ),
    "mermaid_text_dsl_v1": _validator_target(
        "mermaid_text_dsl_v1",
        "app.services.mermaid_diagram_contract",
        "validate_mermaid_diagram",
    ),
    "vega_lite_controlled_subset": _validator_target(
        "vega_lite_controlled_subset",
        "app.services.vega_lite_contract",
        "validate_vega_lite_spec",
    ),
    "compute_kernel:symbolic.differentiate": _compute_schema_target(
        "symbolic.differentiate", "validate_differentiate_payload"
    ),
    "compute_kernel:symbolic.simplify": _compute_schema_target(
        "symbolic.simplify", "validate_simplify_payload"
    ),
    "compute_kernel:symbolic.solve": _compute_schema_target(
        "symbolic.solve", "validate_solve_payload"
    ),
    "compute_kernel:numeric.integrate": _compute_schema_target(
        "numeric.integrate", "validate_integrate_payload"
    ),
    "compute_kernel:numeric.linear_solve": _compute_schema_target(
        "numeric.linear_solve", "validate_linear_solve_payload"
    ),
}


def resolve_schema_ref(schema_ref: str) -> SchemaRefTarget:
    """Resolve a capability's ``schema_ref`` to its real backend validators."""

    if not isinstance(schema_ref, str) or not schema_ref.strip():
        raise VisualCapabilityError("schema_ref must be a non-empty string")
    from app.services.agent.openui_catalog import OPENUI_CATALOG_V2_SPEC

    if schema_ref.startswith(_OPENUI_SCHEMA_PREFIX):
        component = schema_ref.removeprefix(_OPENUI_SCHEMA_PREFIX)
        if component not in OPENUI_CATALOG_V2_SPEC:
            raise VisualCapabilityError(
                f"unknown openui catalog component in schema_ref: {component}"
            )
        target = SchemaRefTarget(schema_ref, (_OPENUI_VALIDATOR,), variant=component)
    else:
        target = _SCHEMA_REF_VALIDATORS.get(schema_ref)
        if target is None:
            raise VisualCapabilityError(f"unmapped schema_ref: {schema_ref}")
    if (
        any(
            validator.attribute == _OPENUI_VALIDATOR.attribute
            for validator in target.validators
        )
        and target.variant not in OPENUI_CATALOG_V2_SPEC
    ):
        raise VisualCapabilityError(
            f"schema_ref {schema_ref} names unknown openui component: "
            f"{target.variant}"
        )
    for validator in target.validators:
        module = importlib.import_module(validator.module)
        if not callable(getattr(module, validator.attribute, None)):
            raise VisualCapabilityError(
                f"schema_ref {schema_ref} validator is missing: "
                f"{validator.module}.{validator.attribute}"
            )
    return target


@dataclass(frozen=True, slots=True)
class VisualCapability:
    id: str
    version: int
    family: str
    renderer: str
    needs: tuple[str, ...]
    interaction: str
    compute_owner: str | None
    safety_surface: str
    schema_ref: str
    fallback_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not IDENTIFIER_RE.match(self.id):
            raise VisualCapabilityError("capability id is invalid")
        if isinstance(self.version, bool) or not isinstance(self.version, int):
            raise VisualCapabilityError("capability version must be an int")
        if self.version < 1:
            raise VisualCapabilityError("capability version must be positive")
        if self.family not in FAMILIES:
            raise VisualCapabilityError("capability family is unsupported")
        if not isinstance(self.renderer, str) or not self.renderer.strip():
            raise VisualCapabilityError("capability renderer must be non-empty")
        if (
            not isinstance(self.needs, tuple)
            or not self.needs
            or any(
                not isinstance(need, str) or not NEED_RE.match(need)
                for need in self.needs
            )
        ):
            raise VisualCapabilityError("capability needs must be bounded identifiers")
        if len(set(self.needs)) != len(self.needs):
            raise VisualCapabilityError("capability needs must be unique")
        if self.interaction not in INTERACTIONS:
            raise VisualCapabilityError("capability interaction is unsupported")
        if self.compute_owner is not None and (
            not isinstance(self.compute_owner, str) or not self.compute_owner.strip()
        ):
            raise VisualCapabilityError("compute_owner must be non-empty or None")
        for field_name in ("safety_surface", "schema_ref"):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise VisualCapabilityError(f"{field_name} must be non-empty")
        if not isinstance(self.fallback_ids, tuple) or any(
            not isinstance(item, str) or not IDENTIFIER_RE.match(item)
            for item in self.fallback_ids
        ):
            raise VisualCapabilityError("fallback_ids must be bounded identifiers")


def _compute_capability(
    suffix: str, need: str, safety_surface: str
) -> VisualCapability:
    return VisualCapability(
        id=f"compute.{suffix}",
        version=1, family="computed_result",
        renderer="app.services.compute_kernel_registry.invoke_kernel",
        needs=(need,),
        interaction="none",
        compute_owner="app.services.compute_kernel_registry",
        safety_surface=safety_surface,
        schema_ref=f"compute_kernel:{suffix}",
        fallback_ids=("explainer.steps", "text.markdown"),
    )


DEFAULT_CAPABILITIES: tuple[VisualCapability, ...] = (
    VisualCapability(
        id="explainer.static_svg",
        version=1, family="static_svg",
        renderer="app.services.explainer_svg_visualization.render_svg_visualization_html",
        needs=("static_schematic", "structural_relation"),
        interaction="none", compute_owner=None,
        safety_surface="frozen_iframe_svg_allowlist",
        schema_ref="explainer_visualization_plan+svg_allowlist",
        fallback_ids=("explainer.steps",),
    ),
    VisualCapability(
        id="explainer.steps",
        version=1, family="explainer_template",
        renderer="app.services.explainer_demo_templates.render_steps_html",
        needs=("stepwise_explanation",),
        interaction="local", compute_owner=None,
        safety_surface="frozen_iframe_script_style_csp",
        schema_ref="explainer_document",
        fallback_ids=("openui.steps", "text.markdown"),
    ),
    VisualCapability(
        id="explainer.mechanism",
        version=1, family="explainer_template",
        renderer="app.services.explainer_demo_templates.render_mechanism_html",
        needs=("process_sequence", "state_transition"),
        interaction="local", compute_owner=None,
        safety_surface="frozen_iframe_script_style_csp",
        schema_ref="explainer_demo_contract",
        fallback_ids=("explainer.generic_process", "explainer.steps"),
    ),
    VisualCapability(
        id="explainer.param_quadratic",
        version=1, family="explainer_template",
        renderer="app.services.explainer_demo_templates.render_param_html",
        needs=("parameter_sweep_quadratic", "numeric_curve"),
        interaction="local", compute_owner="app.services.explainer_param_demo",
        safety_surface="frozen_iframe_script_style_csp",
        schema_ref="explainer_demo_contract:param:quadratic",
        fallback_ids=("explainer.generic_relation", "openui.plot"),
    ),
    VisualCapability(
        id="explainer.generic_process",
        version=1, family="explainer_template",
        renderer="app.services.explainer_generic_templates.render_generic_html",
        needs=("process_sequence",),
        interaction="local", compute_owner=None,
        safety_surface="frozen_iframe_script_style_csp",
        schema_ref="explainer_generic_contract:process",
        fallback_ids=("explainer.steps",),
    ),
    VisualCapability(
        id="explainer.generic_trace",
        version=1, family="explainer_template",
        renderer="app.services.explainer_generic_templates.render_generic_html",
        needs=("algorithm_trace",),
        interaction="local", compute_owner=None,
        safety_surface="frozen_iframe_script_style_csp",
        schema_ref="explainer_generic_contract:trace",
        fallback_ids=("openui.codeTrace", "explainer.steps"),
    ),
    VisualCapability(
        id="explainer.generic_relation",
        version=1, family="explainer_template",
        renderer="app.services.explainer_generic_templates.render_generic_html",
        needs=("function_relation", "numeric_curve"),
        interaction="local",
        compute_owner="app.services.explainer_generic_formula",
        safety_surface="frozen_iframe_script_style_csp",
        schema_ref="explainer_generic_plot_contract:relation",
        fallback_ids=("explainer.param_quadratic", "openui.plot"),
    ),
    VisualCapability(
        id="explainer.generic_vector",
        version=1, family="explainer_template",
        renderer="app.services.explainer_generic_templates.render_generic_html",
        needs=("vector_2d",),
        interaction="local",
        compute_owner="app.services.explainer_generic_formula",
        safety_surface="frozen_iframe_script_style_csp",
        schema_ref="explainer_generic_plot_contract:vector",
        fallback_ids=("explainer.static_svg",),
    ),
    VisualCapability(
        id="explainer.circuit_network",
        version=1, family="explainer_template",
        renderer=(
            "app.services.controlled_circuit_template.render_controlled_circuit_html"
        ),
        needs=("multibranch_dc_circuit",),
        interaction="local",
        compute_owner="app.services.circuit_boundary",
        safety_surface="frozen_iframe_script_style_csp",
        schema_ref="controlled_circuit_input_v1",
        fallback_ids=("explainer.static_svg", "explainer.steps", "text.markdown"),
    ),
    VisualCapability(
        id="mermaid.diagram",
        version=1, family="mermaid_diagram",
        renderer="frontend/src/components/workspace-host/mermaid/MermaidDiagramBlock.tsx:MermaidDiagramBlock",
        needs=("flowchart_diagram", "sequence_diagram", "relationship_diagram"),
        interaction="none", compute_owner=None,
        safety_surface="isolated_stricter_worker_svg_allowlist",
        schema_ref="mermaid_text_dsl_v1",
        fallback_ids=(
            "openui.diagram",
            "explainer.static_svg",
            "explainer.steps",
            "openui.markdown",
        ),
    ),
    VisualCapability(
        id="vega_lite.chart",
        version=1, family="static_svg",
        renderer=(
            "frontend/src/lib/visual/vega-lite-renderer.ts:renderVegaLiteOffline"
        ),
        needs=("declarative_chart", "vega_lite_chart"),
        interaction="none",
        compute_owner="frontend/src/lib/visual/vega-lite-renderer.ts",
        safety_surface="vega_lite_controlled_subset_offline_svg",
        schema_ref="vega_lite_controlled_subset",
        fallback_ids=("explainer.static_svg", "explainer.steps", "text.markdown"),
    ),
    VisualCapability(
        id="openui.diagram",
        version=2, family="openui_component",
        renderer="frontend/src/components/workspace-host/openui/renderers.tsx:DiagramBlock",
        needs=("network_graph", "hierarchy_diagram"),
        interaction="none", compute_owner=None,
        safety_surface="openui_catalog_v2",
        schema_ref="openui:catalog_v2:diagram",
        fallback_ids=("explainer.static_svg", "openui.markdown"),
    ),
    VisualCapability(
        id="openui.plot",
        version=2, family="openui_component",
        renderer="frontend/src/components/workspace-host/openui/renderers.tsx:PlotBlock",
        needs=("single_series_plot",),
        interaction="local", compute_owner=None,
        safety_surface="openui_catalog_v2",
        schema_ref="openui:catalog_v2:plot",
        fallback_ids=("openui.markdown",),
    ),
    VisualCapability(
        id="openui.codeTrace",
        version=2, family="openui_component",
        renderer="frontend/src/components/workspace-host/openui/renderers.tsx:CodeTraceBlock",
        needs=("code_trace", "algorithm_trace"),
        interaction="local", compute_owner=None,
        safety_surface="openui_catalog_v2",
        schema_ref="openui:catalog_v2:codeTrace",
        fallback_ids=("explainer.generic_trace", "explainer.steps"),
    ),
    VisualCapability(
        id="openui.comparison",
        version=2, family="openui_component",
        renderer="frontend/src/components/workspace-host/openui/renderers.tsx:ComparisonBlock",
        needs=("comparison_table",),
        interaction="none", compute_owner=None,
        safety_surface="openui_catalog_v2",
        schema_ref="openui:catalog_v2:comparison",
        fallback_ids=("openui.markdown",),
    ),
    VisualCapability(
        id="openui.steps",
        version=2, family="openui_component",
        renderer="frontend/src/components/workspace-host/openui/renderers.tsx:StepsBlock",
        needs=("stepwise_explanation",),
        interaction="none", compute_owner=None,
        safety_surface="openui_catalog_v2",
        schema_ref="openui:catalog_v2:steps",
        fallback_ids=("explainer.steps", "text.markdown"),
    ),
    VisualCapability(
        id="openui.markdown",
        version=2, family="openui_component",
        renderer="frontend/src/components/workspace-host/openui/renderers.tsx:MarkdownBlock",
        needs=("rich_text",),
        interaction="none", compute_owner=None,
        safety_surface="openui_catalog_v2",
        schema_ref="openui:catalog_v2:markdown",
        fallback_ids=("text.markdown",),
    ),
    VisualCapability(
        id="openui.choice",
        version=2, family="openui_component",
        renderer="frontend/src/components/workspace-host/openui/renderers.tsx:ChoiceBlock",
        needs=("evidence_submission", "choice_question"),
        interaction="submit", compute_owner=None,
        safety_surface="openui_catalog_v2",
        schema_ref="openui:catalog_v2:choice",
        fallback_ids=("openui.markdown",),
    ),
    VisualCapability(
        id="openui.shortAnswer",
        version=2, family="openui_component",
        renderer="frontend/src/components/workspace-host/openui/renderers.tsx:ShortAnswerBlock",
        needs=("evidence_submission", "short_answer", "learner_explanation"),
        interaction="submit", compute_owner=None,
        safety_surface="openui_catalog_v2",
        schema_ref="openui:catalog_v2:shortAnswer",
        fallback_ids=("openui.markdown",),
    ),
    VisualCapability(
        id="openui.slider",
        version=2, family="openui_component",
        renderer="frontend/src/components/workspace-host/openui/renderers.tsx:SliderBlock",
        needs=("parameter_control",),
        interaction="local", compute_owner=None,
        safety_surface="openui_catalog_v2",
        schema_ref="openui:catalog_v2:slider",
        fallback_ids=("openui.markdown",),
    ),
    _compute_capability(
        "symbolic.differentiate",
        "symbolic_derivation",
        "restricted_expression_ast_subprocess_timeout",
    ),
    _compute_capability(
        "symbolic.simplify",
        "symbolic_simplification",
        "restricted_expression_ast_subprocess_timeout",
    ),
    _compute_capability(
        "symbolic.solve",
        "symbolic_equation_solving",
        "restricted_expression_ast_subprocess_timeout",
    ),
    _compute_capability(
        "numeric.integrate",
        "numeric_integration",
        "restricted_expression_bound_scalar_subprocess_timeout",
    ),
    _compute_capability(
        "numeric.linear_solve",
        "numeric_linear_algebra",
        "bounded_matrix_subprocess_timeout",
    ),
    VisualCapability(
        id="text.markdown",
        version=1, family="text",
        renderer="frontend/src/lib/workspace/openui/renderers:MarkdownText",
        needs=("rich_text",),
        interaction="none", compute_owner=None,
        safety_surface="trusted_plain_markdown",
        schema_ref="markdown_text_only_no_html_links",
        fallback_ids=(),
    ),
)


@dataclass(frozen=True, slots=True)
class VisualRequest:
    need: str
    available: frozenset[str] | None = None
    preferred: tuple[str, ...] = ()
    requires_interaction: bool = False
    requires_submission: bool = False
    requires_deterministic_compute: bool = False
    subject_pack: str | None = None
    learner_output_kind: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.need, str) or not NEED_RE.match(self.need):
            raise VisualCapabilityError("request need must be a bounded identifier")
        if self.available is not None and (
            not isinstance(self.available, frozenset)
            or any(not isinstance(item, str) for item in self.available)
        ):
            raise VisualCapabilityError(
                "available must be a frozenset of strings or None"
            )
        if not isinstance(self.preferred, tuple) or any(
            not isinstance(item, str) or not item.strip() for item in self.preferred
        ):
            raise VisualCapabilityError("preferred must be a tuple of capability ids")
        for field_name in (
            "requires_interaction",
            "requires_submission",
            "requires_deterministic_compute",
        ):
            if not isinstance(getattr(self, field_name), bool):
                raise VisualCapabilityError(f"{field_name} must be a bool")
        if self.subject_pack is not None and (
            not isinstance(self.subject_pack, str) or not self.subject_pack.strip()
        ):
            raise VisualCapabilityError("subject_pack must be non-empty or None")
        if self.learner_output_kind is not None and (
            not isinstance(self.learner_output_kind, str)
            or not NEED_RE.match(self.learner_output_kind)
        ):
            raise VisualCapabilityError("invalid learner_output_kind")


@dataclass(frozen=True, slots=True)
class RouteDecision:
    registry_version: str
    capability_id: str | None
    family: str | None
    renderer: str | None
    interaction: str | None
    compute_owner: str | None
    safety_surface: str | None
    fallback_used: bool
    fallback_chain: tuple[str, ...]
    unmet_requirements: tuple[str, ...]
    reason_codes: tuple[str, ...]


def validate_registry(
    capabilities: Sequence[VisualCapability],
) -> tuple[VisualCapability, ...]:
    if not capabilities:
        raise VisualCapabilityError("capability registry must not be empty")
    seen: set[str] = set()
    for capability in capabilities:
        if not isinstance(capability, VisualCapability):
            raise VisualCapabilityError("registry entries must be VisualCapability")
        if capability.id in seen:
            raise VisualCapabilityError("duplicate capability id")
        seen.add(capability.id)
    for capability in capabilities:
        for fallback in capability.fallback_ids:
            if fallback not in seen:
                raise VisualCapabilityError(
                    f"unknown fallback id {fallback} on {capability.id}"
                )
    return tuple(capabilities)


DEFAULT_REGISTRY = validate_registry(DEFAULT_CAPABILITIES)
_BY_ID: Mapping[str, VisualCapability] = {
    capability.id: capability for capability in DEFAULT_REGISTRY
}


def capability_by_id(capability_id: str) -> VisualCapability | None:
    return _BY_ID.get(capability_id)


def _meets_constraints(capability: VisualCapability, request: VisualRequest) -> bool:
    if request.requires_interaction and capability.interaction not in {
        "local",
        "submit",
    }:
        return False
    if request.requires_submission and capability.interaction != "submit":
        return False
    return not (
        request.requires_deterministic_compute and capability.compute_owner is None
    )


def _unmet_constraints(
    capabilities: Sequence[VisualCapability], request: VisualRequest
) -> tuple[str, ...]:
    unmet: set[str] = set()
    if not capabilities:
        unmet.add("need_not_in_registry")
        return tuple(sorted(unmet))
    if request.requires_interaction and not any(
        capability.interaction in {"local", "submit"} for capability in capabilities
    ):
        unmet.add("requires_interaction")
    if request.requires_submission and not any(
        capability.interaction == "submit" for capability in capabilities
    ):
        unmet.add("requires_submission")
    if request.requires_deterministic_compute and not any(
        capability.compute_owner is not None for capability in capabilities
    ):
        unmet.add("requires_deterministic_compute")
    return tuple(sorted(unmet))


def _fallback_candidates(
    supported: Sequence[VisualCapability],
    request: VisualRequest,
    registry: Sequence[VisualCapability],
) -> tuple[str, ...]:
    chain: list[str] = []
    for capability in supported:
        for fallback in capability.fallback_ids:
            if fallback not in chain:
                chain.append(fallback)
    for preferred in request.preferred:
        if preferred in chain:
            continue
        chain.append(preferred)
    for fallback in DEFAULT_FALLBACK_IDS:
        if fallback not in chain:
            chain.append(fallback)
    known = {item.id for item in registry}
    return tuple(item for item in chain if item in known)


def route_visual(
    request: VisualRequest,
    capabilities: Sequence[VisualCapability] = DEFAULT_REGISTRY,
) -> RouteDecision:
    if not isinstance(request, VisualRequest):
        raise TypeError("request must be VisualRequest")
    registry = validate_registry(capabilities)
    by_id = {capability.id: capability for capability in registry}
    reasons: set[str] = set()
    if request.available is None:
        available = set(by_id)
    else:
        unknown_available = sorted(request.available - set(by_id))
        if unknown_available:
            reasons.add("unknown_available_ids_ignored")
        available = set(request.available) & set(by_id)
    unknown_preferred = sorted(item for item in request.preferred if item not in by_id)
    if unknown_preferred:
        reasons.add("unknown_preferred_ids_ignored")
    preferred_order = {
        item: index for index, item in enumerate(request.preferred) if item in by_id
    }
    supported = [
        capability for capability in registry if request.need in capability.needs
    ]
    available_supported = [
        capability for capability in supported if capability.id in available
    ]
    eligible = [
        capability
        for capability in available_supported
        if _meets_constraints(capability, request)
    ]
    if eligible:
        ordered = sorted(
            eligible,
            key=lambda capability: (
                preferred_order.get(capability.id, len(preferred_order) + 1),
                registry.index(capability),
            ),
        )
        selected = ordered[0]
        if len(eligible) > 1:
            reasons.add("multiple_candidates_considered")
        if selected.id in preferred_order:
            reasons.add("selected_by_preference")
        else:
            reasons.add("selected_by_registry_order")
        if len(available_supported) > len(eligible):
            reasons.add("constraints_filtered_candidates")
        reasons.add("capability_negotiated")
        return RouteDecision(
            registry_version=REGISTRY_VERSION,
            capability_id=selected.id,
            family=selected.family,
            renderer=selected.renderer,
            interaction=selected.interaction,
            compute_owner=selected.compute_owner,
            safety_surface=selected.safety_surface,
            fallback_used=False,
            fallback_chain=(),
            unmet_requirements=(),
            reason_codes=tuple(sorted(reasons)),
        )
    unmet: set[str] = set()
    if not supported:
        unmet.add("need_not_in_registry")
    elif not available_supported:
        unmet.add("capability_unavailable")
    else:
        unmet.update(_unmet_constraints(available_supported, request))
    fallback_chain = _fallback_candidates(available_supported, request, registry)
    if not fallback_chain:
        fallback_chain = tuple(
            item for item in DEFAULT_FALLBACK_IDS if item in available and item in by_id
        )
    for fallback_id in fallback_chain:
        fallback = by_id.get(fallback_id)
        if fallback is None or fallback_id not in available:
            continue
        reasons.add("fallback_applied")
        reasons.add("capability_negotiated")
        return RouteDecision(
            registry_version=REGISTRY_VERSION,
            capability_id=fallback.id,
            family=fallback.family,
            renderer=fallback.renderer,
            interaction=fallback.interaction,
            compute_owner=fallback.compute_owner,
            safety_surface=fallback.safety_surface,
            fallback_used=True,
            fallback_chain=fallback_chain,
            unmet_requirements=tuple(sorted(unmet)),
            reason_codes=tuple(sorted(reasons)),
        )
    reasons.add("no_capability_available")
    return RouteDecision(
        registry_version=REGISTRY_VERSION,
        capability_id=None,
        family=None,
        renderer=None,
        interaction=None,
        compute_owner=None,
        safety_surface=None,
        fallback_used=True,
        fallback_chain=fallback_chain,
        unmet_requirements=tuple(sorted(unmet | {"no_fallback_available"})),
        reason_codes=tuple(sorted(reasons)),
    )


__all__ = [
    "DEFAULT_CAPABILITIES",
    "DEFAULT_FALLBACK_IDS",
    "DEFAULT_REGISTRY",
    "FAMILIES",
    "INTERACTIONS",
    "REGISTRY_VERSION",
    "RouteDecision",
    "SchemaRefTarget",
    "SchemaRefValidator",
    "VisualCapability",
    "VisualCapabilityError",
    "VisualRequest",
    "capability_by_id",
    "resolve_schema_ref",
    "route_visual",
    "validate_registry",
]
