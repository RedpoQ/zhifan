"""#1136 protocol split: JSON explainer contract vs Markdown conversation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.services import (
    explainer_generic_generation,
    interactive_explainer_service as explainer,
)
from app.services.agent import adaptive_teaching
from app.services.explainer_visualization_plan import (
    VISUALIZATION_PROMPT,
    VISUALIZATION_SHAPE_PROMPT,
)
from tests.explainer_generic_samples import MODEL_RESPONSES

BACKEND = Path(__file__).resolve().parents[1]
APP = BACKEND / "app"
JSON_PROMPT_SYMBOLS = (
    "VISUALIZATION_PROMPT",
    "VISUALIZATION_SHAPE_PROMPT",
    "VISUALIZATION_CONTRACT_PROMPT",
    "VISUALIZATION_REQUIRED_PROMPT",
)
JSON_PROMPT_OWNERS = {
    "services/explainer_generic_generation.py",
    "services/interactive_explainer_service.py",
}


def _fenced(payload: object) -> str:
    return "```json\n" + json.dumps(payload, ensure_ascii=False) + "\n```"


def test_markdown_conversation_prompt_uses_existing_visual_carriers_only() -> None:
    prompt = adaptive_teaching.render_adaptive_prompt(
        user_input="解释一下二叉树",
        teaching_context={"requestedMode": "guided"},
    )
    assert adaptive_teaching.SECTION_CONVERSATION_VISUALIZATION in prompt
    assert adaptive_teaching.MARKDOWN_CONVERSATION_PROMPT in prompt
    assert "Markdown" in prompt
    assert "artifact.create" in prompt
    assert "不新建聊天消息协议" in prompt
    assert VISUALIZATION_PROMPT not in prompt
    assert VISUALIZATION_SHAPE_PROMPT not in prompt
    for token in (
        "顶层 visualization 字段",
        '"visualization":',
        '"svg":',
        "needed=true",
        "needed=false",
        "viewBox",
        "learningIntent",
    ):
        assert token not in prompt


def test_json_explainer_prompts_keep_the_visualization_contract() -> None:
    prompts = (
        explainer._MODEL_PROMPT,
        explainer._NO_MATERIAL_MODEL_PROMPT,
        explainer._SHORT_MODEL_PROMPT,
        explainer._SHORT_NO_MATERIAL_MODEL_PROMPT,
        explainer._STEPS_ONLY_PROMPT,
        explainer._STEPS_ONLY_NO_MATERIAL_PROMPT,
        explainer_generic_generation.GENERIC_GENERATION_PROMPT,
    )
    for prompt in prompts:
        assert VISUALIZATION_PROMPT in prompt
        assert VISUALIZATION_SHAPE_PROMPT in prompt
        assert '"visualization":' in prompt
        assert '"svg":' in prompt


def test_json_visualization_prompt_symbols_stay_in_json_explainer_entries() -> None:
    consumers: set[str] = set()
    for path in sorted(APP.rglob("*.py")):
        relative = path.relative_to(APP).as_posix()
        if relative == "services/explainer_visualization_plan.py":
            continue
        source = path.read_text(encoding="utf-8")
        if any(symbol in source for symbol in JSON_PROMPT_SYMBOLS):
            consumers.add(relative)
    assert consumers == JSON_PROMPT_OWNERS


def test_fenced_json_cannot_bypass_the_json_explainer_contract() -> None:
    plan = {
        "needed": True,
        "type": "inline_svg",
        "medium": "inline_svg",
        "genre": "树/层级关系图",
        "rationale": "节点连线更清楚。",
        "learningIntent": "看懂层级关系。",
    }
    steps_only = {
        "title": "标题",
        "summaryMarkdown": "正文",
        "textAlternative": "文字替代",
        "complexity": "static_card",
        "steps": [{"label": "步骤", "text": "说明", "page": None}],
        "visualization": plan,
    }
    with pytest.raises(explainer.ExplainerError) as exc:
        explainer._parse_model_response(_fenced(steps_only))
    assert exc.value.code == "INVALID_MODEL_RESPONSE"

    bad_plan = {**steps_only, "visualization": {**plan, "needed": "yes"}}
    with pytest.raises(explainer.ExplainerError) as exc:
        explainer._parse_model_response(_fenced(bad_plan))
    assert exc.value.code == "INVALID_MODEL_RESPONSE"

    generic = json.loads(MODEL_RESPONSES[2])
    generic["visualization"] = plan
    parsed = explainer_generic_generation.parse_generic_response(_fenced(generic))
    assert parsed["visualization"]["needed"] is True

    generic_bad = {**generic, "visualization": {**plan, "needed": "yes"}}
    with pytest.raises(ValueError):
        explainer_generic_generation.parse_generic_response(_fenced(generic_bad))
