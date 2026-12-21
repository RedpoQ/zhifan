"""Offline contract, golden-case, boundary and timeout tests for compute kernels."""

from __future__ import annotations

import math

import pytest

from app.services.compute_kernel_contract import (
    KERNEL_CONTRACT_VERSION,
    KernelInputError,
    KernelSpec,
    KernelTolerance,
    validate_payload,
)
from app.services.compute_kernel_expressions import (
    ExpressionRejected,
    parse_restricted_expression,
)
from app.services.compute_kernel_registry import (
    DEFAULT_KERNEL_REGISTRY,
    KERNEL_REGISTRY_VERSION,
    invoke_kernel,
    kernel_by_id,
    validate_kernel_payload,
)
from app.services.visual_capability_routing import (
    DEFAULT_REGISTRY,
    resolve_schema_ref,
)

INVALID_EXPRESSIONS: tuple[tuple[str, str], ...] = (
    ("__import__('os').system('id')", "expression_forbidden_call"),
    ("x.__class__", "expression_forbidden_attribute"),
    ("lambda: 1", "expression_forbidden_node"),
    ("[1, 2]", "expression_forbidden_node"),
    ("x if x else 1", "expression_forbidden_node"),
    ("x, y", "expression_forbidden_node"),
    ("factorial(x)", "expression_forbidden_function"),
    ("sin(x, y)", "expression_arity_mismatch"),
    ("sin(x, y=1)", "expression_forbidden_keyword"),
    ("x ** 100", "expression_exponent_out_of_range"),
    ("x ** y", "expression_exponent_not_constant"),
    ("x // 2", "expression_forbidden_operator"),
    ("a__b + 1", "expression_forbidden_name"),
    ("X + 1", "expression_forbidden_name"),
    ("2 + 3j", "expression_forbidden_constant"),
    ("1e400", "expression_non_finite_number"),
    ("x + ", "expression_syntax_error"),
    ("", "expression_empty"),
)

ACCEPTED_EXPRESSIONS = (
    "x**3 + 2*x",
    "-x",
    "sqrt(x**2 + 1)",
    "sin(pi * x)",
    "log(e) + abs(x)",
)


def test_kernel_registry_is_closed_and_schema_refs_resolve() -> None:
    assert len(DEFAULT_KERNEL_REGISTRY) == 5
    assert len({spec.kernel_id for spec in DEFAULT_KERNEL_REGISTRY}) == 5
    assert "symbolic.differentiate@1" in KERNEL_REGISTRY_VERSION
    capabilities_by_need = {
        need: capability for capability in DEFAULT_REGISTRY for need in capability.needs
    }
    for spec in DEFAULT_KERNEL_REGISTRY:
        assert isinstance(spec, KernelSpec)
        assert spec.version >= 1
        assert spec.parameters
        assert spec.output_unit
        assert spec.library_packages
        assert spec.fallback_text
        assert spec.capability_need in capabilities_by_need
        capability = capabilities_by_need[spec.capability_need]
        assert capability.schema_ref == spec.schema_ref
        assert capability.compute_owner == "app.services.compute_kernel_registry"
        target = resolve_schema_ref(spec.schema_ref)
        assert target.validators
        for validator in target.validators:
            assert validator.module == "app.services.compute_kernel_registry"


def test_invalid_expression_forms_are_rejected() -> None:
    for source, expected_code in INVALID_EXPRESSIONS:
        with pytest.raises(ExpressionRejected) as exc_info:
            parse_restricted_expression(source)
        assert exc_info.value.reason_code == expected_code
    too_long = "x" + "+x" * 120
    with pytest.raises(ExpressionRejected) as exc_info:
        parse_restricted_expression(too_long)
    assert exc_info.value.reason_code == "expression_too_long"
    too_many_symbols = "a + b + c + d + f + g + h"
    with pytest.raises(ExpressionRejected) as exc_info:
        parse_restricted_expression(too_many_symbols)
    assert exc_info.value.reason_code == "expression_too_many_symbols"
    deep = "sin(" * 20 + "x" + ")" * 20
    with pytest.raises(ExpressionRejected) as exc_info:
        parse_restricted_expression(deep)
    assert exc_info.value.reason_code in {
        "expression_too_deep",
        "expression_too_complex",
    }
    for source in ACCEPTED_EXPRESSIONS:
        parsed = parse_restricted_expression(source)
        assert parsed.source == source
        assert parsed.symbols == ("x",)


def test_golden_symbolic_differentiate() -> None:
    spec = kernel_by_id("symbolic.differentiate")
    assert spec is not None
    result = invoke_kernel(
        "symbolic.differentiate", {"expression": "x**3 + 2*x", "variable": "x"}
    )
    assert result.status == "ok"
    assert result.degraded is False
    assert result.diagnostics == ()
    assert result.value == {
        "variable": "x",
        "derivative": "3*x**2 + 2",
        "source": "x*(x**2 + 2)",
    }
    assert result.text == "d/dx(x**3 + 2*x) = 3*x**2 + 2"
    assert result.contract_version == KERNEL_CONTRACT_VERSION
    assert result.tolerance == KernelTolerance("exact")
    assert result.assumptions == ("real",)
    assert result.units == (
        ("expression", "dimensionless_expression"),
        ("variable", "identifier"),
        ("assumptions", "closed_assumption_set"),
        ("result", "derivative_expression"),
    )
    assert result.library_versions == (("sympy", "1.13.3"), ("mpmath", "1.3.0"))


def test_golden_symbolic_simplify() -> None:
    result = invoke_kernel("symbolic.simplify", {"expression": "(x**2 - 1)/(x - 1)"})
    assert result.status == "ok"
    assert result.value == {
        "simplified": "x + 1",
        "source": "(x**2 - 1)/(x - 1)",
    }
    assert result.text == "(x**2 - 1)/(x - 1) = x + 1"
    assert result.assumptions == ("real",)
    assert ("sympy", "1.13.3") in result.library_versions


def test_golden_symbolic_solve() -> None:
    result = invoke_kernel(
        "symbolic.solve", {"expression": "x**2 - 5*x + 6", "variable": "x"}
    )
    assert result.status == "ok"
    assert result.value == {"variable": "x", "solutions": ["2", "3"]}
    assert result.text == "x in {2, 3}"
    assert ("sympy", "1.13.3") in result.library_versions


def test_golden_numeric_integrate() -> None:
    spec = kernel_by_id("numeric.integrate")
    assert spec is not None
    result = invoke_kernel(
        "numeric.integrate",
        {"expression": "x**2", "variable": "x", "lower": 0, "upper": 1},
    )
    assert result.status == "ok"
    assert result.degraded is False
    assert result.tolerance == KernelTolerance("absolute", 1e-9)
    assert result.value is not None
    assert math.isclose(float(result.value["integral"]), 1.0 / 3.0, abs_tol=1e-9)
    assert float(result.value["estimated_error"]) <= 1e-9
    assert result.library_versions == (("numpy", "2.2.6"), ("scipy", "1.15.3"))
    assert result.units == (
        ("expression", "expression_unit"),
        ("variable", "variable_identifier"),
        ("lower", "variable_unit"),
        ("upper", "variable_unit"),
        ("result", "expression_unit*variable_unit"),
    )


def test_golden_numeric_linear_solve() -> None:
    spec = kernel_by_id("numeric.linear_solve")
    assert spec is not None
    result = invoke_kernel(
        "numeric.linear_solve",
        {"matrix": [[2, 1], [1, 3]], "rhs": [1, 2]},
    )
    assert result.status == "ok"
    assert result.tolerance == KernelTolerance("absolute", 1e-9)
    assert result.value is not None
    solution = result.value["solution"]
    assert isinstance(solution, list)
    assert math.isclose(solution[0], 0.2, abs_tol=1e-9)
    assert math.isclose(solution[1], 0.6, abs_tol=1e-9)
    assert float(result.value["residual"]) <= 1e-9
    assert result.library_versions == (("numpy", "2.2.6"),)


def test_kernel_calls_are_deterministic_across_repeats() -> None:
    cases = (
        (
            "symbolic.differentiate",
            {"expression": "sin(x) * x**2", "variable": "x"},
        ),
        (
            "symbolic.simplify",
            {"expression": "(x**2 - 1)/(x - 1)"},
        ),
        (
            "symbolic.solve",
            {"expression": "x**2 - 5*x + 6", "variable": "x"},
        ),
        (
            "numeric.integrate",
            {"expression": "sin(x)", "variable": "x", "lower": 0, "upper": 1},
        ),
        (
            "numeric.linear_solve",
            {"matrix": [[3, 1], [1, 2]], "rhs": [9, 8]},
        ),
    )
    for kernel_id, payload in cases:
        first = invoke_kernel(kernel_id, payload)
        second = invoke_kernel(kernel_id, payload)
        assert first.status == "ok"
        assert first == second


def test_rejected_expression_returns_explicit_degraded_result() -> None:
    for source, expected_code in (
        ("__import__('os').system('id')", "expression_forbidden_call"),
        ("x.__class__", "expression_forbidden_attribute"),
        ("x ** 100", "expression_exponent_out_of_range"),
        ("", "expression_empty"),
    ):
        result = invoke_kernel(
            "symbolic.differentiate",
            {"expression": source, "variable": "x"},
        )
        assert result.status == "rejected_input"
        assert result.degraded is True
        assert result.value is None
        assert result.text == result.fallback_text
        assert result.diagnostics
        assert result.diagnostics[0].code == expected_code
        assert result.diagnostics[0].parameter == "expression"
        assert result.library_versions == ()


def test_payload_contract_bounds_reject_out_of_range_inputs() -> None:
    integrate = kernel_by_id("numeric.integrate")
    solve = kernel_by_id("symbolic.solve")
    linear = kernel_by_id("numeric.linear_solve")
    assert integrate is not None and solve is not None and linear is not None
    cases = (
        (
            integrate,
            {"expression": "x", "variable": "x", "lower": 0},
            "missing_parameter",
        ),
        (
            integrate,
            {
                "expression": "x",
                "variable": "x",
                "lower": 0,
                "upper": 1,
                "extra": 1,
            },
            "unexpected_parameter",
        ),
        (
            solve,
            {"expression": "x**2", "variable": "pi"},
            "invalid_identifier",
        ),
        (
            solve,
            {"expression": "x**2", "variable": "x", "assumptions": ["complex"]},
            "unsupported_assumption",
        ),
        (
            solve,
            {"expression": "x**2", "variable": "x", "assumptions": ["real", "real"]},
            "duplicate_assumption",
        ),
        (
            integrate,
            {"expression": "y", "variable": "x", "lower": 0, "upper": 1},
            "expression_unknown_symbol",
        ),
        (
            integrate,
            {
                "expression": "x",
                "variable": "x",
                "lower": float("inf"),
                "upper": 1,
            },
            "non_finite_number",
        ),
        (
            integrate,
            {"expression": "x", "variable": "x", "lower": -(10**9), "upper": 1},
            "number_out_of_range",
        ),
        (
            linear,
            {
                "matrix": [
                    [1, 0, 0, 0, 0],
                    [0, 1, 0, 0, 0],
                    [0, 0, 1, 0, 0],
                    [0, 0, 0, 1, 0],
                    [0, 0, 0, 0, 1],
                ],
                "rhs": [1, 2, 3, 4, 5],
            },
            "matrix_dimension_out_of_range",
        ),
        (
            linear,
            {"matrix": [[1, 2], [3]], "rhs": [1, 2]},
            "matrix_not_square",
        ),
        (
            linear,
            {"matrix": [[1, 2], [3, 4]], "rhs": [1, 2, 3]},
            "matrix_rhs_dimension_mismatch",
        ),
        (
            linear,
            {"matrix": [[1, 0], [0, 1]], "rhs": [1, float("nan")]},
            "non_finite_number",
        ),
    )
    for spec, payload, expected_code in cases:
        with pytest.raises(KernelInputError) as exc_info:
            validate_kernel_payload(spec, payload)
        assert exc_info.value.code == expected_code


def test_timeout_out_of_range_is_rejected_explicitly() -> None:
    result = invoke_kernel(
        "symbolic.simplify",
        {"expression": "x + 1"},
        timeout_seconds=10.0,
    )
    assert result.status == "rejected_input"
    assert result.value is None
    assert result.diagnostics[0].code == "timeout_out_of_range"
    assert result.diagnostics[0].parameter == "timeout"


def test_timeout_is_explicit_and_degraded() -> None:
    result = invoke_kernel(
        "symbolic.simplify",
        {"expression": "(x**2 - 1)/(x - 1)"},
        timeout_seconds=0.001,
    )
    assert result.status == "timeout"
    assert result.degraded is True
    assert result.value is None
    assert result.text == result.fallback_text
    assert result.diagnostics[0].code == "kernel_timeout"
    assert "0.001" in result.diagnostics[0].message


def test_singular_matrix_fails_without_fabricating_value() -> None:
    result = invoke_kernel(
        "numeric.linear_solve",
        {"matrix": [[1, 2], [2, 4]], "rhs": [1, 2]},
    )
    assert result.status == "error"
    assert result.degraded is True
    assert result.value is None
    assert result.text == result.fallback_text
    assert result.diagnostics[0].code == "kernel_singular_matrix"


def test_unknown_kernel_is_an_explicit_error() -> None:
    result = invoke_kernel("missing.kernel", {})
    assert result.status == "error"
    assert result.degraded is True
    assert result.value is None
    assert result.diagnostics[0].code == "unknown_kernel"


def test_assumptions_are_validated_and_echoed_in_result() -> None:
    result = invoke_kernel(
        "symbolic.simplify",
        {"expression": "sqrt(x**2)", "assumptions": ["positive"]},
    )
    assert result.status == "ok"
    assert result.assumptions == ("positive",)
    assert result.value is not None
    assert result.value["simplified"] == "x"


def test_validate_payload_is_pure_and_returns_normalized_mapping() -> None:
    spec = kernel_by_id("symbolic.differentiate")
    assert spec is not None
    normalized = validate_payload(spec, {"expression": "  x**2  ", "variable": "x"})
    assert normalized == {
        "expression": "x**2",
        "variable": "x",
        "assumptions": ("real",),
    }
