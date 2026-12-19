"""Deterministic dual-view teaching decision contract (P0-C1, #805).

Public owner of the structured decision and its trusted prompt block:
``decide_teaching`` turns structured facts into a machine-checkable decision,
``decide_from_learning_context`` lifts the frozen context wire format into it,
and ``render_teaching_decision`` is the only renderer of the prompt section.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from app.models.hint_state import HINT_STATE_UNKNOWN, HINT_STATES
from app.services.agent.learner_plan import comparable_help_records_from_sources
from app.services.agent.practice_start import (
    learner_history_messages,
    thread_recorded_steps,
)
from app.services.agent.practice_submission import (
    confirmed_practice_version,
    practice_attempts_from_sources,
    practice_hint_history_from_sources,
)
from app.services.agent.teaching_decision_render import render_teaching_decision
from app.services.agent.teaching_decision_rules import decide_teaching
from app.services.agent.teaching_decision_signals import (
    detect_learner_control,
    explanation_is_actionable,
    explanation_switch_is_actionable,
)
from app.services.agent.teaching_decision_types import (
    BLOCKAGE_CAUSE_LABELS,
    BLOCKAGE_MINIMAL_QUESTION,
    CURRENT_EXPLICIT_EVIDENCE_PRIORITY,
    DEPTH_LABELS,
    DIRECTION_MINIMAL_QUESTION,
    HELP_LEVEL_LABELS,
    HELP_LEVELS,
    HELP_VISIBILITY_LABELS,
    HISTORY_CLUE_ROLE,
    INTENT_LABELS,
    INTERVENTION_LABELS,
    INTERVENTIONS,
    PERSPECTIVE_LABELS,
    PERSPECTIVES,
    SAME_THREAD_WRONG_IS_NOT_SAME_CONCEPT,
    SECTION_TEACHING_DECISION,
    AnalogyDecision,
    AttemptFact,
    BlockageCause,
    BlockageDecision,
    BlockageEvidence,
    ComparableHelpRecordFact,
    DepthDecision,
    DepthLevel,
    DirectionDecision,
    EvidenceFact,
    ExplanationCheckDecision,
    GoalFact,
    HelpDecision,
    HelpLevel,
    HelpRecordComparison,
    HelpRecordComparisonEntry,
    HelpRecordStatus,
    HelpVisibility,
    HypothesisFact,
    ImmediateConstraint,
    ImmediateIntent,
    InterestRoute,
    Intervention,
    InterventionDecision,
    LearnerControl,
    LearnerPlanDecision,
    LearnerPlanPhase,
    LocalGuidance,
    PerformanceDecision,
    PersonalizationDecision,
    Perspective,
    PracticeAttemptFact,
    PracticeBlockageDecision,
    PracticeBlockageOutcome,
    PracticeBlockerCause,
    PracticeDomain,
    PracticeStartDecision,
    PracticeStartPhase,
    PrerequisiteFact,
    PriorKnowledgeFact,
    ProgressFeedbackDecision,
    ProgressTrend,
    RecordEvidenceStatus,
    RemediationOutcome,
    RevisionDecision,
    SocraticTutoringDecision,
    SocraticTutoringState,
    TeachingDecision,
    TeachingSituation,
    TemporaryPrerequisiteDecision,
    TransferRecordEntry,
    TransferRecordKind,
    TransferTask,
    TransferVerificationDecision,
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


_PRIOR_FACT_PREFIXES = (
    "用户已确认的学习记录（不等于已掌握前置知识）：",
    "用户纠正：",
    "用户自报的外部学习记录（未核实）：",
)


def _authorized_fact_text(item: Mapping[str, object]) -> str | None:
    authorization = item.get("authorization")
    if not isinstance(authorization, Mapping):
        return None
    basis = authorization.get("basis")
    if basis == "explicit_grant":
        return _text(item.get("text"))
    if basis == "scope" and authorization.get("inScope") is True:
        return _text(item.get("text"))
    return None


def _strip_prior_prefix(text: str) -> str:
    for prefix in _PRIOR_FACT_PREFIXES:
        if text.startswith(prefix):
            return text[len(prefix) :].strip()
    if text.startswith("用户相关笔记「") and "」：" in text:
        return text.split("」：", 1)[1].strip()
    return text


def _prior_knowledge_from_personal_facts(
    personal_facts: Mapping[str, object] | None, target: str
) -> tuple[PriorKnowledgeFact, ...]:
    if not isinstance(personal_facts, Mapping):
        return ()
    facts: list[PriorKnowledgeFact] = []
    seen: set[str] = set()
    allowed_background = {"linked_note", "external_practice_report"}
    groups = (
        ("prerequisites", None),
        ("background", allowed_background),
        ("corrections", None),
    )
    for group_name, allowed_kinds in groups:
        group = _mapping(personal_facts, group_name)
        items = _list(group.get("items")) if group is not None else []
        for item in items:
            if not isinstance(item, Mapping):
                continue
            kind = _text(item.get("kind"))
            if allowed_kinds is not None and kind not in allowed_kinds:
                continue
            text = _authorized_fact_text(item)
            if text is None:
                continue
            familiar = _strip_prior_prefix(text)
            if not familiar or familiar in seen:
                continue
            seen.add(familiar)
            facts.append(
                PriorKnowledgeFact(
                    domain="已授权旧经验",
                    familiar_concept=familiar,
                    target_concept=target,
                    shared_property="当前动作需要的那一步关联或匹配",
                    non_transferable=(
                        "旧经验的一对一或唯一匹配假设",
                        "一对多场景的结果行数、重复与唯一性差异",
                    ),
                )
            )
    return tuple(facts)


def _attempt_fact(item: Mapping[str, object], index: int) -> AttemptFact:
    hint_view = item.get("hintState")
    hint_state = HINT_STATE_UNKNOWN
    if isinstance(hint_view, Mapping):
        state = hint_view.get("state")
        if isinstance(state, str) and state in HINT_STATES:
            hint_state = state
    hint_source = None
    hint_reason = None
    if isinstance(hint_view, Mapping):
        hint_source = _text(hint_view.get("source"))
        hint_reason = _text(hint_view.get("reason"))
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
        hint_source=hint_source,
        hint_reason=hint_reason,
        help_level=_text(item.get("helpLevel")),
    )


def situation_from_learning_context(
    learning_context: Mapping[str, object] | None,
    *,
    learner_message: str = "",
    history: Sequence[Mapping[str, str]] | None = None,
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
    review_hint_state = None
    review_hint_source = None
    if observed is not None:
        review = _mapping(observed, "review")
        hint_view = _mapping(review, "lastAnswerHintState") if review else None
        if hint_view is not None:
            state = hint_view.get("state")
            if isinstance(state, str) and state in HINT_STATES:
                review_hint_state = state
            review_hint_source = _text(hint_view.get("source"))
    thread_problem = None
    active_stem = None
    submission_attempt = None
    return_position = None
    if thread is not None:
        thread_problem = _text(thread.get("problemStatement")) or _text(
            thread.get("title")
        )
        thread_id = _text(thread.get("id"))
        revision = thread.get("revision")
        next_action_text = _text(thread.get("nextAction"))
        if thread_id:
            return_position = f"线程 {thread_id} 修订 {revision}"
            if next_action_text:
                return_position += f"，下一步：{next_action_text}"
        submission = _mapping(thread, "submission")
        if submission is not None and submission.get("state") == "ready":
            response_id = _text(submission.get("responseId")) or "已保存作答"
            verdict = _text(submission.get("verdict")) or "未判定"
            answer_text = _text(submission.get("answer"))
            submission_attempt = f"作答 {response_id}（判定：{verdict}"
            if answer_text:
                submission_attempt += f"，原话：{answer_text[:80]}"
            submission_attempt += "）"
    if observed is not None:
        challenge = _mapping(observed, "activeChallenge")
        if challenge is not None:
            active_stem = _text(challenge.get("stem"))
    latest_attempt = max(
        attempts,
        key=lambda item: (
            item.occurred_at or "",
            item.question_id or "",
            item.result,
            item.hint_state,
            item.user_answer or "",
            item.stem or "",
            item.unit_id or "",
            item.thread_id or "",
            item.concept_id or "",
        ),
        default=None,
    )
    original_question = (
        thread_problem
        or (latest_attempt.stem if latest_attempt and latest_attempt.stem else None)
        or active_stem
        or thread_task
    )
    original_attempt = None
    if latest_attempt is not None:
        original_attempt = (
            f"作答 {latest_attempt.attempt_id}（结果：{latest_attempt.result}"
        )
        if latest_attempt.user_answer:
            original_attempt += f"，原话：{latest_attempt.user_answer[:80]}"
        original_attempt += "）"
    elif submission_attempt is not None:
        original_attempt = submission_attempt
    target_concept = (
        thread_task
        or thread_problem
        or material_topic
        or learner_message
        or "当前任务"
    )
    prior_knowledge = _prior_knowledge_from_personal_facts(
        personal, target_concept
    )
    confirmed_version, version_label = confirmed_practice_version(context)
    learner_history = learner_history_messages(history)
    recorded_steps = thread_recorded_steps(thread)
    practice_attempts = practice_attempts_from_sources(
        learning_context=context,
        learner_message=learner_message,
        history=history,
    )
    practice_hint_history = practice_hint_history_from_sources(
        learning_context=context,
        learner_message=learner_message,
        history=history,
    )
    return TeachingSituation(
        learner_message=learner_message,
        goals=tuple(goals),
        existing_capabilities=tuple(capabilities),
        current_practice=tuple(practice),
        thread_task=thread_task,
        material_topic=material_topic,
        unread_range=unread_range,
        attempts=tuple(attempts),
        prior_knowledge=prior_knowledge,
        previous_hypothesis=previous_hypothesis,
        current_evidence=tuple(current_evidence),
        history_clues=tuple(history_clues),
        history_learner_messages=learner_history,
        thread_recorded_steps=recorded_steps,
        lesson_topic=material_topic or (_text(thread.get("title")) if thread else None),
        mainline=thread_task or material_topic,
        attempts_window_truncated=attempts_window_truncated,
        attempts_window_complete=attempts_window_complete,
        attempts_window_count=attempts_window_count,
        attempts_window_wrong=attempts_window_wrong,
        original_question=original_question,
        original_attempt=original_attempt,
        return_position=return_position,
        review_hint_state=review_hint_state,
        review_hint_source=review_hint_source,
        practice_attempts=practice_attempts,
        practice_confirmed_version=confirmed_version,
        practice_version_label=version_label,
        practice_hint_history=practice_hint_history,
        comparable_help_records=comparable_help_records_from_sources(
            history_learner_messages=learner_history,
            thread_recorded_steps=recorded_steps,
            learner_message=learner_message,
        ),
    )


def decide_from_learning_context(
    learning_context: Mapping[str, object] | None,
    *,
    learner_message: str = "",
    history: Sequence[Mapping[str, str]] | None = None,
) -> TeachingDecision:
    return decide_teaching(
        situation_from_learning_context(
            learning_context,
            learner_message=learner_message,
            history=history,
        )
    )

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
    "ComparableHelpRecordFact",
    "BlockageEvidence",
    "DepthDecision",
    "DepthLevel",
    "DirectionDecision",
    "EvidenceFact",
    "ExplanationCheckDecision",
    "GoalFact",
    "HELP_LEVELS",
    "HELP_LEVEL_LABELS",
    "HELP_VISIBILITY_LABELS",
    "HelpDecision",
    "HelpLevel",
    "HelpVisibility",
    "HelpRecordComparison",
    "HelpRecordComparisonEntry",
    "HelpRecordStatus",
    "HypothesisFact",
    "ImmediateConstraint",
    "ImmediateIntent",
    "InterestRoute",
    "Intervention",
    "InterventionDecision",
    "LearnerControl",
    "LearnerPlanDecision",
    "LearnerPlanPhase",
    "LocalGuidance",
    "PerformanceDecision",
    "PersonalizationDecision",
    "Perspective",
    "PracticeAttemptFact",
    "PracticeBlockageDecision",
    "PracticeBlockageOutcome",
    "PracticeBlockerCause",
    "PracticeDomain",
    "PracticeStartDecision",
    "PracticeStartPhase",
    "PrerequisiteFact",
    "PriorKnowledgeFact",
    "RecordEvidenceStatus",
    "ProgressFeedbackDecision",
    "ProgressTrend",
    "RemediationOutcome",
    "RevisionDecision",
    "SocraticTutoringDecision",
    "SocraticTutoringState",
    "TeachingDecision",
    "TeachingSituation",
    "TemporaryPrerequisiteDecision",
    "TransferRecordEntry",
    "TransferRecordKind",
    "TransferTask",
    "TransferVerificationDecision",
    "decide_from_learning_context",
    "decide_teaching",
    "detect_learner_control",
    "explanation_is_actionable",
    "explanation_switch_is_actionable",
    "render_teaching_decision",
    "situation_from_learning_context",
]
