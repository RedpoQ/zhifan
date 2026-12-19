"""Keep a learner's own plan and verification choice for a table task (#1008).

Pure rules over the current utterance, existing thread records, conversation
history and structured comparable-task help records. The learner proposes one
step and its completion criteria first, chooses how to verify it, reviews and
decides the next step. Support is offered only after the learner is stuck, and
direct demonstration, refusal to review and a mid-way change of mind stay
available. The decision never creates a goal, plan task or Agent Todo, never
writes formal evidence or a schedule, and never claims learning gain from fewer
interactions or a single outcome.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from app.services.agent.learner_turn import search_active
from app.services.agent.teaching_decision_types import (
    ComparableHelpRecordFact,
    HelpRecordComparison,
    HelpRecordComparisonEntry,
    HelpRecordStatus,
    ImmediateIntent,
    LearnerControl,
    LearnerPlanDecision,
    LearnerPlanPhase,
    PracticeBlockageDecision,
    PracticeBlockageOutcome,
    TeachingSituation,
)

SCENARIO = "表格整理"
MIGRATED_FROM = "文件分类"

_TABLE_TASK = re.compile(
    r"(?:表格|数据表|电子表格|表单|table)[^。！？\n]{0,14}"
    r"(?:整理|分类|归档|清洗|规范|合并|去重)|"
    r"(?:整理|分类|归档|清洗|规范|合并|去重)[^。！？\n]{0,10}"
    r"(?:表格|数据表|电子表格|表单|table)|"
    r"表格整理|整理表格|数据表整理|整理数据表|"
    r"tidy(?:ing)?\s+(?:a\s+|the\s+)?table",
    re.I,
)
_FILE_CLASSIFY = re.compile(
    r"(?:文件|目录|文件夹)[^。！？\n]{0,12}(?:整理|分类|归档)|"
    r"文件(?:分类|整理|归档)|"
    r"按扩展名分到",
    re.I,
)
_MARKER_LINE = re.compile(r"^【\s*([^】]+?)\s*】\s*[:：]?\s*(.*)$")
_PLAN_MARKERS = {
    "我的一步": "step",
    "我的一步是": "step",
    "我的下一步": "next_step",
    "完成标准": "criteria",
    "我的完成标准": "criteria",
    "检验方法": "verification",
    "验证方法": "verification",
    "我的检验方法": "verification",
    "下一步": "next_step",
}
_HELP_MARKER = "帮助记录"
_HELP_KEYS = {
    "任务": "task",
    "同类": "same_kind",
    "可比": "same_kind",
    "帮助": "help_level",
    "帮助级别": "help_level",
    "结果": "outcome",
    "交互": "interactions",
    "交互次数": "interactions",
}
_QUOTED = re.compile(r'"[^"\n]*"|“[^”\n]*”|「[^」\n]*」|『[^』\n]*』')
_STEP_PATTERNS = (
    re.compile(
        r"(?<!下一步)(?<!接下来)(?:我的计划是|我的一步是|我的一步|"
        r"第一步|我打算|我准备|我先|让我先)\s*[:：]?\s*([^。！？\n]{1,90})"
    ),
    re.compile(r"(?<!下一步)(?<!接下来)(?:先由我|我自己先|我先来)\s*([^。！？\n]{1,90})"),
)
_REDIRECT_STEP = re.compile(
    r"(?:改成|改为|换成|改做|改为先|重新选(?:一步|方法)?)\s*[:：]?\s*"
    r"([^。！？\n，,]{1,80})"
)
_CRITERIA_PATTERNS = (
    re.compile(
        r"(?:完成标准|做完的标准|判断完成的标准)(?:是|为|[:：])?\s*"
        r"([^。！？\n]{1,100})"
    ),
    re.compile(
        r"(?:做到|只要|如果)\s*([^。！？\n]{1,90}?)\s*(?:就|便)"
        r"(?:算|说明|表示|认为)[^。！？\n]{0,12}(?:完成|做完|好了|通过|对)"
    ),
)
_VERIFICATION_PATTERNS = (
    re.compile(
        r"(?:检验方法|验证方法|检查方法|核对方法)(?:是|为|[:：])?\s*"
        r"([^。！？\n]{1,100})"
    ),
    re.compile(
        r"(?:我(?:自己)?|由我(?:自己)?)(?:来)?(?:核对|检查|检验|验证)\s*"
        r"([^。！？\n]{1,90})"
    ),
    re.compile(
        r"(?:用|按)\s*([^。！？\n]{1,70}?)\s*来(?:核对|检查|检验|验证)"
    ),
)
_NEXT_STEP_PATTERNS = (
    re.compile(
        r"(?:下一步|接下来)(?:我)?(?:想|打算|准备|要|会)?\s*[:：]?\s*"
        r"([^。！？\n]{1,100})"
    ),
)
_STUCK = re.compile(
    r"卡住|卡在|卡壳|不知道(?:下一步|现在)?(?:该)?(?:怎么|做什么|怎么办|如何)|"
    r"没思路|无从下手|不会(?:做|弄|整理)|帮帮我|该怎么办|不知道下一步|"
    r"stuck|don't know (?:what|how)",
    re.I,
)
_REVIEW_REQUEST = re.compile(
    r"复盘|回顾|总结一下|检查(?:一下)?(?:我|这步)|检验(?:一下)?结果|"
    r"看看(?:我)?(?:做得|这步)怎么样|review",
    re.I,
)
_REVIEW_REFUSAL = re.compile(
    r"(?:不用|不要|别|不想|不愿意|拒绝|跳过|先不|不)(?:让我|再)?"
    r"(?:复盘|回顾|总结)|跳过复盘",
    re.I,
)
_DIRECT_DEMONSTRATION = re.compile(
    r"直接(?:示范|演示|给我看|来一遍|告诉我(?:这)?一步(?:怎么做)?|"
    r"告诉我怎么做|给我(?:答案|代码|步骤))|"
    r"(?:示范|演示)(?:一下|一遍|给我看|给我)|"
    r"(?:你|教练)(?:先)?(?:来)?(?:示范|演示)|"
    r"给我(?:做|看)一遍|先演示|别让我自己想了",
    re.I,
)
_REDIRECT_RAW = re.compile(
    r"改成|改为|换成|换个(?:方法|一步|做法|思路|计划|方式)|换一种|"
    r"改主意|算了|其实|不按刚才|刚才那个不算|重新选(?:一步|方法)|改为先|改做",
    re.I,
)
_TRAILING_PARTICLE = re.compile(r"(?:来)?(?:检验|验证|核对|检查|一下|吧|呢|吗)$")
_LEADING_PARTICLE = re.compile(r"^[的是为：:，,。！？\s]+")
_QUESTION_LIKE = re.compile(
    r"^(?:做什么|怎么办|该做什么|该怎么做|怎么走|如何做|怎么做|做什么呢)$"
)
_HELP_INSUFFICIENT = (
    "资料不足：缺少可比任务的帮助记录，保留未知；"
    "不比较帮助变化，也不下学习效果结论。"
)
_HELP_LIMITATION = (
    "只并列可比任务的帮助记录；不因交互次数更少或单次表现断言学习效果提升，"
    "真实学习成效仍缺独立证据。"
)


def _text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def _clean(value: str) -> str | None:
    text = _LEADING_PARTICLE.sub("", value.strip())
    text = _TRAILING_PARTICLE.sub("", text).strip(" ，,。；;：:")
    if not text:
        return None
    if _QUESTION_LIKE.match(text):
        return None
    return text[:120]


def _scan_blocks(text: str) -> list[tuple[str, list[str]]]:
    blocks: list[tuple[str, list[str]]] = []
    current: tuple[str, list[str]] | None = None
    for raw in (text or "").splitlines():
        stripped = raw.strip()
        if not stripped:
            continue
        match = _MARKER_LINE.match(stripped)
        if match is not None:
            marker = match.group(1).strip()
            remainder = match.group(2).strip()
            current = (marker, [remainder] if remainder else [])
            blocks.append(current)
            continue
        if current is not None:
            current[1].append(stripped)
    return blocks


def _plan_markers(text: str) -> dict[str, str]:
    found: dict[str, str] = {}
    for marker, lines in _scan_blocks(text):
        field = _PLAN_MARKERS.get(marker)
        if field is None:
            continue
        value = _text(" ".join(lines))
        if value is not None:
            found[field] = value[:120]
    return found


def _parse_bool(value: str | None) -> bool | None:
    text = _text(value)
    if text is None:
        return None
    lowered = text.lower()
    if lowered in {"是", "true", "yes", "同类", "可比"}:
        return True
    if lowered in {"否", "false", "no", "不同", "不可比"}:
        return False
    return None

def _parse_int(value: str | None) -> int | None:
    text = _text(value)
    if text is None:
        return None
    match = re.search(r"\d+", text)
    if match is None:
        return None
    number = int(match.group(0))
    return number if number >= 0 else None


def _help_records(text: str) -> list[ComparableHelpRecordFact]:
    records: list[ComparableHelpRecordFact] = []
    for marker, lines in _scan_blocks(text):
        if marker != _HELP_MARKER:
            continue
        raw: dict[str, str] = {}
        for line in lines:
            if not line:
                continue
            parts = re.split(r"[:：]", line, maxsplit=1)
            if len(parts) != 2:
                continue
            key = _HELP_KEYS.get(parts[0].strip())
            if key is not None:
                raw[key] = parts[1].strip()
        records.append(
            ComparableHelpRecordFact(
                task=_text(raw.get("task")) or "未标注任务",
                same_kind=_parse_bool(raw.get("same_kind")),
                help_level=_text(raw.get("help_level")),
                outcome=_text(raw.get("outcome")),
                interactions=_parse_int(raw.get("interactions")),
            )
        )
    return records


def _first_match(
    patterns: Sequence[re.Pattern[str]], message: str
) -> str | None:
    for pattern in patterns:
        match = pattern.search(message or "")
        if match is not None:
            cleaned = _clean(match.group(1))
            if cleaned is not None:
                return cleaned
    return None


def _clean_step(value: str | None) -> str | None:
    if value is None or re.match(r"^(?:好了|好[，,]|开始)", value):
        return None
    text = re.sub(r"^(?:先)?(?:做|完成|来)?(?:这)?一?步(?:是)?[:：]?\s*", "", value)
    return _clean(text)


def _natural_fields(message: str) -> dict[str, str]:
    found: dict[str, str] = {}
    value = _first_match(_STEP_PATTERNS, message)
    if value is None:
        match = _REDIRECT_STEP.search(_QUOTED.sub(" ", message or ""))
        if match is not None:
            value = _clean(match.group(1))
    cleaned_step = _clean_step(value)
    if cleaned_step is not None:
        found["step"] = cleaned_step
    value = _first_match(_CRITERIA_PATTERNS, message)
    if value is not None:
        found["criteria"] = value
    value = _first_match(_VERIFICATION_PATTERNS, message)
    if value is not None:
        found["verification"] = value
    value = _first_match(_NEXT_STEP_PATTERNS, message)
    if value is not None:
        found["next_step"] = value
    return found


def _message_fields(message: str) -> dict[str, str]:
    fields = _plan_markers(message)
    for key, value in _natural_fields(message).items():
        fields.setdefault(key, value)
    return fields


def _table_context(situation: TeachingSituation) -> tuple[bool, str | None, str | None]:
    sources: list[str] = []
    if situation.thread_task:
        sources.append(situation.thread_task)
    sources.extend(situation.history_learner_messages)
    sources.extend(situation.thread_recorded_steps)
    if situation.learner_message:
        sources.append(situation.learner_message)
    table: str | None = None
    migrated: str | None = None
    for text in sources:
        if table is None:
            match = _TABLE_TASK.search(text)
            if match is not None:
                table = match.group(0).strip()[:120]
        if migrated is None and _FILE_CLASSIFY.search(text):
            migrated = MIGRATED_FROM
    return table is not None, table, migrated


def _older_step(
    texts: Sequence[str], current_step: str | None
) -> str | None:
    fallback: str | None = None
    for text in texts:
        fields = _message_fields(text)
        step = fields.get("step")
        if step is None:
            continue
        if fallback is None:
            fallback = step
        if step != current_step:
            return step
    return fallback


def _combine_fields(
    situation: TeachingSituation,
) -> tuple[dict[str, str], list[str], dict[str, str]]:
    ordered_records: list[str] = list(situation.thread_recorded_steps)
    history = list(situation.history_learner_messages)
    ordered_records.extend(reversed(history))
    inherited: dict[str, str] = {}
    for text in ordered_records:
        for key, value in _plan_markers(text).items():
            inherited.setdefault(key, value)
    for text in reversed(history):
        for key, value in _natural_fields(text).items():
            inherited.setdefault(key, value)
    current = _message_fields(situation.learner_message or "")
    fields = dict(inherited)
    fields.update(current)
    older_sources = [*situation.thread_recorded_steps, *reversed(history)]
    return fields, older_sources, current


def comparable_help_records_from_sources(
    *,
    history_learner_messages: Sequence[str],
    thread_recorded_steps: Sequence[str],
    learner_message: str,
) -> tuple[ComparableHelpRecordFact, ...]:
    seen: set[tuple[object, ...]] = set()
    records: list[ComparableHelpRecordFact] = []
    sources = [
        *history_learner_messages,
        *thread_recorded_steps,
        learner_message,
    ]
    for text in sources:
        for record in _help_records(text):
            key = (
                record.task,
                record.same_kind,
                record.help_level,
                record.outcome,
                record.interactions,
            )
            if key in seen:
                continue
            seen.add(key)
            records.append(record)
    return tuple(records)


def _compare_help_records(
    facts: Sequence[ComparableHelpRecordFact],
) -> HelpRecordComparison:
    entries: list[HelpRecordComparisonEntry] = []
    excluded: list[str] = []
    unknown: list[str] = []
    comparable = 0
    for fact in facts:
        task = _text(fact.task) or "未标注任务"
        if fact.same_kind is False:
            excluded.append(task)
            continue
        if fact.same_kind is None:
            if "任务可比性" not in unknown:
                unknown.append("任务可比性")
            entries.append(
                HelpRecordComparisonEntry(
                    task=task,
                    help_level=_text(fact.help_level),
                    outcome=_text(fact.outcome),
                    interactions=fact.interactions,
                    status=HelpRecordStatus.UNKNOWN,
                    basis="任务可比性未知，保留未知，不与其他任务比较。",
                )
            )
            continue
        help_level = _text(fact.help_level)
        outcome = _text(fact.outcome)
        missing: list[str] = []
        if help_level is None:
            missing.append("帮助级别")
        if outcome is None:
            missing.append("结果")
        if fact.interactions is None and "交互次数" not in unknown:
            unknown.append("交互次数")
        for label in missing:
            if label not in unknown:
                unknown.append(label)
        if missing:
            entries.append(
                HelpRecordComparisonEntry(
                    task=task,
                    help_level=help_level,
                    outcome=outcome,
                    interactions=fact.interactions,
                    status=HelpRecordStatus.UNKNOWN,
                    basis=f"缺少{'、'.join(missing)}记录，保留未知。",
                )
            )
            continue
        comparable += 1
        count_text = (
            str(fact.interactions) if fact.interactions is not None else "未知"
        )
        entry_basis = (
            f"学习者记录：帮助={help_level}，结果={outcome}，"
            f"交互次数={count_text}。"
        )
        entries.append(
            HelpRecordComparisonEntry(
                task=task,
                help_level=help_level,
                outcome=outcome,
                interactions=fact.interactions,
                status=HelpRecordStatus.EVIDENCE,
                basis=entry_basis,
            )
        )
    insufficient = comparable < 2
    limitation = _HELP_INSUFFICIENT if insufficient else _HELP_LIMITATION
    if not insufficient and "交互次数" in unknown:
        limitation = (
            _HELP_LIMITATION
            + "部分任务缺少交互次数记录，交互次数保留未知。"
        )
    return HelpRecordComparison(
        reviewed=True,
        comparable_task_count=comparable,
        entries=tuple(entries),
        excluded_tasks=tuple(excluded),
        unknown_fields=tuple(unknown),
        insufficient_data=insufficient,
        limitation=limitation,
        interaction_reduced_claimed_gain=False,
        learning_gain_claimed=False,
        formal_evidence_claimed=False,
    )


def _empty_comparison() -> HelpRecordComparison:
    return HelpRecordComparison(
        reviewed=False,
        comparable_task_count=0,
        entries=(),
        excluded_tasks=(),
        unknown_fields=(),
        insufficient_data=True,
        limitation=None,
        interaction_reduced_claimed_gain=False,
        learning_gain_claimed=False,
        formal_evidence_claimed=False,
    )

def _inactive() -> LearnerPlanDecision:
    return LearnerPlanDecision(
        active=False,
        scenario=None,
        migrated_from=None,
        current_task=None,
        phase=LearnerPlanPhase.INACTIVE,
        learner_step=None,
        learner_completion_criteria=None,
        learner_verification_method=None,
        learner_next_step=None,
        step_from_learner=False,
        criteria_from_learner=False,
        verification_from_learner=False,
        next_step_from_learner=False,
        previous_step=None,
        redirected=False,
        review_refused=False,
        review_requested=False,
        demonstration_requested=False,
        demonstration_allowed=False,
        stuck=False,
        support_offered=(),
        support_requires_stuck=True,
        agent_todo_used=False,
        creates_agent_todo=False,
        creates_goal=False,
        creates_plan_task=False,
        formal_goal_relationship="not_applicable",
        formal_goals=(),
        reuses_current_task=False,
        help_comparison=_empty_comparison(),
        mastery_claimed=False,
        independence_claimed=False,
        writes_formal_evidence=False,
        advances_schedule=False,
    )

def _support_lines(
    blockage: PracticeBlockageDecision | None,
    criteria: str | None,
) -> tuple[str, ...]:
    lines: list[str] = []
    if blockage is not None and blockage.active:
        if blockage.observation_prompt:
            lines.append(blockage.observation_prompt)
        if blockage.hint:
            lines.append(blockage.hint)
    if not lines:
        if criteria:
            lines.append(
                "先观察当前表格的一个具体现象（例如第一行的列名或一列取值），"
                f"对照你自己的完成标准「{criteria}」；只指出最小下一步，"
                "不替学习者制定整步计划。"
            )
        else:
            lines.append(
                "先观察当前表格的一个具体现象（例如第一行的列名或一列取值），"
                "并先由学习者说出这一步的完成标准；不替学习者制定计划。"
            )
    return tuple(lines[:2])

def decide_learner_plan(
    situation: TeachingSituation,
    control: LearnerControl,
    blockage: PracticeBlockageDecision | None = None,
) -> LearnerPlanDecision:
    """Read the learner's own table-tidying plan, verification and review."""

    if control.intent in {ImmediateIntent.PAUSE_OR_STOP, ImmediateIntent.DECLINE}:
        return _inactive()
    active, table_task, migrated = _table_context(situation)
    if not active:
        return _inactive()
    message = situation.learner_message or ""
    fields, older_sources, current = _combine_fields(situation)
    redirected = bool(_REDIRECT_RAW.search(_QUOTED.sub(" ", message)))
    step = _text(fields.get("step"))
    criteria = _text(fields.get("criteria"))
    verification = _text(fields.get("verification"))
    next_step = _text(fields.get("next_step"))
    previous_step: str | None = None
    if redirected:
        previous_step = _older_step(older_sources, step)
        if step is not None and "step" in current:
            if previous_step == step:
                previous_step = None
            criteria = _text(current.get("criteria"))
            verification = _text(current.get("verification"))
    stuck = bool(
        search_active(_STUCK, message)
        or (
            blockage is not None
            and blockage.active
            and blockage.outcome
            in {
                PracticeBlockageOutcome.BLOCKED,
                PracticeBlockageOutcome.HYPOTHESIS_REVISED,
                PracticeBlockageOutcome.INSUFFICIENT_EVIDENCE,
            }
        )
    )
    review_requested = search_active(_REVIEW_REQUEST, message)
    review_refused = bool(search_active(_REVIEW_REFUSAL, message))
    demonstration_requested = bool(
        search_active(_DIRECT_DEMONSTRATION, message)
        or control.intent is ImmediateIntent.DIRECT_ANSWER
        or control.answer_first
    )
    if demonstration_requested:
        phase = LearnerPlanPhase.DEMONSTRATION
    elif stuck:
        phase = LearnerPlanPhase.STUCK
    elif review_requested and not review_refused:
        phase = LearnerPlanPhase.REVIEW
    elif step is None:
        phase = LearnerPlanPhase.AWAITING_STEP
    elif criteria is None:
        phase = LearnerPlanPhase.AWAITING_CRITERIA
    elif verification is None:
        phase = LearnerPlanPhase.AWAITING_VERIFICATION
    else:
        phase = LearnerPlanPhase.READY
    support = (
        _support_lines(blockage, criteria)
        if stuck and not demonstration_requested
        else ()
    )
    goals = tuple(goal.name for goal in situation.goals if _text(goal.name))
    current_task = situation.thread_task or table_task
    return LearnerPlanDecision(
        active=True,
        scenario=SCENARIO,
        migrated_from=migrated,
        current_task=_text(current_task) or table_task,
        phase=phase,
        learner_step=step,
        learner_completion_criteria=criteria,
        learner_verification_method=verification,
        learner_next_step=next_step,
        step_from_learner=step is not None,
        criteria_from_learner=criteria is not None,
        verification_from_learner=verification is not None,
        next_step_from_learner=next_step is not None,
        previous_step=previous_step if redirected else None,
        redirected=redirected,
        review_refused=review_refused,
        review_requested=review_requested,
        demonstration_requested=demonstration_requested,
        demonstration_allowed=demonstration_requested,
        stuck=stuck,
        support_offered=support,
        support_requires_stuck=True,
        agent_todo_used=False,
        creates_agent_todo=False,
        creates_goal=False,
        creates_plan_task=False,
        formal_goal_relationship="unconfirmed" if goals else "no_goal",
        formal_goals=goals,
        reuses_current_task=bool(situation.thread_task),
        help_comparison=_compare_help_records(situation.comparable_help_records),
        mastery_claimed=False,
        independence_claimed=False,
        writes_formal_evidence=False,
        advances_schedule=False,
    )

def _render_comparison(comparison: HelpRecordComparison) -> list[str]:
    if not comparison.reviewed:
        return []
    lines = ["可比任务帮助记录比较（只列学习者记录，不写正式证据）："]
    if comparison.comparable_task_count == 0:
        lines.append("可比任务记录：0 条；资料不足，保留未知，不比较帮助变化。")
    for entry in comparison.entries:
        state = (
            "有依据" if entry.status is HelpRecordStatus.EVIDENCE else "未知"
        )
        interactions = (
            str(entry.interactions)
            if entry.interactions is not None
            else "未知"
        )
        lines.append(
            f"帮助记录｜{entry.task}：{state}"
            f"（帮助级别：{entry.help_level or '未知'}；"
            f"结果：{entry.outcome or '未知'}；交互次数：{interactions}；"
            f"依据：{entry.basis}）"
        )
    if comparison.excluded_tasks:
        lines.append(
            f"不可比任务：{'、'.join(comparison.excluded_tasks)}（不参与比较）。"
        )
    if comparison.unknown_fields:
        lines.append(f"未知字段：{'、'.join(comparison.unknown_fields)}（保留未知）。")
    if comparison.limitation:
        lines.append(f"比较限制：{comparison.limitation}")
    lines.append(
        "不以交互次数减少或单次表现断言学习效果提升；不据帮助记录宣称掌握。"
    )
    return lines

def render_learner_plan(decision: LearnerPlanDecision) -> list[str]:
    if not decision.active:
        return []
    header = "学习者自订计划（表格整理；只复用当轮与已有线程记录/决策事实）"
    if decision.migrated_from:
        header += f"，从{decision.migrated_from}迁移"
    lines = [header + "："]
    lines.append(
        "区分：这里只记录学习者自己提出的一步与完成标准；"
        "不创建 #152 Agent Todo，不写入正式 Goal、plan_tasks 或持久化计划。"
    )
    if decision.current_task:
        lines.append(f"当前任务（复用）：{decision.current_task}")
    if decision.formal_goals:
        lines.append(
            f"已保存正式目标：{'、'.join(decision.formal_goals)}；"
            "与学习者这一步的关联未确认，不假定二者互相服务；"
            "不把学习者计划写成 Goal 或 Agent Todo。"
        )
    else:
        lines.append("正式目标：无；不把学习者计划写成 Goal 或 Agent Todo。")
    if decision.learner_step:
        lines.append(
            f"学习者自己提出的一步：{decision.learner_step}"
            "（来自学习者输入或已有线程记录，非教练代拟）。"
        )
    else:
        lines.append(
            "尚未由学习者提出一步：由学习者自己说一步想做什么，"
            "不替学习者制定计划或整步步骤。"
        )
    if decision.learner_completion_criteria:
        lines.append(
            f"学习者自己的完成标准：{decision.learner_completion_criteria}。"
        )
    else:
        lines.append(
            "缺少完成标准：先由学习者说明怎样算完成这一步，"
            "不代为规定完成标准。"
        )
    if decision.learner_verification_method:
        lines.append(
            f"学习者选择的检验方法：{decision.learner_verification_method}。"
        )
    else:
        lines.append(
            "检验方法由学习者自己选：由学习者说明打算怎样检验这一步，不替选方法。"
        )
    if decision.redirected:
        if decision.previous_step:
            lines.append(
                f"中途改口：先前一步「{decision.previous_step}」不再作为当前计划；"
                "以学习者新的选择为准，不静默沿用旧计划或旧标准。"
            )
        else:
            lines.append(
                "中途改口：以学习者当前新的选择为准，不静默沿用旧计划或旧标准。"
            )
    if decision.review_refused:
        lines.append(
            "按学习者要求跳过复盘：不强迫复盘、回顾或总结，直接按当前一步继续。"
        )
    if decision.demonstration_requested:
        lines.append(
            "直接示范（按学习者当前要求）：可示范必要一步并说明理由，"
            "由学习者自己动手核对；不代替学习者操作，不宣称独立掌握。"
        )
    if decision.stuck and not decision.demonstration_requested:
        lines.append(
            "卡住后才提供适量支持（只给最小观察或方向提示，"
            "不给完整计划、完整答案或整段修复）："
        )
        lines.extend(f"支持：{item}" for item in decision.support_offered)
    elif not decision.demonstration_requested:
        lines.append(
            "学习者未表示卡住：不主动追加计划或步骤，等待学习者提出并执行自己的一步。"
        )
    if decision.phase is LearnerPlanPhase.REVIEW or decision.review_requested:
        if decision.review_refused:
            lines.append("本轮不复盘；不输出复盘总结或帮助记录比较结论。")
        else:
            lines.append("复盘只引用已有真实记录与上面的完成标准，不改写历史。")
            if decision.learner_next_step:
                lines.append(
                    f"下一步（由学习者决定）：{decision.learner_next_step}；"
                    "不自动安排下一任务或持久化计划。"
                )
            else:
                lines.append(
                    "下一步由学习者自己决定：由学习者说出下一步想做什么，"
                    "不自动安排下一任务或持久化计划。"
                )
    if not decision.review_refused and decision.help_comparison.reviewed:
        lines.extend(_render_comparison(decision.help_comparison))
    lines.append(
        "不写入正式 Evidence、不改 FSRS 或复习排期、不建 Goal/plan_tasks/"
        "Agent Todo、不启动后台任务。"
    )
    return lines


__all__ = [
    "MIGRATED_FROM",
    "SCENARIO",
    "comparable_help_records_from_sources",
    "decide_learner_plan",
    "render_learner_plan",
]
