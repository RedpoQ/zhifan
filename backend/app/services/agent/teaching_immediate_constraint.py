"""Pure extraction of immediate task, deadline and time-budget constraints (#993).

Reads only the learner's current utterance (quoted old speech and pasted
instructions are not live) and returns a structured constraint. It never decides
follow-up action, never reads storage and never writes learning facts.
"""

from __future__ import annotations

import re

from app.services.agent.learner_turn import current_utterance
from app.services.agent.teaching_decision_types import ImmediateConstraint

_CN_DIGITS = {
    "零": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}
_TIME_BUDGET = re.compile(
    r"(?:(?:只有|只剩|仅剩|仅有|就剩|还有|可用|能投入|投入|花|用)\s*)?"
    r"(\d+(?:\.\d+)?|[零一二两三四五六七八九十半]+)\s*(?:个)?\s*"
    r"(分钟|小时|钟头|minutes?|mins?|hours?|hrs?|h)",
    re.I,
)
_DEADLINE = re.compile(
    r"(今天下午|今天上午|今天|今晚|今早|明天上午|明天下午|明天|明早|明晚|"
    r"大后天|后天|下周[一二三四五六日天]?|本周[一二三四五六日天]?|这周|周末|"
    r"周[一二三四五六日天]|星期[一二三四五六日天]|马上|待会|一会儿|"
    r"\d{4}-\d{1,2}-\d{1,2}|\d{1,2}月\d{1,2}[日号])"
)
_TASK_CLAUSE_SPLIT = re.compile(
    r"[，,。；;！!？?\n]|(?:但是|不过|可是|只有|只剩|仅剩|就剩)"
)
_TASK_PREFIX = re.compile(
    r"^(?:我|我们|帮我|我要|我想|我得|我需要|需要|得|要|还要|先|再|还|"
    r"有个|有一个|有|这次|这个|的|准备要)\s*"
)
_TASK_REJECT = re.compile(
    r"不学|不想|不要|别管|放弃|跳过|拒绝|暂停|结束|不谈|换掉|"
    r"回到|来到|刚从|到了|现在到"
)
_TASK_FILLER = re.compile(
    r"^(?:时间|期限|截止|日期|而已|一下|吧|呢|啊|了|的|演示|准备|做|学|任务|安排)$"
)
_TASK_QUESTION = re.compile(
    r"下一步|接下来|该学|该做|学什么|做什么|什么好|怎么安排|从哪.{0,2}开始|"
    r"what should i (?:learn|do) next",
    re.I,
)


def _cn_number(value: str) -> int | None:
    if value.isdigit():
        return int(value)
    if "." in value:
        try:
            return int(float(value))
        except ValueError:
            return None
    if value == "半":
        return 30
    if "半" in value and len(value) <= 3:
        return None
    if "十" in value:
        left, _, right = value.partition("十")
        tens = _CN_DIGITS.get(left, 1) if left else 1
        ones = _CN_DIGITS.get(right, 0) if right else 0
        if left and left not in _CN_DIGITS:
            return None
        if right and right not in _CN_DIGITS:
            return None
        return tens * 10 + ones
    if len(value) == 1 and value in _CN_DIGITS:
        return _CN_DIGITS[value]
    return None


def _time_budget_minutes(scope: str) -> tuple[int, str] | None:
    special = re.search(r"一个半小时|一个半钟头|1\.5\s*小时", scope)
    if special:
        return 90, special.group(0).strip()
    match = _TIME_BUDGET.search(scope)
    if match is None:
        return None
    raw_number, unit = match.group(1), match.group(2).lower()
    number = _cn_number(raw_number)
    if number is None:
        return None
    if "半" in raw_number:
        return number, f"{raw_number}{unit}"
    if unit.startswith(("小时", "钟头", "h")):
        return number * 60, f"{raw_number}{unit}"
    return number, f"{raw_number}{unit}"


def _extract_immediate_task(
    scope: str, deadline: str | None, time_text: str | None
) -> str | None:
    text = scope
    if time_text:
        text = text.replace(time_text, " ")
    if deadline:
        text = text.replace(deadline, " ")
    for part in _TASK_CLAUSE_SPLIT.split(text):
        cleaned = part.strip(" \t：:，,。；;！!？?\n")
        previous = None
        while cleaned and cleaned != previous:
            previous = cleaned
            cleaned = _TASK_PREFIX.sub("", cleaned).strip()
        cleaned = re.sub(r"\s+", "", cleaned).strip("的了呢吧啊")
        if not cleaned or len(cleaned) < 2:
            continue
        if _TIME_BUDGET.fullmatch(cleaned) or _DEADLINE.fullmatch(cleaned):
            continue
        if _TASK_QUESTION.search(cleaned) or _TASK_REJECT.search(cleaned):
            continue
        if _TASK_FILLER.fullmatch(cleaned):
            continue
        return cleaned
    return None


def _find_deadline(scope: str) -> str | None:
    for match in _DEADLINE.finditer(scope):
        prefix = scope[: match.start()].rstrip()
        if prefix.endswith(("回到", "来到", "到", "到了", "现在到")):
            continue
        return match.group(0)
    return None


def detect_immediate_constraint(
    learner_message: str, *, task_hint: str | None = None
) -> ImmediateConstraint | None:
    scope = current_utterance(learner_message or "")
    if not scope:
        return None
    budget = _time_budget_minutes(scope)
    deadline = _find_deadline(scope)
    task = _extract_immediate_task(
        scope, deadline, budget[1] if budget else None
    )
    if task is None:
        hint = (task_hint or "").strip()
        if hint and not _TASK_REJECT.search(hint):
            task = hint
    if budget is None and not (deadline and task):
        return None
    if not task and budget is None:
        return None
    return ImmediateConstraint(
        task=task,
        deadline=deadline,
        time_budget_minutes=None if budget is None else budget[0],
        time_budget_text=None if budget is None else budget[1],
    )


__all__ = ["detect_immediate_constraint"]
