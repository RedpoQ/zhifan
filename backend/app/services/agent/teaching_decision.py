"""Deterministic dual-view teaching decision contract (P0-C1, #805).

Public owner of the structured decision and its trusted prompt block:
``decide_teaching`` turns structured facts into a machine-checkable decision,
``decide_from_learning_context`` lifts the frozen context wire format into it,
and ``render_teaching_decision`` is the only renderer of the prompt section.
"""

from __future__ import annotations

from collections.abc import Mapping

from app.models.hint_state import HINT_STATE_UNKNOWN, HINT_STATES
from app.services.agent.teaching_decision_rules import decide_teaching
from app.services.agent.teaching_decision_signals import detect_learner_control
from app.services.agent.teaching_decision_types import (
    BLOCKAGE_CAUSE_LABELS,
    BLOCKAGE_MINIMAL_QUESTION,
    CURRENT_EXPLICIT_EVIDENCE_PRIORITY,
    DEPTH_LABELS,
    DIRECTION_MINIMAL_QUESTION,
    HISTORY_CLUE_ROLE,
    INTENT_LABELS,
    INTERVENTION_LABELS,
    INTERVENTIONS,
    PERSPECTIVE_LABELS,
    PERSPECTIVES,
    SAME_THREAD_WRONG_IS_NOT_SAME_CONCEPT,
    SECTION_TEACHING_DECISION,
    WHITESPACE_JOIN,
    AnalogyDecision,
    AttemptFact,
    BlockageCause,
    BlockageDecision,
    BlockageEvidence,
    DepthDecision,
    DepthLevel,
    DirectionDecision,
    EvidenceFact,
    GoalFact,
    HypothesisFact,
    ImmediateIntent,
    InterestRoute,
    Intervention,
    InterventionDecision,
    LearnerControl,
    LocalGuidance,
    PerformanceDecision,
    PersonalizationDecision,
    Perspective,
    PrerequisiteFact,
    PriorKnowledgeFact,
    RevisionDecision,
    TeachingDecision,
    TeachingSituation,
)


def _mapping(container: object, key: str) -> Mapping[str, object] | None:
    if not isinstance(container, Mapping):
        return None
    value = container.get(key)
    return value if isinstance(value, Mapping) else None


def _list(value: object) -> list[object]:
    return list(value) if isinstance(value, (list, tuple)) else []


def _text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def _attempt_fact(item: Mapping[str, object], index: int) -> AttemptFact:
    hint_view = item.get("hintState")
    hint_state = HINT_STATE_UNKNOWN
    if isinstance(hint_view, Mapping):
        state = hint_view.get("state")
        if isinstance(state, str) and state in HINT_STATES:
            hint_state = state
    return AttemptFact(
        attempt_id=str(item.get("attemptId") or f"attempt-{index}"),
        question_id=_text(item.get("questionId")),
        thread_id=_text(item.get("threadId")),
        unit_id=_text(item.get("learningUnitId")),
        concept_id=None,
        stem=_text(item.get("stem")),
        user_answer=_text(item.get("userAnswer")),
        result=str(item.get("result") or "unknown"),
        hint_state=hint_state,
        occurred_at=_text(item.get("occurredAt")) or _text(item.get("timestamp")),
    )


def situation_from_learning_context(
    learning_context: Mapping[str, object] | None, *, learner_message: str = ""
) -> TeachingSituation:
    """Lift existing frozen context facts into the decision contract's input.

    Only facts already projected by context owners are read; prerequisites,
    analogies, blockage evidence and hypotheses are left empty unless a caller
    supplies them explicitly to :func:`decide_teaching`.
    """

    context = learning_context if isinstance(learning_context, Mapping) else {}
    goal = _mapping(context, "goal")
    material = _mapping(context, "material")
    thread = _mapping(context, "thread")
    state = _mapping(context, "learningState")
    recall = _mapping(context, "recall")
    observed = _mapping(state, "observed") if state else None
    declared = _mapping(state, "user_reported") if state else None
    judged = _mapping(state, "system_judged") if state else None
    goals: list[GoalFact] = []
    seen_goals: set[tuple[str, str | None]] = set()
    if goal is not None:
        name = _text(goal.get("name"))
        if name:
            deadline = _text(goal.get("deadline"))
            seen_goals.add((name, deadline))
            goals.append(GoalFact(name=name, deadline=deadline))
    if declared is not None:
        goal_group = _mapping(declared, "goals")
        for item in _list(goal_group.get("items") if goal_group else None):
            if not isinstance(item, Mapping):
                continue
            name = _text(item.get("name"))
            if not name:
                continue
            deadline = _text(item.get("deadline"))
            if (name, deadline) in seen_goals:
                continue
            seen_goals.add((name, deadline))
            goals.append(GoalFact(name=name, deadline=deadline))
    capabilities: list[str] = []
    if judged is not None:
        evidence = _mapping(judged, "evidenceConclusion")
        if evidence is not None and evidence.get("status") == "established":
            capabilities.append("已有系统判定的目标证据结论")
    if observed is not None:
        objective = _mapping(observed, "objectiveEvidence")
        if objective is not None and objective.get("supported") is True:
            capabilities.append("精确目标版本存在支持证据")
    practice: list[str] = []
    if observed is not None:
        threads = _mapping(observed, "threads")
        for item in _list(threads.get("items") if threads else None):
            if not isinstance(item, Mapping):
                continue
            label = _text(item.get("nextAction")) or _text(item.get("title"))
            if label and label not in practice:
                practice.append(label)
    attempts: list[AttemptFact] = []
    attempts_window_truncated = False
    attempts_window_complete = True
    attempts_window_count: int | None = None
    attempts_window_wrong: int | None = None
    if observed is not None:
        recent = _mapping(observed, "recentAttempts")
        for index, item in enumerate(
            _list(recent.get("items") if recent else None)
        ):
            if isinstance(item, Mapping):
                attempts.append(_attempt_fact(item, index))
        if recent is not None:
            complete = recent.get("countComplete")
            if isinstance(complete, bool):
                attempts_window_complete = complete
            omitted = recent.get("omitted")
            if (
                isinstance(omitted, int)
                and not isinstance(omitted, bool)
                and omitted > 0
            ):
                attempts_window_truncated = True
            if not attempts_window_complete:
                attempts_window_truncated = True
            count = recent.get("count")
            if isinstance(count, int) and not isinstance(count, bool):
                attempts_window_count = count
            counts = _mapping(recent, "resultCounts")
            wrong = None if counts is None else counts.get("wrong")
            if isinstance(wrong, int) and not isinstance(wrong, bool):
                attempts_window_wrong = wrong
    thread_task = None
    if thread is not None:
        thread_task = (
            _text(thread.get("problemStatement"))
            or _text(thread.get("title"))
            or _text(thread.get("nextAction"))
        )
    material_topic = None
    unread_range = None
    if material is not None:
        material_topic = (
            _text(material.get("unitTitle"))
            or _text(material.get("documentTitle"))
        )
        next_segment = material.get("nextSegment")
        segment_count = material.get("segmentCount")
        if (
            isinstance(next_segment, int)
            and not isinstance(next_segment, bool)
            and isinstance(segment_count, int)
            and not isinstance(segment_count, bool)
        ):
            unread_range = f"第 {next_segment}–{segment_count} 段"
    history_clues: list[str] = []
    if recall is not None:
        for item in _list(recall.get("candidates")):
            if not isinstance(item, Mapping):
                continue
            summary = _text(item.get("summary"))
            if summary:
                kind = _text(item.get("kind")) or "record"
                history_clues.append(f"{kind}: {summary}")
    previous_hypothesis: HypothesisFact | None = None
    current_evidence: list[EvidenceFact] = []
    personal = _mapping(context, "personalFacts")
    if personal is not None:
        prior_group = _mapping(personal, "priorJudgments")
        counter_group = _mapping(personal, "counterEvidence")
        counters = _list(counter_group.get("items") if counter_group else None)
        if prior_group is not None:
            for item in _list(prior_group.get("items")):
                if not isinstance(item, Mapping):
                    continue
                if item.get("state") != "superseded":
                    continue
                old_ref = _text(item.get("sourceRef"))
                superseded_by = item.get("supersededBy")
                new_ref = (
                    _text(superseded_by.get("sourceRef"))
                    if isinstance(superseded_by, Mapping)
                    else None
                )
                if old_ref is None or new_ref is None:
                    continue
                matches = [
                    counter
                    for counter in counters
                    if isinstance(counter, Mapping)
                    and counter.get("stance") == "contradicts_prior_judgment"
                    and _text(counter.get("contradictsRef")) == old_ref
                    and _text(counter.get("sourceRef")) == new_ref
                ]
                statement = _text(item.get("text"))
                if statement is None or not matches:
                    continue
                previous_hypothesis = HypothesisFact(statement=statement, key=old_ref)
                current_evidence = [
                    EvidenceFact(
                        summary=_text(counter.get("text")) or "",
                        source="current_explicit",
                        stance="contradicts",
                        key=_text(counter.get("sourceRef")) or new_ref,
                    )
                    for counter in matches
                ]
                break
    return TeachingSituation(
        learner_message=learner_message,
        goals=tuple(goals),
        existing_capabilities=tuple(capabilities),
        current_practice=tuple(practice),
        thread_task=thread_task,
        material_topic=material_topic,
        unread_range=unread_range,
        attempts=tuple(attempts),
        previous_hypothesis=previous_hypothesis,
        current_evidence=tuple(current_evidence),
        history_clues=tuple(history_clues),
        lesson_topic=material_topic or (_text(thread.get("title")) if thread else None),
        mainline=thread_task or material_topic,
        attempts_window_truncated=attempts_window_truncated,
        attempts_window_complete=attempts_window_complete,
        attempts_window_count=attempts_window_count,
        attempts_window_wrong=attempts_window_wrong,
    )


def decide_from_learning_context(
    learning_context: Mapping[str, object] | None, *, learner_message: str = ""
) -> TeachingDecision:
    return decide_teaching(
        situation_from_learning_context(
            learning_context, learner_message=learner_message
        )
    )


_DEFERS_CHOICE_INTENTS = frozenset(
    {
        ImmediateIntent.PAUSE_OR_STOP,
        ImmediateIntent.DECLINE,
        ImmediateIntent.NO_PRACTICE,
        ImmediateIntent.ADVICE_ONLY,
    }
)


def _consecutive_wrong_text(performance: PerformanceDecision) -> str:
    minimum = performance.consecutive_wrong
    maximum = performance.consecutive_wrong_max
    if maximum is None:
        return f"连续判错至少 {minimum} 次（快照窗口截断，上限未知）"
    if maximum > minimum:
        return (
            f"连续判错 {minimum}–{maximum} 次"
            f"（可确定下界 {minimum} 次、上限 {maximum} 次；"
            "同一时间的作答先后未知，不按作答 ID 推断）"
        )
    return f"连续判错 {minimum} 次"


def render_teaching_decision(decision: TeachingDecision) -> str:
    """Render the trusted, deterministic decision block for the prompt."""

    lines = [SECTION_TEACHING_DECISION]
    lines.append("以【本次问题】中的最新要求为准；历史对话或引述中的旧要求不当作本轮指令。")
    perspectives = " + ".join(
        PERSPECTIVE_LABELS[item] for item in decision.perspectives
    )
    focus_label = {
        "both": "两者并列",
        Perspective.GLOBAL_NAVIGATION.value: "全局学习导航",
        Perspective.CONTEXTUAL_COACHING.value: "局部任务指导",
    }[decision.focus]
    lines.append(f"视角：{perspectives}（并列；本轮侧重：{focus_label}）")
    direction = decision.direction
    lines.append(f"全局方向（{direction.state}）：{direction.next_step}")
    if direction.basis:
        lines.append(f"依据：{WHITESPACE_JOIN.join(direction.basis)}")
    if direction.uncertainty:
        lines.append(f"不确定性：{WHITESPACE_JOIN.join(direction.uncertainty)}")
    local = decision.local_guidance
    if local.task or local.material_topic:
        lines.append(
            f"局部任务：{local.task or '（未绑定线程）'}；"
            f"材料：{local.material_topic or '（未选择材料）'}"
        )
    else:
        lines.append("局部任务：本轮没有绑定的线程或材料（全局范围同样可用）")
    if local.unread_range:
        lines.append(
            f"未读范围：{local.unread_range}（没有读到就说明未知，不要假装读过全文）"
        )
    intervention = decision.intervention
    defers_choice = (
        intervention.deferred
        or decision.control.intent in _DEFERS_CHOICE_INTENTS
    )
    if defers_choice:
        lines.append(
            "本轮干预：未预设（理由：没有可由结构化事实确认的即时教学方式；"
            "由模型按【本次问题】中的当前明确要求与已知事实选择）"
        )
    else:
        lines.append(
            f"本轮干预：{INTERVENTION_LABELS[intervention.intervention]}"
            f"（理由：{intervention.reason}）"
        )
    if decision.control.intent in _DEFERS_CHOICE_INTENTS:
        lines.append("可选干预：由模型按【本次问题】中的当前明确要求选择。")
    else:
        allowed = "、".join(
            INTERVENTION_LABELS[item] for item in intervention.allowed
        )
        lines.append(f"可选干预：{allowed}")
    if decision.question:
        lines.append(f"只问这一个问题（会改变下一步选择）：{decision.question}")
    else:
        lines.append("本轮无需为了补信息而追加提问。")
    personalization = decision.personalization
    if personalization.analogy is not None:
        analogy = personalization.analogy
        lines.append(
            f"个性化类比：用「{analogy.domain}」的「{analogy.familiar_concept}」"
            f"解释「{analogy.target_concept}」；类比边界：{analogy.boundary}"
        )
    if personalization.interest is not None:
        interest = personalization.interest
        lines.append(
            f"兴趣探索：{interest.exploring}；{interest.return_cue}"
        )
    depth = personalization.prerequisite_depth
    depth_line = f"深度控制：{DEPTH_LABELS[depth.depth]}（{depth.reason}）"
    if depth.deferred_topics:
        depth_line += f"；暂缓深入：{'、'.join(depth.deferred_topics)}"
    lines.append(depth_line)
    performance = decision.performance
    concept_reason = (
        f"；概念归因：{performance.concept_attribution}"
        f"（{performance.concept_attribution_reason}）"
        if performance.concept_attribution_reason
        else f"；概念归因：{performance.concept_attribution}"
    )
    lines.append(
        f"表现调整：{_consecutive_wrong_text(performance)}"
        f"（范围：{performance.wrong_scope}{concept_reason}）；"
        "一次答对不等于掌握，不宣称掌握；"
        f"提示证据：{', '.join(performance.hint_states) or '无记录'}"
        f"（{performance.hint_limit}），不宣称独立表现。"
    )
    if performance.blockage.reviewed:
        cause_label = (
            BLOCKAGE_CAUSE_LABELS[performance.blockage.cause]
            if performance.blockage.cause is not None
            else "尚未区分"
        )
        lines.append(
            f"受阻复核：{cause_label}；最小辨别："
            f"{performance.blockage.minimal_distinguisher}"
        )
    if performance.revision is not None:
        revision = performance.revision
        lines.append(
            f"修正解释：先前判断「{revision.previous_hypothesis}」"
            f"已按当前明确证据更正为：{revision.revised_explanation}"
            f"（当前明确证据：{WHITESPACE_JOIN.join(revision.evidence)}；"
            "历史只作线索）"
        )
    if decision.control.read_only:
        lines.append(
            "本轮只读：本轮不写入学习记录；是否练习、讲解或暂停，"
            "以【本次问题】中用户的当前明确要求为准。"
        )
    if decision.control.answer_first:
        lines.append(
            "若用户本轮明确要求直接答案或只要建议，则本轮先直接给出答案或建议，"
            "再按需要解释；否则以【本次问题】中用户的当前明确要求为准。"
        )
    return "\n".join(lines)

__all__ = [
    "BLOCKAGE_CAUSE_LABELS",
    "BLOCKAGE_MINIMAL_QUESTION",
    "CURRENT_EXPLICIT_EVIDENCE_PRIORITY",
    "DEPTH_LABELS",
    "DIRECTION_MINIMAL_QUESTION",
    "HISTORY_CLUE_ROLE",
    "INTENT_LABELS",
    "INTERVENTIONS",
    "INTERVENTION_LABELS",
    "PERSPECTIVES",
    "PERSPECTIVE_LABELS",
    "SECTION_TEACHING_DECISION",
    "SAME_THREAD_WRONG_IS_NOT_SAME_CONCEPT",
    "AnalogyDecision",
    "AttemptFact",
    "BlockageCause",
    "BlockageDecision",
    "BlockageEvidence",
    "DepthDecision",
    "DepthLevel",
    "DirectionDecision",
    "EvidenceFact",
    "GoalFact",
    "HypothesisFact",
    "ImmediateIntent",
    "InterestRoute",
    "Intervention",
    "InterventionDecision",
    "LearnerControl",
    "LocalGuidance",
    "PerformanceDecision",
    "PersonalizationDecision",
    "Perspective",
    "PrerequisiteFact",
    "PriorKnowledgeFact",
    "RevisionDecision",
    "TeachingDecision",
    "TeachingSituation",
    "decide_from_learning_context",
    "decide_teaching",
    "detect_learner_control",
    "render_teaching_decision",
    "situation_from_learning_context",
]
