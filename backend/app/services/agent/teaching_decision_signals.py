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
from app.services.agent.learner_turn import current_utterance, search_active
from app.services.agent.teaching import (
    CORRECTION_APPROACH_LABELS,
    TeachingMode,
    correction_approach_for,
    effective_teaching_mode,
)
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
    ExplanationCheckDecision,
    ImmediateIntent,
    Intervention,
    LearnerControl,
    PerformanceDecision,
    RemediationOutcome,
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
    r"我想(?:先)?自己(?:先)?(?:试|尝试|来|想)|"
    r"我自己(?:先)?(?:想|试)|"
    r"我想(?:先)?自己(?:先)?做"
    r"(?=$|[，。！？,!?；;\s]|吧|啊|呢|这|那|题|练习|一下|看)|"
    r"let me try|let me (?:work on it|solve it)|"
    r"(?:i(?:'ll| will| want to)\s+)?(?:try|solve)\s+(?:it\s+)?myself|"
    r"(?:try|solve)\s+(?:it\s+)?on my own)",
    re.I,
)
_ATTEMPT_WITHHOLD = re.compile(
    r"答案.{0,4}(?:先)?(?:捂着|藏着|留着|别说|不给|先不给|不要给|别给)|"
    r"(?:先)?别(?:告诉我|透露|说)(?:答案|结果|解法)|"
    r"(?:先)?(?:不要|别给|不用给|不需要)(?:我)?(?:答案|结果|解法)|"
    r"(?:写完|做完|答完|试完|想完|算完).{0,10}(?:再|才).{0,10}"
    r"(?:挑错|检查|批改|核对|看|反馈|说)|"
    r"(?:leave|hold)\s+(?:the\s+)?answer|"
    r"(?:finish|write|try).{0,24}(?:then|before)\s+(?:you\s+)?"
    r"(?:check|review|grade)",
    re.I,
)
_HINT_REQUEST = re.compile(
    r"(?:给|来|来点|给点|给个|要|想要|需要|求|提供|给一点|透露一点)"
    r"\s*(?:我)?\s*(?:一个|一点|个|点|下)?\s*(?:方向性?|思路)?\s*(?:提示|hint|方向|思路)|"
    r"(?:只要|只需|仅要|只想|只需要)\s*(?:一个|个|点)?\s*提示|"
    r"(?:提示|hint)\s*(?:一下|下|一点|一点点|吗|吧)|"
    r"(?:give|get|need|want|just)\s+(?:me\s+)?(?:a\s+)?hint\b|"
    r"\bhint\s+only\b",
    re.I,
)
_NO_HINTS = re.compile(
    r"(?:暂时)?(?:不要|别|先别|不用|不需要)(?:再)?(?:给|对我)?(?:我)?(?:任何)?提示|"
    r"不许提示|"
    r"(?:do not|don't|no|without)\s+(?:give\s+me\s+)?(?:any\s+)?hints?",
    re.I,
)
_ADVICE_ONLY = re.compile(
    r"只要建议|只给建议|给点建议|只问建议|advice only|只要讲解|直接讲解|只讲解|"
    r"just advice|only advice",
    re.I,
)
_NO_PRACTICE = re.compile(
    r"不做题|不要做题|别让我做题|不要出题|别出题|不要练习|不想练习|"
    r"不想做题|不想做练习|不想练|不做了|不练了|别考我|不要考我|"
    r"no practice|no quiz|"
    r"(?:don't|do not)\s+(?:quiz|test) me|不要提问",
    re.I,
)
_PAUSE_OR_STOP = re.compile(
    r"(?:先)?暂停|先停一下|停一下|结束(?:指导|练习)?|停止(?:指导|练习)?|"
    r"先不用教|pause|stop",
    re.I,
)
_DECLINE = re.compile(
    r"不想(?:学|继续学|被教)|拒绝|别教我|不用你教|no thanks|"
    r"i\s+don't\s+want\s+to\s+learn",
    re.I,
)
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
        r"听不懂|不理解|没理解|看不懂(?:讲解|概念)|讲不明白|没明白|"
        r"概念.{0,4}(?:不懂|没懂|误解|混淆)|理解偏了"
    ),
    BlockageCause.EXECUTION: re.compile(
        r"知道(?:怎么做|思路).{0,8}(?:但|却|还是).{0,6}(?:错|算错|写错|手滑|执行)|"
        r"步骤.{0,4}写错|操作.{0,4}(?:出错|受阻|不会)"
    ),
    BlockageCause.RETRIEVAL: re.compile(
        r"学过.{0,10}(?:想不起来|忘了|提取不出|回忆不起来|答不上来)|"
        r"闭卷.{0,8}(?:想不起来|记不起|答不出|不会|空白)|"
        r"开卷.{0,8}会.{0,8}闭卷|"
        r"记得.{0,8}(?:但|却).{0,8}(?:说不出|写不出|想不起来)|"
        r"提取.{0,4}困难"
    ),
}
_BLOCKED = re.compile(r"卡住|不会做|做不下去|又错了|还是不会|连续.{0,4}错|还是错")
_SKIP_PREREQUISITE = re.compile(
    r"跳过.{0,8}(?:前置|基础|补)|先不补|不用补|不补前置|直接回到|先回到(?:刚才|原)"
)


def skip_prerequisite_requested(learner_message: str) -> bool:
    return bool(_SKIP_PREREQUISITE.search(learner_message or ""))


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
    scope = current_utterance(message)
    matched: list[ImmediateIntent] = []
    direct = effective_teaching_mode(TeachingMode.GUIDED, message)
    if direct is TeachingMode.DIRECT_ANSWER:
        matched.append(ImmediateIntent.DIRECT_ANSWER)
    if search_active(_STEP_BY_STEP, message):
        matched.append(ImmediateIntent.STEP_BY_STEP)
    if search_active(_SELF_ATTEMPT_FIRST, message) or search_active(
        _ATTEMPT_WITHHOLD, message
    ):
        matched.append(ImmediateIntent.SELF_ATTEMPT_FIRST)
    if search_active(_HINT_REQUEST, message):
        matched.append(ImmediateIntent.HINT_ONLY)
    if search_active(_NO_HINTS, message):
        matched.append(ImmediateIntent.NO_HINTS)
    if search_active(_ADVICE_ONLY, message):
        matched.append(ImmediateIntent.ADVICE_ONLY)
    if search_active(_NO_PRACTICE, message):
        matched.append(ImmediateIntent.NO_PRACTICE)
    if search_active(_PAUSE_OR_STOP, message):
        matched.append(ImmediateIntent.PAUSE_OR_STOP)
    if search_active(_DECLINE, message):
        matched.append(ImmediateIntent.DECLINE)
    detected_focus = interest_focus
    if search_active(_INTEREST_CUE, message):
        matched.append(ImmediateIntent.EXPLORE_INTEREST)
        if not detected_focus:
            found = _INTEREST_TOPIC.search(scope)
            if found:
                detected_focus = found.group(1).strip()
    precedence = (
        ImmediateIntent.PAUSE_OR_STOP,
        ImmediateIntent.DECLINE,
        ImmediateIntent.DIRECT_ANSWER,
        ImmediateIntent.HINT_ONLY,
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
    return search_active(_ASKS_DIRECTION, situation.learner_message or "")

def _blockage_evidence(situation: TeachingSituation) -> BlockageEvidence:
    message = current_utterance(situation.learner_message or "")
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
        retrieval_difficulty=bool(
            _MESSAGE_BLOCKAGE[BlockageCause.RETRIEVAL].search(message)
        ),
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
        retrieval_difficulty=(
            given.retrieval_difficulty or detected.retrieval_difficulty
        ),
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


def ordered_attempts(attempts: tuple[AttemptFact, ...]) -> list[AttemptFact]:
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


_BLOCKAGE_NEXT_STEPS = {
    BlockageCause.PROBLEM_STATEMENT: (
        "先复述题意并确认题目要求，不先归因于能力；"
        "题意含糊时先用正反例澄清再继续"
    ),
    BlockageCause.PREREQUISITE_KNOWLEDGE: (
        "先用极小普通函数演示函数返回的小示范：参数传入、返回值与调用返回点，"
        "只补缺的那一步，再回到原任务"
    ),
    BlockageCause.UNDERSTANDING: (
        "换场景应用：换一个同构但不同的场景应用（改任务或条件），"
        "检查是否只会套原例题；不重学已确认的前置"
    ),
    BlockageCause.RETRIEVAL: (
        "先闭卷做一次短提取回忆再给纠错反馈，逐步减少提示；"
        "不误判成没学过或要求重学"
    ),
    BlockageCause.EXECUTION: (
        "检查具体操作步骤，指出实际出错的那一步并给局部提示，"
        "不重讲概念"
    ),
}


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
        facts.append("知道思路但操作步骤出错")
    if evidence.retrieval_difficulty:
        causes.append(BlockageCause.RETRIEVAL)
        facts.append("学过但提取或回忆困难")
    explicit_flags = (
        evidence.learner_blocked
        or evidence.problem_statement_unclear
        or evidence.prerequisite_gap
        or evidence.understanding_gap
        or evidence.execution_slip
        or evidence.retrieval_difficulty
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
    if missing_prerequisites:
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
            BlockageCause.RETRIEVAL: Intervention.INDEPENDENT_ATTEMPT,
            BlockageCause.EXECUTION: Intervention.HINT,
        }[cause]
        return BlockageDecision(
            reviewed=True,
            cause=cause,
            candidates=tuple(causes),
            minimal_distinguisher=action.value,
            single_question=None,
            evidence=tuple(facts),
            next_step=_BLOCKAGE_NEXT_STEPS[cause],
        )
    return BlockageDecision(
        reviewed=True,
        cause=None,
        candidates=tuple(causes),
        minimal_distinguisher="single_question",
        single_question=BLOCKAGE_MINIMAL_QUESTION,
        evidence=tuple(facts),
        next_step=(
            "先问一个最小辨别问题确认卡在哪一步，保留未知，"
            "不先归因或重讲整章"
        ),
    )

def _misconception_key(attempt: AttemptFact) -> str | None:
    if attempt.question_id:
        return f"question:{attempt.question_id}"
    if attempt.concept_id:
        return f"concept:{attempt.concept_id}"
    return None


def _ordered_misconception_events(
    attempts: tuple[AttemptFact, ...],
) -> dict[str, list[AttemptFact]]:
    per_key: dict[str, list[AttemptFact]] = {}
    blocked: set[str] = set()
    for timestamp, batch in _attempt_batches(attempts):
        if not timestamp:
            for attempt in batch:
                key = _misconception_key(attempt)
                if key:
                    blocked.add(key)
            continue
        by_key: dict[str, list[AttemptFact]] = {}
        for attempt in batch:
            key = _misconception_key(attempt)
            if key:
                by_key.setdefault(key, []).append(attempt)
        for key, items in by_key.items():
            if len(items) != 1:
                blocked.add(key)
                continue
            per_key.setdefault(key, []).append(items[0])
    return {
        key: events
        for key, events in per_key.items()
        if key not in blocked and events
    }


def _explanation_limitation(previous_approach: str) -> str:
    label = CORRECTION_APPROACH_LABELS.get(previous_approach, previous_approach)
    return (
        f"上一种解释的局限：只重复了「{label}」的结论或术语，"
        "没有让学习者核对对象与引用关系如何导致结果；原样重复不会改变理解"
    )


def _explanation_next_step(
    outcome: RemediationOutcome, previous_approach: str, next_approach: str
) -> tuple[str, str | None]:
    previous_label = CORRECTION_APPROACH_LABELS.get(
        previous_approach, previous_approach
    )
    next_label = CORRECTION_APPROACH_LABELS.get(next_approach, next_approach)
    if outcome is RemediationOutcome.SWITCH:
        return (
            f"换教法：不再重复「{previous_label}」，改用「{next_label}」"
            "（可选对象关系对照、反例或小实验），先指出上一种解释的局限，"
            "再让学习者预测一个新结果并核对；可复用已有对照/步骤讲解工件，"
            "不强制建卡",
            "请学习者先预测一个新输入的结果，再观察或做小实验核对，不先给答案",
        )
    if outcome is RemediationOutcome.STILL_WRONG:
        return (
            f"补救后仍答错：不重复「{previous_label}」，改用「{next_label}」"
            "或更小的反例/小实验，先让学习者预测一个更具体的新结果并核对差异，"
            "保留未知，不连续堆讲解，也不强制建卡",
            "请学习者预测一个更小、更具体的新结果，核对后指出差异，保留不确定",
        )
    return (
        f"补救后答对：说清这次是借助「{next_label}」答对，不宣称掌握；"
        "下一步用同知识点的新情境让学习者再预测一次，检查是否迁移，不重复原题",
        None,
    )


def _explanation_decision(
    attempts: tuple[AttemptFact, ...],
) -> ExplanationCheckDecision:
    candidates: list[tuple[int, int, str, str, RemediationOutcome, int]] = []
    for key, events in _ordered_misconception_events(attempts).items():
        newest = events[0]
        if newest.result == "wrong":
            count = 0
            for event in events:
                if event.result != "wrong":
                    break
                count += 1
            if count >= 2:
                outcome = (
                    RemediationOutcome.SWITCH
                    if count == 2
                    else RemediationOutcome.STILL_WRONG
                )
                candidates.append(
                    (1, count, newest.occurred_at or "", key, outcome, count)
                )
        elif newest.result == "correct":
            count = 0
            for event in events[1:]:
                if event.result != "wrong":
                    break
                count += 1
            if count >= 2:
                candidates.append(
                    (
                        0,
                        count,
                        newest.occurred_at or "",
                        key,
                        RemediationOutcome.CORRECT,
                        count,
                    )
                )
    if not candidates:
        return ExplanationCheckDecision(
            reviewed=False,
            outcome=None,
            misconception_key=None,
            same_misconception_count=0,
            previous_approach=None,
            next_approach=None,
            limitation=None,
            next_step=None,
            prediction_check=None,
        )
    candidates.sort(key=lambda item: (item[0], item[2], item[3], item[1]), reverse=True)
    _, _, _, key, outcome, count = candidates[0]
    if outcome is RemediationOutcome.CORRECT:
        previous_approach = correction_approach_for(count)
        next_approach = previous_approach
        limitation = None
    else:
        previous_approach = correction_approach_for(count - 1)
        next_approach = correction_approach_for(count)
        limitation = _explanation_limitation(previous_approach)
    next_step, prediction_check = _explanation_next_step(
        outcome, previous_approach, next_approach
    )
    return ExplanationCheckDecision(
        reviewed=True,
        outcome=outcome,
        misconception_key=key,
        same_misconception_count=count,
        previous_approach=previous_approach,
        next_approach=next_approach,
        limitation=limitation,
        next_step=next_step,
        prediction_check=prediction_check,
    )


def explanation_is_actionable(
    control: LearnerControl, explanation: ExplanationCheckDecision
) -> bool:
    return (
        explanation.reviewed
        and explanation.outcome is not None
        and control.intent is ImmediateIntent.DEFAULT
        and not control.read_only
        and not control.answer_first
    )


def explanation_switch_is_actionable(
    control: LearnerControl, explanation: ExplanationCheckDecision
) -> bool:
    return explanation_is_actionable(control, explanation) and explanation.outcome in {
        RemediationOutcome.SWITCH,
        RemediationOutcome.STILL_WRONG,
    }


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
    ordered = ordered_attempts(situation.attempts)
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
    explanation = _explanation_decision(situation.attempts)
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
        explanation=explanation,
        revision=revision,
        evidence_priority=CURRENT_EXPLICIT_EVIDENCE_PRIORITY,
    )
