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
    RETRIEVAL = "retrieval"
    EXECUTION = "execution"


class RemediationOutcome(StrEnum):
    SWITCH = "switch"
    STILL_WRONG = "still_wrong"
    CORRECT = "correct"


class SocraticTutoringState(StrEnum):
    INACTIVE = "inactive"
    ACTIVE = "active"
    PAUSED_DIRECT_ANSWER = "paused_direct_answer"
    PAUSED_OR_STOPPED = "paused_or_stopped"


class ProgressTrend(StrEnum):
    IMPROVED = "improved"
    NO_PROGRESS = "no_progress"
    NOT_COMPARABLE = "not_comparable"
    SUPPRESSED = "suppressed"


class ImmediateIntent(StrEnum):
    DEFAULT = "default"
    DIRECT_ANSWER = "direct_answer"
    STEP_BY_STEP = "step_by_step"
    SELF_ATTEMPT_FIRST = "self_attempt_first"
    HINT_ONLY = "hint_only"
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


class HelpLevel(StrEnum):
    WAIT = "wait"
    GUIDED_OBSERVATION = "guided_observation"
    DIRECTIONAL_HINT = "directional_hint"
    KEY_KNOWLEDGE = "key_knowledge"
    PARTIAL_DEMONSTRATION = "partial_demonstration"
    FULL_DEMONSTRATION = "full_demonstration"


class HelpVisibility(StrEnum):
    PROVIDED = "provided"
    VIEWED = "viewed"
    SELF_REPORTED = "self_reported"
    UNKNOWN = "unknown"


class PracticeStartPhase(StrEnum):
    INACTIVE = "inactive"
    FIRST_STEP = "first_step"
    DEMONSTRATE = "demonstrate"
    CLASSIFY = "classify"
    DIRECT_ANSWER = "direct_answer"
    STOPPED = "stopped"
    REDIRECTED = "redirected"


class PracticeDomain(StrEnum):
    FILE_CLASSIFICATION = "file_classification"
    MATH_DERIVATION = "math_derivation"
    EXCEL_FORMULA = "excel_formula"


class PracticeBlockerCause(StrEnum):
    NONE = "none"
    PATH = "path"
    CONDITION = "condition"
    OPERATION = "operation"
    MATH_INVALID_EQUALITY = "math_invalid_equality"
    MATH_LOST_CONDITION = "math_lost_condition"
    EXCEL_REFERENCE_OFFSET = "excel_reference_offset"
    EXCEL_DATA_TYPE = "excel_data_type"
    EXCEL_FORMULA_ERROR = "excel_formula_error"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"


class PracticeBlockageOutcome(StrEnum):
    INACTIVE = "inactive"
    BLOCKED = "blocked"
    HYPOTHESIS_REVISED = "hypothesis_revised"
    CORRECTED = "corrected"
    VERIFIED = "verified"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"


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
    BlockageCause.PROBLEM_STATEMENT: "题意含糊",
    BlockageCause.PREREQUISITE_KNOWLEDGE: "前置缺失",
    BlockageCause.UNDERSTANDING: "概念误解",
    BlockageCause.RETRIEVAL: "提取困难",
    BlockageCause.EXECUTION: "操作受阻",
}
DEPTH_LABELS = {
    DepthLevel.FOUNDATION: "先补基础",
    DepthLevel.TARGETED: "按当前目标",
    DepthLevel.ADVANCED: "可深入",
}
HELP_LEVELS: tuple[HelpLevel, ...] = tuple(HelpLevel)
HELP_LEVEL_LABELS = {
    HelpLevel.WAIT: "等待",
    HelpLevel.GUIDED_OBSERVATION: "引导观察",
    HelpLevel.DIRECTIONAL_HINT: "方向提示",
    HelpLevel.KEY_KNOWLEDGE: "关键知识",
    HelpLevel.PARTIAL_DEMONSTRATION: "局部示范",
    HelpLevel.FULL_DEMONSTRATION: "完整演示",
}
HELP_VISIBILITY_LABELS = {
    HelpVisibility.PROVIDED: "提供",
    HelpVisibility.VIEWED: "查看",
    HelpVisibility.SELF_REPORTED: "自述",
    HelpVisibility.UNKNOWN: "未知",
}
PRACTICE_BLOCKER_LABELS = {
    PracticeBlockerCause.NONE: "无卡点",
    PracticeBlockerCause.PATH: "路径拼接",
    PracticeBlockerCause.CONDITION: "条件判断",
    PracticeBlockerCause.OPERATION: "操作步骤",
    PracticeBlockerCause.MATH_INVALID_EQUALITY: "首个不成立的等式",
    PracticeBlockerCause.MATH_LOST_CONDITION: "丢失条件",
    PracticeBlockerCause.EXCEL_REFERENCE_OFFSET: "引用偏移",
    PracticeBlockerCause.EXCEL_DATA_TYPE: "数据类型",
    PracticeBlockerCause.EXCEL_FORMULA_ERROR: "公式结果不一致",
    PracticeBlockerCause.INSUFFICIENT_EVIDENCE: "证据不足",
}
INTENT_LABELS = {
    ImmediateIntent.DEFAULT: "未指定即时控制",
    ImmediateIntent.DIRECT_ANSWER: "直接给答案",
    ImmediateIntent.STEP_BY_STEP: "一步一步带做",
    ImmediateIntent.SELF_ATTEMPT_FIRST: "先自己尝试",
    ImmediateIntent.HINT_ONLY: "只要提示",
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
    "你现在主要卡在哪一步：前置缺失（基础不够）、概念误解（理解偏了）、"
    "提取困难（学过但一时想不起来），还是操作受阻（知道思路但步骤出错）？"
    "如果是题意或题目要求不清楚，也可以直接说。"
)
DIRECTION_MINIMAL_QUESTION = "你现在最想学会或最想解决的一件事是什么？"


@dataclass(frozen=True, slots=True)
class GoalFact:
    name: str
    deadline: str | None = None


@dataclass(frozen=True, slots=True)
class ImmediateConstraint:
    task: str | None = None
    deadline: str | None = None
    time_budget_minutes: int | None = None
    time_budget_text: str | None = None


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
    hint_source: str | None = None
    hint_reason: str | None = None
    help_level: str | None = None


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
    retrieval_difficulty: bool = False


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
class PracticeAttemptFact:
    version: str | None = None
    code: str | None = None
    expected: str | None = None
    output: str | None = None


@dataclass(frozen=True, slots=True)
class PracticeBlockageDecision:
    active: bool
    outcome: PracticeBlockageOutcome
    cause: PracticeBlockerCause
    blockage_cause: BlockageCause | None
    confirmed_version: str | None
    version_label: str
    expected: str | None
    actual_output: str | None
    evidence: tuple[str, ...]
    suspected_step: str | None
    observation_prompt: str | None
    hint: str | None
    missing_evidence: tuple[str, ...]
    version_mismatch: bool
    hint_history: tuple[str, ...]
    hint_only_requested: bool
    withhold_full_fix: bool
    full_fix: str | None
    code_execution_claimed: bool
    independence_claimed: bool
    compared_steps: tuple[str, ...]
    revised_hypothesis: str | None
    next_attempt_independent: bool
    local_fix_only: bool
    mastery_claimed: bool
    domain: PracticeDomain = PracticeDomain.FILE_CLASSIFICATION


class TransferRecordKind(StrEnum):
    INDEPENDENT = "independent_attempt"
    HINT_CORRECTED = "hint_corrected"
    FULL_DEMONSTRATION = "full_demonstration"


class RecordEvidenceStatus(StrEnum):
    EVIDENCE = "evidence"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class TransferRecordEntry:
    kind: TransferRecordKind
    label: str
    status: RecordEvidenceStatus
    basis: str
    source: str


@dataclass(frozen=True, slots=True)
class TransferTask:
    scenario: str
    task: str
    methods: tuple[str, ...]
    learner_chooses_method: bool
    chosen_method: str | None
    solution_exposed: bool
    original_answer_exposed: bool


@dataclass(frozen=True, slots=True)
class TransferVerificationDecision:
    active: bool
    project: str | None
    work_completed: bool
    work_completion_basis: str | None
    records: tuple[TransferRecordEntry, ...]
    formal_record_count: int
    open_record_count: int
    transfer_task: TransferTask | None
    mastery_claimed: bool
    independence_claimed: bool
    schedule_advanced: bool


class LearnerPlanPhase(StrEnum):
    INACTIVE = "inactive"
    AWAITING_STEP = "awaiting_step"
    AWAITING_CRITERIA = "awaiting_criteria"
    AWAITING_VERIFICATION = "awaiting_verification"
    READY = "ready"
    STUCK = "stuck"
    DEMONSTRATION = "demonstration"
    REVIEW = "review"


class HelpRecordStatus(StrEnum):
    EVIDENCE = "evidence"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class ComparableHelpRecordFact:
    task: str
    same_kind: bool | None = None
    help_level: str | None = None
    outcome: str | None = None
    interactions: int | None = None


@dataclass(frozen=True, slots=True)
class HelpRecordComparisonEntry:
    task: str
    help_level: str | None
    outcome: str | None
    interactions: int | None
    status: HelpRecordStatus
    basis: str


@dataclass(frozen=True, slots=True)
class HelpRecordComparison:
    reviewed: bool
    comparable_task_count: int
    entries: tuple[HelpRecordComparisonEntry, ...]
    excluded_tasks: tuple[str, ...]
    unknown_fields: tuple[str, ...]
    insufficient_data: bool
    limitation: str | None
    interaction_reduced_claimed_gain: bool
    learning_gain_claimed: bool
    formal_evidence_claimed: bool


@dataclass(frozen=True, slots=True)
class LearnerPlanDecision:
    active: bool
    scenario: str | None
    migrated_from: str | None
    current_task: str | None
    phase: LearnerPlanPhase
    learner_step: str | None
    learner_completion_criteria: str | None
    learner_verification_method: str | None
    learner_next_step: str | None
    step_from_learner: bool
    criteria_from_learner: bool
    verification_from_learner: bool
    next_step_from_learner: bool
    previous_step: str | None
    redirected: bool
    review_refused: bool
    review_requested: bool
    demonstration_requested: bool
    demonstration_allowed: bool
    stuck: bool
    support_offered: tuple[str, ...]
    support_requires_stuck: bool
    agent_todo_used: bool
    creates_agent_todo: bool
    creates_goal: bool
    creates_plan_task: bool
    formal_goal_relationship: str
    formal_goals: tuple[str, ...]
    reuses_current_task: bool
    help_comparison: HelpRecordComparison
    mastery_claimed: bool
    independence_claimed: bool
    writes_formal_evidence: bool
    advances_schedule: bool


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
    history_learner_messages: tuple[str, ...] = ()
    thread_recorded_steps: tuple[str, ...] = ()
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
    original_question: str | None = None
    original_attempt: str | None = None
    return_position: str | None = None
    review_hint_state: str | None = None
    review_hint_source: str | None = None
    immediate_task: str | None = None
    immediate_deadline: str | None = None
    time_budget_minutes: int | None = None
    time_budget_text: str | None = None
    practice_attempts: tuple[PracticeAttemptFact, ...] = ()
    practice_confirmed_version: str | None = None
    practice_version_label: str = "版本"
    practice_hint_history: tuple[str, ...] = ()
    comparable_help_records: tuple[ComparableHelpRecordFact, ...] = ()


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
    action: str | None = None
    completion_criteria: str | None = None
    refusable: bool = True
    goal_association: str = "not_applicable"


@dataclass(frozen=True, slots=True)
class LocalGuidance:
    task: str | None
    material_topic: str | None
    unread_range: str | None
    must_not_assume_unread: bool
    next_step: str | None = None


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
    effective_for: str = ""


@dataclass(frozen=True, slots=True)
class TemporaryPrerequisiteDecision:
    needed_knowledge: str
    for_action: str
    bridge: AnalogyDecision | None
    return_to: str
    original_question: str | None
    original_attempt: str | None
    return_position: str
    allow_skip: bool
    skip_hint: str
    skip_requested: bool = False
    reapply_mastery_claimed: bool = False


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
    temporary_prerequisite: TemporaryPrerequisiteDecision | None = None


@dataclass(frozen=True, slots=True)
class BlockageDecision:
    reviewed: bool
    cause: BlockageCause | None
    candidates: tuple[BlockageCause, ...]
    minimal_distinguisher: str
    single_question: str | None
    evidence: tuple[str, ...]
    next_step: str | None = None


@dataclass(frozen=True, slots=True)
class ExplanationCheckDecision:
    reviewed: bool
    outcome: RemediationOutcome | None
    misconception_key: str | None
    same_misconception_count: int
    previous_approach: str | None
    next_approach: str | None
    limitation: str | None
    next_step: str | None
    prediction_check: str | None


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
    explanation: ExplanationCheckDecision
    revision: RevisionDecision | None
    evidence_priority: str


@dataclass(frozen=True, slots=True)
class HelpDecision:
    level: HelpLevel
    reason: str
    visibility: HelpVisibility
    visibility_basis: str
    hint_state: str
    withhold_key_answer: bool
    demonstration_allowed: bool
    explicit_request: bool
    reduced_after_success: bool
    restored_support: bool
    independence_claimed: bool


@dataclass(frozen=True, slots=True)
class SocraticTutoringDecision:
    state: SocraticTutoringState
    active: bool
    branch: str | None
    resumed: bool
    direct_answer_allowed: bool
    exit_allowed: bool
    forced_diagnostic: bool
    writes_levels_or_schedule: bool


@dataclass(frozen=True, slots=True)
class ProgressFeedbackDecision:
    reviewed: bool
    trend: ProgressTrend
    comparable_scope: str | None
    concrete_progress: str | None
    evidence: tuple[str, ...]
    limitations: tuple[str, ...]
    shrink_step: str | None
    preserved_next_step: str | None
    fatigue_expressed: bool
    ending_allowed: bool
    simpler_task_requested: bool
    easier_task_notice: str | None
    suppressed_reason: str | None
    mastery_claimed: bool
    permanent_label: bool


@dataclass(frozen=True, slots=True)
class PracticeStartDecision:
    phase: PracticeStartPhase
    active: bool
    project: str | None
    goal: str | None
    expected_result: str | None
    current_action: str | None
    completion_criteria: str | None
    verification: str | None
    demonstration: bool
    direct_answer_allowed: bool
    preserves_learner_control: bool
    forces_goal: bool
    forces_grammar_lesson: bool
    reads_real_files: bool
    runs_commands: bool
    background_action: bool
    domain: PracticeDomain = PracticeDomain.FILE_CLASSIFICATION


@dataclass(frozen=True, slots=True)
class TeachingDecision:
    perspectives: tuple[Perspective, ...]
    focus: str
    direction: DirectionDecision
    local_guidance: LocalGuidance
    intervention: InterventionDecision
    personalization: PersonalizationDecision
    performance: PerformanceDecision
    help: HelpDecision
    progress_feedback: ProgressFeedbackDecision
    control: LearnerControl
    question: str | None
    question_about: str | None
    forced_goal_creation: bool
    forced_assessment: bool
    forced_task_tree: bool
    forced_setup: tuple[str, ...]
    socratic: SocraticTutoringDecision
    practice_start: PracticeStartDecision
    practice_blockage: PracticeBlockageDecision
    transfer_verification: TransferVerificationDecision
    learner_plan: LearnerPlanDecision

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
