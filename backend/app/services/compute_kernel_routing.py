"""Pure adapter from visual capability routing to deterministic compute kernels.

Routing owns capability negotiation; the kernel registry owns validation and
execution. This module only maps a routed compute capability to its kernel,
invokes the unified entry and degrades explicitly when the capability is
missing, a constraint is unmet or the kernel returns an explicit failure. It
never fabricates a numeric value and never writes state or calls a model.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from app.services.compute_kernel_contract import KernelResult
from app.services.compute_kernel_registry import invoke_kernel, kernel_by_id
from app.services.visual_capability_routing import (
    RouteDecision,
    VisualRequest,
    route_visual,
)

KERNEL_CAPABILITIES: Mapping[str, str] = {
    "symbolic.differentiate": "compute.symbolic.differentiate",
    "symbolic.simplify": "compute.symbolic.simplify",
    "symbolic.solve": "compute.symbolic.solve",
    "numeric.integrate": "compute.numeric.integrate",
    "numeric.linear_solve": "compute.numeric.linear_solve",
}
CAPABILITY_KERNELS: Mapping[str, str] = {
    capability_id: kernel_id for kernel_id, capability_id in KERNEL_CAPABILITIES.items()
}


@dataclass(frozen=True, slots=True)
class RoutedKernelOutcome:
    route: RouteDecision
    result: KernelResult | None
    degraded: bool
    fallback_reason: str | None
    text: str


def invoke_routed_kernel(
    *,
    need: str,
    kernel_id: str,
    payload: object,
    available: frozenset[str] | None = None,
    timeout_seconds: float | None = None,
) -> RoutedKernelOutcome:
    """Route one explicit need to its compute capability and invoke the kernel."""

    capability_id = KERNEL_CAPABILITIES.get(kernel_id)
    if capability_id is None:
        raise ValueError("kernel id is not registered as a routed capability")
    spec = kernel_by_id(kernel_id)
    if spec is None:
        raise ValueError("kernel id is not in the default kernel registry")
    if need != spec.capability_need:
        raise ValueError("need does not match the kernel's declared capability need")
    request = VisualRequest(
        need=need,
        available=available,
        preferred=(capability_id,),
        requires_deterministic_compute=True,
    )
    decision = route_visual(request)
    if decision.fallback_used or decision.capability_id != capability_id:
        unmet = (
            decision.unmet_requirements[0]
            if decision.unmet_requirements
            else "capability_not_selected"
        )
        return RoutedKernelOutcome(
            route=decision,
            result=None,
            degraded=True,
            fallback_reason=f"capability:{unmet}",
            text=spec.fallback_text,
        )
    result = invoke_kernel(kernel_id, payload, timeout_seconds=timeout_seconds)
    if result.status != "ok":
        code = result.diagnostics[0].code if result.diagnostics else result.status
        return RoutedKernelOutcome(
            route=decision,
            result=result,
            degraded=True,
            fallback_reason=f"kernel:{result.status}:{code}",
            text=result.fallback_text,
        )
    return RoutedKernelOutcome(
        route=decision,
        result=result,
        degraded=False,
        fallback_reason=None,
        text=result.text,
    )


__all__ = [
    "CAPABILITY_KERNELS",
    "KERNEL_CAPABILITIES",
    "RoutedKernelOutcome",
    "invoke_routed_kernel",
]
