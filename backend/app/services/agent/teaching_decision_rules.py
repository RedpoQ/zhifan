"""Deterministic direction, personalisation and intervention rules (#805).

Pure rules over structured facts. They consume the signals owner for turn-local
control, blockage, performance and revision and never apply the dedicated
fixed-count correction path to global dialogue.
"""

from __future__ import annotations

from app.services.agent.graded_help import (
    decide_help,
    explicit_intervention_for_help,
)
from app.services.agent.learner_plan import decide_learner_plan
from app.services.agent.practice_blockage import decide_practice_blockage
from app.services.agent.practice_start import decide_practice_start
from app.services.agent.progress_feedback import decide_progress_feedback
from app.services.agent.socratic_tutoring import decide_socratic_tutoring
from app.services.agent.teaching_decision_signals import (
    GOAL_NAME_KEY,
    asks_direction_for,
    decide_performance,
    detect_learner_control,
    explanation_switch_is_actionable,
    skip_prerequisite_requested,
)
from app.services.agent.teaching_decision_types import (
    BLOCKAGE_CAUSE_LABELS,
    DIRECTION_MINIMAL_QUESTION,
    HELP_LEVEL_LABELS,
    INTERVENTIONS,
    PERSPECTIVES,
    AnalogyDecision,
    BlockageCause,
    BlockageDecision,
    DepthDecision,
    DepthLevel,
    DirectionDecision,
    ExplanationCheckDecision,
    GoalFact,
    HelpDecision,
    ImmediateIntent,
    InterestRoute,
    Intervention,
    InterventionDecision,
    LearnerControl,
    LocalGuidance,
    PerformanceDecision,
    PersonalizationDecision,
    Perspective,
    PracticeStartPhase,
    PriorKnowledgeFact,
    TeachingDecision,
    TeachingSituation,
    TemporaryPrerequisiteDecision,
)
from app.services.agent.teaching_immediate_direction import resolve_immediate_direction
from app.services.agent.transfer_verification import decide_transfer_verification


def _choose_goal(goals: tuple[GoalFact, ...]) -> GoalFact | None:
    if not goals:
        return None
    return min(
        goals,
        key=lambda goal: (
            goal.deadline is None,
            goal.deadline or "",
            GOAL_NAME_KEY.sub("", goal.name.lower()),
            goal.name,
        ),
    )


def _decide_direction(
    situation: TeachingSituation,
    control: LearnerControl,
    blockage_question: str | None,
    performance: PerformanceDecision,
) -> DirectionDecision:
    if control.intent in {
        ImmediateIntent.PAUSE_OR_STOP,
        ImmediateIntent.DECLINE,
    }:
        return DirectionDecision(
            state="unclear",
            next_step="按【本次问题】中用户当前原话回应；教学方式由模型根据当前原话判断。",
            basis=("本轮不写入学习事实；用户当前原话以外的旧要求不作为本轮要求。",),
            uncertainty=("不从关键词或旧对话推断学习方向或下一步。",),
            question=None,
        )
    if control.read_only:
        return DirectionDecision(
            state="unclear",
            next_step="按【本次问题】中用户当前原话回应；教学方式由模型根据当前原话判断。",
            basis=("本轮不写入学习事实；用户当前原话以外的旧要求不作为本轮要求。",),
            uncertainty=("不从关键词或旧对话推断学习方向或下一步。",),
            question=None,
        )
    if control.intent is ImmediateIntent.DIRECT_ANSWER:
        return DirectionDecision(
            state="unclear",
            next_step="按【本次问题】中用户当前原话回应；教学方式由模型根据当前原话判断。",
            basis=("用户当前原话以外的旧要求不作为本轮要求。",),
            uncertainty=("不从关键词或旧对话推断学习方向或下一步。",),
            question=None,
        )
    immediate = resolve_immediate_direction(
        situation, blockage_question, performance
    )
    if immediate is not None:
        return immediate
    asks_direction = asks_direction_for(situation)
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
            basis.append(
                f"当前实践记录：{situation.current_practice[0]}（与目标的关联未确认）"
            )
            uncertainty.append(
                "当前实践与已保存目标的关系没有明确事实，不假定二者互相服务"
            )
        elif situation.thread_task:
            basis.append(
                f"当前线程任务：{situation.thread_task}（与目标的关联未确认）"
            )
            uncertainty.append(
                "当前线程任务与已保存目标的关系没有明确事实，不假定二者互相服务"
            )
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
    shared = chosen.shared_property or "当前动作需要的那一步关联或匹配"
    if chosen.non_transferable:
        limits = "、".join(chosen.non_transferable)
    else:
        limits = f"{chosen.domain}的其他规则"
    boundary = (
        f"类比只对应「{chosen.target_concept}」的「{shared}」；"
        f"{limits}在{chosen.domain}里的设定不适用于真实系统，"
        "尤其旧经验按一对一处理时，一对多场景会返回多条或重复，"
        "不能据此推断真实规则。"
    )
    effective = (
        f"只借「{shared}」这一步；{chosen.domain}中的其余规则不迁移"
    )
    return AnalogyDecision(
        domain=chosen.domain,
        familiar_concept=chosen.familiar_concept,
        target_concept=chosen.target_concept,
        shared_property=shared,
        boundary=boundary,
        effective_for=effective,
    )


def _attempt_stable_key(attempt) -> tuple[str, ...]:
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


def _latest_attempt(situation: TeachingSituation):
    if not situation.attempts:
        return None, False
    ordered = sorted(situation.attempts, key=_attempt_stable_key)
    latest = ordered[-1]
    latest_time = latest.occurred_at or ""
    ambiguous = (
        sum(1 for item in situation.attempts if (item.occurred_at or "") == latest_time)
        > 1
    )
    return latest, ambiguous


def _attempt_text(attempt, *, include_id: bool = True) -> str:
    parts = [attempt.attempt_id] if include_id else []
    if attempt.result:
        parts.append(f"结果：{attempt.result}")
    if attempt.question_id:
        parts.append(f"题目：{attempt.question_id}")
    if attempt.user_answer:
        parts.append(f"作答：{attempt.user_answer[:80]}")
    if attempt.stem:
        parts.append(f"题干：{attempt.stem[:80]}")
    return "；".join(parts)


def _decide_temporary_prerequisite(
    situation: TeachingSituation,
    control: LearnerControl,
    blockage: BlockageDecision,
    analogy: AnalogyDecision | None,
) -> TemporaryPrerequisiteDecision | None:
    if control.intent in {
        ImmediateIntent.PAUSE_OR_STOP,
        ImmediateIntent.DECLINE,
    }:
        return None
    latest, ambiguous_latest = _latest_attempt(situation)
    task = (
        situation.thread_task
        or situation.mainline
        or situation.material_topic
        or situation.lesson_topic
    )
    missing = tuple(
        item.name for item in situation.prerequisites if item.status != "known"
    )
    has_prereq_evidence = any("前置" in item for item in blockage.evidence)
    active = bool(
        missing
        or situation.prerequisites
        or has_prereq_evidence
        or blockage.cause is BlockageCause.PREREQUISITE_KNOWLEDGE
        or blockage.reviewed
        or (
            analogy is not None
            and task is not None
            and bool(situation.prior_knowledge)
        )
    )
    if not active:
        return None
    action = (
        task
        or (latest.stem if latest is not None and latest.stem else None)
        or situation.learner_message
        or "当前任务"
    )
    if missing:
        needed = "、".join(missing)
    elif situation.prerequisites:
        needed = "、".join(item.name for item in situation.prerequisites)
    else:
        needed = f"「{action}」当前动作需要的那一步前置"
    skip_requested = skip_prerequisite_requested(situation.learner_message)
    original_question = (
        situation.original_question
        or (latest.stem if latest is not None and latest.stem else None)
        or task
    )
    original_attempt = situation.original_attempt or (
        _attempt_text(latest, include_id=not ambiguous_latest)
        if latest is not None
        else None
    )
    return_to = task or situation.mainline or original_question or action
    return_position = situation.return_position or (
        f"原题：{original_question}"
        if original_question
        else f"原任务：{return_to}"
    )
    skip_hint = (
        "已按学习者要求跳过前置补充，直接回到原题；跳过不等于错误，也不标为已会。"
        if skip_requested
        else "可随时跳过前置补充，直接回到原任务；跳过不等于错误，也不标为已会。"
    )
    return TemporaryPrerequisiteDecision(
        needed_knowledge=needed,
        for_action=action,
        bridge=None if skip_requested else analogy,
        return_to=return_to,
        original_question=original_question,
        original_attempt=original_attempt,
        return_position=return_position,
        allow_skip=True,
        skip_hint=skip_hint,
        skip_requested=skip_requested,
        reapply_mastery_claimed=False,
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


def _explanation_intervention(
    explanation: ExplanationCheckDecision,
) -> Intervention:
    approach = explanation.next_approach or ""
    if approach in {"contrast", "counterexample"}:
        return Intervention.CONTRAST
    if approach == "diagram":
        return Intervention.VISUALIZATION
    if approach == "worked_steps":
        return Intervention.DEMONSTRATION
    return Intervention.CONTRAST


def _decide_intervention(
    control: LearnerControl,
    blockage: BlockageDecision,
    explanation: ExplanationCheckDecision,
    interest: InterestRoute | None,
    temporary: TemporaryPrerequisiteDecision | None,
    help: HelpDecision,
    *,
    fatigue_expressed: bool = False,
) -> InterventionDecision:
    allowed = _allowed_interventions(control)
    deferred = False
    if control.intent in {ImmediateIntent.PAUSE_OR_STOP, ImmediateIntent.DECLINE}:
        primary = Intervention.NO_INTERVENTION
        reason = "学习者明确暂停、结束或拒绝本轮指导"
    elif control.intent is ImmediateIntent.DIRECT_ANSWER:
        primary = Intervention.EXPLANATION
        reason = "学习者明确要求直接答案，先直接给足、不再劝阻"
    elif control.intent is ImmediateIntent.HINT_ONLY:
        primary = Intervention.HINT
        reason = "学习者只想要提示，给方向性提示并暂扣答案与完整解法"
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
    elif temporary is not None and temporary.skip_requested:
        primary = Intervention.NO_INTERVENTION
        reason = "学习者要求跳过前置补充，直接回到原任务；不强迫补前置"
    elif (help_intervention := explicit_intervention_for_help(help)) is not None:
        primary = help_intervention
        reason = (
            "学习者本轮明确要求对应分级帮助："
            f"{HELP_LEVEL_LABELS[help.level]}"
        )
    elif fatigue_expressed and control.intent is ImmediateIntent.DEFAULT:
        primary = Intervention.NO_INTERVENTION
        reason = "学习者表达疲惫，允许现在结束并保留下一步，不追加新任务"
    elif explanation_switch_is_actionable(control, explanation):
        primary = _explanation_intervention(explanation)
        reason = (
            "同一误解按时间顺序反复出现，上一种解释未奏效；"
            "先指出其局限，再换一种教学方式并让学习者预测核对"
        )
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
    else:
        primary = Intervention.NO_INTERVENTION
        reason = (
            "没有明确的即时控制或受阻事实；不预设教学方式，"
            "由模型按本轮请求与已知事实选择"
        )
        deferred = True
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
        deferred=deferred,
    )

def decide_teaching(situation: TeachingSituation) -> TeachingDecision:
    """Turn structured facts into one deterministic, machine-checkable decision."""

    control = detect_learner_control(
        situation.learner_message, interest_focus=situation.interest_focus
    )
    practice = decide_practice_start(situation, control)
    performance = decide_performance(situation)
    help = decide_help(situation, control, performance)
    progress = decide_progress_feedback(situation, control, performance, help)
    practice_blockage = decide_practice_blockage(situation, control, practice)
    transfer_verification = decide_transfer_verification(
        situation, control, practice_blockage
    )
    learner_plan = decide_learner_plan(situation, control, practice_blockage)
    explanation = performance.explanation
    explanation_switch = explanation_switch_is_actionable(control, explanation)
    suppress_question = (
        control.read_only
        or control.intent is ImmediateIntent.DIRECT_ANSWER
        or control.intent is ImmediateIntent.HINT_ONLY
        or control.intent is ImmediateIntent.SELF_ATTEMPT_FIRST
        or progress.fatigue_expressed
        or practice.phase is not PracticeStartPhase.INACTIVE
    )
    explanation_question = (
        explanation.prediction_check if explanation_switch else None
    )
    blockage_question = (
        None
        if suppress_question
        else explanation_question or performance.blockage.single_question
    )
    direction = _decide_direction(
        situation, control, blockage_question, performance
    )
    if practice.phase in {PracticeStartPhase.STOPPED, PracticeStartPhase.REDIRECTED}:
        direction = DirectionDecision(
            state="unclear",
            next_step="按【本次问题】中用户当前原话回应；不继续旧任务，也不在后台执行任何步骤。",
            basis=("当前请求改变目标或要求退出，不沿用旧任务。",),
            uncertainty=("不从旧任务继续推断下一步；无后台动作。",),
            question=None,
        )
    elif practice.phase in {
        PracticeStartPhase.FIRST_STEP,
        PracticeStartPhase.DEMONSTRATE,
        PracticeStartPhase.CLASSIFY,
    }:
        subject_basis = (
            "学习者通过现有学习线程提出数学推导练习，"
            "只在文本推导和预先核实结果上完成当前步骤。"
            if practice.domain.value == "math_derivation"
            else "学习者通过现有学习线程提出 Excel 公式练习，"
            "只在匿名表和预先核实样例上完成当前步骤。"
            if practice.domain.value == "excel_formula"
            else "学习者通过现有学习线程提出边做边学目标，"
            "先用只读模拟数据完成最小一步。"
        )
        subject_uncertainty = (
            "只使用文本推导，不打开外部软件或真实文件；不据此宣称已掌握。"
            if practice.domain.value == "math_derivation"
            else "只使用匿名表格文本与样例，不打开外部软件或真实文件；"
            "不据此宣称已掌握。"
            if practice.domain.value == "excel_formula"
            else "只使用只读模拟文件列表，不访问真实文件；不据此宣称已掌握。"
        )
        direction = DirectionDecision(
            state="clear",
            next_step=(
                f"{practice.current_action}；可观察完成标准："
                f"{practice.completion_criteria}；可拒绝：可暂停、改目标或退出，"
                "不修改目标或排期。"
            ),
            basis=(subject_basis,),
            uncertainty=(subject_uncertainty,),
            question=None,
            action=practice.current_action,
            completion_criteria=practice.completion_criteria,
            refusable=True,
            goal_association="unconfirmed" if situation.goals else "no_goal",
        )
    if suppress_question:
        direction = DirectionDecision(
            state=direction.state,
            next_step=direction.next_step,
            basis=direction.basis,
            uncertainty=direction.uncertainty,
            question=None,
            action=direction.action,
            completion_criteria=direction.completion_criteria,
            refusable=direction.refusable,
            goal_association=direction.goal_association,
        )
    question = blockage_question or direction.question
    if explanation_question is not None:
        question_about: str | None = "explanation"
    elif blockage_question is not None:
        question_about = "blockage"
    elif direction.question is not None:
        question_about = "direction"
    else:
        question_about = None
    local = LocalGuidance(
        task=situation.thread_task,
        material_topic=situation.material_topic,
        unread_range=situation.unread_range,
        must_not_assume_unread=bool(situation.unread_range),
        next_step=(
            direction.next_step if direction.action is not None else None
        ),
    )
    depth = _decide_depth(situation)
    analogy = _decide_analogy(situation, control)
    interest = _decide_interest(situation, control)
    temporary = _decide_temporary_prerequisite(
        situation, control, performance.blockage, analogy
    )
    if temporary is not None and temporary.skip_requested:
        analogy = None
    personalization = PersonalizationDecision(
        analogy=analogy,
        prerequisite_depth=depth,
        interest=interest,
        temporary_prerequisite=temporary,
    )
    intervention = _decide_intervention(
        control,
        performance.blockage,
        explanation,
        interest,
        temporary,
        help,
        fatigue_expressed=progress.fatigue_expressed,
    )
    socratic = decide_socratic_tutoring(situation, control)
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
        help=help,
        progress_feedback=progress,
        control=control,
        question=question,
        question_about=question_about,
        forced_goal_creation=False,
        forced_assessment=False,
        forced_task_tree=False,
        forced_setup=(),
        socratic=socratic,
        practice_start=practice,
        practice_blockage=practice_blockage,
        transfer_verification=transfer_verification,
        learner_plan=learner_plan,
    )
