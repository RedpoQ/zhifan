"""Restricted expression boundary for deterministic compute kernels.

Untrusted text is parsed with the standard library ``ast`` in ``eval`` mode and
converted into this module's own closed node tree. Only identifiers, numeric
literals, whitelisted unary/binary operators, whitelisted constant names and
whitelisted functions are accepted. Attribute access, subscripts, lambdas,
comprehensions, imports and private or dunder names are rejected before any
symbolic library sees the text. Nothing here calls ``eval``, ``exec`` or
``sympy.parse_expr``, and the module imports only the standard library.
"""

from __future__ import annotations

import ast
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass

MAX_SOURCE_LENGTH = 200
MAX_AST_NODES = 80
MAX_SYMBOLS = 6
MAX_EXPONENT = 12.0
MAX_DEPTH = 16
MAX_CONSTANT_ABSOLUTE = 1_000_000.0
ALLOWED_FUNCTIONS = frozenset(
    {
        "abs",
        "acos",
        "asin",
        "atan",
        "cos",
        "exp",
        "log",
        "sin",
        "sqrt",
        "tan",
    }
)
ALLOWED_CONSTANT_NAMES = frozenset({"e", "pi"})
IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,19}$")

_UNARY_OPERATORS = {ast.UAdd: "+", ast.USub: "-"}
_BINARY_OPERATORS = {
    ast.Add: "+",
    ast.Sub: "-",
    ast.Mult: "*",
    ast.Div: "/",
    ast.Pow: "**",
}


class ExpressionRejected(ValueError):
    """Input text outside the restricted expression boundary."""

    def __init__(self, reason_code: str, message: str) -> None:
        super().__init__(message)
        self.reason_code = reason_code


@dataclass(frozen=True, slots=True)
class NumberNode:
    value: int | float


@dataclass(frozen=True, slots=True)
class NameNode:
    name: str


@dataclass(frozen=True, slots=True)
class ConstantNode:
    name: str


@dataclass(frozen=True, slots=True)
class UnaryNode:
    operator: str
    operand: ExpressionNode


@dataclass(frozen=True, slots=True)
class BinaryNode:
    operator: str
    left: ExpressionNode
    right: ExpressionNode


@dataclass(frozen=True, slots=True)
class CallNode:
    function: str
    argument: ExpressionNode


ExpressionNode = (
    NumberNode | NameNode | ConstantNode | UnaryNode | BinaryNode | CallNode
)


@dataclass(frozen=True, slots=True)
class ParsedExpression:
    source: str
    node: ExpressionNode
    symbols: tuple[str, ...]
    node_count: int
    depth: int


def is_valid_identifier(value: object) -> bool:
    """Return whether ``value`` is an accepted public identifier."""

    if not isinstance(value, str):
        return False
    if "__" in value:
        return False
    return bool(IDENTIFIER_PATTERN.match(value))


def _reject(reason_code: str, message: str) -> ExpressionRejected:
    return ExpressionRejected(reason_code, message)


def _check_constant_number(value: object, node_count: int) -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _reject(
            "expression_forbidden_constant",
            "only int and float literals are allowed",
        )
    if not math.isfinite(float(value)):
        raise _reject("expression_non_finite_number", "numeric literal is not finite")
    if abs(float(value)) > MAX_CONSTANT_ABSOLUTE:
        raise _reject(
            "expression_constant_out_of_range",
            "numeric literal exceeds the contract bound",
        )
    if node_count > MAX_AST_NODES:
        raise _reject("expression_too_complex", "expression node budget exceeded")
    return value


def _constant_exponent(node: ast.AST) -> int | float:
    if isinstance(node, ast.Constant):
        return _check_constant_number(node.value, 1)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPERATORS:
        inner = _constant_exponent(node.operand)
        return inner if isinstance(node.op, ast.UAdd) else -inner
    raise _reject(
        "expression_exponent_not_constant",
        "exponents must be numeric literals within the contract bound",
    )


class _Converter:
    def __init__(
        self,
        allowed_symbols: frozenset[str] | None,
        max_symbols: int,
        max_exponent: float,
        max_depth: int,
    ) -> None:
        self._allowed_symbols = allowed_symbols
        self._max_symbols = max_symbols
        self._max_exponent = max_exponent
        self._max_depth = max_depth
        self.symbols: set[str] = set()

    def convert(self, node: ast.AST, depth: int) -> ExpressionNode:
        if depth > self._max_depth:
            raise _reject("expression_too_deep", "expression nesting budget exceeded")
        if isinstance(node, ast.Constant):
            value = _check_constant_number(node.value, 1)
            return NumberNode(value)
        if isinstance(node, ast.Name):
            return self._name(node.id)
        if isinstance(node, ast.UnaryOp):
            operator = _UNARY_OPERATORS.get(type(node.op))
            if operator is None:
                raise _reject(
                    "expression_forbidden_operator", "unary operator is not allowed"
                )
            return UnaryNode(operator, self.convert(node.operand, depth + 1))
        if isinstance(node, ast.BinOp):
            operator = _BINARY_OPERATORS.get(type(node.op))
            if operator is None:
                raise _reject(
                    "expression_forbidden_operator", "binary operator is not allowed"
                )
            if operator == "**":
                exponent = _constant_exponent(node.right)
                if abs(float(exponent)) > self._max_exponent:
                    raise _reject(
                        "expression_exponent_out_of_range",
                        "exponent magnitude exceeds the contract bound",
                    )
                right: ExpressionNode = NumberNode(exponent)
            else:
                right = self.convert(node.right, depth + 1)
            return BinaryNode(operator, self.convert(node.left, depth + 1), right)
        if isinstance(node, ast.Call):
            return self._call(node, depth)
        if isinstance(node, ast.Attribute):
            raise _reject(
                "expression_forbidden_attribute", "attribute access is not allowed"
            )
        raise _reject(
            "expression_forbidden_node",
            f"expression node {type(node).__name__} is not allowed",
        )

    def _name(self, raw: str) -> ExpressionNode:
        if raw in ALLOWED_CONSTANT_NAMES:
            return ConstantNode(raw)
        if not is_valid_identifier(raw):
            raise _reject(
                "expression_forbidden_name", "identifier is outside the allowlist"
            )
        if self._allowed_symbols is not None and raw not in self._allowed_symbols:
            raise _reject(
                "expression_unknown_symbol", "identifier is not a declared symbol"
            )
        if raw not in self.symbols:
            if len(self.symbols) >= self._max_symbols:
                raise _reject("expression_too_many_symbols", "symbol budget exceeded")
            self.symbols.add(raw)
        return NameNode(raw)

    def _call(self, node: ast.Call, depth: int) -> ExpressionNode:
        if node.keywords:
            raise _reject(
                "expression_forbidden_keyword", "keyword arguments are not allowed"
            )
        if not isinstance(node.func, ast.Name):
            raise _reject(
                "expression_forbidden_call", "only whitelisted direct calls are allowed"
            )
        function = node.func.id
        if function not in ALLOWED_FUNCTIONS:
            raise _reject(
                "expression_forbidden_function", "function is not in the allowlist"
            )
        if len(node.args) != 1:
            raise _reject(
                "expression_arity_mismatch", "whitelisted functions take one argument"
            )
        return CallNode(function, self.convert(node.args[0], depth + 1))


def parse_restricted_expression(
    source: object,
    *,
    allowed_symbols: Sequence[str] | None = None,
    max_length: int = MAX_SOURCE_LENGTH,
    max_nodes: int = MAX_AST_NODES,
    max_symbols: int = MAX_SYMBOLS,
    max_exponent: float = MAX_EXPONENT,
    max_depth: int = MAX_DEPTH,
) -> ParsedExpression:
    """Parse untrusted expression text into the bounded node tree."""

    if not isinstance(source, str):
        raise _reject("expression_not_string", "expression must be a string")
    text = source.strip()
    if not text:
        raise _reject("expression_empty", "expression is empty")
    if len(text) > max_length:
        raise _reject("expression_too_long", "expression exceeds the length budget")
    try:
        parsed = ast.parse(text, mode="eval")
    except SyntaxError as exc:
        raise _reject(
            "expression_syntax_error", "expression is not valid syntax"
        ) from exc
    node_count = sum(1 for _ in ast.walk(parsed))
    if node_count > max_nodes:
        raise _reject("expression_too_complex", "expression node budget exceeded")
    allowed = frozenset(allowed_symbols) if allowed_symbols is not None else None
    converter = _Converter(allowed, max_symbols, max_exponent, max_depth)
    root = converter.convert(parsed.body, 1)
    depth = _node_depth(root)
    if depth > max_depth:
        raise _reject("expression_too_deep", "expression nesting budget exceeded")
    return ParsedExpression(
        source=text,
        node=root,
        symbols=tuple(sorted(converter.symbols)),
        node_count=node_count,
        depth=depth,
    )


def _node_depth(node: ExpressionNode) -> int:
    if isinstance(node, UnaryNode):
        return 1 + _node_depth(node.operand)
    if isinstance(node, BinaryNode):
        return 1 + max(_node_depth(node.left), _node_depth(node.right))
    if isinstance(node, CallNode):
        return 1 + _node_depth(node.argument)
    return 1


__all__ = [
    "ALLOWED_CONSTANT_NAMES",
    "ALLOWED_FUNCTIONS",
    "BinaryNode",
    "CallNode",
    "ConstantNode",
    "ExpressionNode",
    "ExpressionRejected",
    "NameNode",
    "NumberNode",
    "ParsedExpression",
    "UnaryNode",
    "is_valid_identifier",
    "parse_restricted_expression",
]
