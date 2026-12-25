"""Shared pure helpers for math-derivation and spreadsheet-formula practice."""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from fractions import Fraction

from app.services.agent.learner_turn import find_active
from app.services.agent.teaching_decision_types import (
    PracticeAttemptFact,
    PracticeBlockerCause,
    PracticeDomain,
)

MATH_PROJECT = "数学推导"
EXCEL_PROJECT = "Excel 公式"

_MATH_PROJECT_PATTERN = re.compile(
    r"数学(?:推导|练习|题)|解方程|方程组|不等式|等式变形|因式分解|"
    r"代数推导|推导(?:过程|步骤|练习|题)"
)
_EXCEL_PROJECT_PATTERN = re.compile(
    r"excel|电子表格|表格公式|单元格公式|工作表|"
    r"公式(?:练习|对照|检查|复制|填充|样例)",
    re.I,
)
_FILE_PROJECT_PATTERN = re.compile(
    r"(?:文件|目录|文件夹)[^。！？\n]{0,10}(?:整理|分类|归档)|"
    r"(?:整理|分类|归档)(?:工具|程序|项目|脚本)",
    re.I,
)
_NUMERIC = re.compile(r"^[-+]?\d+(?:\.\d+)?$")
_ROOT_TOKEN = re.compile(r"x\s*=\s*([-+]?\d+(?:/\d+)?)")
_EXPRESSION_POINTS = tuple(Fraction(value) for value in range(7))


@dataclass(frozen=True, slots=True)
class AttemptDiagnosis:
    cause: PracticeBlockerCause
    evidence: tuple[str, ...]
    suspected_step: str | None = None
    observation_prompt: str | None = None
    hint: str | None = None
    full_fix: str | None = None
    missing: tuple[str, ...] = ()
    version_mismatch: bool = False


def _match_pattern(
    pattern: re.Pattern[str], text: str | None, *, active_only: bool
) -> bool:
    if not isinstance(text, str) or not text.strip():
        return False
    if active_only:
        return find_active(pattern, text) is not None
    return pattern.search(text) is not None


def detect_practice_domain(
    text: str | None, *, active_only: bool = False
) -> PracticeDomain | None:
    """Detect the practice domain from a current message or a thread task."""

    if _match_pattern(_EXCEL_PROJECT_PATTERN, text, active_only=active_only):
        return PracticeDomain.EXCEL_FORMULA
    if _match_pattern(_MATH_PROJECT_PATTERN, text, active_only=active_only):
        return PracticeDomain.MATH_DERIVATION
    if _match_pattern(_FILE_PROJECT_PATTERN, text, active_only=active_only):
        return PracticeDomain.FILE_CLASSIFICATION
    return None


def subject_project_label(domain: PracticeDomain) -> str | None:
    if domain is PracticeDomain.MATH_DERIVATION:
        return MATH_PROJECT
    if domain is PracticeDomain.EXCEL_FORMULA:
        return EXCEL_PROJECT
    return None


def text_value(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def normalize_version(value: str) -> str:
    text = value.strip().lower()
    for prefix in ("草稿修订", "笔记修订", "线程修订", "版本", "修订", "第"):
        if text.startswith(prefix):
            text = text[len(prefix) :]
            break
    text = text.lstrip("v")
    if text.endswith("版"):
        text = text[:-1]
    return text.strip()


def versions_match(submitted: str | None, confirmed: str | None) -> bool:
    if submitted is None or confirmed is None:
        return False
    return normalize_version(submitted) == normalize_version(confirmed)


def version_display(attempt: PracticeAttemptFact, fallback: str = "较早提交") -> str:
    if attempt.version:
        return f"版本 {attempt.version}"
    return fallback


def domain_for_project(project: str | None) -> PracticeDomain:
    if project == MATH_PROJECT:
        return PracticeDomain.MATH_DERIVATION
    if project == EXCEL_PROJECT:
        return PracticeDomain.EXCEL_FORMULA
    return PracticeDomain.FILE_CLASSIFICATION


def truncate(value: str, limit: int = 120) -> str:
    compact = " ".join(value.split())
    if len(compact) <= limit:
        return compact
    return compact[:limit] + "…"


def normalize_symbols(text: str) -> str:
    return (
        text.replace("²", "^2")
        .replace("³", "^3")
        .replace("−", "-")
        .replace("–", "-")
        .replace("×", "*")
        .replace("÷", "/")
        .replace("·", "*")
        .replace("（", "(")
        .replace("）", ")")
    )


def to_python_expr(text: str) -> str:
    value = normalize_symbols(text).replace(" ", "").replace("^", "**")
    value = re.sub(r"(\d)(?=[x(])", r"\1*", value)
    return re.sub(r"(x|\))(?=[x(\d])", r"\1*", value)


def _eval_ast(node: ast.AST, x_value: Fraction | None) -> Fraction | None:
    if isinstance(node, ast.Expression):
        return _eval_ast(node.body, x_value)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool):
            return None
        if isinstance(node.value, int):
            return Fraction(node.value)
        if isinstance(node.value, float):
            return Fraction(str(node.value))
        return None
    if isinstance(node, ast.Name):
        if node.id == "x" and x_value is not None:
            return x_value
        return None
    if isinstance(node, ast.UnaryOp):
        operand = _eval_ast(node.operand, x_value)
        if operand is None:
            return None
        if isinstance(node.op, ast.USub):
            return -operand
        if isinstance(node.op, ast.UAdd):
            return operand
        return None
    if isinstance(node, ast.BinOp):
        left = _eval_ast(node.left, x_value)
        right = _eval_ast(node.right, x_value)
        if left is None or right is None:
            return None
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            return None if right == 0 else left / right
        if isinstance(node.op, ast.Pow):
            if right.denominator != 1 or abs(right.numerator) > 6:
                return None
            return left**right.numerator
        return None
    return None


def eval_expression(text: str, x_value: Fraction | None) -> Fraction | None:
    try:
        parsed = ast.parse(to_python_expr(text), mode="eval")
    except (SyntaxError, ValueError):
        return None
    try:
        return _eval_ast(parsed, x_value)
    except (ArithmeticError, ValueError, OverflowError):
        return None


def equation_vector(equation: str) -> tuple[Fraction, ...] | None:
    if equation.count("=") != 1:
        return None
    if re.search(r"√|\bsqrt\b", equation, re.I):
        return None
    left, right = equation.split("=", 1)
    if not left.strip() or not right.strip():
        return None
    values: list[Fraction] = []
    for point in _EXPRESSION_POINTS:
        left_value = eval_expression(left, point)
        right_value = eval_expression(right, point)
        if left_value is None or right_value is None:
            return None
        values.append(left_value - right_value)
    return tuple(values)


def proportional(
    first: tuple[Fraction, ...], second: tuple[Fraction, ...]
) -> bool:
    for index, value in enumerate(first):
        if value != 0:
            scale = second[index] / value
            return all(
                second[pos] == scale * first[pos] for pos in range(len(first))
            )
    return all(value == 0 for value in second)


def root_tokens(value: str) -> tuple[str, ...]:
    normalized = normalize_symbols(value).replace(" ", "")
    matches = _ROOT_TOKEN.findall(normalized)
    if matches:
        return tuple(sorted(set(matches)))
    parts = re.split(r"[或,，、;；]+", normalized)
    return tuple(sorted(part for part in parts if part))


def numeric_match(value: str) -> bool:
    return bool(_NUMERIC.match(value.strip()))


def output_matches(expected: str | None, output: str | None) -> bool:
    if expected is None or output is None:
        return False
    normalized_expected = normalize_symbols(expected).replace(" ", "").lower()
    normalized_output = normalize_symbols(output).replace(" ", "").lower()
    if normalized_expected == normalized_output:
        return True
    if numeric_match(normalized_expected) and numeric_match(normalized_output):
        return Fraction(normalized_expected) == Fraction(normalized_output)
    expected_roots = root_tokens(expected)
    output_roots = root_tokens(output)
    if expected_roots and output_roots:
        return expected_roots == output_roots
    return False


__all__ = [
    "EXCEL_PROJECT",
    "MATH_PROJECT",
    "AttemptDiagnosis",
    "detect_practice_domain",
    "domain_for_project",
    "equation_vector",
    "eval_expression",
    "normalize_symbols",
    "normalize_version",
    "numeric_match",
    "output_matches",
    "proportional",
    "root_tokens",
    "subject_project_label",
    "text_value",
    "to_python_expr",
    "truncate",
    "version_display",
    "versions_match",
]
