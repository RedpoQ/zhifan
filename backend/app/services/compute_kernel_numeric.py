"""NumPy/SciPy adapter kernels behind the restricted expression boundary.

Every expression is parsed by ``compute_kernel_expressions`` into the bounded
node tree and evaluated directly with NumPy primitives; raw text never reaches
``sympy.parse_expr`` or ``eval``. Failures produce explicit diagnostics instead
of fabricated numeric values. Library imports happen inside the handlers.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping

from app.services.compute_kernel_contract import (
    KernelExecutionError,
    KernelTolerance,
)
from app.services.compute_kernel_expressions import (
    BinaryNode,
    ConstantNode,
    ExpressionNode,
    NameNode,
    NumberNode,
    UnaryNode,
    parse_restricted_expression,
)

INTEGRAL_EPSABS = 1e-10
INTEGRAL_EPSREL = 1e-10
INTEGRAL_LIMIT = 50


def _evaluate(node: ExpressionNode, variable: str, value: object) -> object:
    import numpy as np

    if isinstance(node, NumberNode):
        return node.value
    if isinstance(node, NameNode):
        if node.name != variable:
            raise KernelExecutionError(
                "kernel_unknown_symbol", "numeric expression requires a value binding"
            )
        return value
    if isinstance(node, ConstantNode):
        return math.pi if node.name == "pi" else math.e
    if isinstance(node, UnaryNode):
        operand = _evaluate(node.operand, variable, value)
        return operand if node.operator == "+" else -operand
    if isinstance(node, BinaryNode):
        left = _evaluate(node.left, variable, value)
        right = _evaluate(node.right, variable, value)
        if node.operator == "+":
            return left + right
        if node.operator == "-":
            return left - right
        if node.operator == "*":
            return left * right
        if node.operator == "/":
            return left / right
        return left**right
    functions: dict[str, Callable[[object], object]] = {
        "abs": np.abs,
        "acos": np.arccos,
        "asin": np.arcsin,
        "atan": np.arctan,
        "cos": np.cos,
        "exp": np.exp,
        "log": np.log,
        "sin": np.sin,
        "sqrt": np.sqrt,
        "tan": np.tan,
    }
    return functions[node.function](_evaluate(node.argument, variable, value))


def _integrand(expression_source: str, variable: str) -> Callable[[float], float]:
    import numpy as np

    parsed = parse_restricted_expression(expression_source, allowed_symbols=(variable,))

    def evaluate(point: float) -> float:
        with np.errstate(all="ignore"):
            result = _evaluate(parsed.node, variable, point)
        return float(result)

    return evaluate


def integrate(payload: Mapping[str, object]) -> dict[str, object]:
    from scipy.integrate import quad

    variable = str(payload["variable"])
    expression_source = str(payload["expression"])
    lower = float(payload["lower"])
    upper = float(payload["upper"])
    evaluate = _integrand(expression_source, variable)
    value, estimated_error = quad(
        evaluate,
        lower,
        upper,
        epsabs=INTEGRAL_EPSABS,
        epsrel=INTEGRAL_EPSREL,
        limit=INTEGRAL_LIMIT,
    )
    value = float(value)
    estimated_error = float(estimated_error)
    if not (math.isfinite(value) and math.isfinite(estimated_error)):
        raise KernelExecutionError(
            "kernel_non_finite_result", "numeric integral is not finite"
        )
    tolerance = KernelTolerance("absolute", 1e-9)
    if estimated_error > float(tolerance.value or 0.0):
        raise KernelExecutionError(
            "kernel_tolerance_not_met",
            "numeric integral exceeds the declared absolute tolerance",
        )
    text = (
        f"integral of ({expression_source}) d{variable} from "
        f"{lower:g} to {upper:g} = {value:.12g} "
        f"(estimated error {estimated_error:.3e})"
    )
    return {
        "value": {
            "variable": variable,
            "lower": lower,
            "upper": upper,
            "integral": value,
            "estimated_error": estimated_error,
        },
        "text": text,
    }


def linear_solve(payload: Mapping[str, object]) -> dict[str, object]:
    import numpy as np

    rows = payload["matrix"]
    rhs = payload["rhs"]
    if not isinstance(rows, (list, tuple)) or not isinstance(rhs, (list, tuple)):
        raise KernelExecutionError(
            "kernel_invalid_payload", "numeric linear solve requires nested sequences"
        )
    matrix = np.asarray(rows, dtype=np.float64)
    vector = np.asarray(rhs, dtype=np.float64)
    try:
        solution = np.linalg.solve(matrix, vector)
    except np.linalg.LinAlgError as exc:
        raise KernelExecutionError(
            "kernel_singular_matrix", "linear system is singular"
        ) from exc
    if not np.all(np.isfinite(solution)):
        raise KernelExecutionError(
            "kernel_non_finite_result", "linear solution is not finite"
        )
    residual = float(np.max(np.abs(matrix @ solution - vector)))
    if not math.isfinite(residual):
        raise KernelExecutionError(
            "kernel_non_finite_result", "linear residual is not finite"
        )
    if residual > 1e-9:
        raise KernelExecutionError(
            "kernel_tolerance_not_met",
            "linear residual exceeds the declared absolute tolerance",
        )
    solution_values = [float(item) for item in solution]
    text = (
        f"solution = [{', '.join(f'{item:.12g}' for item in solution_values)}], "
        f"residual = {residual:.3e}"
    )
    return {
        "value": {"solution": solution_values, "residual": residual},
        "text": text,
    }


__all__ = [
    "integrate",
    "linear_solve",
]
