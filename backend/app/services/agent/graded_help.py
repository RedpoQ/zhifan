"""Graded help ladder over existing attempt, hint and review records.

The deterministic decision owner for how much help the current turn should
offer: wait, guided observation, directional hint, key knowledge, partial
demonstration or full demonstration. It reads the existing attempt and hint
state projections and never writes a learning fact. Visibility is split into
provided, viewed, self-reported and unknown so missing visibility evidence stays
unknown instead of being reported as independence.
"""

from __future__ import annotations

import re

from app.models.hint_state import (
    HINT_STATE_NOT_RECORDED,
    HINT_STATE_SHOWN,
    HINT_STATE_UNKNOWN,
)
from app.services.agent.learner_turn import search_active
from app.services.agent.teaching_decision_signals import ordered_attempts
from app.services.agent.teaching_decision_types import (
    HELP_LEVEL_LABELS,
    HELP_VISIBILITY_LABELS,
    AttemptFact,
    BlockageCause,
    HelpDecision,
    HelpLevel,
    HelpVisibility,
    ImmediateIntent,
    Intervention,
    LearnerControl,
    PerformanceDecision,
    TeachingSituation,
)

_SELF_REPORTED_HELP = re.compile(
    r"(?:我)?(?:刚才|刚刚|之前|已经)?(?:看|用|按|参考|借助)(?:了|过)?"
    r"(?:你|刚才|之前|那个|这个|上面的|给的|你的|我|的|\s){0,4}(?:提示|hint)|"
    r"(?:提示|hint)(?:我)?(?:已经)?(?:看|用)(?:了|过)|"
    r"i\s+(?:saw|used|read)\s+(?:the\s+|your\s+)?(?:hint|nudge)",
    re.I,
)
_FULL_DEMONSTRATION = re.compile(
    r"(?:完整|从头到尾|全部)(?:的)?(?:演示|示范)|"
    r"直接(?:演示|示范)|"
    r"(?:演示|示范)(?:一遍|完整过程|全部步骤|整个过程)|"
    r"完整(?:过程|步骤).{0,4}(?:演示|示范)|"
    r"show\s+(?:me\s+)?(?:the\s+)?full\s+(?:demo|demonstration|solution)|"
    r"full\s+demonstration",
    re.I,
)
_PARTIAL_DEMONSTRATION = re.compile(
    r"(?:局部|部分|先)(?:演示|示范)|"
    r"(?:演示|示范)(?:第一步|一步|其中一步)|"
    r"(?:带|教)我做(?:这)?一步|"
    r"show\s+(?:me\s+)?(?:the\s+)?first\s+step|"
    r"partial\s+(?:demo|demonstration)",
    re.I,
)
_KEY_KNOWLEDGE = re.compile(
    r"关键知识|关键概念|核心知识点?|关键点|先讲(?:一下)?(?:关键|核心)|"
    r"(?:what\s+(?:is|are)\s+)?the\s+key\s+(?:knowledge|concept)",
    re.I,
)
_GUIDED_OBSERVATION = re.compile(
    r"(?:引导|带|帮我|提示)(?:我)?(?:先)?观察|"
    r"(?:我)?(?:该|要|先)(?:观察|注意|看)什么|"
    r"(?:先)?(?:观察|注意)(?:一下)?(?:哪里|哪一步|什么)|"
    r"guided\s+observation",
    re.I,
)

_CAUSE_HELP_LEVELS = {
    BlockageCause.PROBLEM_STATEMENT: HelpLevel.GUIDED_OBSERVATION,
    BlockageCause.PREREQUISITE_KNOWLEDGE: HelpLevel.PARTIAL_DEMONSTRATION,
    BlockageCause.UNDERSTANDING: HelpLevel.KEY_KNOWLEDGE,
    BlockageCause.EXECUTION: HelpLevel.PARTIAL_DEMONSTRATION,
    BlockageCause.RETRIEVAL: HelpLevel.GUIDED_OBSERVATION,
}
_EXPLICIT_HELP_INTERVENTIONS = {
    HelpLevel.GUIDED_OBSERVATION: Intervention.HINT,
    HelpLevel.DIRECTIONAL_HINT: Intervention.HINT,
    HelpLevel.KEY_KNOWLEDGE: Intervention.EXPLANATION,
    HelpLevel.PARTIAL_DEMONSTRATION: Intervention.DEMONSTRATION,
    HelpLevel.FULL_DEMONSTRATION: Intervention.DEMONSTRATION,
}


def help_visibility_from_hint_state(
    state: str | None,
    source: str | None = None,
    reason: str | None = None,
    *,
    self_reported: bool = False,
    provided: bool = False,
) -> HelpVisibility:
    """Classify visibility without upgrading a missing record to independence."""

    normalized = state if isinstance(state, str) else HINT_STATE_UNKNOWN
    origin = " ".join(part for part in (source, reason) if part).lower()
    if normalized == HINT_STATE_SHOWN:
        if "user" in origin or "self" in origin or self_reported:
            return HelpVisibility.SELF_REPORTED
        return HelpVisibility.VIEWED
    if self_reported:
        return HelpVisibility.SELF_REPORTED
    if provided:
        return HelpVisibility.PROVIDED
    return HelpVisibility.UNKNOWN


def _explicit_help_level(
    message: str, control: LearnerControl
) -> tuple[HelpLevel | None, str | None]:
    if control.intent in {
        ImmediateIntent.PAUSE_OR_STOP,
        ImmediateIntent.DECLINE,
    }:
        return HelpLevel.WAIT, "学习者暂停、结束或拒绝本轮指导，不提供提示或示范"
    if search_active(_FULL_DEMONSTRATION, message):
        return HelpLevel.FULL_DEMONSTRATION, "学习者明确要求完整演示，允许直接示范"
    if search_active(_PARTIAL_DEMONSTRATION, message):
        return HelpLevel.PARTIAL_DEMONSTRATION, "学习者明确要求局部示范，只示范当前一步"
    if search_active(_KEY_KNOWLEDGE, message):
        return HelpLevel.KEY_KNOWLEDGE, "学习者明确要求关键知识，先讲关键概念"
    if search_active(_GUIDED_OBSERVATION, message):
        return HelpLevel.GUIDED_OBSERVATION, "学习者明确要求引导观察，只给观察线索"
    if control.intent is ImmediateIntent.DIRECT_ANSWER:
        return (
            HelpLevel.FULL_DEMONSTRATION,
            "学习者明确要求直接给答案，允许直接说明完整结果",
        )
    if control.intent is ImmediateIntent.STEP_BY_STEP:
        return (
            HelpLevel.PARTIAL_DEMONSTRATION,
            "学习者明确要求一步一步带做，只推进当前一步",
        )
    if control.intent is ImmediateIntent.HINT_ONLY:
        return (
            HelpLevel.DIRECTIONAL_HINT,
            "学习者只要提示，只给方向线索，不泄露关键答案",
        )
    if control.intent in {
        ImmediateIntent.SELF_ATTEMPT_FIRST,
        ImmediateIntent.NO_HINTS,
    }:
        return HelpLevel.WAIT, "学习者要求先自己尝试或暂时不要提示，保留独立尝试机会"
    if control.intent in {
        ImmediateIntent.ADVICE_ONLY,
        ImmediateIntent.NO_PRACTICE,
    }:
        return HelpLevel.KEY_KNOWLEDGE, "学习者只要建议或讲解，只讲关键知识、不布置练习"
    return None, None


def _latest_visibility(
    latest: AttemptFact | None,
    situation: TeachingSituation,
    *,
    self_reported: bool,
    provided: bool,
) -> tuple[HelpVisibility, str, str]:
    if latest is not None:
        visibility = help_visibility_from_hint_state(
            latest.hint_state,
            latest.hint_source,
            latest.hint_reason,
            self_reported=self_reported,
        )
        if visibility is HelpVisibility.VIEWED:
            return (
                visibility,
                "应用内提示记录显示作答前已展示提示",
                latest.hint_state,
            )
        if visibility is HelpVisibility.SELF_REPORTED:
            return (
                visibility,
                "自述或用户报告显示看过提示，不是应用内查看记录",
                latest.hint_state,
            )
        return (
            visibility,
            "缺少可见性证据；未记录提示不等于证明完全独立",
            latest.hint_state,
        )
    if situation.review_hint_state == HINT_STATE_SHOWN:
        visibility = help_visibility_from_hint_state(
            situation.review_hint_state,
            situation.review_hint_source,
            self_reported=self_reported,
            provided=provided,
        )
        if visibility is HelpVisibility.VIEWED:
            return (
                visibility,
                "复习会话提示记录显示已展示提示",
                situation.review_hint_state,
            )
        return (
            visibility,
            "记录来源不是应用内查看证据，保留未知或自述",
            situation.review_hint_state,
        )
    visibility = help_visibility_from_hint_state(
        HINT_STATE_UNKNOWN,
        self_reported=self_reported,
        provided=provided,
    )
    if visibility is HelpVisibility.SELF_REPORTED:
        return (
            visibility,
            "学习者自述看过或用过提示，不是应用内查看记录",
            HINT_STATE_UNKNOWN,
        )
    if visibility is HelpVisibility.PROVIDED:
        return (
            visibility,
            "本轮决定提供帮助，尚无查看或自述证据",
            HINT_STATE_UNKNOWN,
        )
    return (
        visibility,
        "缺少可见性证据；未记录提示不等于证明完全独立",
        HINT_STATE_UNKNOWN,
    )


def decide_help(
    situation: TeachingSituation,
    control: LearnerControl,
    performance: PerformanceDecision,
) -> HelpDecision:
    """Select one graded help level from current request and recorded evidence."""

    message = situation.learner_message or ""
    latest = next(iter(ordered_attempts(situation.attempts)), None)
    self_reported = search_active(_SELF_REPORTED_HELP, message)
    explicit_level, explicit_reason = _explicit_help_level(message, control)
    reduced_after_success = False
    restored_support = False
    if explicit_level is not None:
        level = explicit_level
        reason = explicit_reason or "按学习者当前明确要求调整帮助"
        explicit = True
    elif latest is not None and latest.result == "correct":
        explicit = False
        reduced_after_success = True
        if latest.hint_state == HINT_STATE_NOT_RECORDED:
            level = HelpLevel.WAIT
            reason = "上一道已成功且应用内明确未记录提示，下一道变式减少帮助"
        elif latest.hint_state == HINT_STATE_UNKNOWN:
            level = HelpLevel.GUIDED_OBSERVATION
            reason = "上一道已成功但提示可见性未知，下一道变式只减少到引导观察"
        else:
            level = HelpLevel.GUIDED_OBSERVATION
            reason = "上一道借助提示已成功，下一道变式减少到引导观察，不宣称独立完成"
    elif performance.blockage.reviewed:
        explicit = False
        restored_support = (
            performance.consecutive_wrong >= 2
            or performance.blockage.cause is not None
        )
        cause = performance.blockage.cause
        level = (
            _CAUSE_HELP_LEVELS.get(cause, HelpLevel.GUIDED_OBSERVATION)
            if cause is not None
            else HelpLevel.GUIDED_OBSERVATION
        )
        if cause is None:
            reason = (
                "反复受阻原因未区分，恢复到引导观察并先问最小辨别问题"
                if performance.consecutive_wrong >= 2
                else "学习者表示受阻但原因尚未区分，先引导观察并问最小辨别问题"
            )
        else:
            reason = (
                f"反复受阻证据指向受阻原因，恢复到"
                f"{HELP_LEVEL_LABELS[level]}，不按回合数机械升降"
            )
    else:
        explicit = False
        level = HelpLevel.WAIT
        reason = "没有明确请求或反复受阻证据，保留独立尝试机会、不主动加提示"
    provided = explicit or level is not HelpLevel.WAIT
    visibility, visibility_basis, hint_state = _latest_visibility(
        latest,
        situation,
        self_reported=self_reported,
        provided=provided,
    )
    withhold_key_answer = (
        level is not HelpLevel.FULL_DEMONSTRATION and not control.answer_first
    )
    demonstration_allowed = level in {
        HelpLevel.PARTIAL_DEMONSTRATION,
        HelpLevel.FULL_DEMONSTRATION,
    }
    return HelpDecision(
        level=level,
        reason=reason,
        visibility=visibility,
        visibility_basis=visibility_basis,
        hint_state=hint_state,
        withhold_key_answer=withhold_key_answer,
        demonstration_allowed=demonstration_allowed,
        explicit_request=explicit,
        reduced_after_success=reduced_after_success,
        restored_support=restored_support,
        independence_claimed=False,
    )


def explicit_intervention_for_help(decision: HelpDecision) -> Intervention | None:
    """Map an explicit graded-help request to its existing intervention owner."""

    if not decision.explicit_request:
        return None
    return _EXPLICIT_HELP_INTERVENTIONS.get(decision.level)


def render_help_decision(decision: HelpDecision) -> str:
    """Render the graded help decision into the trusted decision block."""

    parts = [
        f"分级帮助：{HELP_LEVEL_LABELS[decision.level]}（{decision.reason}）",
        (
            f"可见性：{HELP_VISIBILITY_LABELS[decision.visibility]}"
            f"（{decision.visibility_basis}）"
        ),
    ]
    if decision.withhold_key_answer:
        parts.append("只给当前层级所需线索，不透露关键答案或完整解法")
    if decision.demonstration_allowed:
        parts.append("明确要求示范/演示时允许直接示范，不先扣住步骤")
    if decision.reduced_after_success:
        parts.append("上一题已成功，下一道变式减少帮助")
    if decision.restored_support:
        parts.append("反复受阻，恢复支持")
    parts.append("不按回合数固定升降，不宣称独立表现")
    if decision.hint_state in {HINT_STATE_NOT_RECORDED, HINT_STATE_UNKNOWN}:
        parts.append("未记录提示不等于证明完全独立")
    return "；".join(parts)


__all__ = [
    "decide_help",
    "explicit_intervention_for_help",
    "help_visibility_from_hint_state",
    "render_help_decision",
]
