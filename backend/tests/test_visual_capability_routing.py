"""Offline tests for deterministic visual capability negotiation."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.services.visual_capability_routing import (
    DEFAULT_REGISTRY,
    REGISTRY_VERSION,
    VisualCapability,
    VisualCapabilityError,
    VisualRequest,
    capability_by_id,
    route_visual,
    validate_registry,
)


def test_default_registry_is_closed_and_contains_existing_renderers() -> None:
    assert len(DEFAULT_REGISTRY) == 18
    assert len({capability.id for capability in DEFAULT_REGISTRY}) == 18
    assert capability_by_id("openui.diagram") is not None
    assert capability_by_id("explainer.static_svg") is not None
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
