"""Model prompt and parsing seam for the generic interactive explainer (#132).

Phase 1 owns the contract, the trusted runtime and the templates; wiring this
seam into ``interactive_explainer_service`` belongs to Phase 2 after the open
explainer-service PR lands. This module is the piece Phase 2 calls: one prompt
that asks the model to select a visualization form and answer with a declarative
scene, one parser that validates the scene through the contract, and one call
that reuses the explainer budget through
:mod:`app.services.explainer_model_call` so no second budget number or timeout
exists here.
"""
from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

from app.services import explainer_model_call, model_access
from app.services.explainer_answer_fields import parse_answer_fields
from app.services.explainer_generic_contract import (
    GENERIC_CONTRACT_PROMPT,
    parse_generic_scene,
)
from app.services.explainer_visualization_plan import (
    VISUALIZATION_PROMPT,
    VISUALIZATION_SHAPE_PROMPT,
    parse_visualization_plan,
    validate_plan_consistency,
)

CODE_FENCE_RULE = (
    "外层 JSON 不使用 Markdown 代码围栏；"
    "summaryMarkdown 里的代码示例或算法代码必须写成 ```语言 围栏代码块并闭合围栏，"
    "不得写成缩进段落或行内文本。"
)

GENERIC_GENERATION_PROMPT = (
    "你在为一份学习讲解选择可视化形态并组织受信任的图解载荷。"
    "只返回一个 JSON 对象，不要解释。"
    "不要写可执行脚本、外部资源或普通 HTML/CSS/JS 演示；"
    "静态自包含内联 SVG 是允许的例外。"
    '形状：{"title": ..., "summaryMarkdown": ..., '
    + VISUALIZATION_SHAPE_PROMPT
    + ', "scene": {"kind": ...}}。'
    "needed=true 时必须有 svg、scene 或 demo 之一，不能只有 steps；"
    "needed=false 时不得返回 svg 或 scene。"
    + VISUALIZATION_PROMPT
    + GENERIC_CONTRACT_PROMPT
    + CODE_FENCE_RULE
)

GENERIC_HINT_PROMPT = (
    " 动态交互/场景数据优先用下面的通用场景契约（流程→process、轨迹→trace、"
    "曲线→relation、向量→vector、层级/图→tree；"
    "旧 demo 契约（mechanism / param）兼容保留）。"
    "是否需要图解由你的 visualization 计划显性决定，不按主题关键词套固定模板；"
    "选择不做图时用 needed=false + static_card steps 或文字讲解即可："
    + GENERIC_GENERATION_PROMPT
)


def parse_generic_response(raw: str) -> dict[str, Any]:
    """One generic model answer as ``title``/``summaryMarkdown``/scene."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("AI 返回为空。")
    text = raw.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text).strip()
    try:
        data = json.loads(text)
    except (TypeError, ValueError) as exc:
        raise ValueError("AI 返回的 JSON 无效。") from exc
    if not isinstance(data, Mapping):
        raise ValueError("AI 返回必须是 JSON 对象。")
    title, summary_markdown = parse_answer_fields(data)
    visualization = (
        parse_visualization_plan(data.get("visualization"))
        if "visualization" in data
        else None
    )
    validate_plan_consistency(data, visualization)
    scene = data.get("scene")
    kind = scene.get("kind") if isinstance(scene, Mapping) else None
    parsed_scene = parse_generic_scene(kind, scene)
    return {
        "title": title,
        "summaryMarkdown": summary_markdown,
        "kind": parsed_scene["kind"],
        "scene": parsed_scene,
        "visualization": visualization,
    }


def generate_generic(
    client: Any, *, prompt: str, context: str
) -> dict[str, Any]:
    """One generic generation attempt with the shared explainer budget."""
    return explainer_model_call.generate(
        client, prompt, context, parse_generic_response
    )


def generate_generic_with_configured_model(
    *, prompt: str, context: str, conversation_id: str | None = None
) -> dict[str, Any]:
    """Resolve the configured client through ``model_access`` and generate."""
    client, provenance = model_access.require_client(conversation_id=conversation_id)
    result = generate_generic(client, prompt=prompt, context=context)
    result["provenance"] = provenance
    return result
