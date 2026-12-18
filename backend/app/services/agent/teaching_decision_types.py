"""Value types, labels and closed vocabularies for the teaching decision contract.

Split from ``teaching_decision.py`` to keep each module focused and inside the
file-size budget; the public owner re-exports every name here.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, fields, is_dataclass
from enum import StrEnum

from app.models.hint_state import HINT_STATE_UNKNOWN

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
    attempts_window_truncated: bool = False
    attempts_window_complete: bool = True
    attempts_window_count: int | None = None
    attempts_window_wrong: int | None = None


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
    deferred: bool = False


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
    consecutive_wrong_max: int | None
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
