"""Turn-local control, blockage, performance and revision signals (#805).

Split from ``teaching_decision_rules.py`` to keep ownership focused and inside
the file-size budget. Every function is pure and never writes.
"""

from __future__ import annotations

import re

from app.models.hint_state import (
    HINT_STATE_NOT_RECORDED,
    HINT_STATE_SHOWN,
    HINT_STATE_UNKNOWN,
    HINT_STATES,
)
from app.services.agent.teaching import TeachingMode, effective_teaching_mode
from app.services.agent.teaching_decision_types import (
    BLOCKAGE_MINIMAL_QUESTION,
    CURRENT_EXPLICIT_EVIDENCE_PRIORITY,
    HISTORY_CLUE_ROLE,
    SAME_THREAD_WRONG_IS_NOT_SAME_CONCEPT,
    WHITESPACE_JOIN,
    AttemptFact,
    BlockageCause,
    BlockageDecision,
    BlockageEvidence,
    ImmediateIntent,
    Intervention,
    LearnerControl,
    PerformanceDecision,
    RevisionDecision,
    TeachingSituation,
)

GOAL_NAME_KEY = re.compile(r"[^a-z0-9\u4e00-\u9fff]+")
_STEP_BY_STEP = re.compile(r"一步一步|一步步|分步带我|带我一步步|step by step", re.I)
_SELF_ATTEMPT_FIRST = re.compile(
    r"(?<![不别没])(?<!不要)(?<!不用)(?<!不想)(?<!不是)(?<!没有)"
    r"(?:(?:先)?让我自己(?:试|尝试|做|想|来)|"
    r"我先(?:自己)?(?:试|尝试)|"
    r"我自己(?:来|试)|"
    r"我想(?:先)?自己(?:先)?(?:试|尝试|来)|"
    r"我想(?:先)?自己(?:先)?做"
    r"(?=$|[，。！？,!?；;\s]|吧|啊|呢|这|那|题|练习|一下|看)|"
    r"let me try)",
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

def asks_direction_for(situation: TeachingSituation) -> bool:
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


def _attempt_order_key(attempt: AttemptFact) -> tuple[str, ...]:
    return (
        attempt.occurred_at or "",
        attempt.question_id or "",
        attempt.result,
        attempt.hint_state,
        attempt.user_answer or "",
        attempt.stem or "",
        attempt.unit_id or "",
        attempt.thread_id or "",
        attempt.concept_id or "",
    )


def _ordered_attempts(attempts: tuple[AttemptFact, ...]) -> list[AttemptFact]:
    return sorted(attempts, key=_attempt_order_key, reverse=True)


def _attempt_batches(
    attempts: tuple[AttemptFact, ...],
) -> list[tuple[str, list[AttemptFact]]]:
    grouped: dict[str, list[AttemptFact]] = {}
    for attempt in attempts:
        key = attempt.occurred_at or ""
        grouped.setdefault(key, []).append(attempt)
    return [
        (key, sorted(grouped[key], key=_attempt_order_key, reverse=True))
        for key in sorted(grouped, reverse=True)
    ]


def _wrong_streak_bounds(
    situation: TeachingSituation,
) -> tuple[tuple[AttemptFact, ...], int, int | None]:
    attempts = situation.attempts
    batches = _attempt_batches(attempts)
    if not batches:
        if situation.attempts_window_truncated and situation.attempts_window_count:
            maximum = (
                situation.attempts_window_wrong
                if situation.attempts_window_complete
                else None
            )
            return (), 0, maximum
        return (), 0, 0
    definite: list[AttemptFact] = []
    maximum = 0
    stopped_index: int | None = None
    for index, (_key, batch) in enumerate(batches):
        wrong = [attempt for attempt in batch if attempt.result == "wrong"]
        maximum += len(wrong)
        if len(wrong) == len(batch):
            definite.extend(wrong)
            continue
        stopped_index = index
        break
    minimum = len(definite)
    if not situation.attempts_window_truncated:
        return tuple(definite), minimum, maximum
    window_count = situation.attempts_window_count
    window_wrong = situation.attempts_window_wrong
    all_window_wrong = (
        window_count is not None
        and window_count > 0
        and window_wrong == window_count
    )
    if all_window_wrong:
        visible_wrong = tuple(
            attempt
            for _key, batch in batches
            for attempt in batch
            if attempt.result == "wrong"
        )
        upper = window_count if situation.attempts_window_complete else None
        return visible_wrong, window_count, upper
    reaches_oldest = stopped_index is None or stopped_index == len(batches) - 1
    if not reaches_oldest:
        return tuple(definite), minimum, maximum
    prefix: list[AttemptFact] = []
    for _key, batch in batches[:-1]:
        if any(attempt.result != "wrong" for attempt in batch):
            break
        prefix.extend(batch)
    lower = len(prefix)
    upper = window_wrong if situation.attempts_window_complete else None
    return tuple(prefix), lower, upper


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


def decide_blockage(
    situation: TeachingSituation,
    evidence: BlockageEvidence,
    wrong: list[AttemptFact],
    *,
    minimum_wrong: int | None = None,
    maximum_wrong: int | None = None,
) -> BlockageDecision:
    proven_wrong = len(wrong) if minimum_wrong is None else minimum_wrong
    upper_wrong = proven_wrong if maximum_wrong is None else maximum_wrong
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
    repeated = proven_wrong >= 2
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
        if upper_wrong is None:
            facts.append(
                f"最近连续判错至少 {proven_wrong} 次"
                "（快照窗口截断，上限未知；仅说明受阻，不归因为同概念错误）"
            )
        elif upper_wrong > proven_wrong:
            facts.append(
                f"最近可确定连续判错 {proven_wrong} 次（上限 {upper_wrong} 次；"
                "同一时间作答先后未知；仅说明受阻，不归因为同概念错误）"
            )
        else:
            facts.append(
                f"最近连续判错 {proven_wrong} 次（仅说明受阻，不归因为同概念错误）"
            )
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

def decide_revision(situation: TeachingSituation) -> RevisionDecision | None:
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
        f"根据当前明确证据：{WHITESPACE_JOIN.join(evidence)}"
    )
    return RevisionDecision(
        previous_hypothesis=previous.statement,
        revised_explanation=revised,
        evidence=evidence,
        history_role=HISTORY_CLUE_ROLE,
    )


def decide_performance(
    situation: TeachingSituation,
) -> PerformanceDecision:
    ordered = _ordered_attempts(situation.attempts)
    wrong_prefix, minimum_wrong, maximum_wrong = _wrong_streak_bounds(situation)
    wrong = list(wrong_prefix)
    scope = _wrong_scope(wrong)
    concept, concept_reason = _concept_attribution(wrong, scope)
    blockage = decide_blockage(
        situation,
        _blockage_evidence(situation),
        wrong,
        minimum_wrong=minimum_wrong,
        maximum_wrong=maximum_wrong,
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
    revision = decide_revision(situation)
    return PerformanceDecision(
        consecutive_wrong=minimum_wrong,
        consecutive_wrong_max=maximum_wrong,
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
