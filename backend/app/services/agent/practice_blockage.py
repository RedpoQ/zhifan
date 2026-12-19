"""Locate a file-classification practice blocker from a real confirmed attempt (#1003).

Pure rules over the user-confirmed submission facts already sent through the
#1002 markers and the #1001 practice start. It distinguishes a destination path
error, an extension-condition error, an operation error (old output or code not
rerun) and insufficient evidence, points at the concrete step, compares a
resubmission with the previous result, revises its hypothesis when still wrong,
and keeps the next attempt independent after a local fix. It never reads real
files, runs code, calls a model or writes a learning fact.
"""

from __future__ import annotations

import re

from app.models.hint_state import (
    HINT_STATE_NOT_RECORDED,
    HINT_STATE_SHOWN,
    HINT_STATE_UNKNOWN,
)
from app.services.agent.practice_subject_guidance import (
    decide_subject_practice_blockage,
    render_subject_practice_blockage,
)
from app.services.agent.teaching_decision_signals import ordered_attempts
from app.services.agent.teaching_decision_types import (
    HELP_LEVEL_LABELS,
    PRACTICE_BLOCKER_LABELS,
    BlockageCause,
    HelpLevel,
    ImmediateIntent,
    LearnerControl,
    PracticeAttemptFact,
    PracticeBlockageDecision,
    PracticeBlockageOutcome,
    PracticeBlockerCause,
    PracticeDomain,
    PracticeStartDecision,
    PracticeStartPhase,
    TeachingSituation,
)

_SAME_DIRECTORY = re.compile(
    r"(?:全部|全都|所有|都|全)[^。！？\n]{0,12}?"
    r"(?:落入|落在|放进|放到|进入?|归到|在)[^。！？\n]{0,8}?"
    r"(?:同一(?:个)?|一个)(?:个)?(?:目录|文件夹)|"
    r"(?:分类|结果)[^。！？\n]{0,16}?(?:同一(?:个)?|一个)(?:个)?(?:目录|文件夹)|"
    r"(?:all|everything)[^.\n]{0,20}?same\s+(?:directory|folder)",
    re.I,
)
_OPERATION = re.compile(
    r"(?:还没|还没有|没有|没|未|忘了|忘记)(?:重新)?(?:运行|跑|执行)|"
    r"运行(?:的)?是旧|旧(?:版|的)?(?:输出|结果)|"
    r"修改前的旧|改(?:完|好|了)?(?:代码)?[^。！？\n]{0,12}"
    r"(?:但|可是|不过)[^。！？\n]{0,12}(?:没|还没|未|忘了)[^。！？\n]{0,6}"
    r"(?:运行|跑|执行)|"
    r"stale\s+output|ran\s+(?:the\s+)?old|did\s*n'?t\s+(?:re)?run|not\s+rerun",
    re.I,
)
_EXT_BRANCH = re.compile(
    r"^\s*(?:if|elif)\b[^\n]*(?:\bext\b|\bextension\b|\bsuffix\b|splitext|endswith)",
    re.I,
)
_EXT_LINE = re.compile(
    r"\b(?:ext|extension|suffix)\b|os\.path\.splitext\([^)]*\)\[1\]",
    re.I,
)
_EXT_TRUTHY = re.compile(r"^\s*(?:if|elif)\s+(?:ext|extension|suffix)\s*:", re.I)
_EXT_LITERAL = re.compile(r"(['\"])([^'\"]*)\1")
_PATH_ASSIGNMENT = re.compile(
    r"^\s*(?:target|dest|destination|target_dir|dest_dir|out|output|folder|dest_path)"
    r"\w*\s*=",
    re.I,
)
_PATH_LIKE = re.compile(r"os\.path\.join|\.join\(|/|\\\\|out_dir|dest|target", re.I)
_HINT_STATE_LABELS = {
    HINT_STATE_SHOWN: "提示已展示",
    HINT_STATE_NOT_RECORDED: "无应用内提示记录",
    HINT_STATE_UNKNOWN: "提示记录未知",
}


def _text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def _normalize_version(value: str) -> str:
    text = value.strip().lower()
    for prefix in ("草稿修订", "笔记修订", "线程修订", "版本", "修订", "第"):
        if text.startswith(prefix):
            text = text[len(prefix) :]
            break
    text = text.lstrip("v")
    if text.endswith("版"):
        text = text[:-1]
    return text.strip()


def _versions_match(submitted: str | None, confirmed: str | None) -> bool:
    if submitted is None or confirmed is None:
        return False
    return _normalize_version(submitted) == _normalize_version(confirmed)


def _line_list(code: str) -> list[str]:
    return code.splitlines()


def _condition_bug(code: str) -> tuple[int, str] | None:
    for index, line in enumerate(_line_list(code), start=1):
        if _EXT_TRUTHY.search(line):
            return index, line.strip()
        if not _EXT_LINE.search(line):
            continue
        if not re.search(r"==|!=|\bin\b|endswith|splitext", line, re.I):
            continue
        wrong = False
        for _quote, literal in _EXT_LITERAL.findall(line):
            if literal and not literal.startswith("."):
                wrong = True
                break
        if wrong:
            return index, line.strip()
    return None


def _path_bug(code: str) -> tuple[int, str] | None:
    lines = _line_list(code)
    cutoff = len(lines)
    for index, line in enumerate(lines):
        if _EXT_BRANCH.search(line):
            cutoff = index
            break
    for index, line in enumerate(lines[:cutoff], start=1):
        if not _PATH_ASSIGNMENT.search(line):
            continue
        if not _PATH_LIKE.search(line):
            continue
        return index, line.strip()
    return None


def _diagnose(
    attempt: PracticeAttemptFact,
    *,
    message: str,
    confirmed_version: str | None,
) -> dict[str, object]:
    code = _text(attempt.code)
    output = _text(attempt.output)
    missing: list[str] = []
    if code is None:
        missing.append("当前版本代码")
    if output is None:
        missing.append("实际输出")
    if _text(attempt.version) is None:
        missing.append("提交版本标记")
    if _text(confirmed_version) is None:
        missing.append("确认版本")
    version_mismatch = (
        _text(attempt.version) is not None
        and _text(confirmed_version) is not None
        and not _versions_match(attempt.version, confirmed_version)
    )
    if version_mismatch or missing:
        return {
            "cause": PracticeBlockerCause.INSUFFICIENT_EVIDENCE,
            "missing": tuple(missing),
            "version_mismatch": version_mismatch,
            "suspected_step": None,
            "evidence": (
                ("提交版本与用户确认版本不一致",)
                if version_mismatch
                else ("缺少定位卡点所需的证据",)
            ),
            "observation_prompt": None,
            "hint": "先补充当前确认版本的代码和实际输出；不先判断是路径还是条件问题。",
            "full_fix": None,
        }
    assert code is not None and output is not None
    operation_text = "\n".join(part for part in (output, message) if part)
    if _SAME_DIRECTORY.search(output):
        if _OPERATION.search(operation_text):
            step = (
                "操作步骤：保存并重新运行当前确认版本，再贴出新的实际输出"
                "（当前是旧输出或尚未重新运行）"
            )
            return {
                "cause": PracticeBlockerCause.OPERATION,
                "missing": (),
                "version_mismatch": False,
                "suspected_step": step,
                "evidence": (
                    "实际结果或当前说明显示当前版本尚未重新运行",
                    "实际输出显示全部落入同一目录",
                ),
                "observation_prompt": (
                    "先观察实际扩展名并确认输出属于当前确认版本：重新运行这一版后，"
                    "把每个文件的实际扩展名（包含点号与大小写）和所在目录一起贴出来。"
                ),
                "hint": (
                    "先保存并重新运行当前这一版，再用新输出判断；"
                    "旧输出不能说明新代码。"
                ),
                "full_fix": "保存当前确认版本并重新运行，然后贴出新的实际输出。",
            }
        condition = _condition_bug(code)
        if condition is not None:
            line_no, line_text = condition
            return {
                "cause": PracticeBlockerCause.CONDITION,
                "missing": (),
                "version_mismatch": False,
                "suspected_step": f"第 {line_no} 行：{line_text}",
                "evidence": (
                    f"当前确认版本代码第 {line_no} 行判断扩展名时"
                    "比较的写法与实际扩展名不一致",
                    "实际输出显示全部落入同一目录",
                ),
                "observation_prompt": (
                    "先观察实际扩展名：把这次输出里每个文件的实际扩展名"
                    f"（包含点号与大小写）列出来，再对照第 {line_no} 行"
                    "判断扩展名时比较的字符串。"
                ),
                "hint": (
                    f"只检查第 {line_no} 行：代码里比较的扩展名写法，"
                    "和输出里实际扩展名是否完全一致（包含点号和大小写）。"
                ),
                "full_fix": (
                    "先取实际扩展名并统一大小写，再用带点号的扩展名比较分支；"
                    "例如 ext = os.path.splitext(name)[1].lower()，"
                    "再分别判断 .jpg、.pdf。"
                ),
            }
        path = _path_bug(code)
        if path is not None:
            line_no, line_text = path
            return {
                "cause": PracticeBlockerCause.PATH,
                "missing": (),
                "version_mismatch": False,
                "suspected_step": f"第 {line_no} 行：{line_text}",
                "evidence": (
                    f"当前确认版本代码第 {line_no} 行把目标目录写死为同一个目录",
                    "实际输出显示全部落入同一目录",
                ),
                "observation_prompt": (
                    "先观察实际扩展名：把这次输出里每个文件的实际扩展名"
                    f"（包含点号与大小写）列出来，再对照第 {line_no} 行"
                    "把文件移到哪个目录。"
                ),
                "hint": (
                    f"只检查第 {line_no} 行：目标目录是否写死成同一个目录，"
                    "没有按分类结果拼出对应的子目录。"
                ),
                "full_fix": (
                    "把目标目录改成按分类结果拼接的子目录，再移动文件；"
                    "不要把所有文件都写进同一个固定目录。"
                ),
            }
        return {
            "cause": PracticeBlockerCause.INSUFFICIENT_EVIDENCE,
            "missing": (),
            "version_mismatch": False,
            "suspected_step": None,
            "evidence": (
                "当前确认版本代码中没有找到可定位的路径或扩展名条件证据",
                "实际输出显示全部落入同一目录",
            ),
            "observation_prompt": (
                "先观察实际扩展名：把这次输出里每个文件的实际扩展名"
                "（包含点号与大小写）列出来，再贴出你负责移动文件和判断扩展名的那几行代码。"
            ),
            "hint": (
                "先观察实际扩展名，再贴出移动文件和判断扩展名的具体几步；"
                "不先猜原因。"
            ),
            "full_fix": None,
        }
    return {
        "cause": PracticeBlockerCause.NONE,
        "missing": (),
        "version_mismatch": False,
        "suspected_step": None,
        "evidence": ("实际输出没有显示全部落入同一目录",),
        "observation_prompt": None,
        "hint": None,
        "full_fix": None,
    }


def _hint_history(situation: TeachingSituation) -> tuple[str, ...]:
    labels: list[str] = []
    labels.extend(situation.practice_hint_history)
    if situation.review_hint_state in _HINT_STATE_LABELS:
        labels.append(
            f"最近作答提示记录：{_HINT_STATE_LABELS[situation.review_hint_state]}"
        )
    for attempt in ordered_attempts(situation.attempts):
        if attempt.help_level:
            try:
                level = HelpLevel(attempt.help_level)
            except ValueError:
                level = None
            if level is not None:
                labels.append(f"分级帮助：{HELP_LEVEL_LABELS[level]}")
            else:
                labels.append(f"分级帮助：{attempt.help_level}")
        if attempt.hint_state in _HINT_STATE_LABELS:
            labels.append(f"提示记录：{_HINT_STATE_LABELS[attempt.hint_state]}")
    deduped: list[str] = []
    for label in labels:
        if label and label not in deduped:
            deduped.append(label)
    return tuple(deduped)


def _inactive(
    situation: TeachingSituation,
    *,
    confirmed_version: str | None,
    hint_history: tuple[str, ...],
) -> PracticeBlockageDecision:
    return PracticeBlockageDecision(
        active=False,
        outcome=PracticeBlockageOutcome.INACTIVE,
        cause=PracticeBlockerCause.NONE,
        blockage_cause=None,
        confirmed_version=confirmed_version,
        version_label=situation.practice_version_label,
        expected=None,
        actual_output=None,
        evidence=(),
        suspected_step=None,
        observation_prompt=None,
        hint=None,
        missing_evidence=(),
        version_mismatch=False,
        hint_history=hint_history,
        hint_only_requested=False,
        withhold_full_fix=True,
        full_fix=None,
        code_execution_claimed=False,
        independence_claimed=False,
        compared_steps=(),
        revised_hypothesis=None,
        next_attempt_independent=False,
        local_fix_only=False,
        mastery_claimed=False,
    )


def _version_display(attempt: PracticeAttemptFact, fallback: str) -> str:
    if attempt.version:
        return f"版本 {attempt.version}"
    return fallback


def decide_practice_blockage(
    situation: TeachingSituation,
    control: LearnerControl,
    practice: PracticeStartDecision,
    *,
    confirmed_version: str | None = None,
) -> PracticeBlockageDecision:
    """Diagnose one file-classification practice blocker from confirmed facts."""

    confirmed = confirmed_version
    if confirmed is None:
        confirmed = situation.practice_confirmed_version
    hint_history = _hint_history(situation)
    if practice.project is None or not situation.practice_attempts:
        return _inactive(
            situation, confirmed_version=confirmed, hint_history=hint_history
        )
    if practice.phase in {PracticeStartPhase.STOPPED, PracticeStartPhase.REDIRECTED}:
        return _inactive(
            situation, confirmed_version=confirmed, hint_history=hint_history
        )
    if control.intent in {ImmediateIntent.PAUSE_OR_STOP, ImmediateIntent.DECLINE}:
        return _inactive(
            situation, confirmed_version=confirmed, hint_history=hint_history
        )
    if practice.domain in {
        PracticeDomain.MATH_DERIVATION,
        PracticeDomain.EXCEL_FORMULA,
    }:
        subject_decision = decide_subject_practice_blockage(
            situation,
            control,
            practice,
            confirmed_version=confirmed,
            hint_history=hint_history,
        )
        if subject_decision is not None:
            return subject_decision
    message = situation.learner_message or ""
    attempts = situation.practice_attempts
    current = attempts[-1]
    previous = attempts[-2] if len(attempts) >= 2 else None
    current_result = _diagnose(current, message=message, confirmed_version=confirmed)
    cause = current_result["cause"]
    assert isinstance(cause, PracticeBlockerCause)
    missing = current_result["missing"]
    assert isinstance(missing, tuple)
    version_mismatch = bool(current_result["version_mismatch"])
    suspected_step = current_result["suspected_step"]
    assert suspected_step is None or isinstance(suspected_step, str)
    evidence = current_result["evidence"]
    assert isinstance(evidence, tuple)
    observation = current_result["observation_prompt"]
    assert observation is None or isinstance(observation, str)
    hint = current_result["hint"]
    assert hint is None or isinstance(hint, str)
    full_fix = current_result["full_fix"]
    assert full_fix is None or isinstance(full_fix, str)
    same_directory = bool(
        current.output is not None and _SAME_DIRECTORY.search(current.output)
    )
    if cause is PracticeBlockerCause.NONE and previous is None:
        return _inactive(
            situation, confirmed_version=confirmed, hint_history=hint_history
        )
    compared_steps: tuple[str, ...] = ()
    revised_hypothesis: str | None = None
    outcome = PracticeBlockageOutcome.BLOCKED
    next_attempt_independent = False
    local_fix_only = False
    if cause is PracticeBlockerCause.INSUFFICIENT_EVIDENCE:
        outcome = PracticeBlockageOutcome.INSUFFICIENT_EVIDENCE
        if previous is not None and previous.output is not None:
            compared_steps = (
                f"修正前（{_version_display(previous, '较早提交')}）："
                f"实际结果「{_truncate(previous.output)}」",
                f"修正后（{_version_display(current, '当前确认版本')}）："
                f"实际结果「"
                f"{_truncate(current.output) if current.output else '缺少输出'}」",
            )
        observation = None
    elif cause is PracticeBlockerCause.NONE and previous is not None:
        outcome = PracticeBlockageOutcome.CORRECTED
        cause = PracticeBlockerCause.NONE
        next_attempt_independent = True
        local_fix_only = True
        compared_steps = (
            f"修正前（{_version_display(previous, '较早提交')}）："
            f"实际结果「{_truncate(previous.output or '缺少输出')}」",
            f"修正后（{_version_display(current, '当前确认版本')}）："
            f"实际结果「{_truncate(current.output or '缺少输出')}」",
            "比较：该「全部落入同一目录」现象已消除，与预期一致。",
        )
        suspected_step = None
        observation = None
        hint = None
        evidence = ("实际输出不再全部落入同一目录，与预期结果一致",)
        full_fix = None
    elif previous is not None and same_directory:
        outcome = PracticeBlockageOutcome.HYPOTHESIS_REVISED
        previous_result = _diagnose(
            previous, message="", confirmed_version=_text(previous.version)
        )
        previous_cause = previous_result["cause"]
        assert isinstance(previous_cause, PracticeBlockerCause)
        compared_steps = (
            f"修正前（{_version_display(previous, '较早提交')}）："
            f"实际结果「{_truncate(previous.output or '缺少输出')}」",
            f"修正后（{_version_display(current, '当前确认版本')}）："
            f"实际结果「{_truncate(current.output or '缺少输出')}」",
            "比较：现象未变（仍全部落入同一目录）。",
        )
        current_label = PRACTICE_BLOCKER_LABELS[cause]
        if previous_cause in {
            PracticeBlockerCause.PATH,
            PracticeBlockerCause.CONDITION,
            PracticeBlockerCause.OPERATION,
        } and previous_cause is not cause:
            previous_label = PRACTICE_BLOCKER_LABELS[previous_cause]
            revised_hypothesis = (
                f"先前假设「{previous_label}」未解释仍复现的现象；"
                f"修正为「{current_label}」：{evidence[0]}"
            )
        elif previous_cause is cause:
            revised_hypothesis = (
                f"先前假设「{current_label}」改过一处后现象仍复现；"
                f"修正假设：可能不只在{current_label}，先核对当前确认版本是否真正重新运行，"
                "并按观察线索核对实际扩展名。"
            )
        else:
            revised_hypothesis = (
                f"先前证据不足，当前仍全部落入同一目录；"
                f"修正假设：按当前确认代码指向「{current_label}」。"
            )
        local_fix_only = False
    hint_only_requested = (
        control.intent is ImmediateIntent.HINT_ONLY
        or ImmediateIntent.HINT_ONLY in control.matched
    )
    direct_allowed = (
        control.intent is ImmediateIntent.DIRECT_ANSWER or control.answer_first
    )
    withhold_full_fix = not direct_allowed
    blockage_cause = (
        BlockageCause.EXECUTION
        if cause
        in {
            PracticeBlockerCause.PATH,
            PracticeBlockerCause.CONDITION,
            PracticeBlockerCause.OPERATION,
        }
        else None
    )
    return PracticeBlockageDecision(
        active=True,
        outcome=outcome,
        cause=cause,
        blockage_cause=blockage_cause,
        confirmed_version=confirmed,
        version_label=situation.practice_version_label,
        expected=_text(current.expected)
        or (_text(previous.expected) if previous is not None else None),
        actual_output=_text(current.output),
        evidence=evidence,
        suspected_step=suspected_step,
        observation_prompt=observation,
        hint=hint,
        missing_evidence=missing,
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
    )


def _truncate(value: str, limit: int = 120) -> str:
    compact = " ".join(value.split())
    if len(compact) <= limit:
        return compact
    return compact[:limit] + "…"


def render_practice_blockage(decision: PracticeBlockageDecision) -> list[str]:
    if not decision.active:
        return []
    if decision.domain in {
        PracticeDomain.MATH_DERIVATION,
        PracticeDomain.EXCEL_FORMULA,
    }:
        return render_subject_practice_blockage(decision)
    lines = ["实践卡点（文件分类；对照用户确认版本，不执行代码）："]
    if decision.confirmed_version:
        lines.append(
            f"确认版本：{decision.version_label} {decision.confirmed_version}"
        )
    if decision.expected:
        lines.append(f"预期结果：{decision.expected}")
    if decision.actual_output:
        lines.append(f"实际输出：{_truncate(decision.actual_output, 200)}")
    history = (
        "；".join(decision.hint_history)
        if decision.hint_history
        else "无已记录提示"
    )
    lines.append(f"提示历史：{history}；不据此宣称独立。")
    if decision.version_mismatch:
        lines.append(
            "版本核对：提交版本与用户确认版本不一致，不能作为当前版本证据；"
            "先请用户确认使用哪一版代码和输出。"
        )
    if decision.missing_evidence:
        lines.append(f"缺少证据：{'、'.join(decision.missing_evidence)}")
        if "实际输出" in decision.missing_evidence:
            lines.append(
                "缺少实际输出：不声称运行过代码，请先贴出这一版的实际输出（或报错）再判断。"
            )
        if "当前版本代码" in decision.missing_evidence:
            lines.append(
                "缺少当前版本代码：请先贴出用户确认版本的代码，不按猜测定位。"
            )
        lines.append("不先判断是路径还是条件问题。")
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
    if decision.revised_hypothesis:
        lines.append(f"修正假设：{decision.revised_hypothesis}")
    if decision.outcome is PracticeBlockageOutcome.CORRECTED:
        lines.append(
            "修正结果：这次输出已不再全部落入同一目录，与预期结果一致"
            "（只说明这一次分类现象已修正）。"
        )
        lines.append(
            "下一次独立尝试：用同一步的新文件清单或新扩展名先自己分类并贴出输出，"
            "暂不给提示。"
        )
        lines.append("不将局部修好记为整项掌握。")
    if decision.hint_only_requested:
        lines.append(
            "仅给提示：只给观察线索与定向提示，不贴整段修复代码或完整结果。"
        )
    if decision.full_fix and not decision.withhold_full_fix:
        lines.append(f"完整修复（当前明确要求）：{decision.full_fix}")
    if decision.withhold_full_fix and decision.outcome in {
        PracticeBlockageOutcome.BLOCKED,
        PracticeBlockageOutcome.HYPOTHESIS_REVISED,
    }:
        lines.append("不贴整段修复代码，由学习者按观察线索自己修改。")
    lines.append("未执行代码：本次没有运行代码，也不声称运行过代码。")
    lines.append("不写入正式学习记录、证据或排期；不新建学科状态。")
    return lines


__all__ = [
    "PRACTICE_BLOCKER_LABELS",
    "decide_practice_blockage",
    "render_practice_blockage",
]
