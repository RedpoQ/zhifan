"""How one saved answer becomes the coach review's data section.

Split out of :mod:`study_thread_coach_review` because it is a different job, and
because the review module was already at 794 of G11's 800-line ceiling before
this change: the split created headroom, it did not fix a failing gate. The
review module decides *which* saved answer is eligible and *what* next step to
offer; this module only renders the facts that travel with it (thread, prompt,
options, the answer given, the verdict, whether a hint was used, and the review
basis) under one length bound per field.

Pure: no IO, no database, no model, no state. The basis constants belong to
:mod:`app.services.agent.coach_review` and are read here, never redefined.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from typing import Any

from app.models.hint_state import (
    HINT_STATE_LABELS,
    HINT_STATE_UNKNOWN,
    hint_state_flag,
)
from app.services.agent import coach_review

MAX_PROMPT_CHARS = 800
MAX_OPTIONS_CHARS = 900
MAX_ANSWER_CHARS = 600
MAX_EXPLANATION_CHARS = 600
MAX_EXCERPT_CHARS = 120


def clip(value: str, limit: int) -> str:
    """Collapse whitespace and cut to ``limit`` characters with an ellipsis."""

    text = " ".join(str(value or "").split())
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def excerpt(value: str) -> str:
    return clip(value, MAX_EXCERPT_CHARS)


def render_options(options: Any) -> str:
    parts: list[str] = []
    for option in options or ():
        if not isinstance(option, Mapping):
            continue
        key = str(option.get("key") or "").strip()
        text = str(option.get("text") or "").strip()
        if key and text:
            parts.append(f"{key}. {text}")
    return "；".join(parts)


def verdict_line(*, result: str, correct_label: str, explanation: str) -> str:
    label = {
        "correct": "通过（正确）",
        "partial": "部分正确",
        "wrong": "未通过（错误）",
    }.get(result, "已保存（结果未标注）")
    parts = [label]
    if correct_label.strip():
        parts.append(f"正确答案：{clip(correct_label, MAX_EXPLANATION_CHARS)}")
    if explanation.strip():
        parts.append(f"解析：{clip(explanation, MAX_EXPLANATION_CHARS)}")
    return "；".join(parts)


def render_facts(
    *,
    thread: sqlite3.Row | None,
    source_label: str,
    prompt: str,
    options: str,
    answer: str,
    verdict: str,
    hint_used: bool | None = None,
    review_basis: str,
    card_material: str | None = None,
    hint_state: Mapping[str, Any] | None = None,
) -> str:
    """The saved facts as the data section the prompt carries."""

    lines = [] if thread is None else [
        f"学习线程：{str(thread['title'] or thread['problem_statement'] or '').strip()}"
        f"（线程版本 {int(thread['revision'])}）",
    ]
    lines.extend([
        f"来源：{source_label}",
        f"题面：{clip(prompt, MAX_PROMPT_CHARS) or '（未保存题面）'}",
    ])
    if card_material:
        lines.append(f"卡片显示材料（非正式题干）：\n{card_material}")
    if options:
        lines.append(f"选项：{clip(options, MAX_OPTIONS_CHARS)}")
    lines.append(
        f"学习者已提交的作答：{clip(answer, MAX_ANSWER_CHARS) or '（未保存内容）'}"
    )
    lines.append(f"系统判定：{verdict}")
    state = hint_state.get("state") if isinstance(hint_state, Mapping) else None
    flag = hint_state_flag(hint_state) if hint_state is not None else hint_used
    if state == HINT_STATE_UNKNOWN or flag is None:
        hint_answer = "未知"
    elif flag:
        hint_answer = "是"
    else:
        hint_answer = "否"
    lines.append(f"作答前是否看过提示：{hint_answer}")
    if isinstance(hint_state, Mapping):
        scope = hint_state.get("scope")
        kind = scope.get("kind") if isinstance(scope, Mapping) else None
        label = HINT_STATE_LABELS.get(str(state), "未知")
        lines.append(
            f"提示状态：{label}（来源：{hint_state.get('source')}；范围：{kind}；"
            "应用内记录不能证明外部无辅助，明确未记录不等于完全独立完成）"
        )
    lines.append(
        "点评基准："
        + {
            coach_review.BASIS_JUDGED: "已保存的正式判定",
            coach_review.BASIS_NOT_JUDGED_BY_DESIGN: "按题型不判定（本题不计入复习）",
        }.get(review_basis, "只有观察记录，没有正式判定")
    )
    lines.append(
        "教学归因边界：系统判定只记录这次作答与冻结标准的比较结果，"
        "不是对学习者认知原因的判断；点评提出的错因只能作为待验证的教学假设。"
    )
    return "\n".join(lines)


__all__ = [
    "MAX_ANSWER_CHARS",
    "MAX_EXCERPT_CHARS",
    "MAX_EXPLANATION_CHARS",
    "MAX_OPTIONS_CHARS",
    "MAX_PROMPT_CHARS",
    "clip",
    "excerpt",
    "render_facts",
    "render_options",
    "verdict_line",
]
