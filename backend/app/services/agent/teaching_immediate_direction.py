"""Immediate task, deadline and time-budget direction rules (#993).

Extracted from the teaching-decision rules module to keep every focused owner
inside the file-size budget. Pure rules over structured facts; never writes.
"""

from __future__ import annotations

from app.services.agent.teaching_decision_types import (
    DirectionDecision,
    ImmediateConstraint,
    PerformanceDecision,
    TeachingSituation,
)
from app.services.agent.teaching_immediate_constraint import (
    detect_immediate_constraint,
)


def _immediate_constraint_for(
    situation: TeachingSituation,
) -> ImmediateConstraint | None:
    hint = situation.thread_task or (
        situation.current_practice[0] if situation.current_practice else None
    )
    parsed = detect_immediate_constraint(
        situation.learner_message or "", task_hint=hint
    )
    explicit = (
        situation.immediate_task is not None
        or situation.immediate_deadline is not None
        or situation.time_budget_minutes is not None
    )
    if not explicit and parsed is None:
        return None
    base = parsed or ImmediateConstraint()
    task = situation.immediate_task or base.task
    deadline = situation.immediate_deadline or base.deadline
    minutes = (
        situation.time_budget_minutes
        if situation.time_budget_minutes is not None
        else base.time_budget_minutes
    )
    text = situation.time_budget_text or base.time_budget_text
    if not task and (minutes is not None or deadline is not None):
        task = (situation.thread_task or "").strip() or None
    return ImmediateConstraint(
        task=task,
        deadline=deadline,
        time_budget_minutes=minutes,
        time_budget_text=text,
    )


def _time_display(constraint: ImmediateConstraint) -> str | None:
    if constraint.time_budget_minutes is None:
        return None
    minutes = constraint.time_budget_minutes
    raw = (constraint.time_budget_text or "").strip()
    if raw and raw not in {f"{minutes}分钟", f"{minutes} 分钟"}:
        return f"{minutes} 分钟（{raw}）"
    return f"{minutes} 分钟"


def _immediate_direction(
    situation: TeachingSituation,
    blockage_question: str | None,
    performance: PerformanceDecision,
    constraint: ImmediateConstraint,
) -> DirectionDecision:
    basis: list[str] = []
    uncertainty: list[str] = []
    task = constraint.task
    deadline = constraint.deadline
    minutes = _time_display(constraint)
    if deadline and minutes:
        basis.append(
            f"当前请求给出眼前期限「{deadline}」和可用时间 {minutes}，"
            "先安排时间盒内可完成的最小一步"
        )
    elif deadline:
        basis.append(
            f"当前请求给出眼前期限「{deadline}」，先安排截止前可完成的最小一步"
        )
    elif minutes:
        basis.append(
            f"当前请求给出可用时间 {minutes}，先安排时间盒内可完成的最小一步"
        )
    goals = situation.goals
    if len(goals) == 1:
        goal = goals[0]
        goal_text = f"《{goal.name}》"
        if goal.deadline:
            goal_text += f"（截止 {goal.deadline}）"
        basis.append(f"已保存目标{goal_text}只保留为长期方向，不作本步的强制归属")
        if task:
            uncertainty.append(
                f"已保存目标{goal_text}与当前任务「{task}」的关联未确认，"
                "不按最近期限强行绑定"
            )
        association = "unconfirmed"
    elif len(goals) > 1:
        names = "、".join(goal.name for goal in goals)
        uncertainty.append(
            f"有多个已保存目标（{names}），当前任务的归属未确认，"
            "不按最近期限强行绑定"
        )
        association = "multiple"
    else:
        uncertainty.append("没有已保存目标，当前下一步只依据眼前任务、期限与可用时间")
        association = "no_goal"
    total_attempts = len(situation.attempts)
    wrong_attempts = sum(
        1 for attempt in situation.attempts if attempt.result == "wrong"
    )
    correct_attempts = sum(
        1 for attempt in situation.attempts if attempt.result == "correct"
    )
    if total_attempts:
        basis.append(
            f"已有尝试：最近 {total_attempts} 次作答"
            f"（判对 {correct_attempts}、判错 {wrong_attempts}）"
        )
        if performance.consecutive_wrong:
            basis.append(
                f"连续判错 {performance.consecutive_wrong} 次，"
                "只说明近期受阻，不当作掌握或失败结论"
            )
    else:
        uncertainty.append("缺少当前任务相关的已有尝试记录，不假定已经尝试过或不会")
    if situation.attempts_window_truncated:
        uncertainty.append("作答窗口被截断，已有尝试的数量不完整")
    if situation.existing_capabilities:
        basis.append(
            f"已有能力证据：{'、'.join(situation.existing_capabilities)}"
        )
    else:
        uncertainty.append("还没有可用的已确认能力证据")
    if (
        situation.thread_task
        and task
        and task not in situation.thread_task
        and situation.thread_task not in task
    ):
        uncertainty.append(
            f"当前线程任务「{situation.thread_task}」与本轮任务「{task}」"
            "关联未确认，按本轮原话优先且不假装二者互相服务"
        )
    concrete_task = bool(task)
    if not task and len(goals) == 1:
        goal = goals[0]
        time_part = f" {minutes}" if minutes else "短时"
        action = (
            f"先围绕目标《{goal.name}》做一次{time_part}最小练习："
            "只完成一个可观察的小步骤并立即核对结果"
        )
    elif task:
        deadline_prefix = deadline or ""
        subject = f"{deadline_prefix}{task}"
        time_part = f" {minutes}" if minutes else ""
        action = (
            f"先为「{subject}」做一次{time_part}最小演练："
            "只用最小示例数据把这次任务的主路径完整走通一遍"
            "（开始→完成一个核心操作→看到预期结果）"
        )
        if wrong_attempts:
            action = (
                "结合已有判错记录，先只练最近出错的那一步而不是重做全部："
                + action
            )
        elif correct_attempts:
            action = "已有判对记录不等于掌握，" + action
    else:
        action = "先用一个会改变选择的问题确认具体任务，再在可用时间内做最小一步"
    if task and deadline and minutes:
        criteria = (
            f"{deadline}前能在 {minutes}内不看讲稿完整走通一次最小主路径，"
            "并能展示或说出预期结果"
        )
    elif task and minutes:
        criteria = (
            f"能在 {minutes}内不看讲稿完整走通一次最小主路径，"
            "并能展示或说出预期结果"
        )
    elif task and deadline:
        criteria = (
            f"{deadline}前能不看讲稿完整走通一次最小主路径，"
            "并能展示或说出预期结果"
        )
    elif task:
        criteria = "能不看讲稿完整走通一次最小主路径，并能展示或说出预期结果"
    else:
        criteria = "问清具体任务后给出能在可用时间内完成并核对结果的一步"
    question: str | None = None
    if blockage_question is None:
        has_background = bool(
            situation.thread_task
            or situation.current_practice
            or situation.attempts
            or situation.existing_capabilities
            or situation.material_topic
        )
        if not task:
            question = "这次截止前，你最想先完成的一件具体事是什么？"
        elif len(goals) > 1:
            names = "、".join(goal.name for goal in goals)
            question = (
                f"这几个目标（{names}）里，这次「{task}」的下一步先服务哪一个？"
            )
        elif not goals and not has_background:
            question = f"这次「{task}」最想先确保哪一步能走通（只练那一步）？"
    next_step = (
        f"{action}；可观察完成标准：{criteria}；"
        "可拒绝：可以跳过或换方向，不会修改目标或排期。"
    )
    state = "clear" if concrete_task or len(goals) == 1 else "unclear"
    return DirectionDecision(
        state=state,
        next_step=next_step,
        basis=tuple(basis),
        uncertainty=tuple(uncertainty),
        question=question,
        action=action,
        completion_criteria=criteria,
        refusable=True,
        goal_association=association,
    )


def resolve_immediate_direction(
    situation: TeachingSituation,
    blockage_question: str | None,
    performance: PerformanceDecision,
) -> DirectionDecision | None:
    constraint = _immediate_constraint_for(situation)
    if constraint is None:
        return None
    return _immediate_direction(
        situation, blockage_question, performance, constraint
    )


__all__ = ["resolve_immediate_direction"]
