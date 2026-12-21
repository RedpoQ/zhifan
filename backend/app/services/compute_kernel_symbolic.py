"""SymPy adapter kernels behind the restricted expression boundary.

Every expression is first parsed by ``compute_kernel_expressions``; the raw
input string is never handed to ``sympy.parse_expr``. Operations are pure and
deterministic: same input, same versions, same output. Library imports happen
inside the kernel handlers so the host process stays free of symbolic imports.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from app.services.compute_kernel_contract import KernelExecutionError
from app.services.compute_kernel_expressions import (
    BinaryNode,
    ConstantNode,
    ExpressionNode,
    NameNode,
    NumberNode,
    ParsedExpression,
    UnaryNode,
    parse_restricted_expression,
)


def _symbol_kwargs(assumptions: Sequence[str]) -> dict[str, bool]:
    kwargs: dict[str, bool] = {}
    if "integer" in assumptions:
        kwargs["integer"] = True
    if "positive" in assumptions:
        kwargs["positive"] = True
    elif "nonnegative" in assumptions:
        kwargs["nonnegative"] = True
    elif "real" in assumptions:
        kwargs["real"] = True
    return kwargs


def build_symbols(
    names: Sequence[str], assumptions: Sequence[str]
) -> dict[str, object]:
    import sympy as sp

    kwargs = _symbol_kwargs(assumptions)
    return {name: sp.Symbol(name, **kwargs) for name in sorted(set(names))}


def _to_sympy(node: ExpressionNode, symbols: Mapping[str, object]) -> object:
    import sympy as sp

    if isinstance(node, NumberNode):
        if isinstance(node.value, int):
            return sp.Integer(node.value)
        return sp.Float(repr(node.value))
    if isinstance(node, NameNode):
        return symbols[node.name]
    if isinstance(node, ConstantNode):
        return sp.pi if node.name == "pi" else sp.E
    if isinstance(node, UnaryNode):
        operand = _to_sympy(node.operand, symbols)
        return operand if node.operator == "+" else -operand
    if isinstance(node, BinaryNode):
        left = _to_sympy(node.left, symbols)
        right = _to_sympy(node.right, symbols)
        if node.operator == "+":
            return left + right
        if node.operator == "-":
            return left - right
        if node.operator == "*":
            return left * right
        if node.operator == "/":
            return left / right
        return left**right
    functions = {
        "abs": sp.Abs,
        "acos": sp.acos,
        "asin": sp.asin,
        "atan": sp.atan,
        "cos": sp.cos,
        "exp": sp.exp,
        "log": sp.log,
        "sin": sp.sin,
        "sqrt": sp.sqrt,
        "tan": sp.tan,
    }
    return functions[node.function](_to_sympy(node.argument, symbols))


def _sympy_expression(
    payload: Mapping[str, object], variable_name: str | None
) -> tuple[object, ParsedExpression, object | None, dict[str, object]]:
    source = payload["expression"]
    parsed = parse_restricted_expression(str(source))
    assumptions = tuple(str(item) for item in payload.get("assumptions", ()))
    names = set(parsed.symbols)
    if variable_name is not None:
        names.add(variable_name)
    symbols = build_symbols(sorted(names), assumptions)
    expression = _to_sympy(parsed.node, symbols)
    variable_symbol = symbols[variable_name] if variable_name is not None else None
    return expression, parsed, variable_symbol, symbols


def differentiate(payload: Mapping[str, object]) -> dict[str, object]:
    import sympy as sp

    variable_name = str(payload["variable"])
    expression, _parsed, variable_symbol, _symbols = _sympy_expression(
        payload, variable_name
    )
    derivative = sp.simplify(sp.diff(expression, variable_symbol))
    derivative_text = str(derivative)
    if not derivative_text.strip():
        raise KernelExecutionError(
            "kernel_empty_result", "symbolic derivative produced no expression"
        )
    source = str(payload["expression"])
    return {
        "value": {
            "variable": variable_name,
            "derivative": derivative_text,
            "source": str(sp.simplify(expression)),
        },
        "text": f"d/d{variable_name}({source}) = {derivative_text}",
    }


def simplify(payload: Mapping[str, object]) -> dict[str, object]:
    import sympy as sp

    expression, _parsed, _variable_symbol, _symbols = _sympy_expression(payload, None)
    simplified = str(sp.simplify(expression))
    if not simplified.strip():
        raise KernelExecutionError(
            "kernel_empty_result", "symbolic simplify produced no expression"
        )
    source = str(payload["expression"])
    return {
        "value": {"simplified": simplified, "source": source},
        "text": f"{source} = {simplified}",
    }


def solve(payload: Mapping[str, object]) -> dict[str, object]:
    import sympy as sp

    variable_name = str(payload["variable"])
    expression, _parsed, variable_symbol, _symbols = _sympy_expression(
        payload, variable_name
    )
    try:
        raw_solutions = sp.solve(sp.Eq(expression, 0), variable_symbol)
    except NotImplementedError as exc:
        raise KernelExecutionError(
            "kernel_unsupported_equation", "equation is outside the supported solver"
        ) from exc
    solutions = sorted(str(solution) for solution in raw_solutions)
    text = (
        f"{variable_name} in {{{', '.join(solutions)}}}"
        if solutions
        else f"{variable_name} = 0 has no solution returned by the symbolic solver"
    )
    return {
        "value": {"variable": variable_name, "solutions": solutions},
        "text": text,
    }


__all__ = [
    "build_symbols",
    "differentiate",
    "simplify",
    "solve",
]
