"""Closed deterministic compute kernel registry and unified invocation entry.

``invoke_kernel`` is the only caller-facing entry. It validates the payload
against the kernel's declared contract in-process, then runs the pure kernel in
an isolated child interpreter with a wall-clock timeout. Every outcome is an
explicit ``KernelResult``: ``ok`` carries a value and reproducer text, while
``rejected_input``, ``timeout`` and ``error`` carry diagnostics and the
declared textual fallback, never a fabricated number. No storage, model or
network access happens here.
"""

from __future__ import annotations

import json
import math
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from app.services.compute_kernel_contract import (
    KERNEL_CONTRACT_VERSION,
    KERNEL_STATUSES,
    KernelDiagnostic,
    KernelInputError,
    KernelLimits,
    KernelParameter,
    KernelResult,
    KernelSpec,
    KernelTolerance,
    applied_assumptions,
    failure_result,
    spec_units,
    validate_payload,
)
from app.services.compute_kernel_expressions import (
    ExpressionRejected,
    parse_restricted_expression,
)

BACKEND_ROOT = Path(__file__).resolve().parents[2]
WORKER_MODULE = "app.services.compute_kernel_worker"

SYMBOLIC_LIMITS = KernelLimits(
    max_expression_length=120,
    max_ast_nodes=60,
    max_symbols=4,
    max_exponent=8.0,
    max_matrix_dimension=4,
    max_matrix_elements=16,
    timeout_seconds=2.0,
)
NUMERIC_LIMITS = KernelLimits(
    max_expression_length=120,
    max_ast_nodes=60,
    max_symbols=1,
    max_exponent=8.0,
    max_matrix_dimension=4,
    max_matrix_elements=16,
    timeout_seconds=2.0,
)
_ASSUMPTION_PARAMETER = KernelParameter(
    "assumptions", "assumptions", "closed_assumption_set", required=False
)
_FALLBACK_SYMBOLIC = "确定性符号内核当前不可用；已保留步骤与文字说明，未生成数值结果。"
_FALLBACK_NUMERIC = "确定性数值内核当前不可用；已保留步骤与文字说明，未生成数值结果。"

DEFAULT_KERNELS: tuple[KernelSpec, ...] = (
    KernelSpec(
        kernel_id="symbolic.differentiate",
        version=1,
        domain="symbolic",
        operation="differentiate",
        capability_need="symbolic_derivation",
        schema_ref="compute_kernel:symbolic.differentiate",
        parameters=(
            KernelParameter("expression", "expression", "dimensionless_expression"),
            KernelParameter("variable", "identifier", "identifier"),
            _ASSUMPTION_PARAMETER,
        ),
        output_unit="derivative_expression",
        assumptions=("real",),
        tolerance=KernelTolerance("exact"),
        limits=SYMBOLIC_LIMITS,
        library="sympy",
        library_packages=("sympy", "mpmath"),
        fallback_text=_FALLBACK_SYMBOLIC,
    ),
    KernelSpec(
        kernel_id="symbolic.simplify",
        version=1,
        domain="symbolic",
        operation="simplify",
        capability_need="symbolic_simplification",
        schema_ref="compute_kernel:symbolic.simplify",
        parameters=(
            KernelParameter("expression", "expression", "dimensionless_expression"),
            _ASSUMPTION_PARAMETER,
        ),
        output_unit="simplified_expression",
        assumptions=("real",),
        tolerance=KernelTolerance("exact"),
        limits=SYMBOLIC_LIMITS,
        library="sympy",
        library_packages=("sympy", "mpmath"),
        fallback_text=_FALLBACK_SYMBOLIC,
    ),
    KernelSpec(
        kernel_id="symbolic.solve",
        version=1,
        domain="symbolic",
        operation="solve",
        capability_need="symbolic_equation_solving",
        schema_ref="compute_kernel:symbolic.solve",
        parameters=(
            KernelParameter("expression", "expression", "dimensionless_expression"),
            KernelParameter("variable", "identifier", "identifier"),
            _ASSUMPTION_PARAMETER,
        ),
        output_unit="solution_set",
        assumptions=("real",),
        tolerance=KernelTolerance("exact"),
        limits=SYMBOLIC_LIMITS,
        library="sympy",
        library_packages=("sympy", "mpmath"),
        fallback_text=_FALLBACK_SYMBOLIC,
    ),
    KernelSpec(
        kernel_id="numeric.integrate",
        version=1,
        domain="numeric",
        operation="integrate",
        capability_need="numeric_integration",
        schema_ref="compute_kernel:numeric.integrate",
        parameters=(
            KernelParameter("expression", "expression", "expression_unit"),
            KernelParameter("variable", "identifier", "variable_identifier"),
            KernelParameter("lower", "number", "variable_unit"),
            KernelParameter("upper", "number", "variable_unit"),
        ),
        output_unit="expression_unit*variable_unit",
        assumptions=("real",),
        tolerance=KernelTolerance("absolute", 1e-9),
        limits=NUMERIC_LIMITS,
        library="scipy",
        library_packages=("numpy", "scipy"),
        fallback_text=_FALLBACK_NUMERIC,
    ),
    KernelSpec(
        kernel_id="numeric.linear_solve",
        version=1,
        domain="numeric",
        operation="linear_solve",
        capability_need="numeric_linear_algebra",
        schema_ref="compute_kernel:numeric.linear_solve",
        parameters=(
            KernelParameter("matrix", "matrix", "matrix_entry_unit"),
            KernelParameter("rhs", "vector", "rhs_unit"),
        ),
        output_unit="rhs_unit/matrix_entry_unit",
        assumptions=(),
        tolerance=KernelTolerance("absolute", 1e-9),
        limits=NUMERIC_LIMITS,
        library="numpy",
        library_packages=("numpy",),
        fallback_text=_FALLBACK_NUMERIC,
    ),
)

KERNEL_REGISTRY_VERSION = f"{KERNEL_CONTRACT_VERSION}:" + ",".join(
    f"{spec.kernel_id}@{spec.version}" for spec in DEFAULT_KERNELS
)


def validate_kernel_registry(
    kernels: Sequence[KernelSpec],
) -> tuple[KernelSpec, ...]:
    if not kernels:
        raise ValueError("kernel registry must not be empty")
    seen: set[str] = set()
    for spec in kernels:
        if not isinstance(spec, KernelSpec):
            raise ValueError("kernel registry entries must be KernelSpec")
        if spec.kernel_id in seen:
            raise ValueError(f"duplicate kernel id: {spec.kernel_id}")
        seen.add(spec.kernel_id)
    return tuple(kernels)


DEFAULT_KERNEL_REGISTRY = validate_kernel_registry(DEFAULT_KERNELS)
_KERNELS_BY_ID: Mapping[str, KernelSpec] = {
    spec.kernel_id: spec for spec in DEFAULT_KERNEL_REGISTRY
}


def kernel_by_id(
    kernel_id: str, registry: Sequence[KernelSpec] = DEFAULT_KERNEL_REGISTRY
) -> KernelSpec | None:
    for spec in registry:
        if spec.kernel_id == kernel_id:
            return spec
    return None


def validate_kernel_payload(spec: KernelSpec, payload: object) -> dict[str, object]:
    normalized = validate_payload(spec, payload)
    if spec.kernel_id == "numeric.integrate":
        variable = str(normalized["variable"])
        try:
            parse_restricted_expression(
                str(normalized["expression"]),
                allowed_symbols=(variable,),
                max_length=spec.limits.max_expression_length,
                max_nodes=spec.limits.max_ast_nodes,
                max_symbols=spec.limits.max_symbols,
                max_exponent=spec.limits.max_exponent,
            )
        except ExpressionRejected as exc:
            raise KernelInputError(exc.reason_code, str(exc), "expression") from exc
    if spec.kernel_id == "numeric.linear_solve":
        matrix = normalized["matrix"]
        rhs = normalized["rhs"]
        if (
            isinstance(matrix, list)
            and isinstance(rhs, list)
            and len(matrix) != len(rhs)
        ):
            raise KernelInputError(
                "matrix_rhs_dimension_mismatch",
                "rhs length must match the matrix dimension",
                "rhs",
            )
    return normalized


def validate_differentiate_payload(payload: object) -> None:
    validate_kernel_payload(_require_spec("symbolic.differentiate"), payload)


def validate_simplify_payload(payload: object) -> None:
    validate_kernel_payload(_require_spec("symbolic.simplify"), payload)


def validate_solve_payload(payload: object) -> None:
    validate_kernel_payload(_require_spec("symbolic.solve"), payload)


def validate_integrate_payload(payload: object) -> None:
    validate_kernel_payload(_require_spec("numeric.integrate"), payload)


def validate_linear_solve_payload(payload: object) -> None:
    validate_kernel_payload(_require_spec("numeric.linear_solve"), payload)


def _require_spec(kernel_id: str) -> KernelSpec:
    spec = _KERNELS_BY_ID.get(kernel_id)
    if spec is None:
        raise ValueError(f"unknown kernel: {kernel_id}")
    return spec


def _unknown_kernel_result(kernel_id: str) -> KernelResult:
    return KernelResult(
        kernel_id=kernel_id if isinstance(kernel_id, str) else "",
        kernel_version=0,
        contract_version=KERNEL_CONTRACT_VERSION,
        status="error",
        value=None,
        text="未知计算内核；未生成数值结果。",
        diagnostics=(
            KernelDiagnostic("unknown_kernel", "kernel id is not registered"),
        ),
        units=(),
        assumptions=(),
        tolerance=KernelTolerance("exact"),
        library_versions=(),
        fallback_text="未知计算内核；未生成数值结果。",
        degraded=True,
    )


def _effective_timeout(spec: KernelSpec, requested: object) -> float:
    limit = float(spec.limits.timeout_seconds)
    if requested is None:
        return limit
    if isinstance(requested, bool) or not isinstance(requested, (int, float)):
        raise KernelInputError(
            "timeout_out_of_range", "timeout must be a finite number", "timeout"
        )
    value = float(requested)
    if not math.isfinite(value) or value < 0.001 or value > limit:
        raise KernelInputError(
            "timeout_out_of_range",
            "timeout must stay within the kernel contract bound",
            "timeout",
        )
    return value


def _result_from_worker(
    spec: KernelSpec,
    normalized: Mapping[str, object],
    payload: Mapping[str, object],
) -> KernelResult:
    status = payload.get("status")
    if status not in KERNEL_STATUSES:
        return failure_result(
            spec,
            "error",
            (
                KernelDiagnostic(
                    "kernel_worker_output_invalid", "worker status is not recognised"
                ),
            ),
        )
    library_versions = _parse_library_versions(payload.get("library_versions"))
    diagnostics = _parse_diagnostics(payload.get("diagnostics"))
    assumptions = applied_assumptions(spec, normalized)
    if status != "ok":
        if not diagnostics:
            diagnostics = (
                KernelDiagnostic("kernel_error", "kernel reported an error"),
            )
        return failure_result(
            spec,
            str(status),
            diagnostics,
            library_versions=library_versions,
            assumptions=tuple(assumptions),
        )
    value = payload.get("value")
    text = payload.get("text")
    if not isinstance(value, Mapping) or not isinstance(text, str) or not text.strip():
        return failure_result(
            spec,
            "error",
            (
                KernelDiagnostic(
                    "kernel_worker_output_invalid",
                    "worker ok result is missing a value or text",
                ),
            ),
            library_versions=library_versions,
        )
    return KernelResult(
        kernel_id=spec.kernel_id,
        kernel_version=spec.version,
        contract_version=KERNEL_CONTRACT_VERSION,
        status="ok",
        value=dict(value),
        text=text,
        diagnostics=diagnostics,
        units=spec_units(spec),
        assumptions=tuple(assumptions),
        tolerance=spec.tolerance,
        library_versions=library_versions,
        fallback_text=spec.fallback_text,
        degraded=False,
    )


def _parse_library_versions(raw: object) -> tuple[tuple[str, str], ...]:
    if not isinstance(raw, list):
        return ()
    entries: list[tuple[str, str]] = []
    for item in raw:
        if (
            isinstance(item, list)
            and len(item) == 2
            and isinstance(item[0], str)
            and isinstance(item[1], str)
        ):
            entries.append((item[0], item[1]))
    return tuple(entries)


def _parse_diagnostics(raw: object) -> tuple[KernelDiagnostic, ...]:
    if not isinstance(raw, list):
        return ()
    entries: list[KernelDiagnostic] = []
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        code = item.get("code")
        message = item.get("message")
        parameter = item.get("parameter")
        if isinstance(code, str) and isinstance(message, str):
            entries.append(
                KernelDiagnostic(
                    code,
                    message,
                    parameter if isinstance(parameter, str) else None,
                )
            )
    return tuple(entries)


def invoke_kernel(
    kernel_id: str,
    payload: object,
    *,
    timeout_seconds: float | None = None,
    registry: Sequence[KernelSpec] = DEFAULT_KERNEL_REGISTRY,
) -> KernelResult:
    """Validate ``payload`` then execute one kernel in an isolated child."""

    if not isinstance(kernel_id, str):
        return _unknown_kernel_result("")
    validate_kernel_registry(registry)
    spec = kernel_by_id(kernel_id, registry)
    if spec is None:
        return _unknown_kernel_result(kernel_id)
    try:
        normalized = validate_kernel_payload(spec, payload)
        timeout = _effective_timeout(spec, timeout_seconds)
    except KernelInputError as exc:
        return failure_result(
            spec,
            "rejected_input",
            (KernelDiagnostic(exc.code, str(exc), exc.parameter),),
        )
    request = json.dumps(
        {"kernel_id": kernel_id, "payload": normalized},
        sort_keys=True,
        allow_nan=False,
    )
    try:
        completed = subprocess.run(
            [sys.executable, "-m", WORKER_MODULE],
            input=request,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=str(BACKEND_ROOT),
            check=False,
        )
    except subprocess.TimeoutExpired:
        return failure_result(
            spec,
            "timeout",
            (
                KernelDiagnostic(
                    "kernel_timeout",
                    f"kernel exceeded the {timeout:g}s execution timeout",
                ),
            ),
        )
    except OSError as exc:
        return failure_result(
            spec,
            "error",
            (
                KernelDiagnostic(
                    "kernel_worker_unavailable",
                    f"kernel worker could not start: {type(exc).__name__}",
                ),
            ),
        )
    if completed.returncode != 0:
        return failure_result(
            spec,
            "error",
            (
                KernelDiagnostic(
                    "kernel_worker_failed",
                    f"kernel worker exited with code {completed.returncode}",
                ),
            ),
        )
    try:
        worker_payload = json.loads(completed.stdout)
    except (json.JSONDecodeError, TypeError):
        return failure_result(
            spec,
            "error",
            (
                KernelDiagnostic(
                    "kernel_worker_output_invalid", "kernel worker output is not JSON"
                ),
            ),
        )
    if (
        not isinstance(worker_payload, Mapping)
        or worker_payload.get("kernel_id") != spec.kernel_id
        or worker_payload.get("kernel_version") != spec.version
    ):
        return failure_result(
            spec,
            "error",
            (
                KernelDiagnostic(
                    "kernel_worker_output_invalid",
                    "kernel worker identity does not match the registered spec",
                ),
            ),
        )
    return _result_from_worker(spec, normalized, worker_payload)


__all__ = [
    "BACKEND_ROOT",
    "DEFAULT_KERNELS",
    "DEFAULT_KERNEL_REGISTRY",
    "KERNEL_REGISTRY_VERSION",
    "SYMBOLIC_LIMITS",
    "NUMERIC_LIMITS",
    "invoke_kernel",
    "kernel_by_id",
    "validate_differentiate_payload",
    "validate_integrate_payload",
    "validate_kernel_payload",
    "validate_kernel_registry",
    "validate_linear_solve_payload",
    "validate_simplify_payload",
    "validate_solve_payload",
]
