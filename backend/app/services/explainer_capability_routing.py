"""Pure adapter from the explainer write path to visual capability routing.

``visual_capability_routing`` owns the registry and the deterministic
negotiation. This module owns only the mapping from the explainer's explicit
visualization plan and existing demo shapes to one ``VisualRequest``, and the
mapping from an unmet requirement or capability gap to the existing degraded
reason prefix. It never inspects subject names or keywords, never adds a model
output field, never writes state and never calls a model.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.services.explainer_demo_contract import (
    DEMO_SHAPE_MECHANISM,
    DEMO_SHAPE_PARAM,
    DEMO_SHAPE_PROCESS,
    DEMO_SHAPE_RELATION,
    DEMO_SHAPE_STEPS,
    DEMO_SHAPE_SVG,
    DEMO_SHAPE_TRACE,
    DEMO_SHAPE_TREE,
    DEMO_SHAPE_VECTOR,
)
from app.services.visual_capability_routing import (
    RouteDecision,
    VisualRequest,
    route_visual,
)

CAPABILITY_REASON_PREFIX = "capability:"
NO_CAPABILITY_REASON = "no_capability_available"
WRITE_PATH_AVAILABLE: frozenset[str] | None = None


@dataclass(frozen=True, slots=True)
class ShapeCapability:
    need: str
    preferred: tuple[str, ...]
    requires_interaction: bool
    requires_deterministic_compute: bool


@dataclass(frozen=True, slots=True)
class CapabilityNegotiation:
    applicable: bool
    request: VisualRequest | None
    decision: RouteDecision | None
    degraded: bool
    fallback_reason: str | None


SHAPE_CAPABILITIES: Mapping[str, ShapeCapability] = {
    DEMO_SHAPE_STEPS: ShapeCapability(
        "stepwise_explanation", ("explainer.steps",), False, False
    ),
    DEMO_SHAPE_MECHANISM: ShapeCapability(
        "process_sequence", ("explainer.mechanism",), True, False
    ),
    DEMO_SHAPE_PARAM: ShapeCapability(
        "parameter_sweep_quadratic", ("explainer.param_quadratic",), True, True
    ),
    DEMO_SHAPE_PROCESS: ShapeCapability(
        "process_sequence", ("explainer.generic_process",), True, False
    ),
    DEMO_SHAPE_TRACE: ShapeCapability(
        "algorithm_trace", ("explainer.generic_trace",), True, False
    ),
    DEMO_SHAPE_RELATION: ShapeCapability(
        "function_relation", ("explainer.generic_relation",), True, True
    ),
    DEMO_SHAPE_VECTOR: ShapeCapability(
        "vector_2d", ("explainer.generic_vector",), True, True
    ),
    DEMO_SHAPE_TREE: ShapeCapability(
        "hierarchy_diagram", ("openui.diagram",), False, False
    ),
    DEMO_SHAPE_SVG: ShapeCapability(
        "static_schematic", ("explainer.static_svg",), False, False
    ),
}


def build_visual_request(
    demo_shape: str | None,
    *,
    available: frozenset[str] | None = None,
    requires_interaction: bool | None = None,
    requires_submission: bool = False,
    requires_deterministic_compute: bool | None = None,
    subject_pack: str | None = None,
) -> VisualRequest | None:
    """One VisualRequest for a known demo shape, or None for legacy shapes."""
    shape = SHAPE_CAPABILITIES.get(demo_shape) if isinstance(demo_shape, str) else None
    if shape is None:
        return None
    return VisualRequest(
        need=shape.need,
        available=available,
        preferred=shape.preferred,
        requires_interaction=(
            shape.requires_interaction
            if requires_interaction is None
            else requires_interaction
        ),
        requires_submission=requires_submission,
        requires_deterministic_compute=(
            shape.requires_deterministic_compute
            if requires_deterministic_compute is None
            else requires_deterministic_compute
        ),
        subject_pack=subject_pack,
    )


def capability_reason(decision: RouteDecision) -> str | None:
    """The existing degraded-reason prefix for a gap or unmet constraint."""
    if decision.unmet_requirements:
        return f"{CAPABILITY_REASON_PREFIX}{decision.unmet_requirements[0]}"
    if decision.capability_id is None:
        return f"{CAPABILITY_REASON_PREFIX}{NO_CAPABILITY_REASON}"
    return None


def negotiate_visual_request(request: VisualRequest) -> CapabilityNegotiation:
    """Route one explicit request and project the degraded reason if any."""
    decision = route_visual(request)
    fallback_reason = capability_reason(decision)
    return CapabilityNegotiation(
        applicable=True,
        request=request,
        decision=decision,
        degraded=fallback_reason is not None,
        fallback_reason=fallback_reason,
    )


def negotiate_explainer_visual(
    plan: Mapping[str, Any] | None,
    demo_shape: str | None,
    *,
    available: frozenset[str] | None = None,
    requires_interaction: bool | None = None,
    requires_submission: bool = False,
    requires_deterministic_compute: bool | None = None,
    subject_pack: str | None = None,
) -> CapabilityNegotiation:
    """Negotiate one explainer answer; needed=false never reports a gap."""
    if isinstance(plan, Mapping) and plan.get("needed") is False:
        return CapabilityNegotiation(False, None, None, False, None)
    request = build_visual_request(
        demo_shape,
        available=available,
        requires_interaction=requires_interaction,
        requires_submission=requires_submission,
        requires_deterministic_compute=requires_deterministic_compute,
        subject_pack=subject_pack,
    )
    if request is None:
        return CapabilityNegotiation(False, None, None, False, None)
    return negotiate_visual_request(request)


def apply_write_path_routing(
    data: Mapping[str, Any],
    *,
    available: frozenset[str] | None = None,
    subject_pack: str | None = None,
) -> dict[str, Any]:
    """Apply capability degradation to one parsed explainer answer before write."""
    result = dict(data)
    if result.get("demoFallbackReason"):
        return result
    plan = result.get("visualization")
    demo_shape = result.get("demoShape")
    negotiation = negotiate_explainer_visual(
        plan if isinstance(plan, Mapping) else None,
        demo_shape if isinstance(demo_shape, str) else None,
        available=WRITE_PATH_AVAILABLE if available is None else available,
        subject_pack=subject_pack,
    )
    if not negotiation.degraded or negotiation.fallback_reason is None:
        return result
    result["demoShape"] = DEMO_SHAPE_STEPS
    result["demo"] = None
    result["generic"] = None
    result["svg"] = None
    result["visualization"] = None
    result["demoFallbackReason"] = negotiation.fallback_reason
    return result


__all__ = [
    "CAPABILITY_REASON_PREFIX",
    "NO_CAPABILITY_REASON",
    "SHAPE_CAPABILITIES",
    "WRITE_PATH_AVAILABLE",
    "CapabilityNegotiation",
    "ShapeCapability",
    "apply_write_path_routing",
    "build_visual_request",
    "capability_reason",
    "negotiate_explainer_visual",
    "negotiate_visual_request",
]
