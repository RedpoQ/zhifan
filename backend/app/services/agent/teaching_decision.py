"""Deterministic dual-view teaching decision contract (P0-C1, #805).

This module owns the structured decision the course-correction contract asks
for: global learning navigation and contextual task coaching stand side by side,
a direction decision names the most worthwhile next step with its basis and
uncertainty, personalisation keeps analogies bounded and interest detours
returnable, and performance adjustment distinguishes problem statement,
prerequisite, understanding and execution without turning one correct answer
into mastery.

It is pure: every input is structured fact; the same situation yields the same
decision and the same rendered text. It never calls a model and never writes.
The dedicated correction path in ``teaching.py`` keeps its own fixed-count rule
for formal wrong-answer correction; this module neither copies that rule nor
extends it to global dialogue. Hint evidence is read through the three-way
states owned by ``app.models.hint_state``.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, fields, is_dataclass
from enum import StrEnum

from app.models.hint_state import (
    HINT_STATE_NOT_RECORDED,
    HINT_STATE_SHOWN,
    HINT_STATE_UNKNOWN,
    HINT_STATES,
)
from app.services.agent.teaching import TeachingMode, effective_teaching_mode

SECTION_TEACHING_DECISION = (
    "【教学决策（确定性契约，按已知事实生成；当轮用户明确要求优先）】"
)
WHITESPACE_JOIN = "；"


class Perspective(StrEnum):
    GLOBAL_NAVIGATION = "global_navigation"
    CONTEXTUAL_COACHING = "contextual_coaching"


class Intervention(StrEnum):
    CONTRAST = "contrast"
    DEMONSTRATION = "demonstration"
    EXPLANATION = "explanation"
    VISUALIZATION = "visualization"
    HINT = "hint"
    INDEPENDENT_ATTEMPT = "independent_attempt"
    NO_INTERVENTION = "no_intervention"


class BlockageCause(StrEnum):
    PROBLEM_STATEMENT = "problem_statement"
    PREREQUISITE_KNOWLEDGE = "prerequisite_knowledge"
    UNDERSTANDING = "understanding"
    EXECUTION = "execution"


class ImmediateIntent(StrEnum):
    DEFAULT = "default"
    DIRECT_ANSWER = "direct_answer"
    STEP_BY_STEP = "step_by_step"
    SELF_ATTEMPT_FIRST = "self_attempt_first"
    NO_HINTS = "no_hints"
    ADVICE_ONLY = "advice_only"
    NO_PRACTICE = "no_practice"
    PAUSE_OR_STOP = "pause_or_stop"
    DECLINE = "decline"
    EXPLORE_INTEREST = "explore_interest"


class DepthLevel(StrEnum):
    FOUNDATION = "foundation"
    TARGETED = "targeted"
    ADVANCED = "advanced"


PERSPECTIVES: tuple[Perspective, ...] = (
    Perspective.GLOBAL_NAVIGATION,
    Perspective.CONTEXTUAL_COACHING,
)
PERSPECTIVE_LABELS = {
    Perspective.GLOBAL_NAVIGATION: "全局学习导航",
    Perspective.CONTEXTUAL_COACHING: "局部任务指导",
}
INTERVENTIONS: tuple[Intervention, ...] = tuple(Intervention)
INTERVENTION_LABELS = {
    Intervention.CONTRAST: "对照",
    Intervention.DEMONSTRATION: "示范",
    Intervention.EXPLANATION: "讲解",
    Intervention.VISUALIZATION: "可视化",
    Intervention.HINT: "提示",
    Intervention.INDEPENDENT_ATTEMPT: "独立尝试",
    Intervention.NO_INTERVENTION: "暂不介入",
}
BLOCKAGE_CAUSE_LABELS = {
    BlockageCause.PROBLEM_STATEMENT: "题面",
    BlockageCause.PREREQUISITE_KNOWLEDGE: "前置知识",
    BlockageCause.UNDERSTANDING: "理解",
    BlockageCause.EXECUTION: "执行",
}
DEPTH_LABELS = {
    DepthLevel.FOUNDATION: "先补基础",
    DepthLevel.TARGETED: "按当前目标",
    DepthLevel.ADVANCED: "可深入",
}
INTENT_LABELS = {
    ImmediateIntent.DEFAULT: "未指定即时控制",
    ImmediateIntent.DIRECT_ANSWER: "直接给答案",
    ImmediateIntent.STEP_BY_STEP: "一步一步带做",
    ImmediateIntent.SELF_ATTEMPT_FIRST: "先自己尝试",
    ImmediateIntent.NO_HINTS: "暂时不要提示",
    ImmediateIntent.ADVICE_ONLY: "只要建议或讲解",
    ImmediateIntent.NO_PRACTICE: "不做题",
    ImmediateIntent.PAUSE_OR_STOP: "暂停或结束指导",
    ImmediateIntent.DECLINE: "拒绝指导",
    ImmediateIntent.EXPLORE_INTEREST: "顺着兴趣探索",
}

SAME_THREAD_WRONG_IS_NOT_SAME_CONCEPT = (
    "same_thread_consecutive_wrong_is_not_same_concept_wrong"
)
CURRENT_EXPLICIT_EVIDENCE_PRIORITY = "current_explicit_evidence_over_history_clue"
HISTORY_CLUE_ROLE = "clue_only"
BLOCKAGE_MINIMAL_QUESTION = (
    "你现在主要卡在哪一步：题面没读懂、前置知识不够、"
    "没理解概念，还是知道怎么做但执行出错？"
)
DIRECTION_MINIMAL_QUESTION = "你现在最想学会或最想解决的一件事是什么？"

_GOAL_NAME_KEY = re.compile(r"[^a-z0-9\u4e00-\u9fff]+")
_STEP_BY_STEP = re.compile(r"一步一步|一步步|分步带我|带我一步步|step by step", re.I)
_SELF_ATTEMPT_FIRST = re.compile(
    r"(?:先)?让我自己(?:试|尝试|做|想)|我先(?:自己)?(?:试|尝试)|"
    r"我自己(?:来|试)|let me try",
    re.I,
)
_NO_HINTS = re.compile(
    r"(?:暂时)?(?:不要|别|先别|不用|不需要)(?:给)?提示|不许提示|no hints?",
    re.I,
)
_ADVICE_ONLY = re.compile(
    r"只要建议|只给建议|给点建议|只问建议|advice only|只要讲解|直接讲解|只讲解",
    re.I,
)
_NO_PRACTICE = re.compile(
    r"不做题|不要做题|别让我做题|不要出题|别出题|不要练习|不想练习|"
    r"别考我|不要考我|no practice|不要提问",
    re.I,
)
_PAUSE_OR_STOP = re.compile(
    r"(?:先)?暂停|先停一下|停一下|结束(?:指导|练习)?|停止(?:指导|练习)?|"
    r"先不用教|pause|stop",
    re.I,
)
_DECLINE = re.compile(r"不想(?:学|做|练|被教)|拒绝|别教我|不用你教|no thanks", re.I)
_ASKS_DIRECTION = re.compile(
    r"下一步|接下来(?:学|做)|该学什么|该做什么|学什么好|先学什么|"
    r"从哪(?:里)?开始|学习方向|怎么安排|方向不明|"
    r"what should i (?:learn|do) next",
    re.I,
)
_INTEREST_CUE = re.compile(r"顺便|顺带|好奇|兴趣|探索|逛逛|先了解|想了解|想看看")
_INTEREST_TOPIC = re.compile(
    r"(?:探索|看看|了解一下?|学一下?|逛逛|研究一下?)\s*"
    r"([A-Za-z0-9\u4e00-\u9fff+#._-]{1,24})"
)
_MESSAGE_BLOCKAGE = {
    BlockageCause.PROBLEM_STATEMENT: re.compile(
        r"题面|题目.{0,6}(?:没读懂|看不懂|不理解|不清楚)|没看懂题|题意"
    ),
    BlockageCause.PREREQUISITE_KNOWLEDGE: re.compile(
        r"前置|基础.{0,4}(?:不会|忘了|不牢)|还没学"
    ),
    BlockageCause.UNDERSTANDING: re.compile(
        r"听不懂|不理解|看不懂(?:讲解|概念)|讲不明白|没明白"
    ),
    BlockageCause.EXECUTION: re.compile(
        r"知道(?:怎么做|思路).{0,8}(?:但|却|还是).{0,6}(?:错|算错|写错|手滑|执行)|"
        r"步骤.{0,4}写错"
    ),
}
_BLOCKED = re.compile(r"卡住|不会做|做不下去|又错了|还是不会|连续.{0,4}错")


@dataclass(frozen=True, slots=True)
class GoalFact:
    name: str
    deadline: str | None = None


@dataclass(frozen=True, slots=True)
class PrerequisiteFact:
    name: str
    status: str = "unknown"


@dataclass(frozen=True, slots=True)
class AttemptFact:
    attempt_id: str
    question_id: str | None = None
    thread_id: str | None = None
    unit_id: str | None = None
    concept_id: str | None = None
    stem: str | None = None
    user_answer: str | None = None
    result: str = "unknown"
    hint_state: str = HINT_STATE_UNKNOWN
    occurred_at: str | None = None


@dataclass(frozen=True, slots=True)
class PriorKnowledgeFact:
    domain: str
    familiar_concept: str
    target_concept: str
    shared_property: str = ""
    non_transferable: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class BlockageEvidence:
    problem_statement_unclear: bool = False
    prerequisite_gap: bool = False
    understanding_gap: bool = False
    execution_slip: bool = False
    learner_blocked: bool = False


@dataclass(frozen=True, slots=True)
class EvidenceFact:
    summary: str
    source: str = "current_explicit"
    stance: str = "supports"
    key: str = ""


@dataclass(frozen=True, slots=True)
class HypothesisFact:
    statement: str
    key: str = ""


@dataclass(frozen=True, slots=True)
class TeachingSituation:
    learner_message: str = ""
    goals: tuple[GoalFact, ...] = ()
    existing_capabilities: tuple[str, ...] = ()
    prerequisites: tuple[PrerequisiteFact, ...] = ()
    current_practice: tuple[str, ...] = ()
    interests: tuple[str, ...] = ()
    thread_task: str | None = None
    material_topic: str | None = None
    unread_range: str | None = None
    attempts: tuple[AttemptFact, ...] = ()
    prior_knowledge: tuple[PriorKnowledgeFact, ...] = ()
    blockage_evidence: BlockageEvidence | None = None
    previous_hypothesis: HypothesisFact | None = None
    revised_explanation: str | None = None
    current_evidence: tuple[EvidenceFact, ...] = ()
    history_clues: tuple[str, ...] = ()
    asks_for_direction: bool | None = None
    interest_focus: str | None = None
    lesson_topic: str | None = None
    desired_depth: str = DepthLevel.TARGETED.value
    advanced_topics: tuple[str, ...] = ()
    mainline: str | None = None


@dataclass(frozen=True, slots=True)
class LearnerControl:
    intent: ImmediateIntent
    matched: tuple[ImmediateIntent, ...]
    read_only: bool
    practice_allowed: bool
    hints_allowed: bool
    answer_first: bool
    interest_focus: str | None = None


@dataclass(frozen=True, slots=True)
class DirectionDecision:
    state: str
    next_step: str
    basis: tuple[str, ...]
    uncertainty: tuple[str, ...]
    question: str | None


@dataclass(frozen=True, slots=True)
class LocalGuidance:
    task: str | None
    material_topic: str | None
    unread_range: str | None
    must_not_assume_unread: bool


@dataclass(frozen=True, slots=True)
class InterventionDecision:
    intervention: Intervention
    allowed: tuple[Intervention, ...]
    reason: str
    answer_first: bool
    withhold_answer: bool


@dataclass(frozen=True, slots=True)
class AnalogyDecision:
    domain: str
    familiar_concept: str
    target_concept: str
    shared_property: str
    boundary: str


@dataclass(frozen=True, slots=True)
class DepthDecision:
    depth: DepthLevel
    prerequisites_required: tuple[str, ...]
    missing_or_unknown: tuple[str, ...]
    deferred_topics: tuple[str, ...]
    reason: str


@dataclass(frozen=True, slots=True)
class InterestRoute:
    exploring: str
    mainline: str | None
    return_cue: str


@dataclass(frozen=True, slots=True)
class PersonalizationDecision:
    analogy: AnalogyDecision | None
    prerequisite_depth: DepthDecision
    interest: InterestRoute | None


@dataclass(frozen=True, slots=True)
class BlockageDecision:
    reviewed: bool
    cause: BlockageCause | None
    candidates: tuple[BlockageCause, ...]
    minimal_distinguisher: str
    single_question: str | None
    evidence: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RevisionDecision:
    previous_hypothesis: str
    revised_explanation: str
    evidence: tuple[str, ...]
    history_role: str


@dataclass(frozen=True, slots=True)
class PerformanceDecision:
    consecutive_wrong: int
    wrong_scope: str
    concept_attribution: str
    concept_attribution_reason: str | None
    mastery_claimed: bool
    single_correct_is_mastery: bool
    independence_claimed: bool
    hint_states: tuple[str, ...]
    hint_limit: str
    blockage: BlockageDecision
    revision: RevisionDecision | None
    evidence_priority: str


@dataclass(frozen=True, slots=True)
class TeachingDecision:
    perspectives: tuple[Perspective, ...]
    focus: str
    direction: DirectionDecision
    local_guidance: LocalGuidance
    intervention: InterventionDecision
    personalization: PersonalizationDecision
    performance: PerformanceDecision
    control: LearnerControl
    question: str | None
    question_about: str | None
    forced_goal_creation: bool
    forced_assessment: bool
    forced_task_tree: bool
    forced_setup: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return _plain(self)


def _plain(value: object) -> object:
    if isinstance(value, StrEnum):
        return value.value
    if is_dataclass(value) and not isinstance(value, type):
        return {
            field.name: _plain(getattr(value, field.name))
            for field in fields(value)
        }
    if isinstance(value, (tuple, list)):
        return [_plain(item) for item in value]
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    return value


def detect_learner_control(
    learner_message: str, *, interest_focus: str | None = None
) -> LearnerControl:
    """Read explicit turn-local control from the learner's own words.

    Direct-answer wording stays owned by ``teaching.effective_teaching_mode``;
    the remaining explicit controls are turn-local flags and never a learner
    type. Every matched control is kept, while the primary label follows the
    strongest override of the default teaching stance.
    """

    message = learner_message or ""
    matched: list[ImmediateIntent] = []
    direct = effective_teaching_mode(TeachingMode.GUIDED, message)
    if direct is TeachingMode.DIRECT_ANSWER:
        matched.append(ImmediateIntent.DIRECT_ANSWER)
    if _STEP_BY_STEP.search(message):
        matched.append(ImmediateIntent.STEP_BY_STEP)
    if _SELF_ATTEMPT_FIRST.search(message):
        matched.append(ImmediateIntent.SELF_ATTEMPT_FIRST)
    if _NO_HINTS.search(message):
        matched.append(ImmediateIntent.NO_HINTS)
    if _ADVICE_ONLY.search(message):
        matched.append(ImmediateIntent.ADVICE_ONLY)
    if _NO_PRACTICE.search(message):
        matched.append(ImmediateIntent.NO_PRACTICE)
    if _PAUSE_OR_STOP.search(message):
        matched.append(ImmediateIntent.PAUSE_OR_STOP)
    if _DECLINE.search(message):
        matched.append(ImmediateIntent.DECLINE)
    detected_focus = interest_focus
    if _INTEREST_CUE.search(message):
        matched.append(ImmediateIntent.EXPLORE_INTEREST)
        if not detected_focus:
            found = _INTEREST_TOPIC.search(message)
            if found:
                detected_focus = found.group(1).strip()
    precedence = (
        ImmediateIntent.PAUSE_OR_STOP,
        ImmediateIntent.DECLINE,
        ImmediateIntent.DIRECT_ANSWER,
        ImmediateIntent.ADVICE_ONLY,
        ImmediateIntent.NO_PRACTICE,
        ImmediateIntent.SELF_ATTEMPT_FIRST,
        ImmediateIntent.STEP_BY_STEP,
        ImmediateIntent.NO_HINTS,
        ImmediateIntent.EXPLORE_INTEREST,
    )
    primary = next(
        (item for item in precedence if item in matched), ImmediateIntent.DEFAULT
    )
    if not matched:
        matched_list: tuple[ImmediateIntent, ...] = ()
    else:
        order = {item: index for index, item in enumerate(precedence)}
        matched_list = tuple(sorted(set(matched), key=lambda item: order[item]))
    pause_or_decline = (
        ImmediateIntent.PAUSE_OR_STOP in matched
        or ImmediateIntent.DECLINE in matched
    )
    no_practice = (
        pause_or_decline
        or ImmediateIntent.NO_PRACTICE in matched
        or ImmediateIntent.ADVICE_ONLY in matched
        or ImmediateIntent.DIRECT_ANSWER in matched
    )
    read_only = (
        pause_or_decline
        or ImmediateIntent.NO_PRACTICE in matched
        or ImmediateIntent.ADVICE_ONLY in matched
    )
    hints_allowed = not (
        pause_or_decline
        or ImmediateIntent.NO_HINTS in matched
        or ImmediateIntent.DIRECT_ANSWER in matched
        or ImmediateIntent.ADVICE_ONLY in matched
    )
    answer_first = (
        ImmediateIntent.DIRECT_ANSWER in matched
        or ImmediateIntent.ADVICE_ONLY in matched
    )
    return LearnerControl(
        intent=primary,
        matched=matched_list,
        read_only=read_only,
        practice_allowed=not no_practice,
        hints_allowed=hints_allowed,
        answer_first=answer_first,
        interest_focus=detected_focus,
    )


def _asks_direction(situation: TeachingSituation) -> bool:
    if situation.asks_for_direction is not None:
        return situation.asks_for_direction
    return bool(_ASKS_DIRECTION.search(situation.learner_message or ""))


def _blockage_evidence(situation: TeachingSituation) -> BlockageEvidence:
    message = situation.learner_message or ""
    detected = BlockageEvidence(
        problem_statement_unclear=bool(
            _MESSAGE_BLOCKAGE[BlockageCause.PROBLEM_STATEMENT].search(message)
        ),
        prerequisite_gap=bool(
            _MESSAGE_BLOCKAGE[BlockageCause.PREREQUISITE_KNOWLEDGE].search(message)
        ),
        understanding_gap=bool(
            _MESSAGE_BLOCKAGE[BlockageCause.UNDERSTANDING].search(message)
        ),
        execution_slip=bool(
            _MESSAGE_BLOCKAGE[BlockageCause.EXECUTION].search(message)
        ),
        learner_blocked=bool(_BLOCKED.search(message)),
    )
    given = situation.blockage_evidence
    if given is None:
        return detected
    return BlockageEvidence(
        problem_statement_unclear=(
            given.problem_statement_unclear or detected.problem_statement_unclear
        ),
        prerequisite_gap=given.prerequisite_gap or detected.prerequisite_gap,
        understanding_gap=given.understanding_gap or detected.understanding_gap,
        execution_slip=given.execution_slip or detected.execution_slip,
        learner_blocked=given.learner_blocked or detected.learner_blocked,
    )


def _ordered_attempts(attempts: tuple[AttemptFact, ...]) -> list[AttemptFact]:
    if any(attempt.occurred_at for attempt in attempts):
        return sorted(
            attempts,
            key=lambda attempt: (
                attempt.occurred_at or "",
                attempt.attempt_id,
            ),
            reverse=True,
        )
    return list(attempts)


def _consecutive_wrong(ordered: list[AttemptFact]) -> list[AttemptFact]:
    prefix: list[AttemptFact] = []
    for attempt in ordered:
        if attempt.result != "wrong":
            break
        prefix.append(attempt)
    return prefix


def _wrong_scope(wrong: list[AttemptFact]) -> str:
    if not wrong:
        return "none"
    question_ids = {attempt.question_id for attempt in wrong if attempt.question_id}
    if len(question_ids) == 1 and all(attempt.question_id for attempt in wrong):
        return "same_question"
    thread_ids = {attempt.thread_id for attempt in wrong if attempt.thread_id}
    if len(thread_ids) == 1 and all(attempt.thread_id for attempt in wrong):
        return "same_thread"
    return "mixed"


def _concept_attribution(
    wrong: list[AttemptFact], scope: str
) -> tuple[str, str | None]:
    if not wrong:
        return "unknown", None
    concept_ids = {attempt.concept_id for attempt in wrong if attempt.concept_id}
    if len(concept_ids) == 1 and all(attempt.concept_id for attempt in wrong):
        return "same_concept", None
    if scope in {"same_thread", "mixed"}:
        return "unknown", SAME_THREAD_WRONG_IS_NOT_SAME_CONCEPT
    return "unknown", "no_explicit_concept_evidence"


def _decide_blockage(
    situation: TeachingSituation,
    evidence: BlockageEvidence,
    wrong: list[AttemptFact],
) -> BlockageDecision:
    causes: list[BlockageCause] = []
    facts: list[str] = []
    if evidence.problem_statement_unclear:
        causes.append(BlockageCause.PROBLEM_STATEMENT)
        facts.append("题面或题目要求不清楚")
    if evidence.prerequisite_gap:
        causes.append(BlockageCause.PREREQUISITE_KNOWLEDGE)
        facts.append("前置知识存在缺口")
    if evidence.understanding_gap:
        causes.append(BlockageCause.UNDERSTANDING)
        facts.append("概念理解尚未到位")
    if evidence.execution_slip:
        causes.append(BlockageCause.EXECUTION)
        facts.append("理解但执行步骤出错")
    explicit_flags = (
        evidence.learner_blocked
        or evidence.problem_statement_unclear
        or evidence.prerequisite_gap
        or evidence.understanding_gap
        or evidence.execution_slip
    )
    repeated = len(wrong) >= 2
    reviewed = explicit_flags or repeated
    if not reviewed:
        return BlockageDecision(
            reviewed=False,
            cause=None,
            candidates=(),
            minimal_distinguisher="none",
            single_question=None,
            evidence=(),
        )
    missing_prerequisites = [
        item.name for item in situation.prerequisites if item.status != "known"
    ]
    if missing_prerequisites and BlockageCause.PREREQUISITE_KNOWLEDGE not in causes:
        causes.append(BlockageCause.PREREQUISITE_KNOWLEDGE)
        facts.append(f"前置知识未确认：{'、'.join(missing_prerequisites)}")
    if repeated:
        facts.append(f"最近连续判错 {len(wrong)} 次（仅说明受阻，不归因为同概念错误）")
    if len(causes) == 1:
        cause = causes[0]
        action = {
            BlockageCause.PROBLEM_STATEMENT: Intervention.CONTRAST,
            BlockageCause.PREREQUISITE_KNOWLEDGE: Intervention.DEMONSTRATION,
            BlockageCause.UNDERSTANDING: Intervention.EXPLANATION,
            BlockageCause.EXECUTION: Intervention.HINT,
        }[cause]
        return BlockageDecision(
            reviewed=True,
            cause=cause,
            candidates=tuple(causes),
            minimal_distinguisher=action.value,
            single_question=None,
            evidence=tuple(facts),
        )
    return BlockageDecision(
        reviewed=True,
        cause=None,
        candidates=tuple(causes),
        minimal_distinguisher="single_question",
        single_question=BLOCKAGE_MINIMAL_QUESTION,
        evidence=tuple(facts),
    )


def _choose_goal(goals: tuple[GoalFact, ...]) -> GoalFact | None:
    if not goals:
        return None
    return min(
        goals,
        key=lambda goal: (
            goal.deadline is None,
            goal.deadline or "",
            _GOAL_NAME_KEY.sub("", goal.name.lower()),
            goal.name,
        ),
    )


def _decide_direction(
    situation: TeachingSituation,
    control: LearnerControl,
    blockage_question: str | None,
) -> DirectionDecision:
    asks_direction = _asks_direction(situation)
    allow_question = (
        asks_direction
        and blockage_question is None
        and not control.read_only
        and control.intent is not ImmediateIntent.DIRECT_ANSWER
    )
    basis: list[str] = []
    uncertainty: list[str] = []
    question: str | None = None
    state = "clear"
    chosen = _choose_goal(situation.goals)
    if chosen is not None:
        if chosen.deadline:
            next_step = f"围绕目标《{chosen.name}》先推进一步（截止 {chosen.deadline}）"
            basis.append(f"目标《{chosen.name}》有最近截止日期 {chosen.deadline}")
            state = "clear"
        else:
            next_step = f"围绕目标《{chosen.name}》先做一步可验证的练习"
            basis.append(f"已有保存的目标《{chosen.name}》")
            state = "clear" if len(situation.goals) == 1 else "unclear"
        if situation.current_practice:
            next_step += f"：{situation.current_practice[0]}"
            basis.append(f"当前实践记录：{situation.current_practice[0]}")
        elif situation.thread_task:
            next_step += f"：{situation.thread_task}"
            basis.append(f"当前线程任务：{situation.thread_task}")
        else:
            next_step += "，从一个最小可验证的小问题开始"
            basis.append("没有可用的当前实践记录，先选最小一步")
        if situation.existing_capabilities:
            basis.append(f"已知能力：{'、'.join(situation.existing_capabilities)}")
        missing = [
            item.name for item in situation.prerequisites if item.status != "known"
        ]
        if missing:
            basis.append(f"前置知识未确认：{'、'.join(missing)}")
            uncertainty.append(f"不确定前置知识「{'、'.join(missing)}」是否已具备")
        if not situation.existing_capabilities:
            uncertainty.append("还没有可用的已确认能力证据")
        if len(situation.goals) > 1 and all(
            goal.deadline is None for goal in situation.goals
        ):
            uncertainty.append("多个目标都没有截止日期，无法确定优先级")
            if allow_question:
                names = "、".join(goal.name for goal in situation.goals)
                question = (
                    f"这几个目标（{names}）里，哪一个有最近的截止时间或最想先推进？"
                )
        elif (
            allow_question
            and chosen.deadline is None
            and not situation.current_practice
            and not situation.thread_task
        ):
            question = (
                f"围绕《{chosen.name}》，你最近想先解决的一个具体问题或截止时间是什么？"
            )
    elif situation.current_practice or situation.thread_task:
        practice = (
            situation.current_practice[0]
            if situation.current_practice
            else situation.thread_task or ""
        )
        next_step = f"先完成当前实践的一步：{practice}，并确认它服务的目标"
        basis.append(f"没有已保存目标；有当前实践：{practice}")
        uncertainty.append("没有已保存目标或期限，方向依赖当前实践")
        state = "unclear"
    elif situation.interests:
        interest = situation.interests[0]
        next_step = f"先从兴趣「{interest}」做一次小探索，并保留返回主线的问题"
        basis.append(f"没有已保存目标；已知兴趣：{'、'.join(situation.interests)}")
        uncertainty.append("没有已保存目标或期限，方向来自兴趣假设")
        state = "unclear"
        if allow_question and len(situation.interests) > 1:
            names = "、".join(situation.interests)
            question = f"这几个兴趣（{names}）里，先探索哪一个，或它们服务于什么目标？"
    elif asks_direction:
        next_step = "先澄清一个会影响方向的问题，再决定下一步"
        basis.append("没有已保存目标、兴趣或当前实践记录")
        uncertainty.append("缺少目标、期限、已有能力与当前实践")
        state = "unclear"
        if allow_question:
            question = DIRECTION_MINIMAL_QUESTION
    else:
        next_step = "先回应本轮具体问题；全局方向仍缺目标、期限与实践记录"
        basis.append("没有已保存的全局目标或实践记录")
        uncertainty.append("缺少目标、期限、已有能力与当前实践，不据此假设方向")
        state = "unclear"
    return DirectionDecision(
        state=state,
        next_step=next_step,
        basis=tuple(basis),
        uncertainty=tuple(uncertainty),
        question=question,
    )


def _decide_depth(situation: TeachingSituation) -> DepthDecision:
    required = tuple(item.name for item in situation.prerequisites)
    missing = tuple(
        item.name for item in situation.prerequisites if item.status != "known"
    )
    requested = situation.desired_depth
    if requested not in {level.value for level in DepthLevel}:
        requested = DepthLevel.TARGETED.value
    if missing:
        depth = DepthLevel.FOUNDATION
        reason = (
            f"前置知识未确认：{'、'.join(missing)}；先补到能支撑当前目标，"
            "暂不深入高级细节"
        )
        deferred = tuple(situation.advanced_topics)
    elif required:
        depth = DepthLevel(requested)
        reason = f"前置知识已确认：{'、'.join(required)}；可按当前目标控制深度"
        if depth is DepthLevel.ADVANCED and situation.advanced_topics:
            reason += f"，可深入{'、'.join(situation.advanced_topics)}"
        deferred = ()
    else:
        depth = DepthLevel(requested)
        reason = "没有登记的前置判断；按当前问题所需深度作答，不默认扩展到更深内容"
        deferred = ()
    return DepthDecision(
        depth=depth,
        prerequisites_required=required,
        missing_or_unknown=missing,
        deferred_topics=deferred,
        reason=reason,
    )


def _decide_analogy(
    situation: TeachingSituation, control: LearnerControl
) -> AnalogyDecision | None:
    if not situation.prior_knowledge:
        return None
    message = situation.learner_message or ""
    corpus = " ".join(
        part
        for part in (
            message,
            situation.lesson_topic,
            situation.thread_task,
            situation.material_topic,
            control.interest_focus,
        )
        if part
    ).lower()
    cue = any(word in message for word in ("类比", "就像", "用我熟悉", "用熟悉的"))
    chosen: PriorKnowledgeFact | None = None
    for fact in situation.prior_knowledge:
        if (
            cue
            or fact.target_concept.lower() in corpus
            or fact.domain.lower() in corpus
        ):
            chosen = fact
            break
    if chosen is None:
        return None
    shared = chosen.shared_property or "可迁移的那一部分"
    if chosen.non_transferable:
        limits = "、".join(chosen.non_transferable)
    else:
        limits = f"{chosen.domain}的其他规则"
    boundary = (
        f"类比只对应「{chosen.target_concept}」的「{shared}」；"
        f"{limits}在{chosen.domain}里的设定不适用于真实系统，"
        "不能据此推断真实规则。"
    )
    return AnalogyDecision(
        domain=chosen.domain,
        familiar_concept=chosen.familiar_concept,
        target_concept=chosen.target_concept,
        shared_property=shared,
        boundary=boundary,
    )


def _decide_interest(
    situation: TeachingSituation, control: LearnerControl
) -> InterestRoute | None:
    focus = control.interest_focus or situation.interest_focus
    exploring = (
        focus is not None
        or control.intent is ImmediateIntent.EXPLORE_INTEREST
        or (not situation.goals and bool(situation.interests))
    )
    if not exploring:
        return None
    topic = focus
    if not topic and situation.interests:
        topic = situation.interests[0]
    if not topic:
        topic = "学习者提到的兴趣方向"
    mainline = (
        situation.mainline
        or situation.thread_task
        or situation.lesson_topic
        or situation.material_topic
    )
    if mainline:
        return_cue = f"探索结束后返回主线：{mainline}"
    else:
        return_cue = "探索结束后先问学习者是否回到原任务（本次没有记录主线）"
    return InterestRoute(
        exploring=topic,
        mainline=mainline,
        return_cue=return_cue,
    )


def _allowed_interventions(control: LearnerControl) -> tuple[Intervention, ...]:
    if control.intent in {ImmediateIntent.PAUSE_OR_STOP, ImmediateIntent.DECLINE}:
        return (Intervention.NO_INTERVENTION,)
    allowed: list[Intervention] = []
    for item in INTERVENTIONS:
        if item is Intervention.NO_INTERVENTION:
            continue
        if item is Intervention.INDEPENDENT_ATTEMPT and not control.practice_allowed:
            continue
        if item is Intervention.HINT and not (
            control.practice_allowed and control.hints_allowed
        ):
            continue
        allowed.append(item)
    allowed.append(Intervention.NO_INTERVENTION)
    return tuple(allowed)


def _decide_intervention(
    situation: TeachingSituation,
    control: LearnerControl,
    blockage: BlockageDecision,
    interest: InterestRoute | None,
) -> InterventionDecision:
    allowed = _allowed_interventions(control)
    if control.intent in {ImmediateIntent.PAUSE_OR_STOP, ImmediateIntent.DECLINE}:
        primary = Intervention.NO_INTERVENTION
        reason = "学习者明确暂停、结束或拒绝本轮指导"
    elif control.intent is ImmediateIntent.DIRECT_ANSWER:
        primary = Intervention.EXPLANATION
        reason = "学习者明确要求直接答案，先直接给足、不再劝阻"
    elif control.intent is ImmediateIntent.ADVICE_ONLY:
        primary = Intervention.EXPLANATION
        reason = "学习者只要建议或讲解，保持只读、不布置练习"
    elif control.intent is ImmediateIntent.NO_PRACTICE:
        primary = Intervention.EXPLANATION
        reason = "学习者明确不做题，只回应或讲解、不考查"
    elif control.intent is ImmediateIntent.SELF_ATTEMPT_FIRST:
        primary = Intervention.INDEPENDENT_ATTEMPT
        reason = "学习者要求先自己尝试，保留尝试权"
    elif control.intent is ImmediateIntent.STEP_BY_STEP:
        primary = Intervention.DEMONSTRATION
        reason = "学习者要求一步一步带做"
    elif blockage.reviewed and blockage.cause is not None:
        primary = Intervention(blockage.minimal_distinguisher)
        label = BLOCKAGE_CAUSE_LABELS[blockage.cause]
        reason = f"连续受阻的现有证据指向{label}，选择对应的最小干预"
    elif blockage.reviewed:
        primary = Intervention.EXPLANATION
        reason = "受阻原因尚未区分，先用一个最小辨别问题确认，不急着换讲法"
    elif interest is not None:
        primary = Intervention.EXPLANATION
        reason = f"顺着兴趣「{interest.exploring}」探索，同时保留返回主线线索"
    elif situation.unread_range:
        primary = Intervention.EXPLANATION
        reason = "当前只看到部分材料，答案须限定在已读范围并说明未读范围"
    else:
        primary = Intervention.EXPLANATION
        reason = "默认先回应与讲解，保持干预方式可选"
    if primary not in allowed:
        primary = allowed[0]
    return InterventionDecision(
        intervention=primary,
        allowed=allowed,
        reason=reason,
        answer_first=control.answer_first,
        withhold_answer=(
            primary in {Intervention.HINT, Intervention.INDEPENDENT_ATTEMPT}
            and not control.answer_first
        ),
    )


def _decide_revision(situation: TeachingSituation) -> RevisionDecision | None:
    current = [
        item
        for item in situation.current_evidence
        if item.source == "current_explicit"
    ]
    contradictions = [item for item in current if item.stance == "contradicts"]
    previous = situation.previous_hypothesis
    if previous is None or not contradictions:
        return None
    evidence = tuple(item.summary for item in contradictions)
    revised = situation.revised_explanation or (
        f"先前解释「{previous.statement}」不再成立；根据当前明确证据："
        f"{WHITESPACE_JOIN.join(evidence)}"
    )
    return RevisionDecision(
        previous_hypothesis=previous.statement,
        revised_explanation=revised,
        evidence=evidence,
        history_role=HISTORY_CLUE_ROLE,
    )


def _decide_performance(
    situation: TeachingSituation,
) -> PerformanceDecision:
    ordered = _ordered_attempts(situation.attempts)
    wrong = _consecutive_wrong(ordered)
    scope = _wrong_scope(wrong)
    concept, concept_reason = _concept_attribution(wrong, scope)
    blockage = _decide_blockage(
        situation, _blockage_evidence(situation), wrong
    )
    hint_states: list[str] = []
    for attempt in ordered:
        state = (
            attempt.hint_state
            if attempt.hint_state in HINT_STATES
            else HINT_STATE_UNKNOWN
        )
        if state not in hint_states:
            hint_states.append(state)
    if HINT_STATE_SHOWN in hint_states:
        hint_limit = "hint_shown_before_answer"
    elif HINT_STATE_UNKNOWN in hint_states:
        hint_limit = "hint_state_unknown"
    elif HINT_STATE_NOT_RECORDED in hint_states:
        hint_limit = "in_app_record_only_not_independence_proof"
    else:
        hint_limit = "no_attempt_record"
    revision = _decide_revision(situation)
    return PerformanceDecision(
        consecutive_wrong=len(wrong),
        wrong_scope=scope,
        concept_attribution=concept,
        concept_attribution_reason=concept_reason,
        mastery_claimed=False,
        single_correct_is_mastery=False,
        independence_claimed=False,
        hint_states=tuple(hint_states),
        hint_limit=hint_limit,
        blockage=blockage,
        revision=revision,
        evidence_priority=CURRENT_EXPLICIT_EVIDENCE_PRIORITY,
    )


def decide_teaching(situation: TeachingSituation) -> TeachingDecision:
    """Turn structured facts into one deterministic, machine-checkable decision."""

    control = detect_learner_control(
        situation.learner_message, interest_focus=situation.interest_focus
    )
    performance = _decide_performance(situation)
    suppress_question = (
        control.read_only or control.intent is ImmediateIntent.DIRECT_ANSWER
    )
    blockage_question = (
        None if suppress_question else performance.blockage.single_question
    )
    direction = _decide_direction(situation, control, blockage_question)
    if suppress_question:
        direction = DirectionDecision(
            state=direction.state,
            next_step=direction.next_step,
            basis=direction.basis,
            uncertainty=direction.uncertainty,
            question=None,
        )
    question = blockage_question or direction.question
    if blockage_question is not None:
        question_about: str | None = "blockage"
    elif direction.question is not None:
        question_about = "direction"
    else:
        question_about = None
    local = LocalGuidance(
        task=situation.thread_task,
        material_topic=situation.material_topic,
        unread_range=situation.unread_range,
        must_not_assume_unread=bool(situation.unread_range),
    )
    depth = _decide_depth(situation)
    analogy = _decide_analogy(situation, control)
    interest = _decide_interest(situation, control)
    personalization = PersonalizationDecision(
        analogy=analogy,
        prerequisite_depth=depth,
        interest=interest,
    )
    intervention = _decide_intervention(
        situation, control, performance.blockage, interest
    )
    has_local = bool(
        situation.thread_task or situation.material_topic or situation.attempts
    )
    if has_local and (situation.goals or situation.current_practice):
        focus = "both"
    elif has_local:
        focus = Perspective.CONTEXTUAL_COACHING.value
    else:
        focus = Perspective.GLOBAL_NAVIGATION.value
    return TeachingDecision(
        perspectives=PERSPECTIVES,
        focus=focus,
        direction=direction,
        local_guidance=local,
        intervention=intervention,
        personalization=personalization,
        performance=performance,
        control=control,
        question=question,
        question_about=question_about,
        forced_goal_creation=False,
        forced_assessment=False,
        forced_task_tree=False,
        forced_setup=(),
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
    if observed is not None:
        recent = _mapping(observed, "recentAttempts")
        for index, item in enumerate(
            _list(recent.get("items") if recent else None)
        ):
            if isinstance(item, Mapping):
                attempts.append(_attempt_fact(item, index))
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
    return TeachingSituation(
        learner_message=learner_message,
        goals=tuple(goals),
        existing_capabilities=tuple(capabilities),
        current_practice=tuple(practice),
        thread_task=thread_task,
        material_topic=material_topic,
        unread_range=unread_range,
        attempts=tuple(attempts),
        history_clues=tuple(history_clues),
        lesson_topic=material_topic or (_text(thread.get("title")) if thread else None),
        mainline=thread_task or material_topic,
    )


def decide_from_learning_context(
    learning_context: Mapping[str, object] | None, *, learner_message: str = ""
) -> TeachingDecision:
    return decide_teaching(
        situation_from_learning_context(
            learning_context, learner_message=learner_message
        )
    )


def render_teaching_decision(decision: TeachingDecision) -> str:
    """Render the trusted, deterministic decision block for the prompt."""

    lines = [SECTION_TEACHING_DECISION]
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
    lines.append(
        f"本轮干预：{INTERVENTION_LABELS[intervention.intervention]}"
        f"（理由：{intervention.reason}）"
    )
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
        f"表现调整：连续判错 {performance.consecutive_wrong} 次"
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
            f"修正解释：此前「{revision.previous_hypothesis}」不再成立；"
            f"改为：{revision.revised_explanation}"
            f"（当前明确证据：{WHITESPACE_JOIN.join(revision.evidence)}；"
            "历史只作线索）"
        )
    if decision.control.read_only:
        lines.append("本轮只读：尊重拒绝、不做题或只要建议，不布置练习、不考查。")
    if decision.control.answer_first:
        lines.append("本轮先直接给出答案或建议，再按需要解释。")
    return "\n".join(lines)


__all__ = [
    "BLOCKAGE_CAUSE_LABELS",
    "BLOCKAGE_MINIMAL_QUESTION",
    "CURRENT_EXPLICIT_EVIDENCE_PRIORITY",
    "DEPTH_LABELS",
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
