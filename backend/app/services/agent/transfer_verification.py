"""Separate finished work from independent capability and verify transfer (#1004).

Pure rules over existing practice submissions, formal Answer Attempts, hint
records and graded-help facts. It recaps what the learner did and what help
they received, keeps an independent attempt, a hint-corrected attempt and a
full demonstration apart with a basis or unknown, refuses to turn work
completion into mastery, and offers a new photo-archiving transfer task where
the learner chooses the method without exposing the original solution or answer.
It never calls a model, reads real files, executes code or writes a learning
fact, evidence or schedule.
"""

from __future__ import annotations

import re

from app.models.hint_state import HINT_STATE_NOT_RECORDED, HINT_STATE_SHOWN
from app.services.agent.learner_turn import search_active
from app.services.agent.practice_subject_common import (
    EXCEL_PROJECT,
    MATH_PROJECT,
    detect_practice_domain,
    subject_project_label,
)
from app.services.agent.teaching_decision_signals import ordered_attempts
from app.services.agent.teaching_decision_types import (
    HELP_LEVEL_LABELS,
    AttemptFact,
    HelpLevel,
    ImmediateIntent,
    LearnerControl,
    PracticeAttemptFact,
    PracticeBlockageDecision,
    PracticeBlockageOutcome,
    PracticeDomain,
    RecordEvidenceStatus,
    TeachingSituation,
    TransferRecordEntry,
    TransferRecordKind,
    TransferTask,
    TransferVerificationDecision,
)

_CLASSIFY_PROJECT = re.compile(
    r"(?:文件|目录|文件夹)[^。！？\n]{0,10}(?:整理|分类|归档)|"
    r"(?:整理|分类|归档)(?:工具|程序|项目|脚本)",
    re.I,
)
_COMPLETED = re.compile(
    r"(?:已经|刚|刚刚)?(?:做|写|搭|实现|完成|整理|分类|归档)"
    r"(?:好|完|了|成)(?:了)?|"
    r"(?:分类|整理|归档)(?:结果)?(?:好了|完成|完了)|"
    r"(?:已经|都)(?:分开|分好|分到不同目录)|"
    r"作品(?:已经)?完成|"
    r"(?:finished|completed|done)\b",
    re.I,
)
_TRANSFER_REQUEST = re.compile(
    r"换(?:个|一个)?场景|新场景|新情境|换(?:个|一个)?任务|新任务|"
    r"迁移验证|验证迁移|照片归档|换题|另一道|transfer",
    re.I,
)
_RECAP_REQUEST = re.compile(
    r"复盘|总结(?:一下)?(?:我)?|我做过什么|获得过什么帮助|回顾|"
    r"回读(?:一下)?帮助|帮助情况",
    re.I,
)
_FULL_DEMO_TEXT = re.compile(
    r"完整(?:演示|示范)|从头到尾(?:演示|示范)|full\s+demonstration",
    re.I,
)
_FULL_DEMO_SELF_REPORT = re.compile(
    r"(?:你|刚才|之前|刚刚)[^。！？\n]{0,8}(?:完整)?(?:演示|示范)(?:了|过)",
    re.I,
)
_METHOD_PATTERNS = (
    ("按文件类型", re.compile(r"按(?:文件)?类型|按扩展名", re.I)),
    ("按拍摄日期", re.compile(r"按(?:拍摄)?日期|按(?:拍摄)?时间", re.I)),
    ("按主题或事件", re.compile(r"按主题|按事件|按拍摄主题", re.I)),
)
_MATH_METHOD_PATTERNS = (
    ("移项后因式分解", re.compile(r"移项.*因式分解|因式分解", re.I)),
    ("配方法", re.compile(r"配方", re.I)),
    ("公式法", re.compile(r"公式法|求根公式", re.I)),
)
_EXCEL_METHOD_PATTERNS = (
    ("相对引用填充", re.compile(r"相对引用", re.I)),
    ("绝对引用锁定", re.compile(r"绝对引用|锁(?:定|住)", re.I)),
    ("先统一数值类型", re.compile(r"数据类型|数值类型|统一.*数值", re.I)),
)
TRANSFER_SCENARIO = "照片归档任务"
TRANSFER_METHODS: tuple[str, ...] = ("按文件类型", "按拍摄日期", "按主题或事件")
TRANSFER_PROMPT = (
    "换一个场景验证迁移：有一批照片文件需要归档（只操作只读模拟文件列表，"
    "不访问真实文件）。方法由你自己选：按文件类型、按拍摄日期，或按主题或事件。"
    "先写下你选择的方法与分类规则，再列出每张照片的去向；不提供原题答案或现成解法。"
)
MATH_TRANSFER_SCENARIO = "数学推导新情境"
MATH_TRANSFER_METHODS: tuple[str, ...] = ("移项后因式分解", "配方法", "公式法")
MATH_TRANSFER_PROMPT = (
    "换一个新情境验证迁移：解方程 x^2 = 5x（只使用文本推导，不打开外部软件）。"
    "先自己写出每一步等式和依据，并标出两边同除以变量时的适用条件；"
    "不提供原题答案或现成解法。"
)
EXCEL_TRANSFER_SCENARIO = "Excel 公式新情境"
EXCEL_TRANSFER_METHODS: tuple[str, ...] = (
    "相对引用填充",
    "绝对引用锁定",
    "先统一数值类型",
)
EXCEL_TRANSFER_PROMPT = (
    "换一个新情境验证迁移：匿名表有 A 名称、B 数量、C 单价、D 金额四列，"
    "需要把 D4 的金额公式向下填充到 D5（只操作匿名表文本，不打开电子表格软件）。"
    "先写出 D4 的公式并说明填充到 D5 后引用与数据类型怎么核对；"
    "不提供原题答案或现成解法。"
)
FORMAL_SOURCE = "正式作答记录"
OPEN_SOURCE = "开放练习记录"
NO_SOURCE = "无记录"
RECORD_LABELS = {
    TransferRecordKind.INDEPENDENT: "独立尝试",
    TransferRecordKind.HINT_CORRECTED: "提示后修正",
    TransferRecordKind.FULL_DEMONSTRATION: "完整示范",
}
_HINT_HELP_LEVELS = {
    HelpLevel.GUIDED_OBSERVATION,
    HelpLevel.DIRECTIONAL_HINT,
    HelpLevel.KEY_KNOWLEDGE,
}


def _text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def _project_from_text(text: str | None, *, active_only: bool) -> str | None:
    value = _text(text)
    if value is None:
        return None
    if active_only:
        scope = value
        if not search_active(_CLASSIFY_PROJECT, scope):
            return None
        match = _CLASSIFY_PROJECT.search(scope)
        return None if match is None else match.group(0).strip()
    match = _CLASSIFY_PROJECT.search(value)
    return None if match is None else match.group(0).strip()


def _subject_project(situation: TeachingSituation) -> str | None:
    domain = detect_practice_domain(situation.thread_task, active_only=False)
    if domain in {
        PracticeDomain.MATH_DERIVATION,
        PracticeDomain.EXCEL_FORMULA,
    }:
        return subject_project_label(domain)
    for text in situation.history_learner_messages:
        domain = detect_practice_domain(text, active_only=True)
        if domain in {
            PracticeDomain.MATH_DERIVATION,
            PracticeDomain.EXCEL_FORMULA,
        }:
            return subject_project_label(domain)
    domain = detect_practice_domain(situation.learner_message, active_only=True)
    if domain in {
        PracticeDomain.MATH_DERIVATION,
        PracticeDomain.EXCEL_FORMULA,
    }:
        return subject_project_label(domain)
    return None


def _detect_project(situation: TeachingSituation) -> str | None:
    subject = _subject_project(situation)
    if subject is not None:
        return subject
    project = _project_from_text(situation.thread_task, active_only=False)
    if project is not None:
        return project
    for text in situation.history_learner_messages:
        project = _project_from_text(text, active_only=True)
        if project is not None:
            return project
    return _project_from_text(situation.learner_message, active_only=True)


def _project_domain(project: str | None) -> PracticeDomain:
    if project == MATH_PROJECT:
        return PracticeDomain.MATH_DERIVATION
    if project == EXCEL_PROJECT:
        return PracticeDomain.EXCEL_FORMULA
    return PracticeDomain.FILE_CLASSIFICATION


def _practice_attempts(
    situation: TeachingSituation,
) -> tuple[PracticeAttemptFact, ...]:
    return tuple(
        attempt
        for attempt in situation.practice_attempts
        if any(
            _text(value) is not None
            for value in (
                attempt.version,
                attempt.code,
                attempt.expected,
                attempt.output,
            )
        )
    )


def _hint_labels(situation: TeachingSituation) -> tuple[str, ...]:
    labels: list[str] = []
    for label in situation.practice_hint_history:
        if label and label not in labels:
            labels.append(label)
    return tuple(labels)


def _attempt_hint_label(attempt: AttemptFact) -> str | None:
    parts: list[str] = []
    if attempt.hint_state == HINT_STATE_SHOWN:
        parts.append("提示已展示")
    if attempt.help_level:
        try:
            level = HelpLevel(attempt.help_level)
        except ValueError:
            level = None
        if level in _HINT_HELP_LEVELS:
            parts.append(f"分级帮助：{HELP_LEVEL_LABELS[level]}")
    return "；".join(parts) or None


def _is_full_demo_level(value: str | None) -> bool:
    if not value:
        return False
    if _FULL_DEMO_TEXT.search(value):
        return True
    try:
        return HelpLevel(value) is HelpLevel.FULL_DEMONSTRATION
    except ValueError:
        return False


def _work_completion(
    situation: TeachingSituation,
    blockage: PracticeBlockageDecision,
    open_attempts: tuple[PracticeAttemptFact, ...],
) -> tuple[bool, str | None]:
    if blockage.outcome is PracticeBlockageOutcome.CORRECTED:
        if blockage.domain is PracticeDomain.MATH_DERIVATION:
            return (
                True,
                "确认版本结果已修正（与预先核实结果一致）；"
                "只说明当前推导步骤已修正，不等于独立能力或掌握",
            )
        if blockage.domain is PracticeDomain.EXCEL_FORMULA:
            return (
                True,
                "确认版本样例输出已修正（与预先核实结果一致）；"
                "只说明当前公式步骤已修正，不等于独立能力或掌握",
            )
        return (
            True,
            "确认版本输出已修正（分类结果不再全部落入同一目录）；"
            "只说明这次作品步骤完成，不等于独立能力或掌握",
        )
    message = situation.learner_message or ""
    if search_active(_COMPLETED, message):
        if open_attempts or situation.thread_recorded_steps or situation.attempts:
            return (
                True,
                "记录显示已提交作品步骤（来自对话或线程记录，未核验独立能力）",
            )
        return True, "学习者自述作品完成（未核验独立能力）"
    return False, None


def _independent_entry(attempts: tuple[AttemptFact, ...]) -> TransferRecordEntry:
    ordered = list(reversed(ordered_attempts(attempts)))
    correct = [attempt for attempt in ordered if attempt.result == "correct"]
    if correct:
        latest = correct[-1]
        if latest.hint_state == HINT_STATE_NOT_RECORDED:
            return TransferRecordEntry(
                kind=TransferRecordKind.INDEPENDENT,
                label=RECORD_LABELS[TransferRecordKind.INDEPENDENT],
                status=RecordEvidenceStatus.EVIDENCE,
                source=FORMAL_SOURCE,
                basis=(
                    f"正式作答 {latest.attempt_id} 结果正确，"
                    "应用内提示记录显示作答前未展示提示"
                    "（仅应用内记录，不等同于完全独立）"
                ),
            )
        if latest.hint_state == HINT_STATE_SHOWN:
            return TransferRecordEntry(
                kind=TransferRecordKind.INDEPENDENT,
                label=RECORD_LABELS[TransferRecordKind.INDEPENDENT],
                status=RecordEvidenceStatus.UNKNOWN,
                source=FORMAL_SOURCE,
                basis=(
                    f"正式作答 {latest.attempt_id} 前有提示展示记录，"
                    "不记为独立尝试；独立尝试证据未知"
                ),
            )
        return TransferRecordEntry(
            kind=TransferRecordKind.INDEPENDENT,
            label=RECORD_LABELS[TransferRecordKind.INDEPENDENT],
            status=RecordEvidenceStatus.UNKNOWN,
            source=FORMAL_SOURCE,
            basis=(
                f"正式作答 {latest.attempt_id} 缺少提示可见性记录，"
                "是否独立未知"
            ),
        )
    return TransferRecordEntry(
        kind=TransferRecordKind.INDEPENDENT,
        label=RECORD_LABELS[TransferRecordKind.INDEPENDENT],
        status=RecordEvidenceStatus.UNKNOWN,
        source=NO_SOURCE,
        basis="没有正式作答记录，独立尝试未知",
    )


def _formal_hint_correction(
    attempts: tuple[AttemptFact, ...],
) -> tuple[TransferRecordEntry | None, bool]:
    ordered = list(reversed(ordered_attempts(attempts)))
    prior_hint: dict[str, tuple[str, str]] = {}
    seen_problem: set[str] = set()
    unverified = False
    for attempt in ordered:
        key = attempt.question_id or attempt.attempt_id
        if attempt.result == "correct":
            if key in prior_hint:
                prior_id, hint_label = prior_hint[key]
                return (
                    TransferRecordEntry(
                        kind=TransferRecordKind.HINT_CORRECTED,
                        label=RECORD_LABELS[TransferRecordKind.HINT_CORRECTED],
                        status=RecordEvidenceStatus.EVIDENCE,
                        source=FORMAL_SOURCE,
                        basis=(
                            f"正式作答 {prior_id} 有提示记录（{hint_label}），"
                            f"随后 {attempt.attempt_id} 修正为正确"
                        ),
                    ),
                    False,
                )
            if key in seen_problem:
                unverified = True
        elif attempt.result in {"wrong", "partial"}:
            seen_problem.add(key)
        hint_label = _attempt_hint_label(attempt)
        if hint_label:
            prior_hint[key] = (attempt.attempt_id, hint_label)
    return None, unverified


def _hint_corrected_entry(
    blockage: PracticeBlockageDecision,
    attempts: tuple[AttemptFact, ...],
    open_attempts: tuple[PracticeAttemptFact, ...],
    hints: tuple[str, ...],
) -> TransferRecordEntry:
    formal_entry, formal_unverified = _formal_hint_correction(attempts)
    if formal_entry is not None:
        return formal_entry
    non_demo_hints = [label for label in hints if not _FULL_DEMO_TEXT.search(label)]
    if blockage.outcome is PracticeBlockageOutcome.CORRECTED:
        if non_demo_hints:
            return TransferRecordEntry(
                kind=TransferRecordKind.HINT_CORRECTED,
                label=RECORD_LABELS[TransferRecordKind.HINT_CORRECTED],
                status=RecordEvidenceStatus.EVIDENCE,
                source=OPEN_SOURCE,
                basis=(
                    f"开放练习记录：此前有提示记录（{non_demo_hints[0]}），"
                    "后续确认版本输出已修正"
                ),
            )
        basis = (
            "开放练习有修正前后记录，但缺少提示记录，是否提示后修正未知"
            if open_attempts
            else "缺少提示记录，是否提示后修正未知"
        )
        return TransferRecordEntry(
            kind=TransferRecordKind.HINT_CORRECTED,
            label=RECORD_LABELS[TransferRecordKind.HINT_CORRECTED],
            status=RecordEvidenceStatus.UNKNOWN,
            source=OPEN_SOURCE if open_attempts else NO_SOURCE,
            basis=basis,
        )
    if formal_unverified:
        return TransferRecordEntry(
            kind=TransferRecordKind.HINT_CORRECTED,
            label=RECORD_LABELS[TransferRecordKind.HINT_CORRECTED],
            status=RecordEvidenceStatus.UNKNOWN,
            source=FORMAL_SOURCE,
            basis="存在前后修正记录，但缺少提示可见性记录，是否提示后修正未知",
        )
    if non_demo_hints and open_attempts:
        return TransferRecordEntry(
            kind=TransferRecordKind.HINT_CORRECTED,
            label=RECORD_LABELS[TransferRecordKind.HINT_CORRECTED],
            status=RecordEvidenceStatus.UNKNOWN,
            source=OPEN_SOURCE,
            basis="有提示记录但还没有修正后的确认输出，是否提示后修正未知",
        )
    return TransferRecordEntry(
        kind=TransferRecordKind.HINT_CORRECTED,
        label=RECORD_LABELS[TransferRecordKind.HINT_CORRECTED],
        status=RecordEvidenceStatus.UNKNOWN,
        source=NO_SOURCE,
        basis="尚无提示后修正记录，是否发生提示后修正未知",
    )


def _full_demonstration_entry(
    situation: TeachingSituation,
    attempts: tuple[AttemptFact, ...],
    hints: tuple[str, ...],
) -> TransferRecordEntry:
    ordered = list(reversed(ordered_attempts(attempts)))
    full_formal = [
        attempt for attempt in ordered if _is_full_demo_level(attempt.help_level)
    ]
    if full_formal:
        latest = full_formal[-1]
        return TransferRecordEntry(
            kind=TransferRecordKind.FULL_DEMONSTRATION,
            label=RECORD_LABELS[TransferRecordKind.FULL_DEMONSTRATION],
            status=RecordEvidenceStatus.EVIDENCE,
            source=FORMAL_SOURCE,
            basis=(
                f"正式帮助记录显示作答 {latest.attempt_id} 使用了完整演示"
                "（提供记录；查看情况未知）"
            ),
        )
    demo_labels = [label for label in hints if _FULL_DEMO_TEXT.search(label)]
    if demo_labels:
        return TransferRecordEntry(
            kind=TransferRecordKind.FULL_DEMONSTRATION,
            label=RECORD_LABELS[TransferRecordKind.FULL_DEMONSTRATION],
            status=RecordEvidenceStatus.EVIDENCE,
            source=OPEN_SOURCE,
            basis=(
                f"开放练习提示历史记录：{demo_labels[0]}"
                "（仅说明提供过完整示范，不等同于独立完成）"
            ),
        )
    if search_active(_FULL_DEMO_SELF_REPORT, situation.learner_message or ""):
        return TransferRecordEntry(
            kind=TransferRecordKind.FULL_DEMONSTRATION,
            label=RECORD_LABELS[TransferRecordKind.FULL_DEMONSTRATION],
            status=RecordEvidenceStatus.UNKNOWN,
            source=NO_SOURCE,
            basis=(
                "只有学习者自述获得完整示范，缺少提供或查看记录，"
                "是否获得完整示范未知"
            ),
        )
    return TransferRecordEntry(
        kind=TransferRecordKind.FULL_DEMONSTRATION,
        label=RECORD_LABELS[TransferRecordKind.FULL_DEMONSTRATION],
        status=RecordEvidenceStatus.UNKNOWN,
        source=NO_SOURCE,
        basis="没有完整示范的提供或查看记录，是否获得完整示范未知",
    )


def _chosen_method(
    message: str, domain: PracticeDomain = PracticeDomain.FILE_CLASSIFICATION
) -> str | None:
    if domain is PracticeDomain.MATH_DERIVATION:
        patterns = _MATH_METHOD_PATTERNS
    elif domain is PracticeDomain.EXCEL_FORMULA:
        patterns = _EXCEL_METHOD_PATTERNS
    else:
        patterns = _METHOD_PATTERNS
    for label, pattern in patterns:
        if search_active(pattern, message or ""):
            return label
    return None


def _build_transfer_task(
    message: str, domain: PracticeDomain = PracticeDomain.FILE_CLASSIFICATION
) -> TransferTask:
    if domain is PracticeDomain.MATH_DERIVATION:
        scenario = MATH_TRANSFER_SCENARIO
        prompt = MATH_TRANSFER_PROMPT
        methods = MATH_TRANSFER_METHODS
    elif domain is PracticeDomain.EXCEL_FORMULA:
        scenario = EXCEL_TRANSFER_SCENARIO
        prompt = EXCEL_TRANSFER_PROMPT
        methods = EXCEL_TRANSFER_METHODS
    else:
        scenario = TRANSFER_SCENARIO
        prompt = TRANSFER_PROMPT
        methods = TRANSFER_METHODS
    return TransferTask(
        scenario=scenario,
        task=prompt,
        methods=methods,
        learner_chooses_method=True,
        chosen_method=_chosen_method(message, domain),
        solution_exposed=False,
        original_answer_exposed=False,
    )


def _inactive(project: str | None = None) -> TransferVerificationDecision:
    return TransferVerificationDecision(
        active=False,
        project=project,
        work_completed=False,
        work_completion_basis=None,
        records=(),
        formal_record_count=0,
        open_record_count=0,
        transfer_task=None,
        mastery_claimed=False,
        independence_claimed=False,
        schedule_advanced=False,
    )


def decide_transfer_verification(
    situation: TeachingSituation,
    control: LearnerControl,
    blockage: PracticeBlockageDecision,
) -> TransferVerificationDecision:
    """Recap the finished work and offer a method-choice transfer task."""

    project = _detect_project(situation)
    if project is None:
        return _inactive()
    domain = _project_domain(project)
    if control.intent in {ImmediateIntent.PAUSE_OR_STOP, ImmediateIntent.DECLINE}:
        return _inactive(project)
    message = situation.learner_message or ""
    open_attempts = _practice_attempts(situation)
    work_completed, completion_basis = _work_completion(
        situation, blockage, open_attempts
    )
    recap_requested = search_active(_RECAP_REQUEST, message)
    transfer_requested = search_active(_TRANSFER_REQUEST, message)
    if not (
        work_completed
        or recap_requested
        or transfer_requested
        or blockage.outcome is PracticeBlockageOutcome.CORRECTED
    ):
        return _inactive(project)
    hints = _hint_labels(situation)
    records = (
        _independent_entry(situation.attempts),
        _hint_corrected_entry(
            blockage, situation.attempts, open_attempts, hints
        ),
        _full_demonstration_entry(situation, situation.attempts, hints),
    )
    return TransferVerificationDecision(
        active=True,
        project=project,
        work_completed=work_completed,
        work_completion_basis=completion_basis,
        records=records,
        formal_record_count=len(situation.attempts),
        open_record_count=len(open_attempts),
        transfer_task=_build_transfer_task(message, domain),
        mastery_claimed=False,
        independence_claimed=False,
        schedule_advanced=False,
    )


def render_transfer_verification(
    decision: TransferVerificationDecision,
) -> list[str]:
    """Render the read-only recap and transfer task into the decision block."""

    if not decision.active:
        return []
    lines = ["复盘与迁移（只读；作品完成不等于独立能力或掌握）："]
    lines.append(
        f"记录分列：正式作答 {decision.formal_record_count} 条、"
        f"开放练习 {decision.open_record_count} 条；分别回查，不混算，不推进排期。"
    )
    if decision.work_completion_basis:
        status = "作品步骤完成" if decision.work_completed else "作品完成状态未确认"
        lines.append(f"{status}：{decision.work_completion_basis}")
    for entry in decision.records:
        state = (
            "有依据"
            if entry.status is RecordEvidenceStatus.EVIDENCE
            else "未知"
        )
        lines.append(
            f"复盘记录｜{entry.label}：{state}"
            f"（来源：{entry.source}；依据：{entry.basis}）"
        )
    lines.append(
        "不能从项目/作品完成宣称掌握或独立能力；"
        "以上只读复盘，不写正式证据、不改排期。"
    )
    task = decision.transfer_task
    if task is not None:
        lines.append(f"换场景迁移：{task.scenario}")
        lines.append(f"新任务：{task.task}")
        lines.append(
            f"方法选择：{'、'.join(task.methods)}；由学习者自己选择，不替选。"
        )
        if task.chosen_method:
            lines.append(
                f"学习者已选方法：{task.chosen_method}；"
                "请自己写规则与核对，不提供答案。"
            )
        lines.append(
            "新任务不暴露解法或原题答案；"
            "不泄露原题修复步骤、推导代码或答案映射。"
        )
    return lines


__all__ = [
    "EXCEL_TRANSFER_METHODS",
    "EXCEL_TRANSFER_PROMPT",
    "EXCEL_TRANSFER_SCENARIO",
    "FORMAL_SOURCE",
    "MATH_TRANSFER_METHODS",
    "MATH_TRANSFER_PROMPT",
    "MATH_TRANSFER_SCENARIO",
    "NO_SOURCE",
    "OPEN_SOURCE",
    "RECORD_LABELS",
    "TRANSFER_METHODS",
    "TRANSFER_PROMPT",
    "TRANSFER_SCENARIO",
    "decide_transfer_verification",
    "render_transfer_verification",
]
