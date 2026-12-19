"""Progress feedback over comparable attempt evidence (#1000).

The deterministic owner for shrinking repeated failure to one step and reporting
only evidence-backed progress across same-kind attempts. It reads the existing
attempt, hint, blockage and graded-help facts and never writes a learning fact.
An optional caller-supplied attempt help level can record which graded help a
past attempt used; when it is absent only the recorded hint state is read and a
demonstration is never assumed. Only attempts with ordered timestamps and a
shared task-kind identity are compared; missing visibility, missing ordering or
cross-kind records stay unknown instead of becoming a claimed trend.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.models.hint_state import (
    HINT_STATE_NOT_RECORDED,
    HINT_STATE_SHOWN,
    HINT_STATE_UNKNOWN,
)
from app.services.agent.learner_turn import search_active
from app.services.agent.teaching_decision_signals import ordered_attempts
from app.services.agent.teaching_decision_types import (
    HELP_LEVEL_LABELS,
    AttemptFact,
    HelpDecision,
    HelpLevel,
    ImmediateIntent,
    LearnerControl,
    PerformanceDecision,
    ProgressFeedbackDecision,
    ProgressTrend,
    TeachingSituation,
)

_FATIGUE = re.compile(
    r"我?(?:有?点|好|很|太|特别|实在)?(?:累|疲惫|疲倦|没精力|没力气|精疲力尽)|"
    r"想休息|休息一下|今天(?:先)?到这|先歇(?:一下)?|"
    r"i'?m\s+(?:tired|exhausted)|take\s+a\s+break",
    re.I,
)
_SIMPLER_TASK = re.compile(
    r"(?:换|改成|换成|换到)(?:个|一道|一个|成|到)?(?:更)?(?:简单|容易)(?:一?点|些)?(?:的)?"
    r"(?:题|任务|练习)?|"
    r"(?:来个|来一道|先做)(?:更)?(?:简单|容易)(?:一?点|些)?(?:的)?(?:题|任务|练习)?|"
    r"降(?:低)?难度|"
    r"switch\s+to\s+(?:an?\s+)?easier(?:\s+task)?",
    re.I,
)
_DEMONSTRATION_RANK = 4
_HINT_LEVEL_RANK = 2
_SUPPORT_RANKS = {
    HelpLevel.WAIT: 0,
    HelpLevel.GUIDED_OBSERVATION: 1,
    HelpLevel.DIRECTIONAL_HINT: 2,
    HelpLevel.KEY_KNOWLEDGE: 3,
    HelpLevel.PARTIAL_DEMONSTRATION: 4,
    HelpLevel.FULL_DEMONSTRATION: 5,
}


@dataclass(frozen=True, slots=True)
class _AttemptSupport:
    rank: int | None
    label: str
    source: str


def fatigue_expressed(learner_message: str) -> bool:
    return search_active(_FATIGUE, learner_message or "")


def easier_task_requested(learner_message: str) -> bool:
    return search_active(_SIMPLER_TASK, learner_message or "")


def _support_from_help_level(value: str | None) -> _AttemptSupport | None:
    if not isinstance(value, str):
        return None
    try:
        level = HelpLevel(value)
    except ValueError:
        return None
    return _AttemptSupport(
        rank=_SUPPORT_RANKS[level],
        label=HELP_LEVEL_LABELS[level],
        source="help_level",
    )


def _attempt_support(attempt: AttemptFact) -> _AttemptSupport:
    explicit = _support_from_help_level(attempt.help_level)
    if explicit is not None:
        return explicit
    if attempt.hint_state == HINT_STATE_SHOWN:
        return _AttemptSupport(
            rank=_SUPPORT_RANKS[HelpLevel.DIRECTIONAL_HINT],
            label="方向提示（应用内提示记录）",
            source="hint_state",
        )
    if attempt.hint_state == HINT_STATE_NOT_RECORDED:
        return _AttemptSupport(
            rank=_SUPPORT_RANKS[HelpLevel.WAIT],
            label="无应用内提示记录",
            source="hint_state",
        )
    if attempt.hint_state == HINT_STATE_UNKNOWN:
        return _AttemptSupport(
            rank=None,
            label="提示可见性未知",
            source="unknown",
        )
    return _AttemptSupport(rank=None, label="支持条件未知", source="unknown")


def _task_kind(attempt: AttemptFact) -> tuple[tuple[str, str] | None, str | None]:
    if attempt.concept_id:
        return (
            ("concept", attempt.concept_id),
            f"同一概念 {attempt.concept_id}",
        )
    if attempt.unit_id:
        return ("unit", attempt.unit_id), f"同一学习单元 {attempt.unit_id}"
    if attempt.question_id:
        return ("question", attempt.question_id), f"同一题 {attempt.question_id}"
    return None, None


def _unique_ordered(
    attempts: list[AttemptFact],
) -> tuple[list[AttemptFact] | None, str | None]:
    timestamps = [attempt.occurred_at or "" for attempt in attempts]
    if any(not value for value in timestamps):
        return None, "缺少作答时间，无法确认先后顺序"
    if len(set(timestamps)) != len(timestamps):
        return None, "同一时间的作答先后未知，无法确认先后顺序"
    return sorted(attempts, key=lambda attempt: attempt.occurred_at or ""), None


def _comparison_limitations(
    situation: TeachingSituation,
    earlier: AttemptFact,
    newer: AttemptFact,
    newer_support: _AttemptSupport,
) -> list[str]:
    limitations = [
        "只比较这组同类任务中的两次有顺序尝试，不代表长期趋势或整类能力",
        "一次答对不宣称掌握",
    ]
    if earlier.question_id and newer.question_id:
        if earlier.question_id != newer.question_id:
            limitations.append(
                f"两次题目标识不同（{earlier.question_id} → {newer.question_id}），"
                "不是同一题，只说明同类任务上的这次表现，不说明原题掌握"
            )
    else:
        limitations.append("题目标识不完整，不能确认是否同一题")
    if newer_support.source == "hint_state":
        if newer_support.rank == _HINT_LEVEL_RANK:
            limitations.append("最新尝试仍有应用内提示记录，不宣称独立完成")
        elif newer_support.rank == 0:
            limitations.append("无应用内提示记录不等于证明完全独立")
    if situation.attempts_window_truncated:
        limitations.append("近期尝试窗口截断，可能还有更早的同类记录")
    return limitations


def _evaluate_progress(
    situation: TeachingSituation,
) -> tuple[
    bool,
    ProgressTrend,
    str | None,
    str | None,
    tuple[str, ...],
    tuple[str, ...],
]:
    if not situation.attempts:
        return (
            False,
            ProgressTrend.NOT_COMPARABLE,
            None,
            None,
            (),
            ("没有已记录的同类尝试",),
        )
    latest = next(iter(ordered_attempts(situation.attempts)), None)
    latest_kind, scope_label = (
        _task_kind(latest) if latest is not None else (None, None)
    )
    if latest_kind is None or scope_label is None:
        return (
            False,
            ProgressTrend.NOT_COMPARABLE,
            None,
            None,
            (),
            ("缺少可确认的同类任务身份（概念、学习单元或题目标识）",),
        )
    group = [
        attempt
        for attempt in situation.attempts
        if _task_kind(attempt)[0] == latest_kind
    ]
    if len(group) < 2:
        return (
            False,
            ProgressTrend.NOT_COMPARABLE,
            scope_label,
            None,
            (),
            ("只有一次同类尝试，无法比较帮助条件或进步",),
        )
    ordered, order_limitation = _unique_ordered(group)
    if ordered is None:
        return (
            False,
            ProgressTrend.NOT_COMPARABLE,
            scope_label,
            None,
            (),
            (order_limitation or "无法确认尝试先后",),
        )
    newer = ordered[-1]
    newer_support = _attempt_support(newer)
    if newer_support.rank is None:
        return (
            False,
            ProgressTrend.NOT_COMPARABLE,
            scope_label,
            None,
            (),
            (f"最新尝试的{newer_support.label}，无法比较帮助是否减少",),
        )
    earlier: AttemptFact | None = None
    earlier_support: _AttemptSupport | None = None
    for candidate in reversed(ordered[:-1]):
        support = _attempt_support(candidate)
        if support.rank is not None and support.rank > newer_support.rank:
            earlier = candidate
            earlier_support = support
            break
    if (
        earlier is None
        or earlier_support is None
        or earlier_support.rank is None
        or earlier_support.rank < _DEMONSTRATION_RANK
    ):
        return (
            False,
            ProgressTrend.NOT_COMPARABLE,
            scope_label,
            None,
            (),
            (
                "没有更早的同组示范尝试可比较"
                if newer_support.rank <= _HINT_LEVEL_RANK
                else "最新尝试未显示帮助减少到提示层级",
            ),
        )
    evidence = (
        f"较早尝试 {earlier.attempt_id}：结果 {earlier.result}，"
        f"帮助条件「{earlier_support.label}」（来源 {earlier_support.source}）",
        f"最新尝试 {newer.attempt_id}：结果 {newer.result}，"
        f"帮助条件「{newer_support.label}」（来源 {newer_support.source}）",
    )
    limitations = tuple(
        _comparison_limitations(situation, earlier, newer, newer_support)
    )
    if newer.result != "correct" or newer_support.rank > _HINT_LEVEL_RANK:
        return (
            True,
            ProgressTrend.NO_PROGRESS,
            scope_label,
            None,
            evidence,
            limitations,
        )
    concrete = (
        f"同类任务（{scope_label}）从「{earlier_support.label}」减少到"
        f"「{newer_support.label}」后答对：{earlier.attempt_id}"
        f"（{earlier.result}）→ {newer.attempt_id}（correct）"
    )
    return (
        True,
        ProgressTrend.IMPROVED,
        scope_label,
        concrete,
        evidence,
        limitations,
    )


def _shrink_step(
    situation: TeachingSituation, performance: PerformanceDecision
) -> str | None:
    if performance.consecutive_wrong < 2:
        return None
    task = (
        situation.thread_task
        or situation.mainline
        or situation.original_question
        or situation.lesson_topic
        or situation.material_topic
    )
    if performance.blockage.next_step:
        step = performance.blockage.next_step
    elif performance.blockage.single_question:
        step = "先回答上面的最小辨别问题，再只完成那一步"
    else:
        step = "先完成当前任务的第一步，不要求一次写完完整过程"
    if task and task not in step:
        return f"把「{task}」缩小为先只完成其中一步：{step}"
    return f"先只完成其中一步：{step}"


def _preserved_next_step(
    situation: TeachingSituation,
    performance: PerformanceDecision,
    shrink_step: str | None,
) -> str:
    if shrink_step:
        return shrink_step
    if performance.blockage.next_step:
        return performance.blockage.next_step
    if performance.explanation.next_step:
        return performance.explanation.next_step
    if situation.return_position:
        return situation.return_position
    if situation.thread_task:
        return f"继续当前任务：{situation.thread_task}"
    if situation.original_question:
        return f"继续原题：{situation.original_question}"
    return "下次继续时先确认当前问题的最小小一步"


def decide_progress_feedback(
    situation: TeachingSituation,
    control: LearnerControl,
    performance: PerformanceDecision,
    help: HelpDecision,
) -> ProgressFeedbackDecision:
    _ = help
    message = situation.learner_message or ""
    fatigue = fatigue_expressed(message)
    simpler = easier_task_requested(message)
    direct = control.answer_first or control.intent in {
        ImmediateIntent.DIRECT_ANSWER,
        ImmediateIntent.ADVICE_ONLY,
    }
    shrink = None if simpler or direct else _shrink_step(situation, performance)
    preserved = _preserved_next_step(situation, performance, shrink)
    if simpler:
        notice = (
            "已换到更简单任务：只评价当前简单任务的表现，"
            "不声称原难题已掌握；原任务保留为未完成或待验证"
        )
        return ProgressFeedbackDecision(
            reviewed=False,
            trend=ProgressTrend.SUPPRESSED,
            comparable_scope=None,
            concrete_progress=None,
            evidence=(),
            limitations=(
                "换到简单任务后的表现不能说明原难题已掌握",
                "不推断心理状态或永久标签",
            ),
            shrink_step=None,
            preserved_next_step=preserved,
            fatigue_expressed=fatigue,
            ending_allowed=fatigue,
            simpler_task_requested=True,
            easier_task_notice=notice,
            suppressed_reason="easier_task",
            mastery_claimed=False,
            permanent_label=False,
        )
    if direct:
        return ProgressFeedbackDecision(
            reviewed=False,
            trend=ProgressTrend.SUPPRESSED,
            comparable_scope=None,
            concrete_progress=None,
            evidence=(),
            limitations=("本轮只回应直接请求，不据此评价趋势",),
            shrink_step=shrink,
            preserved_next_step=preserved,
            fatigue_expressed=fatigue,
            ending_allowed=fatigue,
            simpler_task_requested=False,
            easier_task_notice=None,
            suppressed_reason="direct_answer",
            mastery_claimed=False,
            permanent_label=False,
        )
    reviewed, trend, scope, concrete, evidence, limitations = _evaluate_progress(
        situation
    )
    if fatigue:
        limitations = (*limitations, "只记录本轮表达疲惫，不推断原因或长期状态")
    return ProgressFeedbackDecision(
        reviewed=reviewed,
        trend=trend,
        comparable_scope=scope,
        concrete_progress=concrete,
        evidence=evidence,
        limitations=limitations,
        shrink_step=shrink,
        preserved_next_step=preserved,
        fatigue_expressed=fatigue,
        ending_allowed=fatigue,
        simpler_task_requested=False,
        easier_task_notice=None,
        suppressed_reason=None,
        mastery_claimed=False,
        permanent_label=False,
    )


def render_progress_feedback(decision: ProgressFeedbackDecision) -> str:
    lines: list[str] = []
    if decision.suppressed_reason == "easier_task":
        notice = decision.easier_task_notice or "已换到更简单任务，不声称原难题已掌握。"
        lines.append(f"进步反馈：{notice}")
    elif decision.suppressed_reason == "direct_answer":
        lines.append(
            "进步反馈：本轮只直接回应答案或建议，"
            "不据此评价学习趋势或进步，不编造学习趋势或进步结论。"
        )
    elif decision.reviewed and decision.trend is ProgressTrend.IMPROVED:
        lines.append(f"进步反馈：具体进步——{decision.concrete_progress}")
        lines.append(f"进步依据：{'；'.join(decision.evidence)}")
    elif decision.reviewed and decision.trend is ProgressTrend.NO_PROGRESS:
        lines.append("进步反馈：尚未看到减少帮助后的成功，不宣称进步。")
        lines.append(f"进步依据：{'；'.join(decision.evidence)}")
    elif decision.trend is ProgressTrend.NOT_COMPARABLE:
        reason = "；".join(decision.limitations) or "没有可比较的同组有顺序尝试"
        lines.append(
            f"进步反馈：证据不足，不给出学习趋势或进步结论（{reason}）。"
        )
    if decision.reviewed and decision.limitations:
        lines.append(f"进步限制：{'；'.join(decision.limitations)}")
    if decision.shrink_step:
        lines.append(f"缩小任务：{decision.shrink_step}")
        lines.append("选择：可继续这一步，也可暂停并保留下一步；不要求一次完成完整过程。")
    if decision.fatigue_expressed:
        lines.append(
            "疲惫信号：学习者本轮表达疲惫，允许现在结束并保留下一步："
            f"{decision.preserved_next_step or '下次继续时确认当前一步'}。"
            "只记录本轮表达，不推断心理状态，不设永久标签。"
        )
    if decision.simpler_task_requested and decision.easier_task_notice:
        lines.append(f"任务难度调整：{decision.easier_task_notice}。")
    return "\n".join(lines)


__all__ = [
    "decide_progress_feedback",
    "easier_task_requested",
    "fatigue_expressed",
    "render_progress_feedback",
]
