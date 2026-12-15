"""Restricted formula DSL for the generic interactive explainer (#132).

Only numbers, declared variables, ``+ - * / ^``, parentheses and four finite
functions (``sin``, ``cos``, ``sqrt``, ``abs``) are accepted. No expression is
ever handed to ``eval`` or a browser ``Function`` constructor: this module
parses and evaluates the text in Python, and
:data:`app.services.explainer_generic_script.GENERIC_EXECUTABLE_SCRIPT` carries
the browser twin inside its ``generic formula`` sentinels. A Node parity test
holds the two implementations equal, so the numbers drawn on first paint (here)
and the numbers drawn while dragging a slider (there) cannot disagree.

The geometry constants next to the evaluator are shared by the trusted
relation template and the frozen runtime for the same reason: the initial
curve path and every later frame use one coordinate rule.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

FORMULA_FUNCTIONS = ("sin", "cos", "sqrt", "abs")
FORMULA_MAX_LENGTH = 200
FORMULA_MAX_DEPTH = 24
FORMULA_TOKEN_LIMIT = 160
FORMULA_VALUE_LIMIT = 1e9

RELATION_WIDTH = 720
RELATION_HEIGHT = 360
RELATION_PAD = 48
RELATION_SAMPLES = 96


class FormulaError(ValueError):
    """A formula the restricted DSL refuses, with a stable reason code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _tokens(text: str) -> list[tuple[str, str]]:
    if not isinstance(text, str):
        raise FormulaError("syntax")
    if not text.strip() or len(text) > FORMULA_MAX_LENGTH:
        raise FormulaError("length")
    tokens: list[tuple[str, str]] = []
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if char in " \t\n\r":
            index += 1
            continue
        if "0" <= char <= "9" or char == ".":
            start = index
            dots = 0
            while index < length and (
                "0" <= text[index] <= "9" or text[index] == "."
            ):
                if text[index] == ".":
                    dots += 1
                index += 1
            raw = text[start:index]
            if dots > 1 or raw.startswith(".") or raw.endswith("."):
                raise FormulaError("syntax")
            tokens.append(("num", raw))
            continue
        if "a" <= char <= "z":
            start = index
            while index < length and (
                "a" <= text[index] <= "z"
                or "0" <= text[index] <= "9"
                or text[index] == "_"
            ):
                index += 1
            tokens.append(("ident", text[start:index]))
            continue
        if char in "+-*/^()":
            tokens.append(("op", char))
            index += 1
            continue
        raise FormulaError("syntax")
    if not tokens or len(tokens) > FORMULA_TOKEN_LIMIT:
        raise FormulaError("syntax")
    return tokens


class _Parser:
    def __init__(self, tokens: list[tuple[str, str]]) -> None:
        self.tokens = tokens
        self.pos = 0

    def peek(self) -> tuple[str, str] | None:
        if self.pos >= len(self.tokens):
            return None
        return self.tokens[self.pos]

    def take(self) -> tuple[str, str]:
        token = self.peek()
        if token is None:
            raise FormulaError("syntax")
        self.pos += 1
        return token

    def parse(self) -> Any:
        node = self.expression(0)
        if self.pos != len(self.tokens):
            raise FormulaError("syntax")
        return node

    def expression(self, depth: int) -> Any:
        if depth > FORMULA_MAX_DEPTH:
            raise FormulaError("depth")
        node = self.term(depth + 1)
        while True:
            token = self.peek()
            if token is None or token[0] != "op" or token[1] not in ("+", "-"):
                return node
            self.take()
            node = ("bin", token[1], node, self.term(depth + 1))

    def term(self, depth: int) -> Any:
        node = self.unary(depth)
        while True:
            token = self.peek()
            if token is None or token[0] != "op" or token[1] not in ("*", "/"):
                return node
            self.take()
            node = ("bin", token[1], node, self.unary(depth))

    def unary(self, depth: int) -> Any:
        if depth > FORMULA_MAX_DEPTH:
            raise FormulaError("depth")
        token = self.peek()
        if token is not None and token[0] == "op" and token[1] == "-":
            self.take()
            return ("neg", self.unary(depth + 1))
        if token is not None and token[0] == "op" and token[1] == "+":
            self.take()
            return self.unary(depth + 1)
        return self.power(depth)

    def power(self, depth: int) -> Any:
        node = self.primary(depth)
        token = self.peek()
        if token is not None and token[0] == "op" and token[1] == "^":
            self.take()
            return ("bin", "^", node, self.unary(depth + 1))
        return node

    def primary(self, depth: int) -> Any:
        if depth > FORMULA_MAX_DEPTH:
            raise FormulaError("depth")
        token = self.take()
        kind, raw = token
        if kind == "num":
            return ("num", float(raw))
        if kind == "ident":
            following = self.peek()
            if following is not None and following == ("op", "("):
                if raw not in FORMULA_FUNCTIONS:
                    raise FormulaError("function")
                self.take()
                argument = self.expression(depth + 1)
                closing = self.take()
                if closing != ("op", ")"):
                    raise FormulaError("syntax")
                return ("call", raw, argument)
            return ("var", raw)
        if token == ("op", "("):
            node = self.expression(depth + 1)
            closing = self.take()
            if closing != ("op", ")"):
                raise FormulaError("syntax")
            return node
        raise FormulaError("syntax")


def _variables_of(node: Any, found: set[str]) -> None:
    if node[0] == "var":
        found.add(node[1])
    elif node[0] == "neg":
        _variables_of(node[1], found)
    elif node[0] == "bin":
        _variables_of(node[2], found)
        _variables_of(node[3], found)
    elif node[0] == "call":
        _variables_of(node[2], found)


def _evaluate_node(node: Any, values: Mapping[str, float]) -> float:
    kind = node[0]
    if kind == "num":
        return float(node[1])
    if kind == "var":
        name = node[1]
        if name not in values:
            raise FormulaError("variable")
        return float(values[name])
    if kind == "neg":
        return -_evaluate_node(node[1], values)
    if kind == "call":
        argument = _evaluate_node(node[2], values)
        name = node[1]
        if name == "sin":
            return math.sin(argument)
        if name == "cos":
            return math.cos(argument)
        if name == "abs":
            return abs(argument)
        if argument < 0:
            raise FormulaError("domain")
        return math.sqrt(argument)
    left = _evaluate_node(node[2], values)
    right = _evaluate_node(node[3], values)
    operator = node[1]
    if operator == "+":
        return left + right
    if operator == "-":
        return left - right
    if operator == "*":
        return left * right
    if operator == "/":
        if right == 0:
            raise FormulaError("domain")
        return left / right
    if left == 0 and right <= 0:
        raise FormulaError("domain")
    if left < 0 and math.floor(right) != right:
        raise FormulaError("domain")
    try:
        result = left**right
    except (OverflowError, ZeroDivisionError, ValueError) as exc:
        raise FormulaError("domain") from exc
    if isinstance(result, complex):
        raise FormulaError("domain")
    return float(result)


class Formula:
    """A parsed formula bound to the variable names it is allowed to read."""

    def __init__(
        self, expression: str, node: Any, names: frozenset[str]
    ) -> None:
        self.expression = expression
        self.node = node
        self.names = names

    def evaluate(self, values: Mapping[str, float]) -> float:
        try:
            result = _evaluate_node(self.node, values)
        except (OverflowError, ZeroDivisionError, ValueError) as exc:
            raise FormulaError("domain") from exc
        if not math.isfinite(result) or abs(result) > FORMULA_VALUE_LIMIT:
            raise FormulaError("domain")
        return result


def parse_formula(expression: Any, variables: object) -> Formula:
    """Parse ``expression`` and refuse any name outside ``variables``."""
    if not isinstance(variables, (set, frozenset, tuple, list)):
        raise FormulaError("variable")
    allowed = frozenset(str(name) for name in variables)
    tokens = _tokens(expression)
    node = _Parser(tokens).parse()
    referenced: set[str] = set()
    _variables_of(node, referenced)
    for name in referenced:
        if name not in allowed:
            raise FormulaError("variable")
    return Formula(str(expression).strip(), node, frozenset(referenced))


def format_formula_number(value: float) -> str:
    """The browser ``genericFormatNumber`` twin: two decimals, no trailing zeros."""
    rounded = math.floor(value * 100 + 0.5) / 100
    if rounded == 0:
        rounded = 0.0
    text = f"{rounded:.2f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def format_coordinate(value: float) -> str:
    """The browser ``genericCoord`` twin: one decimal, half away from zero."""
    rounded = math.floor(value * 10 + 0.5) / 10
    if rounded == 0:
        rounded = 0.0
    return f"{rounded:.1f}"


def relation_curve_path(
    expression: str,
    x_variable: str,
    values: Mapping[str, float],
    domain: Mapping[str, float],
) -> str:
    """The SVG path of ``expression`` over the domain, clipped to the plot box."""
    allowed = set(values) | {x_variable}
    try:
        formula = parse_formula(expression, allowed)
    except FormulaError:
        return ""
    plot_width = RELATION_WIDTH - RELATION_PAD * 2
    plot_height = RELATION_HEIGHT - RELATION_PAD * 2
    parts: list[str] = []
    in_segment = False
    for index in range(RELATION_SAMPLES + 1):
        ratio = index / RELATION_SAMPLES
        x = domain["xMin"] + (domain["xMax"] - domain["xMin"]) * ratio
        scope = {**values, x_variable: x}
        try:
            y = formula.evaluate(scope)
        except FormulaError:
            in_segment = False
            continue
        pixel_y = (
            RELATION_PAD
            + (domain["yMax"] - y) / (domain["yMax"] - domain["yMin"]) * plot_height
        )
        pixel_y = min(max(pixel_y, RELATION_PAD), RELATION_HEIGHT - RELATION_PAD)
        pixel_x = (
            RELATION_PAD
            + (x - domain["xMin"]) / (domain["xMax"] - domain["xMin"]) * plot_width
        )
        prefix = "L " if in_segment else "M "
        parts.append(
            prefix + format_coordinate(pixel_x) + "," + format_coordinate(pixel_y)
        )
        in_segment = True
    return " ".join(parts)
