"""Pre-submit delivery rules for persisted Question rows.

The current rule generator cannot establish that structured options are
semantically neutral.  Every learner therefore receives an independent-text
prompt, while the original Question interaction data remains persisted for
history and later, separately reviewed work.
"""

from __future__ import annotations

import re


_CHOICE_LANGUAGE = re.compile(r"选择|哪一项|哪些说法|请选择|选项")
_SELF_CONTAINED_JUDGMENT = re.compile(
    r'^命题：\s*.+\s*请只输入[“"]正确[”"]或[“"]错误[”"]。?$',
)


def learner_delivery(_question_row: object) -> tuple[str, list[dict[str, str]]]:
    """Return the only pre-submit interaction representation the learner may receive."""
    return "text", []


def independent_free_response_prompt(
    *,
    question_type: str,
    learning_unit_title: str = "",
    original_stem: str = "",
) -> str:
    """Build an independently answerable prompt without reading answer evidence.

    Historical and LLM rows may retain multiple-choice wording even though their
    options are deliberately withheld.  In that case (and for every persisted
    choice-like type) a topic-only free-response prompt is safer than trying to
    repair the original question from its answer, explanation, or source refs.
    """
    topic = learning_unit_title.strip() or "本学习单元"

    if question_type == "evidence_tracing":
        return f"请用自己的话说明「{topic}」中的一项关键结论，并说明支持它的资料依据。"
    if question_type in {"single_choice", "multiple_choice", "judgment"}:
        return f"请用自己的话说明「{topic}」的核心概念、成立条件或关键关系。"
    if original_stem and not _CHOICE_LANGUAGE.search(original_stem):
        return original_stem
    return f"请用自己的话说明「{topic}」的核心概念、成立条件或关键关系。"


def is_self_contained_text_judgment(question_row: object) -> bool:
    """Whether a persisted judgment row is safe to deliver and judge as text.

    A judgment prompt can remain visible only when its own text supplies both
    the proposition and the two allowed responses.  This deliberately ignores
    historical option keys and never uses answer evidence to repair a stem.
    """
    return (
        str(question_row["type"] or "").strip() == "judgment"
        and str(question_row["answer"] or "").strip() in {"正确", "错误"}
        and bool(_SELF_CONTAINED_JUDGMENT.fullmatch(str(question_row["stem"] or "").strip()))
    )


def learner_delivery_stem(
    question_row: object,
    *,
    learning_unit_title: str = "",
) -> str:
    """Build a safe prompt for a persisted Question row."""
    if is_self_contained_text_judgment(question_row):
        return str(question_row["stem"] or "").strip()
    return independent_free_response_prompt(
        question_type=str(question_row["type"] or "").strip(),
        learning_unit_title=learning_unit_title,
        original_stem=str(question_row["stem"] or "").strip(),
    )
