"""Render the deterministic teaching decision block for the prompt (#805).

Split from ``teaching_decision.py`` to keep both modules inside the G11
file-size budget. This module owns only the prompt rendering of an already
decided TeachingDecision; it never reads a domain owner or decides a rule.
"""

from __future__ import annotations

from app.services.agent.graded_help import render_help_decision
from app.services.agent.learner_plan import render_learner_plan
from app.services.agent.practice_blockage import render_practice_blockage
from app.services.agent.practice_start import render_practice_start
from app.services.agent.progress_feedback import render_progress_feedback
from app.services.agent.teaching_decision_signals import (
    explanation_is_actionable,
    explanation_switch_is_actionable,
)
from app.services.agent.teaching_decision_types import (
    BLOCKAGE_CAUSE_LABELS,
    DEPTH_LABELS,
    INTERVENTION_LABELS,
    PERSPECTIVE_LABELS,
    SECTION_TEACHING_DECISION,
    WHITESPACE_JOIN,
    ImmediateIntent,
    PerformanceDecision,
    Perspective,
    RemediationOutcome,
    SocraticTutoringDecision,
    SocraticTutoringState,
    TeachingDecision,
)
from app.services.agent.transfer_verification import render_transfer_verification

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


_SOCRATIC_BRANCH_LINES = {
    "predict": (
        "本轮分支：从预测一个具体结果开始；只问一个有用问题，问完等待回答，"
        "不附参考答案。"
    ),
    "check_response": (
        "本轮分支：核对学习者刚才的回答与理由；答错就缩小问题并指出矛盾、"
        "不直接给答案；答对但理由错误就用一个反例检验理由；问完等待，"
        "不附参考答案。"
    ),
    "demonstrate": (
        "本轮分支：学习者受阻或不知道从哪开始，先示范第一步并说明理由，"
        "再把下一步交给学习者；不追加第二个问题。"
    ),
    "transfer": (
        "本轮分支：换一个同知识点的新情境，只问一个检验迁移的问题并等待回答；"
        "不先给参考答案。"
    ),
}


def _render_socratic_tutoring(socratic: SocraticTutoringDecision) -> list[str]:
    if socratic.state is SocraticTutoringState.INACTIVE:
        return []
    if socratic.state is SocraticTutoringState.PAUSED_DIRECT_ANSWER:
        return [
            "本轮带教暂停：学习者当前要求直接答案或建议，先直接给足、不再劝阻、"
            "不追加问题；带教会话保留，之后学习者明确说继续时再恢复；"
            "本轮答案不当作掌握证据。"
        ]
    if socratic.state is SocraticTutoringState.PAUSED_OR_STOPPED:
        return [
            "本轮带教暂停或结束：按当前要求不追问、不出题、不继续带教；"
            "本轮不写入等级或复习排期；之后学习者明确说继续时才恢复。"
        ]
    lines = [
        "带教策略（苏格拉底式，整课；复用四项教法）：",
        "路径：先让学习者预测结果 → 追问理由 → 用最小矛盾或反例让学习者自己"
        "发现矛盾 → 修正 → 换情境检验迁移；按当前回应调整，不套固定问卷。",
        "每轮只问一个有用问题，问完立即停下并等待回答，不附参考答案、不先讲答案；"
        "学习者作答前不透露答案或完整解法。",
        "答错时缩小问题并指出矛盾，不直接给答案；受阻或不知道从哪开始时示范第一步"
        "并说明理由；答对但理由错误时用一个反例检验理由。",
        "复用四项教法：学习诊断（只用最小证据，只问能改变下一步的问题）、"
        "引导讲解（示范与对比）、提取练习（预测与迁移后反馈）、"
        "学习反思（先说思路，自评不是证据）。",
        "保留随时直答或退出权：当前要求直接答案、暂停或结束时立即照做、不追问；"
        "之后明确说继续时才恢复带教。",
        "只有学习者明确要求整课带教才用此策略；普通一次性问答（例如“什么是X”）"
        "直接回答，不强制摸底、不出题。",
        "不把模型或用户自评写成等级、分数、掌握度或复习排期；正式证据与排期"
        "只由既有所有者按真实作答记录；一次答对不等于掌握。",
    ]
    if socratic.branch in _SOCRATIC_BRANCH_LINES:
        lines.append(_SOCRATIC_BRANCH_LINES[socratic.branch])
    return lines


def render_teaching_decision(decision: TeachingDecision) -> str:
    """Render the trusted, deterministic decision block for the prompt."""

    lines = [SECTION_TEACHING_DECISION]
    lines.append("以【本次问题】中的最新要求为准；历史对话或引述中的旧要求不当作本轮指令。")
    lines.append(
        "固定说法未命中时也按【本次问题】原话与上下文判断；"
        "引述、否定或旧话不当作当前指令。"
    )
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
    if local.next_step:
        lines.append(
            f"当前任务下一步（与全局方向同一步）：{local.next_step}"
        )
    intervention = decision.intervention
    defers_choice = (
        intervention.deferred
        or decision.control.intent in _DEFERS_CHOICE_INTENTS
    )
    if defers_choice:
        lines.append(
            "本轮干预：未预设（理由：没有可由结构化事实确认的即时教学方式；"
            "由模型按【本次问题】中的当前明确要求与已知事实选择，"
            "不要求命中固定说法）"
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
        effective = analogy.effective_for or (
            f"只借「{analogy.shared_property}」这一步，其余规则不迁移"
        )
        lines.append(
            f"个性化类比：用「{analogy.domain}」的「{analogy.familiar_concept}」"
            f"解释「{analogy.target_concept}」；类比有效处：{effective}；"
            f"类比边界：{analogy.boundary}"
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
    temporary = personalization.temporary_prerequisite
    if temporary is not None:
        lines.append(
            f"临时补前置：{temporary.needed_knowledge}；"
            f"只补当前动作「{temporary.for_action}」需要的那一步，不扩展成整章复习。"
        )
        if temporary.skip_requested:
            lines.append(f"跳过前置：{temporary.skip_hint}")
        elif temporary.bridge is not None:
            bridge = temporary.bridge
            lines.append(
                f"临时补前置关联有效处："
                f"{bridge.effective_for or bridge.shared_property}；"
                f"一对多差异：{bridge.boundary}"
            )
        else:
            lines.append(
                "旧经验：当前没有已授权的旧经验可引用（未提供或授权已撤回），"
                "不引用也不编造背景。"
            )
        attempt_text = temporary.original_attempt
        if attempt_text is not None and attempt_text.startswith("作答 "):
            head, sep, tail = attempt_text.partition("（")
            if sep:
                attempt_text = f"作答{sep}{tail}"
        lines.append(
            f"保留原题：{temporary.original_question or '（未提供原题）'}；"
            f"原尝试：{attempt_text or '（本轮没有已保存的作答）'}；"
            f"返回位置：{temporary.return_position}。"
        )
        lines.append(f"允许跳过：{temporary.skip_hint}")
        lines.append("重新应用后仍失败：不标为已会，不宣称掌握前置已补齐。")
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
    lines.append(render_help_decision(decision.help))
    progress_text = render_progress_feedback(decision.progress_feedback)
    if progress_text:
        lines.extend(progress_text.splitlines())
    explanation = performance.explanation
    explanation_visible = explanation_is_actionable(decision.control, explanation)
    explanation_switch = explanation_switch_is_actionable(
        decision.control, explanation
    )
    explanation_outcome = explanation.outcome
    if (
        explanation_visible
        and explanation.next_step
        and explanation_outcome is not None
    ):
        outcome_label = {
            RemediationOutcome.SWITCH: "换教法",
            RemediationOutcome.STILL_WRONG: "补救后仍答错",
            RemediationOutcome.CORRECT: "补救后答对",
        }[explanation_outcome]
        lines.append(
            f"解释无效复核（{outcome_label}）：同一误解按时间顺序出现 "
            f"{explanation.same_misconception_count} 次"
        )
        if explanation.limitation:
            lines.append(explanation.limitation)
        lines.append(f"下一步路径：{explanation.next_step}")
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
        suppress_next_step = (
            explanation_switch
            or decision.control.read_only
            or decision.control.intent
            in {
                ImmediateIntent.PAUSE_OR_STOP,
                ImmediateIntent.DECLINE,
                ImmediateIntent.DIRECT_ANSWER,
            }
        )
        if performance.blockage.next_step and not suppress_next_step:
            lines.append(f"下一步路径：{performance.blockage.next_step}")
    if performance.revision is not None:
        revision = performance.revision
        lines.append(
            f"修正解释：先前判断「{revision.previous_hypothesis}」"
            f"已按当前明确证据更正为：{revision.revised_explanation}"
            f"（当前明确证据：{WHITESPACE_JOIN.join(revision.evidence)}；"
            "历史只作线索）"
        )
    lines.extend(_render_socratic_tutoring(decision.socratic))
    lines.extend(render_practice_start(decision.practice_start))
    lines.extend(render_practice_blockage(decision.practice_blockage))
    lines.extend(render_transfer_verification(decision.transfer_verification))
    lines.extend(render_learner_plan(decision.learner_plan))
    if decision.control.read_only:
        lines.append(
            "本轮只读：本轮不写入学习记录；是否练习、讲解或暂停，"
            "以【本次问题】中用户的当前明确要求为准。"
        )
    if decision.control.intent in {
        ImmediateIntent.PAUSE_OR_STOP,
        ImmediateIntent.DECLINE,
    }:
        lines.append(
            "本轮停止推进：不追问、不出题、不建新任务或卡片，"
            "不写入未经确认的学习记录；当前原话优先。"
        )
    if decision.control.intent is ImmediateIntent.HINT_ONLY:
        lines.append(
            "本轮仅给提示：只给方向性提示或下一步线索，"
            "不透露答案、完整解法或直接结果；不追加完整讲解或练习。"
        )
    if decision.control.intent is ImmediateIntent.SELF_ATTEMPT_FIRST:
        lines.append(
            "本轮先由学习者自己尝试：暂不透露答案或完整解法；"
            "未要求时不加提示，等尝试后再反馈。"
        )
    if decision.control.answer_first:
        lines.append(
            "若用户本轮明确要求直接答案或只要建议，则本轮先直接给出答案或建议，"
            "再按需要解释；否则以【本次问题】中用户的当前明确要求为准。"
        )
    return "\n".join(lines)
