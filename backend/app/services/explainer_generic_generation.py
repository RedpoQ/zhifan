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
from app.services.explainer_generic_contract import (
    GENERIC_CONTRACT_PROMPT,
    parse_generic_scene,
)

_TITLE_LENGTH = 200
_SUMMARY_LENGTH = 4000

CODE_FENCE_RULE = (
    "外层 JSON 不使用 Markdown 代码围栏；"
    "summaryMarkdown 里的代码示例或算法代码必须写成 ```语言 围栏代码块并闭合围栏，"
    "不得写成缩进段落或行内文本。"
)

GENERIC_GENERATION_PROMPT = (
    "你在为一份学习讲解选择可视化形态并给出声明式场景数据。"
    "只返回一个 JSON 对象，不要写 HTML/CSS/JS，不要解释。"
    '形状：{"title": ..., "summaryMarkdown": ..., "scene": {"kind": ...}}。'
    + GENERIC_CONTRACT_PROMPT
    + CODE_FENCE_RULE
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
    title = data.get("title")
    if (
        not isinstance(title, str)
        or not title.strip()
        or len(title.strip()) > _TITLE_LENGTH
    ):
        raise ValueError("AI 返回缺少有效 title。")
    summary_markdown = data.get("summaryMarkdown")
    if (
        not isinstance(summary_markdown, str)
        or not summary_markdown.strip()
        or len(summary_markdown.strip()) > _SUMMARY_LENGTH
    ):
        raise ValueError("AI 返回缺少有效 summaryMarkdown。")
    scene = data.get("scene")
    kind = scene.get("kind") if isinstance(scene, Mapping) else None
    parsed_scene = parse_generic_scene(kind, scene)
    return {
        "title": title.strip(),
        "summaryMarkdown": summary_markdown.strip(),
        "kind": parsed_scene["kind"],
        "scene": parsed_scene,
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
