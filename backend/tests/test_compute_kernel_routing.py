"""Offline routing and schema-ref tests for deterministic compute capabilities."""

from __future__ import annotations

import importlib

import pytest

from app.services.compute_kernel_contract import KernelInputError
from app.services.compute_kernel_registry import DEFAULT_KERNEL_REGISTRY
from app.services.compute_kernel_routing import (
    CAPABILITY_KERNELS,
    KERNEL_CAPABILITIES,
    invoke_routed_kernel,
)
from app.services.visual_capability_routing import (
    DEFAULT_REGISTRY,
    VisualCapabilityError,
    VisualRequest,
    capability_by_id,
    resolve_schema_ref,
    route_visual,
)

VALID_PAYLOADS = {
    "symbolic.differentiate": {"expression": "x**2", "variable": "x"},
    "symbolic.simplify": {"expression": "(x**2 - 1)/(x - 1)"},
    "symbolic.solve": {"expression": "x**2 - 1", "variable": "x"},
    "numeric.integrate": {
        "expression": "x",
        "variable": "x",
        "lower": 0,
        "upper": 1,
    },
    "numeric.linear_solve": {
        "matrix": [[1, 0], [0, 1]],
        "rhs": [1, 2],
    },
}
INVALID_PAYLOADS = {
    "symbolic.differentiate": {"expression": "__import__('os')", "variable": "x"},
    "symbolic.simplify": {"expression": ""},
    "symbolic.solve": {"expression": "x**2", "variable": "X"},
    "numeric.integrate": {"expression": "y", "variable": "x", "lower": 0, "upper": 1},
    "numeric.linear_solve": {"matrix": [[1, 2], [3]], "rhs": [1, 2]},
}


def test_registry_registers_five_compute_capabilities() -> None:
    compute = [
        capability
        for capability in DEFAULT_REGISTRY
        if capability.family == "computed_result"
    ]
    assert len(compute) == 5
    assert {capability.id for capability in compute} == set(CAPABILITY_KERNELS)
    assert len(DEFAULT_REGISTRY) == 23
    for capability in compute:
        assert capability.compute_owner == "app.services.compute_kernel_registry"
        assert capability.interaction == "none"
        assert capability.version >= 1
        assert capability.safety_surface
        assert "explainer.steps" in capability.fallback_ids
        assert "text.markdown" in capability.fallback_ids
    for kernel_id, capability_id in KERNEL_CAPABILITIES.items():
        assert CAPABILITY_KERNELS[capability_id] == kernel_id
        assert capability_by_id(capability_id) is not None


def test_route_selects_compute_capability_by_explicit_need() -> None:
    for kernel_id, capability_id in KERNEL_CAPABILITIES.items():
        spec = next(
            spec for spec in DEFAULT_KERNEL_REGISTRY if spec.kernel_id == kernel_id
        )
        decision = route_visual(
            VisualRequest(
                need=spec.capability_need,
                requires_deterministic_compute=True,
            )
        )
        assert decision.capability_id == capability_id
        assert decision.fallback_used is False
        assert decision.family == "computed_result"
        assert decision.compute_owner == "app.services.compute_kernel_registry"
        assert decision.unmet_requirements == ()
        assert "capability_negotiated" in decision.reason_codes


def test_compute_capability_degrades_explicitly_when_unavailable_or_constrained() -> (
    None
):
    available = frozenset(
        capability.id
        for capability in DEFAULT_REGISTRY
        if capability.id != "compute.symbolic.differentiate"
    )
    unavailable = route_visual(
        VisualRequest(need="symbolic_derivation", available=available)
    )
    assert unavailable.fallback_used is True
    assert unavailable.capability_id == "openui.markdown"
    assert unavailable.unmet_requirements == ("capability_unavailable",)
    assert "fallback_applied" in unavailable.reason_codes

    constrained = route_visual(
        VisualRequest(need="symbolic_derivation", requires_interaction=True)
    )
    assert constrained.fallback_used is True
    assert constrained.capability_id == "explainer.steps"
    assert constrained.unmet_requirements == ("requires_interaction",)

    text_only = route_visual(
        VisualRequest(
            need="symbolic_derivation",
            available=frozenset({"text.markdown"}),
        )
    )
    assert text_only.fallback_used is True
    assert text_only.capability_id == "text.markdown"
    assert text_only.unmet_requirements == ("capability_unavailable",)


def test_every_compute_schema_ref_validator_accepts_and_rejects() -> None:
    for spec in DEFAULT_KERNEL_REGISTRY:
        target = resolve_schema_ref(spec.schema_ref)
        assert target.schema_ref == spec.schema_ref
        assert len(target.validators) == 1
        validator = target.validators[0]
        assert validator.module == "app.services.compute_kernel_registry"
        module = importlib.import_module(validator.module)
        function = getattr(module, validator.attribute)
        assert callable(function)
        assert function(VALID_PAYLOADS[spec.kernel_id]) is None
        with pytest.raises(KernelInputError):
            function(INVALID_PAYLOADS[spec.kernel_id])


def test_invoke_routed_kernel_returns_ok_result() -> None:
    outcome = invoke_routed_kernel(
        need="symbolic_derivation",
        kernel_id="symbolic.differentiate",
        payload={"expression": "x**3 + 2*x", "variable": "x"},
    )
    assert outcome.degraded is False
    assert outcome.fallback_reason is None
    assert outcome.route.fallback_used is False
    assert outcome.result is not None
    assert outcome.result.status == "ok"
    assert outcome.result.value is not None
    assert outcome.result.value["derivative"] == "3*x**2 + 2"
    assert outcome.text == outcome.result.text


def test_invoke_routed_kernel_degrades_when_capability_unavailable() -> None:
    fallback_text = next(
        spec.fallback_text
        for spec in DEFAULT_KERNEL_REGISTRY
        if spec.kernel_id == "symbolic.differentiate"
    )
    outcome = invoke_routed_kernel(
        need="symbolic_derivation",
        kernel_id="symbolic.differentiate",
        payload={"expression": "x**3 + 2*x", "variable": "x"},
        available=frozenset({"explainer.steps", "text.markdown"}),
    )
    assert outcome.degraded is True
    assert outcome.result is None
    assert outcome.route.fallback_used is True
    assert outcome.route.capability_id == "explainer.steps"
    assert outcome.fallback_reason == "capability:capability_unavailable"
    assert outcome.text == fallback_text


def test_invoke_routed_kernel_degrades_on_rejected_input_without_value() -> None:
    outcome = invoke_routed_kernel(
        need="symbolic_derivation",
        kernel_id="symbolic.differentiate",
        payload={"expression": "__import__('os').system('id')", "variable": "x"},
    )
    assert outcome.degraded is True
    assert outcome.result is not None
    assert outcome.result.status == "rejected_input"
    assert outcome.result.value is None
    assert outcome.result.degraded is True
    assert outcome.fallback_reason == (
        "kernel:rejected_input:expression_forbidden_call"
    )
    assert outcome.text == outcome.result.fallback_text


def test_invoke_routed_kernel_rejects_mismatched_need_and_unknown_kernel() -> None:
    with pytest.raises(ValueError):
        invoke_routed_kernel(
            need="numeric_integration",
            kernel_id="symbolic.differentiate",
            payload={"expression": "x", "variable": "x"},
        )
    with pytest.raises(ValueError):
        invoke_routed_kernel(
            need="symbolic_derivation",
            kernel_id="missing.kernel",
            payload={},
        )
    with pytest.raises(VisualCapabilityError):
        resolve_schema_ref("compute_kernel:missing.operation")
