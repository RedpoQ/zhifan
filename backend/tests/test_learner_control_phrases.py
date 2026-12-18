"""#975: self-attempt wording keeps the attempt right and explicit hint limits."""

from __future__ import annotations

import pytest

from app.services.agent.prompt import render_prompt
from app.services.agent.teaching_decision import (
    ImmediateIntent,
    Intervention,
    decide_from_learning_context,
    render_teaching_decision,
)


def _context() -> dict[str, object]:
    return {
        "goal": {"name": "部署网站", "deadline": "2026-12-31"},
        "thread": {"title": "部署网站", "problemStatement": "DNS 怎么工作"},
        "learningState": {
            "observed": {
                "recentAttempts": {
                    "items": [
                        {
                            "attemptId": f"attempt-{index}",
                            "questionId": f"q-{index}",
                            "threadId": "thread-1",
                            "result": "wrong",
                            "hintState": {"state": "unknown"},
                            "occurredAt": f"2026-01-01T00:0{index}:00+00:00",
                        }
                        for index in (1, 2, 3)
                    ]
                }
            }
        },
    }


@pytest.mark.parametrize(
    ("message", "hints_allowed"),
    [
        ("让我自己做。", True),
        ("我先自己试试", True),
        ("我想自己试试", True),
        ("我想自己做，先别提示。", False),
    ],
)
def test_self_attempt_phrases_withhold_answer(
    message: str, hints_allowed: bool
) -> None:
    decision = decide_from_learning_context(_context(), learner_message=message)

    assert decision.control.intent is ImmediateIntent.SELF_ATTEMPT_FIRST
    assert decision.intervention.intervention is Intervention.INDEPENDENT_ATTEMPT
    assert decision.intervention.withhold_answer is True
    assert decision.control.hints_allowed is hints_allowed
    if not hints_allowed:
        assert ImmediateIntent.NO_HINTS in decision.control.matched
        assert Intervention.HINT not in decision.intervention.allowed
    rendered = render_teaching_decision(decision)
    assert "本轮干预：独立尝试" in rendered
    allowed_line = next(
        line for line in rendered.splitlines() if line.startswith("可选干预：")
    )
    assert ("提示" in allowed_line) is hints_allowed
    prompt = render_prompt(user_input=message, learning_context=_context())
    assert message in prompt
    assert "本轮干预：独立尝试" in prompt
    assert "本轮先直接给出答案或建议" not in prompt


@pytest.mark.parametrize(
    "message",
    [
        "我不想自己做，直接告诉我答案。",
        "请直接告诉我答案。",
    ],
)
def test_direct_answer_negatives_keep_answer_first(message: str) -> None:
    decision = decide_from_learning_context(_context(), learner_message=message)

    assert decision.control.intent is ImmediateIntent.DIRECT_ANSWER
    assert ImmediateIntent.SELF_ATTEMPT_FIRST not in decision.control.matched
    assert decision.intervention.intervention is Intervention.EXPLANATION
    assert decision.intervention.answer_first is True
    assert decision.intervention.withhold_answer is False
    assert decision.control.hints_allowed is False
    assert decision.control.practice_allowed is False
    assert "本轮先直接给出答案或建议" in render_teaching_decision(decision)
    prompt = render_prompt(user_input=message, learning_context=_context())
    assert "本轮先直接给出答案或建议" in prompt


@pytest.mark.parametrize(
    "message",
    [
        "我想自己做笔记。",
        "我想自己做做饭。",
        "别让我自己做。",
        "不是让我自己做。",
        "没有让我自己做。",
    ],
)
def test_non_attempt_self_do_phrases_stay_off(message: str) -> None:
    decision = decide_from_learning_context(_context(), learner_message=message)

    assert decision.control.intent is ImmediateIntent.DEFAULT
    assert ImmediateIntent.SELF_ATTEMPT_FIRST not in decision.control.matched
    assert decision.intervention.intervention is Intervention.EXPLANATION
    assert decision.intervention.withhold_answer is False
    prompt = render_prompt(user_input=message, learning_context=_context())
    assert "本轮干预：独立尝试" not in prompt


def test_pause_overrides_self_attempt_request() -> None:
    message = "先暂停一下，让我自己做。"
    decision = decide_from_learning_context(
        _context(), learner_message=message
    )

    assert decision.control.intent is ImmediateIntent.PAUSE_OR_STOP
    assert decision.intervention.intervention is Intervention.NO_INTERVENTION
    assert decision.control.read_only is True
    assert decision.intervention.withhold_answer is False
    assert "本轮只读" in render_teaching_decision(decision)
    prompt = render_prompt(user_input=message, learning_context=_context())
    assert "本轮只读" in prompt
    assert "本轮干预：独立尝试" not in prompt


@pytest.mark.parametrize(
    "message",
    [
        "先让我自己试试，算了，还是直接告诉我答案吧。",
        "刚才我说让我自己做，现在请直接告诉我答案。",
    ],
)
def test_change_of_mind_and_quoted_history_defer_to_current_request(
    message: str,
) -> None:
    decision = decide_from_learning_context(_context(), learner_message=message)

    assert decision.control.intent is ImmediateIntent.DIRECT_ANSWER
    assert decision.intervention.intervention is Intervention.EXPLANATION
    assert decision.intervention.answer_first is True
    assert decision.intervention.withhold_answer is False
    assert decision.control.hints_allowed is False
    assert "本轮先直接给出答案或建议" in render_teaching_decision(decision)
    prompt = render_prompt(user_input=message, learning_context=_context())
    assert "本轮先直接给出答案或建议" in prompt
