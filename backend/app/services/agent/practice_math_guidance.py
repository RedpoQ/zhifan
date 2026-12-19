"""Diagnose a math-derivation practice step from confirmed text attempts."""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.services.agent.practice_subject_common import (
    AttemptDiagnosis,
    equation_vector,
    normalize_symbols,
    output_matches,
    proportional,
    root_tokens,
    text_value,
    truncate,
    versions_match,
)
from app.services.agent.teaching_decision_types import (
    PracticeAttemptFact,
    PracticeBlockerCause,
)

_MATH_LINE_PREFIX = re.compile(
    r"^(?:\d+\s*[.、)）]|第\s*\d+\s*步\s*[:：]?|[-*•])\s*"
)
_MATH_CONCLUSION = re.compile(r"^(?:所以|因此|故|则|结论)\s*[:：]?\s*")
_HAS_CONDITION = re.compile(
    r"≠|!=|不等于\s*0|不为\s*0|非零|x\s*!=\s*0|x\s*[>≥]\s*0|"
    r"条件\s*[:：]\s*x\s*[>≥≠!]"
)
_DIVIDE_VARIABLE = re.compile(
    r"(?:两边|左右|同时)?\s*(?:同)?(?:除以|约去|约分)\s*"
    r"(?:变量\s*)?(?P<var>[a-zA-Z])",
    re.I,
)
_SQUARE_BOTH = re.compile(r"两边(?:同时)?平方|平方两边")
_DENOMINATOR_ACTION = re.compile(r"去分母|同乘|乘以.*(?:分母|x\s*[+\-])")
_RADICAL = re.compile(r"√|\bsqrt\b", re.I)
_POINTS = tuple(range(7))


@dataclass(frozen=True, slots=True)
class _MathStep:
    line_no: int
    raw: str
    explanation: str
    equation: str


def _split_step_text(line: str) -> tuple[str, str]:
    explanation = ""
    equation = line
    for marker in ("：", ":"):
        if marker in equation:
            head, tail = equation.rsplit(marker, 1)
            if "=" in tail:
                explanation = head.strip()
                equation = tail.strip()
                break
    if "=" in equation and not re.match(
        r"^[A-Za-z0-9\s()+\-*/^=]+$", equation
    ):
        match = re.search(r"(?:得|所以|因此|故|则)\s*(.+)$", equation)
        if match and "=" in match.group(1):
            explanation = equation[: match.start()].strip()
            equation = match.group(1).strip()
    equation = _MATH_CONCLUSION.sub("", equation.strip()).strip()
    return explanation, equation


def _parse_steps(code: str) -> tuple[_MathStep, ...]:
    steps: list[_MathStep] = []
    for index, raw_line in enumerate(code.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        stripped = _MATH_LINE_PREFIX.sub("", line).strip()
        explanation, equation = _split_step_text(stripped)
        if "=" not in equation or equation.count("=") != 1:
            continue
        steps.append(
            _MathStep(
                line_no=index,
                raw=line,
                explanation=explanation,
                equation=normalize_symbols(equation).strip(),
            )
        )
    return tuple(steps)


def _equations_equivalent(first: str, second: str) -> bool:
    first_vector = equation_vector(first)
    second_vector = equation_vector(second)
    if first_vector is None or second_vector is None:
        return first.replace(" ", "") == second.replace(" ", "")
    return proportional(first_vector, second_vector)


def _lost_factor(previous: str, current: str) -> str | None:
    previous_vector = equation_vector(previous)
    current_vector = equation_vector(current)
    if previous_vector is None or current_vector is None:
        return None
    for root in range(-6, 7):
        shifted = tuple(
            current_vector[index] * (point - root)
            for index, point in enumerate(_POINTS)
        )
        if proportional(previous_vector, shifted):
            return "0" if root == 0 else str(root)
    return None


def _explanation_lost_condition(
    explanation: str, previous: _MathStep | None, full_text: str
) -> str | None:
    if _HAS_CONDITION.search(full_text):
        return None
    match = _DIVIDE_VARIABLE.search(explanation)
    if match is not None:
        variable = match.group("var")
        return (
            f"这一步把两边同时除以变量 {variable}，但没有写出 {variable} ≠ 0 的条件，"
            "会丢掉该变量为 0 时的解"
        )
    if _SQUARE_BOTH.search(explanation):
        return "这一步两边平方，但没有写出原式成立的条件或检验增根"
    if (
        previous is not None
        and _RADICAL.search(previous.equation)
        and not _RADICAL.search(explanation)
    ):
        return "平方后丢掉了根号成立所需的非负条件，需要检验增根"
    if (
        _DENOMINATOR_ACTION.search(explanation)
        and previous is not None
        and re.search(r"/\s*\(?[^()]*x", previous.equation)
    ):
        return "去分母时没有写出分母不为 0 的条件"
    return None


def _step_display(step: _MathStep) -> str:
    return f"第 {step.line_no} 行：{step.equation}"


def _version_display(attempt: PracticeAttemptFact) -> str:
    return f"版本 {attempt.version}" if attempt.version else "较早提交"


def diagnose_math(
    attempt: PracticeAttemptFact, *, confirmed_version: str | None
) -> AttemptDiagnosis:
    """Locate the first invalid equality or a lost condition in one attempt."""

    code = text_value(attempt.code)
    expected = text_value(attempt.expected)
    output = text_value(attempt.output)
    missing: list[str] = []
    if code is None:
        missing.append("当前版本推导")
    if expected is None:
        missing.append("预期结果（预先核实）")
    if output is None:
        missing.append("实际结果")
    if text_value(attempt.version) is None:
        missing.append("提交版本标记")
    if text_value(confirmed_version) is None:
        missing.append("确认版本")
    version_mismatch = (
        text_value(attempt.version) is not None
        and text_value(confirmed_version) is not None
        and not versions_match(attempt.version, confirmed_version)
    )
    if version_mismatch or missing:
        return AttemptDiagnosis(
            cause=PracticeBlockerCause.INSUFFICIENT_EVIDENCE,
            evidence=(
                ("提交版本与用户确认版本不一致",)
                if version_mismatch
                else ("缺少定位推导步骤所需的证据",)
            ),
            hint="先补充当前确认版本的推导、预期结果和实际结果；不先猜是哪一步错。",
            missing=tuple(missing),
            version_mismatch=version_mismatch,
        )
    assert code is not None and expected is not None and output is not None
    steps = _parse_steps(code)
    if not steps:
        return AttemptDiagnosis(
            cause=PracticeBlockerCause.INSUFFICIENT_EVIDENCE,
            evidence=("当前版本推导里没有可核对的等式",),
            hint="先贴出当前确认版本的推导等式；没有等式时不判断第一个不成立的等式。",
            missing=("可核对的等式步骤",),
        )
    if len(steps) == 1:
        single = steps[0]
        lost = _explanation_lost_condition(single.explanation, None, code)
        if lost is not None:
            return AttemptDiagnosis(
                cause=PracticeBlockerCause.MATH_LOST_CONDITION,
                evidence=(lost, "预期结果与实际结果不一致（已丢失条件或解）"),
                suspected_step=_step_display(single),
                observation_prompt=(
                    f"先只看{_step_display(single)}：这一步用了什么变形？"
                    "这个变形需要什么条件才成立，原式里哪个值会让条件不成立？"
                ),
                hint=(
                    "只检查这一步：两边同时除以了什么？它可能等于 0 吗？"
                    "把丢失的条件或解补回来再核对。"
                ),
                full_fix=(
                    "保留上一步等式，写清这个变形的适用条件（例如除数不为 0），"
                    "并补回被丢掉的条件或解，再重新核对全部解。"
                ),
            )
        if not output_matches(expected, output):
            return AttemptDiagnosis(
                cause=PracticeBlockerCause.INSUFFICIENT_EVIDENCE,
                evidence=("只有一条等式，缺少上一步等式来核对第一个不成立的等式",),
                hint="再贴出这一步之前的等式（当前确认版本）；不凭单条等式猜测卡点。",
                missing=("上一步等式",),
            )
        detail = (
            f"这一步变形说明为合法变形（{single.explanation}）"
            if single.explanation
            else "这一步等式与预先核实结果一致"
        )
        return AttemptDiagnosis(
            cause=PracticeBlockerCause.NONE,
            evidence=(detail, f"{_step_display(single)} 与预期结果一致"),
        )
    for index in range(1, len(steps)):
        previous = steps[index - 1]
        current = steps[index]
        if _equations_equivalent(previous.equation, current.equation):
            continue
        lost_detail = _explanation_lost_condition(
            current.explanation, previous, code
        )
        lost_root = _lost_factor(previous.equation, current.equation)
        if lost_detail is None and lost_root is not None:
            lost_detail = (
                f"第 {current.line_no} 行把等式两边约去了含变量的因子"
                f"（丢掉 x = {lost_root} 的条件或解），"
                "但没有写出该因子不为 0 的条件"
            )
        if lost_detail is not None:
            return AttemptDiagnosis(
                cause=PracticeBlockerCause.MATH_LOST_CONDITION,
                evidence=(
                    lost_detail,
                    f"上一步：{previous.equation}；这一步：{current.equation}",
                ),
                suspected_step=_step_display(current),
                observation_prompt=(
                    f"先只核对{_step_display(current)}和上一步"
                    f"（第 {previous.line_no} 行）：两边同时做了什么变形？"
                    "这一步是否要求某个式子不为 0，或者丢掉了哪个解？"
                ),
                hint=(
                    f"只检查{_step_display(current)}：这个变形两边同时除以了"
                    "或约去了什么？它可能等于 0 吗？先写清条件再决定是否丢掉一个解。"
                ),
                full_fix=(
                    f"只改第 {current.line_no} 行：保留上一步等式，写清适用条件"
                    "（除数或约去的因子不为 0），补回丢掉的条件或解，再核对预期结果。"
                ),
            )
        return AttemptDiagnosis(
            cause=PracticeBlockerCause.MATH_INVALID_EQUALITY,
            evidence=(
                f"第 {current.line_no} 行等式与前一步不等价，是第一个不成立的等式",
                f"上一步：{previous.equation}；这一步：{current.equation}",
            ),
            suspected_step=_step_display(current),
            observation_prompt=(
                f"先只核对{_step_display(current)}和上一步"
                f"（第 {previous.line_no} 行）：两边做同一运算后是否相等？"
                "只看这一步，不先改后面的步骤。"
            ),
            hint=(
                f"只检查{_step_display(current)}：从前一步到这一步两边"
                "做的是同一个运算吗？先只改这一行再重新核对。"
            ),
            full_fix=(
                f"只改第 {current.line_no} 行：保留前一步等式，两边做同一运算"
                "写出等价等式，再代回核对。"
            ),
        )
    if output_matches(expected, output):
        detail = (
            "各步等式都与上一步等价，属于合法变形"
            if len(steps) > 1
            else "等式与预先核实结果一致"
        )
        return AttemptDiagnosis(
            cause=PracticeBlockerCause.NONE,
            evidence=(detail, "最终结果与预先核实结果一致"),
        )
    expected_roots = root_tokens(expected)
    output_roots = root_tokens(output)
    last = steps[-1]
    if expected_roots and output_roots and set(output_roots) < set(expected_roots):
        missing_roots = sorted(set(expected_roots) - set(output_roots))
        root_text = "、".join(f"x = {value}" for value in missing_roots)
        return AttemptDiagnosis(
            cause=PracticeBlockerCause.MATH_LOST_CONDITION,
            evidence=(
                f"结论丢掉了条件或解：{root_text}",
                f"预期：{truncate(expected)}；实际：{truncate(output)}",
            ),
            suspected_step=f"结论：{output}",
            observation_prompt=(
                "先只核对最后一步到结论：原式中哪些值会让两边同时除以的式子为 0？"
                "只把丢掉的条件或解补回来再核对。"
            ),
            hint="只检查最后一步到结论：是否有被约去的因子等于 0 时也满足原式？",
            full_fix="保留前面的合法变形，补回被丢掉的条件或解，再核对预期结果。",
        )
    return AttemptDiagnosis(
        cause=PracticeBlockerCause.MATH_INVALID_EQUALITY,
        evidence=(
            "推导各步等价，但最终结果与预先核实结果不一致",
            f"预期：{truncate(expected)}；实际：{truncate(output)}",
        ),
        suspected_step=f"结论（第 {last.line_no} 行后）：{output}",
        observation_prompt="先只核对最后一步到结论：把求出的值代回原式，是否与原式相等？",
        hint="只检查最后一步到结论：把实际结果代回原式，核对是否成立。",
        full_fix="保留前面的合法变形，按最后一步等式重新求解并与预期结果核对。",
    )


def math_compared_steps(
    previous: PracticeAttemptFact, current: PracticeAttemptFact
) -> tuple[str, ...]:
    before = previous.output or "缺少输出"
    after = current.output or "缺少输出"
    return (
        f"修正前（{_version_display(previous)}）：结果「{truncate(before)}」",
        f"修正后（{_version_display(current)}）：结果「{truncate(after)}」",
    )


__all__ = ["diagnose_math", "math_compared_steps"]
