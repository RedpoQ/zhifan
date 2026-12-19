"""Turn-local Socratic tutoring strategy activation and branch selection.

The strategy is activated only by the learner's explicit request to be guided to
understand a topic, plus its continuation across turns. One-off questions stay
ordinary Q&A. A direct-answer turn pauses only that turn; pause/stop ends the
active lesson until an explicit continue. This module never writes learning
facts, levels or schedules.
"""

from __future__ import annotations

import re

from app.services.agent.learner_turn import search_active
from app.services.agent.teaching_decision_signals import detect_learner_control
from app.services.agent.teaching_decision_types import (
    ImmediateIntent,
    LearnerControl,
    SocraticTutoringDecision,
    SocraticTutoringState,
    TeachingSituation,
)

_SOCRATIC_REQUEST = re.compile(
    r"(?:带我|教我|引导我|陪我)(?:真正|一步步|慢慢|认真)?"
    r"(?:理解|搞懂|学会|弄懂|读懂|吃透)|"
    r"(?:想|要|希望)?真正(?:理解|搞懂|学会|弄懂)|"
    r"(?:teach|tutor)\s+me\b|guide\s+me\s+to\s+understand|"
    r"socratic\s+tutor|苏格拉底",
    re.I,
)
_SOCRATIC_CONTINUE = re.compile(
    r"(?:继续|接着|恢复|go\s+on|continue|resume)", re.I
)
_SOCRATIC_TRANSFER = re.compile(
    r"换(?:个|一个)?(?:情境|场景|例子|题|新题)|迁移|新情境|另一道|换一道|"
    r"验证(?:一下)?.*(?:会不会|迁移|真的会)|transfer",
    re.I,
)
_SOCRATIC_BLOCKED = re.compile(
    r"不知道从哪(?:开始|下手)|不知道第一步|不知道如何开始|卡住|不会做|"
    r"做不下去|没思路|无从下手|第一步是什么|stuck|don't\s+know\s+where\s+to\s+start",
    re.I,
)
_SOCRATIC_RESPONSE = re.compile(
    r"我猜|我觉得|我认为|我的答案|答案是|我选|因为|"
    r"my answer|i guess|i think|because",
    re.I,
)
_SOCRATIC_EXIT = re.compile(
    r"(?:退出|结束|停止|暂停)(?:苏格拉底)?带教|别再带我|不用带我"
)


def _inactive() -> SocraticTutoringDecision:
    return SocraticTutoringDecision(
        state=SocraticTutoringState.INACTIVE,
        active=False,
        branch=None,
        resumed=False,
        direct_answer_allowed=True,
        exit_allowed=True,
        forced_diagnostic=False,
        writes_levels_or_schedule=False,
    )


def _history_ends_tutoring(message: str) -> bool:
    if search_active(_SOCRATIC_EXIT, message):
        return True
    intent = detect_learner_control(message).intent
    return intent in {ImmediateIntent.PAUSE_OR_STOP, ImmediateIntent.DECLINE}


def decide_socratic_tutoring(
    situation: TeachingSituation, control: LearnerControl
) -> SocraticTutoringDecision:
    """Recognise an explicitly requested Socratic lesson from current words."""

    message = situation.learner_message or ""
    started_before = False
    ended_after_start = False
    for prior in situation.history_learner_messages:
        if not prior.strip():
            continue
        if search_active(_SOCRATIC_REQUEST, prior):
            started_before = True
            ended_after_start = False
            continue
        if started_before and _history_ends_tutoring(prior):
            ended_after_start = True
    current_start = search_active(_SOCRATIC_REQUEST, message)
    current_exit = (
        control.intent in {ImmediateIntent.PAUSE_OR_STOP, ImmediateIntent.DECLINE}
        or search_active(_SOCRATIC_EXIT, message)
    )
    current_continue = search_active(_SOCRATIC_CONTINUE, message)
    session_started = started_before or current_start
    was_active = started_before and not ended_after_start
    if current_exit:
        if session_started or was_active:
            return SocraticTutoringDecision(
                state=SocraticTutoringState.PAUSED_OR_STOPPED,
                active=False,
                branch=None,
                resumed=False,
                direct_answer_allowed=True,
                exit_allowed=True,
                forced_diagnostic=False,
                writes_levels_or_schedule=False,
            )
        return _inactive()
    active = current_start or was_active or (
        current_continue and started_before
    )
    if not active:
        return _inactive()
    resumed = bool(current_continue and started_before)
    if control.answer_first:
        return SocraticTutoringDecision(
            state=SocraticTutoringState.PAUSED_DIRECT_ANSWER,
            active=False,
            branch=None,
            resumed=resumed,
            direct_answer_allowed=True,
            exit_allowed=True,
            forced_diagnostic=False,
            writes_levels_or_schedule=False,
        )
    if search_active(_SOCRATIC_TRANSFER, message):
        branch = "transfer"
    elif search_active(_SOCRATIC_BLOCKED, message):
        branch = "demonstrate"
    elif search_active(_SOCRATIC_RESPONSE, message):
        branch = "check_response"
    elif current_start or resumed:
        branch = "predict"
    else:
        branch = None
    return SocraticTutoringDecision(
        state=SocraticTutoringState.ACTIVE,
        active=True,
        branch=branch,
        resumed=resumed,
        direct_answer_allowed=True,
        exit_allowed=True,
        forced_diagnostic=False,
        writes_levels_or_schedule=False,
    )


__all__ = ["decide_socratic_tutoring"]
