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

from app.services.agent.openui_catalog import render_openui_catalog_v2_guidance
from app.services.agent.prompt import (
    ADAPTIVE_TEACHING_CONTRACT,
    PROCEDURE_DIRECTORY_HEADER,
    PRODUCT_PERSONA,
    build_system_prompt,
    render_prompt,
)
from app.services.agent.runtime_assembly import persona_patch_text
from app.services.explainer_visualization_plan import VISUALIZATION_PROMPT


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


def test_persona_keeps_changed_mind_explanations_from_leaking_the_pending_answer() -> None:
    """#1074：改口要求讲清通用原理时直接讲清，但不顺带算出受保护练习题的具体答案。"""

    system = build_system_prompt()
    assert "用户改口、撤回或引述此前要求时，以最新明确请求为准" in system
    assert "作答前用户改口要求讲清通用原理或公式时" in system
    assert "直接讲清原理、公式或另举一个不同数据的新例子" in system
    assert "不顺带算出或透露当前这道练习题的具体数值答案" in system
    assert "也不追加追问" in system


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


def test_user_prompt_includes_current_central_artifact_and_step() -> None:
    rendered = render_prompt(
        user_input="中央这一步是什么意思？",
        central_workbench={
            "threadId": "thread_1",
            "tab": "explainer",
            "artifact": {
                "artifactId": "art_1",
                "revision": 2,
                "title": "二分查找",
                "kind": "interactive_html",
                "summary": "每次把区间折半。",
                "currentStep": {
                    "step": 2,
                    "total": 4,
                    "label": "缩小区间",
                    "text": "保留左半段。",
                    "page": 3,
                },
            },
        },
    )
    assert "二分查找" in rendered
    assert "interactive_html" in rendered
    assert "当前可视化步骤：2/4" in rendered
    assert "保留左半段" in rendered
    assert "中央界面状态" in rendered


def test_user_prompt_states_when_central_has_no_readable_artifact() -> None:
    rendered = render_prompt(
        user_input="中央现在显示什么？",
        central_workbench={"threadId": "thread_1", "tab": "challenge", "artifact": None},
    )
    assert "当前中央没有可读取的工件" in rendered
    assert "不要根据旧对话或旧工件猜测中央内容" in rendered


def test_the_resident_contract_covers_the_four_daily_teaching_moves() -> None:
    """#758：诊断、讲解、追问-费曼、练习/直接回答都在常驻契约里，不必先加载技能。"""

    assert 600 <= len(ADAPTIVE_TEACHING_CONTRACT) <= 800, len(ADAPTIVE_TEACHING_CONTRACT)
    for marker in ("讲解：", "诊断：", "追问与费曼：", "练习："):
        assert marker in ADAPTIVE_TEACHING_CONTRACT, marker
    assert "用户当轮的话优先" in ADAPTIVE_TEACHING_CONTRACT
    assert "同一轮里先后切换" in ADAPTIVE_TEACHING_CONTRACT
    assert "直接给足、不再劝阻" in ADAPTIVE_TEACHING_CONTRACT
    assert "不用提问、复述或卡片变相考查" in ADAPTIVE_TEACHING_CONTRACT
    assert "一次答对不等于掌握" in ADAPTIVE_TEACHING_CONTRACT
    assert "不输出等级或分数" in ADAPTIVE_TEACHING_CONTRACT


def test_the_stable_prefix_carries_no_per_run_skill_directory() -> None:
    prefix = build_system_prompt()

    assert PROCEDURE_DIRECTORY_HEADER not in prefix
    assert "`retrieval-practice`" not in prefix
    assert "`openui-card-catalog`" not in prefix
    assert render_openui_catalog_v2_guidance() not in prefix
    assert "bindSliderId" not in prefix


def test_recent_observations_render_as_read_only_data() -> None:
    rendered = render_prompt(
        user_input="继续",
        learning_context={
            "goal": {"name": "目标"},
            "recentObservations": {
                "state": "records",
                "notice": "观察是系统记录的事实，不是证据、不是掌握结论。",
                "items": [
                    {
                        "id": "obs-2",
                        "sourceType": "app_observed",
                        "method": "practice_pack_submission",
                        "occurredAt": "2026-11-18T10:05:00+00:00",
                        "resourceRef": {"kind": "practice", "id": "q-1"},
                        "body": "修正后的观察",
                        "supersedesId": "obs-1",
                    }
                ],
                "omitted": 1,
            }
        },
    )

    assert "【数据·近期观察（只读投影，不是证据或掌握结论）】" in rendered
    assert "不是证据" in rendered
    assert "修正后的观察" in rendered
    assert "obs-1" in rendered
    assert "另有 1 条更早的观察" in rendered


def test_markdown_prompts_do_not_carry_the_json_visualization_contract() -> None:
    system = build_system_prompt()
    user = render_prompt(user_input="解释一下闭包")
    for text in (system, user):
        assert VISUALIZATION_PROMPT not in text
        assert "顶层 visualization 字段" not in text
        assert '"visualization":' not in text
        assert '"svg":' not in text
        assert "needed=true" not in text
        assert "viewBox" not in text
