"""Auditable contract for deterministic compute kernels.

One frozen description per kernel owns its inputs, units, assumptions,
tolerance, resource limits, versions, library packages and textual fallback.
The contract is pure metadata plus validation helpers: no state, no storage,
no model, no network, and no numeric result is ever invented here.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass

from app.services.compute_kernel_expressions import (
    ALLOWED_CONSTANT_NAMES,
    ALLOWED_FUNCTIONS,
    ExpressionRejected,
    is_valid_identifier,
    parse_restricted_expression,
)

KERNEL_CONTRACT_VERSION = "compute_kernel_contract_v1"
KERNEL_STATUSES = frozenset({"ok", "rejected_input", "timeout", "error"})
KERNEL_DOMAINS = frozenset({"symbolic", "numeric"})
KERNEL_PARAMETER_KINDS = frozenset(
    {"expression", "identifier", "number", "matrix", "vector", "assumptions"}
)
ASSUMPTIONS = frozenset({"real", "positive", "nonnegative", "integer"})
TOLERANCE_KINDS = frozenset({"exact", "absolute", "relative"})
KERNEL_ID_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*){1,5}$")
MIN_TIMEOUT_SECONDS = 0.001
MAX_TIMEOUT_SECONDS = 10.0
MAX_MATRIX_DIMENSION = 6
MAX_MATRIX_ELEMENTS = 36


class KernelInputError(ValueError):
    """A payload outside the kernel's declared input contract."""

    def __init__(self, code: str, message: str, parameter: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.parameter = parameter


class KernelExecutionError(ValueError):
    """A kernel computation that cannot produce a trustworthy value."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class KernelParameter:
    name: str
    kind: str
    unit: str
    required: bool = True

    def __post_init__(self) -> None:
        if not is_valid_identifier(self.name):
            raise ValueError("kernel parameter name must be a bounded identifier")
        if self.kind not in KERNEL_PARAMETER_KINDS:
            raise ValueError("kernel parameter kind is unsupported")
        if not isinstance(self.unit, str) or not self.unit.strip():
            raise ValueError("kernel parameter unit must be non-empty")
        if not isinstance(self.required, bool):
            raise ValueError("kernel parameter required flag must be a bool")


@dataclass(frozen=True, slots=True)
class KernelTolerance:
    kind: str
    value: float | None = None

    def __post_init__(self) -> None:
        if self.kind not in TOLERANCE_KINDS:
            raise ValueError("kernel tolerance kind is unsupported")
        if self.kind == "exact":
            if self.value is not None:
                raise ValueError("exact tolerance carries no numeric value")
            return
        if isinstance(self.value, bool) or not isinstance(self.value, (int, float)):
            raise ValueError("numeric tolerance requires a finite positive value")
        if not math.isfinite(float(self.value)) or float(self.value) <= 0:
            raise ValueError("numeric tolerance requires a finite positive value")


@dataclass(frozen=True, slots=True)
class KernelLimits:
    max_expression_length: int = 120
    max_ast_nodes: int = 60
    max_symbols: int = 4
    max_exponent: float = 8.0
    max_matrix_dimension: int = 4
    max_matrix_elements: int = 16
    timeout_seconds: float = 2.0

    def __post_init__(self) -> None:
        for field_name in (
            "max_expression_length",
            "max_ast_nodes",
            "max_symbols",
            "max_matrix_dimension",
            "max_matrix_elements",
        ):
            value = getattr(self, field_name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{field_name} must be a positive integer")
        if self.max_matrix_dimension > MAX_MATRIX_DIMENSION:
            raise ValueError("matrix dimension limit exceeds the contract bound")
        if self.max_matrix_elements > MAX_MATRIX_ELEMENTS:
            raise ValueError("matrix element limit exceeds the contract bound")
        if (
            isinstance(self.max_exponent, bool)
            or not isinstance(self.max_exponent, (int, float))
            or not math.isfinite(float(self.max_exponent))
            or float(self.max_exponent) <= 0
        ):
            raise ValueError("max_exponent must be a finite positive number")
        if (
            isinstance(self.timeout_seconds, bool)
            or not isinstance(self.timeout_seconds, (int, float))
            or not math.isfinite(float(self.timeout_seconds))
            or float(self.timeout_seconds) < MIN_TIMEOUT_SECONDS
            or float(self.timeout_seconds) > MAX_TIMEOUT_SECONDS
        ):
            raise ValueError("timeout_seconds is outside the contract bound")


@dataclass(frozen=True, slots=True)
class KernelSpec:
    kernel_id: str
    version: int
    domain: str
    operation: str
    capability_need: str
    schema_ref: str
    parameters: tuple[KernelParameter, ...]
    output_unit: str
    assumptions: tuple[str, ...]
    tolerance: KernelTolerance
    limits: KernelLimits
    library: str
    library_packages: tuple[str, ...]
    fallback_text: str

    def __post_init__(self) -> None:
        if not isinstance(self.kernel_id, str) or not KERNEL_ID_PATTERN.match(
            self.kernel_id
        ):
            raise ValueError("kernel_id is invalid")
        if isinstance(self.version, bool) or not isinstance(self.version, int):
            raise ValueError("kernel version must be an int")
        if self.version < 1:
            raise ValueError("kernel version must be positive")
        if self.domain not in KERNEL_DOMAINS:
            raise ValueError("kernel domain is unsupported")
        for field_name in (
            "operation",
            "capability_need",
            "schema_ref",
            "output_unit",
            "library",
            "fallback_text",
        ):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field_name} must be non-empty")
        if not isinstance(self.parameters, tuple) or not self.parameters:
            raise ValueError("kernel parameters must be a non-empty tuple")
        names = [parameter.name for parameter in self.parameters]
        if len(set(names)) != len(names):
            raise ValueError("kernel parameter names must be unique")
        if not isinstance(self.assumptions, tuple) or any(
            item not in ASSUMPTIONS for item in self.assumptions
        ):
            raise ValueError("kernel assumptions must come from the closed set")
        if len(set(self.assumptions)) != len(self.assumptions):
            raise ValueError("kernel assumptions must be unique")
        if not isinstance(self.tolerance, KernelTolerance):
            raise ValueError("kernel tolerance contract is missing")
        if not isinstance(self.limits, KernelLimits):
            raise ValueError("kernel limits contract is missing")
        if not isinstance(self.library_packages, tuple) or not self.library_packages:
            raise ValueError("kernel library_packages must be a non-empty tuple")
        if any(
            not isinstance(item, str) or not item.strip()
            for item in self.library_packages
        ):
            raise ValueError("kernel library_packages must be non-empty strings")

    def parameter(self, name: str) -> KernelParameter | None:
        for parameter in self.parameters:
            if parameter.name == name:
                return parameter
        return None


@dataclass(frozen=True, slots=True)
class KernelDiagnostic:
    code: str
    message: str
    parameter: str | None = None


@dataclass(frozen=True, slots=True)
class KernelResult:
    kernel_id: str
    kernel_version: int
    contract_version: str
    status: str
    value: Mapping[str, object] | None
    text: str
    diagnostics: tuple[KernelDiagnostic, ...]
    units: tuple[tuple[str, str], ...]
    assumptions: tuple[str, ...]
    tolerance: KernelTolerance
    library_versions: tuple[tuple[str, str], ...]
    fallback_text: str
    degraded: bool


def spec_units(spec: KernelSpec) -> tuple[tuple[str, str], ...]:
    entries = [(parameter.name, parameter.unit) for parameter in spec.parameters]
    entries.append(("result", spec.output_unit))
    return tuple(entries)


def applied_assumptions(
    spec: KernelSpec, normalized: Mapping[str, object]
) -> tuple[str, ...]:
    if spec.parameter("assumptions") is None:
        return spec.assumptions
    value = normalized.get("assumptions")
    if isinstance(value, (list, tuple)):
        return tuple(str(item) for item in value)
    return spec.assumptions


def failure_result(
    spec: KernelSpec,
    status: str,
    diagnostics: tuple[KernelDiagnostic, ...],
    *,
    library_versions: tuple[tuple[str, str], ...] = (),
    assumptions: tuple[str, ...] | None = None,
) -> KernelResult:
    if status not in KERNEL_STATUSES or status == "ok":
        raise ValueError("failure_result requires a non-ok kernel status")
    return KernelResult(
        kernel_id=spec.kernel_id,
        kernel_version=spec.version,
        contract_version=KERNEL_CONTRACT_VERSION,
        status=status,
        value=None,
        text=spec.fallback_text,
        diagnostics=diagnostics,
        units=spec_units(spec),
        assumptions=spec.assumptions if assumptions is None else assumptions,
        tolerance=spec.tolerance,
        library_versions=library_versions,
        fallback_text=spec.fallback_text,
        degraded=True,
    )


def _finite_number(value: object, parameter: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise KernelInputError(
            "invalid_parameter_type",
            "parameter must be a finite number",
            parameter,
        )
    number = float(value)
    if not math.isfinite(number):
        raise KernelInputError(
            "non_finite_number", "parameter must be finite", parameter
        )
    if abs(number) > 1_000_000.0:
        raise KernelInputError(
            "number_out_of_range", "parameter exceeds the contract bound", parameter
        )
    return number


def _matrix_value(
    value: object, parameter: str, limits: KernelLimits
) -> list[list[float]]:
    if not isinstance(value, (list, tuple)):
        raise KernelInputError(
            "invalid_parameter_type", "matrix must be a nested sequence", parameter
        )
    rows = value
    dimension = len(rows)
    if dimension < 1 or dimension > limits.max_matrix_dimension:
        raise KernelInputError(
            "matrix_dimension_out_of_range",
            "matrix dimension is outside the contract bound",
            parameter,
        )
    total = 0
    normalized: list[list[float]] = []
    for row in rows:
        if not isinstance(row, (list, tuple)):
            raise KernelInputError(
                "invalid_parameter_type", "matrix rows must be sequences", parameter
            )
        if len(row) != dimension:
            raise KernelInputError(
                "matrix_not_square", "matrix must be square", parameter
            )
        converted = [_finite_number(item, parameter) for item in row]
        total += len(converted)
        normalized.append(converted)
    if total > limits.max_matrix_elements:
        raise KernelInputError(
            "matrix_size_out_of_range",
            "matrix element count exceeds the contract bound",
            parameter,
        )
    return normalized


def _vector_value(value: object, parameter: str, limits: KernelLimits) -> list[float]:
    if not isinstance(value, (list, tuple)):
        raise KernelInputError(
            "invalid_parameter_type", "vector must be a sequence", parameter
        )
    if len(value) < 1 or len(value) > limits.max_matrix_dimension:
        raise KernelInputError(
            "matrix_dimension_out_of_range",
            "vector length is outside the contract bound",
            parameter,
        )
    return [_finite_number(item, parameter) for item in value]


def _assumptions_value(value: object, parameter: str) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        raise KernelInputError(
            "invalid_parameter_type", "assumptions must be a sequence", parameter
        )
    items = tuple(value)
    if any(not isinstance(item, str) or item not in ASSUMPTIONS for item in items):
        raise KernelInputError(
            "unsupported_assumption", "assumption is outside the closed set", parameter
        )
    if len(set(items)) != len(items):
        raise KernelInputError(
            "duplicate_assumption", "assumptions must be unique", parameter
        )
    return items


def validate_payload(spec: KernelSpec, payload: object) -> dict[str, object]:
    """Validate ``payload`` against ``spec`` and return normalized values."""

    if not isinstance(payload, Mapping):
        raise KernelInputError("invalid_payload_shape", "payload must be a mapping")
    allowed = {parameter.name for parameter in spec.parameters}
    unexpected = sorted(key for key in payload if key not in allowed)
    if unexpected:
        raise KernelInputError(
            "unexpected_parameter",
            f"unexpected parameter: {unexpected[0]}",
            unexpected[0],
        )
    normalized: dict[str, object] = {}
    limits = spec.limits
    for parameter in spec.parameters:
        raw = payload.get(parameter.name)
        if raw is None:
            if parameter.required:
                raise KernelInputError(
                    "missing_parameter",
                    f"missing required parameter: {parameter.name}",
                    parameter.name,
                )
            if parameter.kind == "assumptions":
                normalized[parameter.name] = spec.assumptions
            continue
        if parameter.kind == "expression":
            if not isinstance(raw, str):
                raise KernelInputError(
                    "invalid_parameter_type",
                    "expression must be a string",
                    parameter.name,
                )
            try:
                parsed = parse_restricted_expression(
                    raw,
                    max_length=limits.max_expression_length,
                    max_nodes=limits.max_ast_nodes,
                    max_symbols=limits.max_symbols,
                    max_exponent=limits.max_exponent,
                )
            except ExpressionRejected as exc:
                raise KernelInputError(
                    exc.reason_code, str(exc), parameter.name
                ) from exc
            normalized[parameter.name] = parsed.source
        elif parameter.kind == "identifier":
            if not isinstance(raw, str) or not is_valid_identifier(raw):
                raise KernelInputError(
                    "invalid_identifier",
                    "identifier is outside the allowlist",
                    parameter.name,
                )
            if raw in ALLOWED_FUNCTIONS or raw in ALLOWED_CONSTANT_NAMES:
                raise KernelInputError(
                    "invalid_identifier",
                    "identifier collides with a whitelisted function or constant",
                    parameter.name,
                )
            normalized[parameter.name] = raw
        elif parameter.kind == "number":
            normalized[parameter.name] = _finite_number(raw, parameter.name)
        elif parameter.kind == "matrix":
            normalized[parameter.name] = _matrix_value(raw, parameter.name, limits)
        elif parameter.kind == "vector":
            normalized[parameter.name] = _vector_value(raw, parameter.name, limits)
        elif parameter.kind == "assumptions":
            normalized[parameter.name] = _assumptions_value(raw, parameter.name)
    return normalized


__all__ = [
    "ASSUMPTIONS",
    "KERNEL_CONTRACT_VERSION",
    "KERNEL_DOMAINS",
    "KERNEL_STATUSES",
    "KernelDiagnostic",
    "KernelExecutionError",
    "KernelInputError",
    "KernelLimits",
    "KernelParameter",
    "KernelResult",
    "KernelSpec",
    "KernelTolerance",
    "MAX_TIMEOUT_SECONDS",
    "MIN_TIMEOUT_SECONDS",
    "applied_assumptions",
    "failure_result",
    "spec_units",
    "validate_payload",
]
