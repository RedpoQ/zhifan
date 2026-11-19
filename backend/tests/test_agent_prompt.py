"""The product persona (backend-owned) and where it is delivered.

What these tests prove:

* the persona still makes the material boundary and the "one answer is not
  mastery" rules explicit - the candidate-A review must add to them, never
  soften them (softening is a regression, not a rewrite);
* the persona names the material kinds the model cannot see (notes, weakness
  list, review schedule) without claiming it has read them;
* the persona answers the user's current question before expanding;
* the ownership of that text stays in ``app/services/agent/prompt.py``: it is
  delivered as the DSH system prompt's ``personaPrefix`` (``runtime_assembly``),
  and the user prompt does not repeat it.
"""

from __future__ import annotations

import pytest

from app.services.agent.prompt import (
    OPENUI_COMPONENT_GUIDANCE,
    PRODUCT_PERSONA,
    STRUCTURED_TEACHING_GUIDANCE,
    render_prompt,
)
from app.services.agent.runtime_assembly import persona_patch_text


def test_persona_keeps_the_material_boundary_rules_intact() -> None:
    # 现有规则比候选文案更具体；补文案时不得把它们改弱或删掉。
    assert "没有材料时也可以学习" in PRODUCT_PERSONA
    assert "有材料时以材料为依据" in PRODUCT_PERSONA
    assert "材料之外的补充必须明确区分" in PRODUCT_PERSONA
    assert "不确定就说不确定" in PRODUCT_PERSONA

    assert "不等于已经掌握" in PRODUCT_PERSONA
    assert "不要替用户下掌握结论" in PRODUCT_PERSONA
    assert "不要假设未提供的信息，也不要索取路径" in PRODUCT_PERSONA
    # 身份类文案不进入 persona（历史回归点）。
    assert "是谁" not in PRODUCT_PERSONA


def test_persona_limits_visibility_to_supplied_state() -> None:
    assert "【数据·学习状态快照】" in PRODUCT_PERSONA
    assert "弱点和复习安排" in PRODUCT_PERSONA
    assert "除此之外，你不能访问资料库" in PRODUCT_PERSONA
    assert "笔记" in PRODUCT_PERSONA
    # 快照是有限投影，不是对其他数据的访问承诺。
    for claim in ("已读过", "读过你的", "已查看你的"):
        assert claim not in PRODUCT_PERSONA


def test_persona_answers_the_current_question_first() -> None:
    assert "先回应用户当前的问题" in PRODUCT_PERSONA
    # 这仍然是「先答复再解释」，不是把每轮对话变成测验。
    assert PRODUCT_PERSONA.index("先回应用户当前的问题") < PRODUCT_PERSONA.index(
        "再补充解释"
    )


def test_persona_patch_carries_the_persona_as_the_system_prompt_prefix() -> None:
    patch = persona_patch_text()
    assert "personaPrefix: |-" in patch
    assert "- id: system-prompt" in patch
    for line in PRODUCT_PERSONA.splitlines():
        if not line:
            continue
        assert f"      {line}" in patch, "persona 的每一行都必须落进 personaPrefix"


@pytest.mark.parametrize("learning_context", [None, {"goal": {"name": "目标"}}])
def test_user_prompt_does_not_repeat_the_persona(learning_context) -> None:
    prompt = render_prompt(user_input="什么是二分查找", learning_context=learning_context)
    assert "不要替用户下掌握结论" not in prompt
    assert "弱点清单" not in prompt


def test_openui_guidance_uses_the_v1_catalog_field_names() -> None:
    """The model must be told the names the frontend catalog actually accepts."""

    comparison = OPENUI_COMPONENT_GUIDANCE["comparison"]
    assert '"leftLabel": string' in comparison
    assert '"rightLabel": string' in comparison
    assert "leftTitle" not in comparison
    assert "rightTitle" not in comparison

    hint = OPENUI_COMPONENT_GUIDANCE["hint"]
    assert '"summary": string' in hint
    assert '"body": string' in hint
    assert '"title"' not in hint
    assert '"text"' not in hint

    slider = OPENUI_COMPONENT_GUIDANCE["slider"]
    assert '"label": string' in slider
    assert '"value"?: number' in slider
    # step is required by the catalog, not optional (the old prompt said `step?`).
    assert '"step": number' in slider
    assert '"step"?' not in slider
    assert "initialValue" not in slider

    # The rendered guidance is built from the same data, so the UI-facing text
    # cannot drift from the assertions above.
    for spec in OPENUI_COMPONENT_GUIDANCE.values():
        assert spec in STRUCTURED_TEACHING_GUIDANCE
