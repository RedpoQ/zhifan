"""Diagnose a spreadsheet-formula practice step from an anonymous table."""

from __future__ import annotations

import re
from fractions import Fraction

from app.services.agent.practice_subject_common import (
    AttemptDiagnosis,
    eval_expression,
    output_matches,
    text_value,
    truncate,
    versions_match,
)
from app.services.agent.teaching_decision_types import (
    PracticeAttemptFact,
    PracticeBlockerCause,
)

_CELL_REF = re.compile(r"(\$?)([A-Z]{1,2})(\$?)(\d+)")
_TABLE_HEAD = re.compile(r"匿名表|表格")
_FORMULA_MARK = re.compile(r"选中步骤|目标单元格|公式")
_CELL_ASSIGN = re.compile(
    r"([A-Z]{1,2})(\d+)\s*[=:：]\s*([^,，;；|\n]+)"
)
_TARGET_REF = re.compile(
    r"(?:目标单元格|单元格|选中步骤)[^A-Z\n]*([A-Z]{1,2}\d+)"
)
_FORMULA_TEXT = re.compile(r"(?:公式|选中步骤)[^=\n]*(=[^\n;；]+)")
_DIRECT_FORMULA = re.compile(
    r"(?:^|\n)\s*([A-Z]{1,2}\d+)\s*[:：]\s*(=[^\n;；]+)"
)
_NUMERIC = re.compile(r"^[-+]?\d+(?:\.\d+)?$")


def _cell_key(col: str, row: str) -> str:
    return f"{col.upper()}{row}"


def _extract_table(code: str) -> dict[str, str] | None:
    table_lines: list[str] = []
    in_table = False
    found = False
    for line in code.splitlines():
        if _TABLE_HEAD.search(line):
            found = True
            in_table = True
            _head, sep, rest = line.partition("：")
            if not sep:
                _head, sep, rest = line.partition(":")
            if rest.strip():
                table_lines.append(rest)
            continue
        if _FORMULA_MARK.search(line):
            in_table = False
            continue
        if in_table:
            table_lines.append(line)
    if not found:
        return None
    cells: dict[str, str] = {}
    for line in table_lines:
        for col, row, value in _CELL_ASSIGN.findall(line):
            cleaned = value.strip()
            if cleaned:
                cells[_cell_key(col, row)] = cleaned
    return cells or None


def _find_formula_and_target(code: str) -> tuple[str, str] | None:
    target_match = _TARGET_REF.search(code)
    formula_match = _FORMULA_TEXT.search(code)
    target = target_match.group(1) if target_match else None
    if formula_match is not None:
        formula = formula_match.group(1).strip()
    else:
        direct = _DIRECT_FORMULA.search(code)
        if direct is None:
            return None
        target = target or direct.group(1)
        formula = direct.group(2).strip()
    if target is None:
        direct = _DIRECT_FORMULA.search(code)
        if direct is not None:
            target = direct.group(1)
    if target is None or not formula.startswith("="):
        return None
    return target.upper(), formula


def _cell_value(raw: str) -> Fraction | str:
    compact = raw.strip()
    if _NUMERIC.match(compact):
        return Fraction(compact)
    return compact


def _parse_sample_output(value: str) -> Fraction | str:
    compact = value.strip()
    if _NUMERIC.match(compact):
        return Fraction(compact)
    return compact.lower()


def _evaluate_formula(
    formula: str, cells: dict[str, str]
) -> tuple[Fraction | None, tuple[str, ...], tuple[str, ...]]:
    expression = formula.lstrip("=").strip()
    text_refs: list[str] = []
    missing_refs: list[str] = []
    for match in _CELL_REF.finditer(expression):
        key = _cell_key(match.group(2), match.group(4))
        if key not in cells:
            if key not in missing_refs:
                missing_refs.append(key)
            continue
        value = _cell_value(cells[key])
        if isinstance(value, str) and key not in text_refs:
            text_refs.append(key)
    if missing_refs:
        return None, tuple(text_refs), tuple(missing_refs)

    def replace_ref(match: re.Match[str]) -> str:
        key = _cell_key(match.group(2), match.group(4))
        raw = cells.get(key)
        if raw is None:
            return match.group(0)
        parsed = _cell_value(raw)
        if isinstance(parsed, str):
            return match.group(0)
        if parsed.denominator == 1:
            return str(parsed.numerator)
        return f"({parsed.numerator}/{parsed.denominator})"

    replaced = _CELL_REF.sub(replace_ref, expression)
    return eval_expression(replaced, None), tuple(text_refs), ()


def _formula_refs(formula: str) -> tuple[tuple[int, bool], ...]:
    refs: list[tuple[int, bool]] = []
    for match in _CELL_REF.finditer(formula.lstrip("=")):
        refs.append((int(match.group(4)), bool(match.group(3))))
    return tuple(refs)


def _target_parts(target: str) -> tuple[str, int] | None:
    match = re.match(r"^([A-Z]{1,2})(\d+)$", target.upper())
    if match is None:
        return None
    return match.group(1), int(match.group(2))


def _adjust_rows_to_target(formula: str, target_row: int) -> str | None:
    changed = False

    def replace_ref(match: re.Match[str]) -> str:
        nonlocal changed
        col_abs, col, row_abs, row = (
            match.group(1),
            match.group(2),
            match.group(3),
            match.group(4),
        )
        if row_abs or int(row) == target_row:
            return match.group(0)
        changed = True
        return f"{col_abs}{col}{target_row}"

    adjusted = _CELL_REF.sub(replace_ref, formula.lstrip("="))
    return "=" + adjusted if changed else None


def _precheck(
    attempt: PracticeAttemptFact, confirmed_version: str | None
) -> AttemptDiagnosis | None:
    code = text_value(attempt.code)
    expected = text_value(attempt.expected)
    output = text_value(attempt.output)
    missing: list[str] = []
    if code is None:
        missing.append("匿名表格与目标公式")
    if expected is None:
        missing.append("预期样例输出")
    if output is None:
        missing.append("实际样例输出")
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
                else ("缺少核对样例输出所需的证据",)
            ),
            hint="先补充当前确认版本的匿名表、目标公式、预期样例输出和实际样例输出。",
            missing=tuple(missing),
            version_mismatch=version_mismatch,
        )
    return None


def diagnose_excel(
    attempt: PracticeAttemptFact, *, confirmed_version: str | None
) -> AttemptDiagnosis:
    """Compare expected and sample output and separate offset from data type."""

    early = _precheck(attempt, confirmed_version)
    if early is not None:
        return early
    code = text_value(attempt.code)
    expected = text_value(attempt.expected)
    output = text_value(attempt.output)
    assert code is not None and expected is not None and output is not None
    table = _extract_table(code)
    formula_info = _find_formula_and_target(code)
    step_missing: list[str] = []
    if table is None:
        step_missing.append("匿名表格")
    if formula_info is None:
        step_missing.append("目标单元格公式")
    if step_missing:
        return AttemptDiagnosis(
            cause=PracticeBlockerCause.INSUFFICIENT_EVIDENCE,
            evidence=("缺少匿名表或目标单元格公式，无法对照样例输出",),
            hint="先贴出匿名表单元格和目标单元格公式；不凭预期结果猜公式错误。",
            missing=tuple(step_missing),
        )
    assert table is not None and formula_info is not None
    target, formula = formula_info
    target_parts = _target_parts(target)
    formula_value, text_refs, missing_refs = _evaluate_formula(formula, table)
    if missing_refs:
        return AttemptDiagnosis(
            cause=PracticeBlockerCause.INSUFFICIENT_EVIDENCE,
            evidence=(f"匿名表缺少公式引用的单元格：{'、'.join(missing_refs)}",),
            hint="先补齐匿名表里被公式引用的单元格，再对照样例输出。",
            missing=tuple(f"匿名表单元格 {ref}" for ref in missing_refs),
        )
    if text_refs:
        detail_parts = [
            f"{ref} 的值「{table[ref]}」不是数值" for ref in text_refs
        ]
        return AttemptDiagnosis(
            cause=PracticeBlockerCause.EXCEL_DATA_TYPE,
            evidence=(
                f"数据类型错误：{'；'.join(detail_parts)}",
                f"目标 {target} 公式 {formula} 做算术时引用了文本单元格",
                f"预期样例输出：{truncate(expected)}；实际：{truncate(output)}",
            ),
            suspected_step=(
                f"{target}：{formula}（引用 {text_refs[0]}：{table[text_refs[0]]}）"
            ),
            observation_prompt=(
                f"先只看当前步骤 {target}：检查被引用单元格 {text_refs[0]} "
                f"里存的是数值还是文本（当前是「{table[text_refs[0]]}」）；"
                "只改这一处的数据类型后再对照样例输出。"
            ),
            hint=(
                f"只检查当前单元格 {target} 引用的 {text_refs[0]}："
                "它是数值还是带文字或空格的文本？先统一数据类型再重算。"
            ),
            full_fix=(
                f"只改当前步骤：把 {text_refs[0]} 的内容改成纯数值"
                "（去掉文本或单位），保留目标公式其余部分，再对照样例输出。"
            ),
        )
    if formula_value is None:
        return AttemptDiagnosis(
            cause=PracticeBlockerCause.INSUFFICIENT_EVIDENCE,
            evidence=("当前公式无法在匿名表上核算（公式或数据不足）",),
            hint="先确认目标公式只包含可用算术和匿名表里的单元格引用。",
            missing=("可核算的目标公式",),
        )
    expected_value = _parse_sample_output(expected)
    actual_value = _parse_sample_output(output)
    if (
        isinstance(expected_value, Fraction)
        and isinstance(actual_value, Fraction)
        and actual_value == expected_value
        and formula_value == expected_value
    ):
        return AttemptDiagnosis(
            cause=PracticeBlockerCause.NONE,
            evidence=(
                f"匿名表核算 {target} {formula} = {formula_value}",
                f"预期样例输出与实际样例输出一致：{truncate(expected)}",
            ),
        )
    if target_parts is not None and isinstance(expected_value, Fraction):
        target_row = target_parts[1]
        refs = _formula_refs(formula)
        mismatched_rows = sorted(
            {row for row, _row_abs in refs if row != target_row}
        )
        if mismatched_rows and formula_value != expected_value:
            adjusted = _adjust_rows_to_target(formula, target_row)
            adjusted_value = (
                _evaluate_formula(adjusted, table)[0]
                if adjusted is not None
                else None
            )
            row_text = "、".join(str(row) for row in mismatched_rows)
            adjusted_note = (
                f"；把相对引用对齐到第 {target_row} 行后核对结果一致"
                if adjusted_value == expected_value
                else ""
            )
            return AttemptDiagnosis(
                cause=PracticeBlockerCause.EXCEL_REFERENCE_OFFSET,
                evidence=(
                    f"引用偏移：目标 {target} 在第 {target_row} 行，"
                    f"但公式 {formula} 引用了第 {row_text} 行",
                    f"按匿名表直接核算得 {formula_value}，"
                    f"与预先核实样例输出 {truncate(expected)} 不一致"
                    f"{adjusted_note}",
                ),
                suspected_step=f"{target}：{formula}",
                observation_prompt=(
                    f"先只看当前步骤 {target} 的公式：它引用的行号是第几行，"
                    f"目标单元格在第 {target_row} 行？检查复制或填充时"
                    "相对引用与 $ 绝对引用分别会不会变化。"
                ),
                hint=(
                    f"只检查 {target} 的引用：公式里的行号和目标行号"
                    f"（第 {target_row} 行）一致吗？$ 是否把该变的引用锁住了？"
                ),
                full_fix=(
                    f"只改当前步骤 {target} 的引用："
                    f"把引用的行号对齐到第 {target_row} 行"
                    "（需要随填充变化时不要用 $ 锁住行），再对照样例输出。"
                ),
            )
    if output_matches(expected, output) and formula_value != expected_value:
        return AttemptDiagnosis(
            cause=PracticeBlockerCause.EXCEL_FORMULA_ERROR,
            evidence=(
                f"目标 {target} 公式在匿名表上算得 {formula_value}，"
                f"与预先核实样例输出 {truncate(expected)} 不一致",
            ),
            suspected_step=f"{target}：{formula}",
            observation_prompt=(
                f"先只看当前步骤 {target}：把这一格的引用逐一代入匿名表，"
                "核对运算符和数值后再与样例输出比较。"
            ),
            hint=(
                f"只检查 {target} 这一格的公式："
                "代入匿名表后应得到什么？先核对运算符。"
            ),
            full_fix=f"只改当前步骤 {target} 的公式，使其在匿名表上算出 {expected}。",
        )
    return AttemptDiagnosis(
        cause=PracticeBlockerCause.EXCEL_FORMULA_ERROR,
        evidence=(
            f"目标 {target} 公式 {formula} 在匿名表上算得 {formula_value}，"
            f"与预期 {truncate(expected)} / 实际 {truncate(output)} 不一致",
        ),
        suspected_step=f"{target}：{formula}",
        observation_prompt=(
            f"先只看当前步骤 {target}：把公式引用代入匿名表，逐项核对运算结果"
            "与预先核实的样例输出。"
        ),
        hint=(
            f"只检查 {target} 这一格的公式：引用位置、数据类型和运算符"
            "哪一项与样例输出对不上？"
        ),
        full_fix=f"只改当前步骤 {target} 的公式，使其在匿名表上得到 {expected}。",
    )


def _version_display(attempt: PracticeAttemptFact) -> str:
    return f"版本 {attempt.version}" if attempt.version else "较早提交"


def excel_compared_steps(
    previous: PracticeAttemptFact, current: PracticeAttemptFact
) -> tuple[str, ...]:
    before = previous.output or "缺少输出"
    after = current.output or "缺少输出"
    return (
        f"修正前（{_version_display(previous)}）：样例输出「{truncate(before)}」",
        f"修正后（{_version_display(current)}）：样例输出「{truncate(after)}」",
    )


__all__ = ["diagnose_excel", "excel_compared_steps"]
