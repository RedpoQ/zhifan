"""Reuse practice blockage guidance for math derivations and spreadsheet formulas.

Pure rules over the text derivation, anonymous table and pre-verified sample
results already sent through the practice markers. Math locates the first invalid
equality and separates a valid transformation from a lost condition. Spreadsheet
formulas compare the expected and sample output and separate a reference offset
from a data-type error. Both help only the selected step, report insufficient
data instead of guessing, keep a next independent attempt after a local fix and
never write learning facts, evidence or schedules, open files or call a model.
"""

from __future__ import annotations

from app.services.agent.practice_excel_guidance import (
    diagnose_excel,
    excel_compared_steps,
)
from app.services.agent.practice_math_guidance import (
    diagnose_math,
    math_compared_steps,
)
from app.services.agent.practice_subject_common import (
    EXCEL_PROJECT,
    MATH_PROJECT,
    AttemptDiagnosis,
    detect_practice_domain,
    subject_project_label,
    text_value,
)
from app.services.agent.teaching_decision_types import (
    PRACTICE_BLOCKER_LABELS,
    BlockageCause,
    ImmediateIntent,
    LearnerControl,
    PracticeAttemptFact,
    PracticeBlockageDecision,
    PracticeBlockageOutcome,
    PracticeBlockerCause,
    PracticeDomain,
    PracticeStartDecision,
    TeachingSituation,
)


def _build_decision(
    *,
    domain: PracticeDomain,
    outcome: PracticeBlockageOutcome,
    cause: PracticeBlockerCause,
    confirmed_version: str | None,
    version_label: str,
    expected: str | None,
    actual_output: str | None,
    evidence: tuple[str, ...],
    suspected_step: str | None,
    observation_prompt: str | None,
    hint: str | None,
    missing_evidence: tuple[str, ...],
    version_mismatch: bool,
    hint_history: tuple[str, ...],
    hint_only_requested: bool,
    withhold_full_fix: bool,
    full_fix: str | None,
    compared_steps: tuple[str, ...],
    revised_hypothesis: str | None,
    next_attempt_independent: bool,
    local_fix_only: bool,
) -> PracticeBlockageDecision:
    blockage_cause = (
        BlockageCause.EXECUTION
        if cause
        not in {
            PracticeBlockerCause.NONE,
            PracticeBlockerCause.INSUFFICIENT_EVIDENCE,
        }
        else None
    )
    return PracticeBlockageDecision(
        active=True,
        outcome=outcome,
        cause=cause,
        blockage_cause=blockage_cause,
        confirmed_version=confirmed_version,
        version_label=version_label,
        expected=expected,
        actual_output=actual_output,
        evidence=evidence,
        suspected_step=suspected_step,
        observation_prompt=observation_prompt,
        hint=hint,
        missing_evidence=missing_evidence,
        version_mismatch=version_mismatch,
        hint_history=hint_history,
        hint_only_requested=hint_only_requested,
        withhold_full_fix=withhold_full_fix,
        full_fix=full_fix,
        code_execution_claimed=False,
        independence_claimed=False,
        compared_steps=compared_steps,
        revised_hypothesis=revised_hypothesis,
        next_attempt_independent=next_attempt_independent,
        local_fix_only=local_fix_only,
        mastery_claimed=False,
        domain=domain,
    )


def _diagnose(
    domain: PracticeDomain,
    attempt: PracticeAttemptFact,
    confirmed_version: str | None,
) -> AttemptDiagnosis:
    if domain is PracticeDomain.MATH_DERIVATION:
        return diagnose_math(attempt, confirmed_version=confirmed_version)
    return diagnose_excel(attempt, confirmed_version=confirmed_version)


def _compared_steps(
    domain: PracticeDomain,
    previous: PracticeAttemptFact,
    current: PracticeAttemptFact,
) -> tuple[str, ...]:
    if domain is PracticeDomain.MATH_DERIVATION:
        return math_compared_steps(previous, current)
    return excel_compared_steps(previous, current)


def decide_subject_practice_blockage(
    situation: TeachingSituation,
    control: LearnerControl,
    practice: PracticeStartDecision,
    *,
    confirmed_version: str | None,
    hint_history: tuple[str, ...],
) -> PracticeBlockageDecision | None:
    """Diagnose a math derivation or spreadsheet formula practice attempt."""

    domain = practice.domain
    if domain not in {
        PracticeDomain.MATH_DERIVATION,
        PracticeDomain.EXCEL_FORMULA,
    }:
        return None
    attempt = situation.practice_attempts[-1]
    expected = text_value(attempt.expected)
    actual = text_value(attempt.output)
    current = _diagnose(domain, attempt, confirmed_version)
    previous_attempt = (
        situation.practice_attempts[-2]
        if len(situation.practice_attempts) >= 2
        else None
    )
    previous = (
        _diagnose(domain, previous_attempt, text_value(previous_attempt.version))
        if previous_attempt is not None
        else None
    )
    hint_only_requested = (
        control.intent is ImmediateIntent.HINT_ONLY
        or ImmediateIntent.HINT_ONLY in control.matched
    )
    direct_allowed = (
        control.intent is ImmediateIntent.DIRECT_ANSWER or control.answer_first
    )
    withhold_full_fix = not direct_allowed
    compared_steps: tuple[str, ...] = ()
    revised_hypothesis: str | None = None
    next_attempt_independent = False
    local_fix_only = False
    if current.missing or current.version_mismatch:
        outcome = PracticeBlockageOutcome.INSUFFICIENT_EVIDENCE
        if previous_attempt is not None:
            compared_steps = _compared_steps(
                domain, previous_attempt, attempt
            )
    elif current.cause is PracticeBlockerCause.NONE:
        if previous_attempt is not None:
            outcome = PracticeBlockageOutcome.CORRECTED
            next_attempt_independent = True
            local_fix_only = True
            compared_steps = _compared_steps(
                domain, previous_attempt, attempt
            ) + ("比较：修正后的结果与预先核实结果一致。",)
        else:
            outcome = PracticeBlockageOutcome.VERIFIED
    elif previous_attempt is not None:
        outcome = PracticeBlockageOutcome.HYPOTHESIS_REVISED
        compared_steps = _compared_steps(
            domain, previous_attempt, attempt
        ) + ("比较：现象仍未通过核对，需要修正假设。",)
        current_label = PRACTICE_BLOCKER_LABELS[current.cause]
        if previous is not None and previous.cause is not current.cause:
            previous_label = PRACTICE_BLOCKER_LABELS[previous.cause]
            revised_hypothesis = (
                f"先前假设「{previous_label}」未解释当前仍不通过的现象；"
                f"修正为「{current_label}」：{current.evidence[0]}"
            )
        else:
            revised_hypothesis = (
                f"先前假设「{current_label}」改过一处后仍未通过核对；"
                f"修正假设：继续按当前步骤「{current_label}」核对，"
                "不把局部修改当作已掌握。"
            )
    else:
        outcome = PracticeBlockageOutcome.BLOCKED
    full_fix = None if current.cause is PracticeBlockerCause.NONE else current.full_fix
    return _build_decision(
        domain=domain,
        outcome=outcome,
        cause=current.cause,
        confirmed_version=confirmed_version,
        version_label=situation.practice_version_label,
        expected=expected,
        actual_output=actual,
        evidence=current.evidence,
        suspected_step=current.suspected_step,
        observation_prompt=current.observation_prompt,
        hint=current.hint,
        missing_evidence=current.missing,
        version_mismatch=current.version_mismatch,
        hint_history=hint_history,
        hint_only_requested=hint_only_requested,
        withhold_full_fix=withhold_full_fix,
        full_fix=full_fix,
        compared_steps=compared_steps,
        revised_hypothesis=revised_hypothesis,
        next_attempt_independent=next_attempt_independent,
        local_fix_only=local_fix_only,
    )


def render_subject_practice_blockage(
    decision: PracticeBlockageDecision,
) -> list[str]:
    """Render a math or spreadsheet practice blockage decision as prompt lines."""

    if decision.domain is PracticeDomain.MATH_DERIVATION:
        title = "实践卡点（数学推导；对照用户确认版本，只用文本推导，不打开外部软件）："
    else:
        title = (
            "实践卡点（Excel 公式；对照用户确认版本，"
            "只用匿名表样例，不打开外部表格软件）："
        )
    lines = [title]
    if decision.confirmed_version:
        lines.append(
            f"确认版本：{decision.version_label} {decision.confirmed_version}"
        )
    if decision.expected:
        label = (
            "预期结果"
            if decision.domain is PracticeDomain.MATH_DERIVATION
            else "预期样例输出"
        )
        lines.append(f"{label}：{decision.expected}")
    if decision.actual_output:
        label = (
            "实际结果"
            if decision.domain is PracticeDomain.MATH_DERIVATION
            else "实际样例输出"
        )
        compact = " ".join(decision.actual_output.split())
        if len(compact) > 200:
            compact = compact[:200] + "…"
        lines.append(f"{label}：{compact}")
    history = (
        "；".join(decision.hint_history)
        if decision.hint_history
        else "无已记录提示"
    )
    lines.append(f"提示历史：{history}；不据此宣称独立表现或掌握。")
    if decision.version_mismatch:
        lines.append(
            "版本核对：提交版本与用户确认版本不一致，不能作为当前版本证据；"
            "先请用户确认使用哪一版推导或公式。"
        )
    if decision.missing_evidence:
        lines.append(f"缺少证据：{'、'.join(decision.missing_evidence)}")
        if any("实际" in item for item in decision.missing_evidence):
            lines.append(
                "缺少实际结果或样例输出：不声称运行过公式或代码，"
                "请先贴出当前确认版本的预期与实际对照再判断。"
            )
        if any(
            item in {"当前版本推导", "匿名表格", "目标单元格公式"}
            for item in decision.missing_evidence
        ):
            lines.append(
                "缺少当前版本步骤：请先贴出用户确认版本的推导或匿名表公式，不按猜测定位。"
            )
        lines.append("不先判断具体卡点类型。")
    if decision.compared_steps:
        lines.append("修正前后对比：")
        lines.extend(decision.compared_steps)
    if decision.outcome in {
        PracticeBlockageOutcome.BLOCKED,
        PracticeBlockageOutcome.HYPOTHESIS_REVISED,
    }:
        label = PRACTICE_BLOCKER_LABELS[decision.cause]
        evidence = "；".join(decision.evidence)
        lines.append(f"卡点判断：{label}（{evidence}）")
        if decision.suspected_step:
            lines.append(f"具体步骤：{decision.suspected_step}")
        if decision.observation_prompt:
            lines.append(f"先观察：{decision.observation_prompt}")
        if decision.hint:
            lines.append(f"定向提示：{decision.hint}")
    elif (
        decision.outcome is PracticeBlockageOutcome.INSUFFICIENT_EVIDENCE
        and decision.evidence
    ):
        lines.append(f"卡点判断：证据不足（{'；'.join(decision.evidence)}）")
        if decision.hint:
            lines.append(f"定向提示：{decision.hint}")
    elif decision.outcome is PracticeBlockageOutcome.VERIFIED:
        evidence = "；".join(decision.evidence)
        if decision.domain is PracticeDomain.MATH_DERIVATION:
            lines.append(f"变形核对：属于合法变形，与预先核实结果一致（{evidence}）。")
        else:
            lines.append(f"公式核对：与匿名表核算和样例输出一致（{evidence}）。")
    if decision.revised_hypothesis:
        lines.append(f"修正假设：{decision.revised_hypothesis}")
    if decision.outcome is PracticeBlockageOutcome.CORRECTED:
        if decision.domain is PracticeDomain.MATH_DERIVATION:
            lines.append(
                "修正结果：这次结果与预先核实结果一致"
                "（只说明当前步骤已修正，不将局部修好记为整项掌握）。"
            )
            lines.append(
                "下一次独立尝试：换一个新的方程或不等式，先自己写推导并标出条件，"
                "暂不给提示。"
            )
        else:
            lines.append(
                "修正结果：这次样例输出与预先核实结果一致"
                "（只说明当前步骤已修正，不将局部修好记为整项掌握）。"
            )
            lines.append(
                "下一次独立尝试：换一张匿名表或新的目标单元格，先自己写公式并对照样例输出，"
                "暂不给提示。"
            )
        lines.append("不将局部修好记为整项掌握。")
    if decision.hint_only_requested:
        lines.append(
            "仅给提示：只给观察线索与定向提示，不贴完整修复或完整结果。"
        )
    if decision.full_fix and not decision.withhold_full_fix:
        lines.append(f"完整修复（当前明确要求）：{decision.full_fix}")
    if decision.withhold_full_fix and decision.outcome in {
        PracticeBlockageOutcome.BLOCKED,
        PracticeBlockageOutcome.HYPOTHESIS_REVISED,
    }:
        lines.append("不贴整段修复，由学习者按观察线索自己修改当前步骤。")
    lines.append(
        "未执行代码或外部软件：本次没有读取真实文件、运行代码或打开外部软件，"
        "也不声称执行过公式或代码。"
    )
    lines.append(
        "不写入正式学习记录、证据或排期；不新建数学或 Excel 专用状态。"
    )
    return lines


__all__ = [
    "EXCEL_PROJECT",
    "MATH_PROJECT",
    "decide_subject_practice_blockage",
    "detect_practice_domain",
    "render_subject_practice_blockage",
    "subject_project_label",
]
