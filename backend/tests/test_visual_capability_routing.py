"""Offline tests for deterministic visual capability negotiation."""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest

from app.services.agent.openui_catalog import OPENUI_CATALOG_V2_SPEC
from app.services.explainer_demo_contract import FAMILY_PARAM_IDS
from app.services.explainer_generic_contract_base import GENERIC_KINDS
from app.services.visual_capability_routing import (
    DEFAULT_REGISTRY,
    REGISTRY_VERSION,
    VisualCapability,
    VisualCapabilityError,
    VisualRequest,
    capability_by_id,
    resolve_schema_ref,
    route_visual,
    validate_registry,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
MARKDOWN_RENDERER = REPO_ROOT / "frontend" / "src" / "components" / "ui" / "markdown-text.tsx"


def test_default_registry_is_closed_and_contains_existing_renderers() -> None:
    assert len(DEFAULT_REGISTRY) == 26
    assert len({capability.id for capability in DEFAULT_REGISTRY}) == 26
    assert capability_by_id("mermaid.diagram") is not None
    assert capability_by_id("openui.diagram") is not None
    assert capability_by_id("explainer.static_svg") is not None
    assert capability_by_id("explainer.circuit_network") is not None
    assert capability_by_id("missing") is None
    assert all(capability.version >= 1 for capability in DEFAULT_REGISTRY)


def test_registry_rejects_duplicates_and_unknown_fallbacks() -> None:
    with pytest.raises(VisualCapabilityError):
        validate_registry(())
    duplicate = (
        DEFAULT_REGISTRY[0],
        VisualCapability(
            id=DEFAULT_REGISTRY[0].id,
            version=1,
            family="text",
            renderer="x",
            needs=("rich_text",),
            interaction="none",
            compute_owner=None,
            safety_surface="text",
            schema_ref="text",
        ),
    )
    with pytest.raises(VisualCapabilityError):
        validate_registry(duplicate)
    unknown_fallback = VisualCapability(
        id="test.unknown-fallback",
        version=1,
        family="text",
        renderer="x",
        needs=("rich_text",),
        interaction="none",
        compute_owner=None,
        safety_surface="text",
        schema_ref="text",
        fallback_ids=("does.not.exist",),
    )
    with pytest.raises(VisualCapabilityError):
        validate_registry((*DEFAULT_REGISTRY, unknown_fallback))


def test_route_uses_explicit_need_and_preference_not_subject_keywords() -> None:
    request = VisualRequest(
        need="stepwise_explanation",
        preferred=("openui.steps",),
        subject_pack="history",
    )
    decision = route_visual(request)
    assert decision.capability_id == "openui.steps"
    assert decision.fallback_used is False
    assert "selected_by_preference" in decision.reason_codes
    other_subject = VisualRequest(
        need="stepwise_explanation",
        preferred=("openui.steps",),
        subject_pack="electronics",
    )
    assert route_visual(other_subject) == decision
    default_decision = route_visual(VisualRequest(need="stepwise_explanation"))
    assert default_decision.capability_id == "explainer.steps"
    assert "selected_by_registry_order" in default_decision.reason_codes


def test_constraints_filter_and_fallbacks_are_deterministic() -> None:
    mismatch = route_visual(
        VisualRequest(
            need="network_graph",
            requires_deterministic_compute=True,
        )
    )
    assert mismatch.fallback_used is True
    assert mismatch.capability_id == "explainer.static_svg"
    assert mismatch.unmet_requirements == ("requires_deterministic_compute",)
    assert "fallback_applied" in mismatch.reason_codes

    unavailable = route_visual(
        VisualRequest(
            need="network_graph",
            available=frozenset({"openui.markdown", "text.markdown"}),
        )
    )
    assert unavailable.fallback_used is True
    assert unavailable.capability_id == "openui.markdown"
    assert "capability_unavailable" in unavailable.unmet_requirements

    unsupported = route_visual(
        VisualRequest(need="circuit_dc_simulation", requires_interaction=True)
    )
    assert unsupported.fallback_used is True
    assert unsupported.capability_id == "openui.markdown"
    assert "need_not_in_registry" in unsupported.unmet_requirements
    assert (
        route_visual(
            VisualRequest(need="circuit_dc_simulation", requires_interaction=True)
        )
        == unsupported
    )


def test_unknown_available_ids_are_ignored_and_no_fallback_is_explicit() -> None:
    ignored = route_visual(
        VisualRequest(
            need="static_schematic",
            available=frozenset({"explainer.static_svg", "future.capability"}),
        )
    )
    assert ignored.capability_id == "explainer.static_svg"
    assert "unknown_available_ids_ignored" in ignored.reason_codes
    empty = route_visual(
        VisualRequest(need="stepwise_explanation", available=frozenset())
    )
    assert empty.capability_id is None
    assert empty.fallback_used is True
    assert "no_fallback_available" in empty.unmet_requirements
    assert "no_capability_available" in empty.reason_codes


def test_request_and_registry_validation() -> None:
    with pytest.raises(VisualCapabilityError):
        VisualRequest(need="Bad Need")
    with pytest.raises(VisualCapabilityError):
        VisualRequest(need="rich_text", preferred=("",))
    with pytest.raises(VisualCapabilityError):
        VisualRequest(need="rich_text", requires_interaction="yes")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        route_visual({"need": "rich_text"})  # type: ignore[arg-type]


def test_offline_runner_audits_current_layers_and_zero_budget() -> None:
    from evals.visual_capability_routing_offline import build_report

    root = Path(__file__).resolve().parents[2]
    report = build_report(root)
    assert report["schema"] == "visual-capability-routing-offline/v1"
    assert report["registry"]["version"] == REGISTRY_VERSION
    assert report["layerAudit"]["status"] == "PASS"
    assert report["layerAudit"]["expectedOpenuiComponentsPresent"] is True
    assert report["layerAudit"]["capabilityComponentRefsPresent"] is True
    assert report["routing"]["scenarioCount"] == 22
    assert report["routing"]["matchedExpectation"] == 22
    assert report["routing"]["fallbackCount"] >= 5
    assert report["subjectInvariance"]["allIdentical"] is True
    assert report["budget"]["providerCalls"] == 0
    assert report["budget"]["networkCalls"] == 0
    assert report["evidenceLevels"]["L3"].startswith("NOT RUN")
    assert report["evidenceLevels"]["L4"].startswith("NOT RUN")


def test_every_registry_schema_ref_resolves_to_a_real_validator() -> None:
    for capability in DEFAULT_REGISTRY:
        target = resolve_schema_ref(capability.schema_ref)
        assert target.schema_ref == capability.schema_ref
        assert target.validators
        for validator in target.validators:
            module = importlib.import_module(validator.module)
            assert callable(getattr(module, validator.attribute)), (
                f"{capability.id} -> {validator.module}.{validator.attribute}"
            )
        if capability.family == "openui_component":
            assert capability.schema_ref.startswith("openui:catalog_v2:")
            assert target.variant == capability.id.removeprefix("openui.")
            assert target.variant in OPENUI_CATALOG_V2_SPEC
        if capability.schema_ref.startswith("explainer_generic_contract:"):
            assert target.variant in GENERIC_KINDS
        if capability.schema_ref.startswith("explainer_demo_contract:param:"):
            assert target.variant in FAMILY_PARAM_IDS


def test_unknown_or_missing_schema_ref_fails_resolution() -> None:
    for bad_ref in ("", "   ", "missing_schema_ref", "openui:catalog_v2:unknown"):
        with pytest.raises(VisualCapabilityError):
            resolve_schema_ref(bad_ref)
    unmapped = VisualCapability(
        id="test.unmapped-schema",
        version=1,
        family="text",
        renderer="x",
        needs=("rich_text",),
        interaction="none",
        compute_owner=None,
        safety_surface="text",
        schema_ref="learn_missing_validator",
    )
    with pytest.raises(VisualCapabilityError):
        resolve_schema_ref(unmapped.schema_ref)


def test_markdown_text_schema_ref_matches_the_safe_renderer_contract() -> None:
    target = resolve_schema_ref("markdown_text_only_no_html_links")
    assert target.variant == "markdown"
    assert target.variant in OPENUI_CATALOG_V2_SPEC
    source = MARKDOWN_RENDERER.read_text(encoding="utf-8")
    assert "dangerouslySetInnerHTML=" not in source
    assert "不解析 HTML、链接" in source


def test_code_trace_scenario_routes_and_validates_end_to_end() -> None:
    from app.services.agent.openui_catalog import validate_openui_component_props

    request = VisualRequest(
        need="code_trace",
        preferred=("openui.codeTrace",),
        requires_interaction=True,
        learner_output_kind="prediction",
    )
    decision = route_visual(request)

    assert decision.capability_id == "openui.codeTrace"
    assert decision.family == "openui_component"
    assert decision.renderer == (
        "frontend/src/components/workspace-host/openui/renderers.tsx:CodeTraceBlock"
    )
    assert decision.interaction == "local"
    assert decision.safety_surface == "openui_catalog_v2"
    assert decision.fallback_used is False
    assert decision.unmet_requirements == ()
    assert request.learner_output_kind == "prediction"

    capability = capability_by_id("openui.codeTrace")
    assert capability is not None
    target = resolve_schema_ref(capability.schema_ref)
    assert target.variant == "codeTrace"
    assert target.variant in OPENUI_CATALOG_V2_SPEC
    validate_openui_component_props(
        "codeTrace",
        {
            "title": "递归调用栈",
            "language": "python",
            "code": "def f(n):\n    return 1 if n <= 1 else f(n - 1) + 1",
            "steps": [
                {"line": 1, "note": "进入 f(3)"},
                {"line": 2, "note": "调用 f(2)，栈帧继续增长"},
            ],
        },
    )
    with pytest.raises(ValueError):
        validate_openui_component_props(
            "codeTrace",
            {
                "code": "def f(n): return n",
                "steps": [{"line": 99, "note": "越界行号"}],
            },
        )


def test_visual_request_accepts_bounded_learner_output_kind() -> None:
    request = VisualRequest(need="rich_text", learner_output_kind="self_explanation")
    decision = route_visual(request)
    assert decision.capability_id == "openui.markdown"
    assert request.learner_output_kind == "self_explanation"
    with pytest.raises(VisualCapabilityError):
        VisualRequest(need="rich_text", learner_output_kind="Bad Kind")
