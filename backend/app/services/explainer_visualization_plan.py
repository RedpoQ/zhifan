"""Model-explicit visualization plan contract for the JSON explainer (#1017).

The model decides whether a visual is needed, which medium/type fits, what
genre of expression it is, why it chose it and what the learner should gain.
This module owns that plan's closed shape, its bounds and the prompt text the
JSON explainer generation seams carry. The Markdown teaching conversation never
asks for this JSON field; conversational visuals use existing artifact and
Activity carriers (#1136). It is a pure contract: no database and no runtime
service access; it only reuses the pure demo-shape contract to check whether a
demo is actually renderable.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.services.explainer_demo_contract import (
    DEMO_SHAPE_MECHANISM,
    DEMO_SHAPE_PARAM,
    parse_demo,
)

PLAN_KEYS = frozenset(
    {"needed", "type", "medium", "genre", "rationale", "learningIntent"}
)
MAX_LABEL_LENGTH = 80
MAX_TEXT_LENGTH = 400

VISUALIZATION_PROMPT = (
    "每个回答都必须包含顶层 visualization 字段（必需，不能省略）："
    '{"needed": true|false, "type": string, "medium": string, '
    '"genre": string, "rationale": string, "learningIntent": string}。'
    "visualization 必须由你显性决定，不允许让代码按主题名词替你猜，"
    "也不按主题关键词套固定图形模板："
    "你应根据学习目标、内容难度和读者是否需要图形辅助，自主决定是否画图以及用什么表达形式；"
    "不需要图解时返回 needed=false，并在 rationale 写明理由"
    "（例如纯定义、一句话结论、文字已足够），"
    "此时不得返回 svg 或任何交互图解载荷，"
    "可用 complexity=\"static_card\" + steps 或文字讲解；"
    "需要图解时返回 needed=true，并选择一种受支持的载荷："
    "顶层 "
    '"svg": "<svg viewBox=\"0 0 720 420\">…</svg>"'
    "（静态自包含内联 SVG）或受支持的声明式图解载荷（通用场景或 demo）；"
    "needed=true 时不能只有 steps。"
    "type/medium 至少给一个（例如 inline_svg、steps、none）；"
    "genre 写表达类型（例如树/层级、流程、时序、函数曲线、向量、对照）；"
    "rationale 写为什么这样选；learningIntent 写希望读者理解什么。"
    "SVG 只允许静态图形标签"
    "（svg/g/rect/circle/ellipse/line/polyline/polygon/path/text/tspan/title/desc）"
    "与安全呈现属性，必须给出 viewBox；"
    "禁止可执行脚本（script）、foreignObject、事件属性（on*）、href、xlink:href、"
    "style 属性与 url()、外链/图片/字体/网络资源、DOCTYPE、注释和 XML 声明，"
    "不要写 xmlns；禁止外部 CDN、可执行脚本、外部资源或普通 HTML/CSS/JS 演示；"
    "静态自包含内联 SVG 是唯一允许的例外。"
    "同一答案里只能选择一种图解载荷。"
)
VISUALIZATION_SHAPE_PROMPT = (
    ' "visualization": {"needed": true|false, "type": string, "medium": string, '
    '"genre": string, "rationale": string, "learningIntent": string}（必需）,'
    ' "svg": "<svg viewBox=\"0 0 720 420\">…</svg>"'
    "（仅当你在 visualization 中判定需要静态图解时提供，配 needed=true；否则省略）"
)
VISUALIZATION_CONTRACT_PROMPT = VISUALIZATION_PROMPT
VISUALIZATION_REQUIRED_PROMPT = VISUALIZATION_PROMPT


class VisualizationPlanError(ValueError):
    """A visualization plan outside the contract."""


def _bounded_text(value: Any, limit: int, field: str) -> str:
    if not isinstance(value, str):
        raise VisualizationPlanError(f"visualization.{field} 必须是字符串。")
    stripped = value.strip()
    if not stripped:
        raise VisualizationPlanError(f"visualization.{field} 不能为空。")
    if len(stripped) > limit:
        raise VisualizationPlanError(
            f"visualization.{field} 超过 {limit} 字符。"
        )
    return stripped


def parse_visualization_plan(raw: Any) -> dict[str, Any]:
    """Validate one explicit plan and return the canonical stored shape."""
    if not isinstance(raw, Mapping):
        raise VisualizationPlanError("visualization 必须是对象。")
    unknown = sorted(frozenset(raw.keys()) - PLAN_KEYS)
    if unknown:
        raise VisualizationPlanError(
            f"visualization 含不支持的字段：{', '.join(unknown)}。"
        )
    needed = raw.get("needed")
    if not isinstance(needed, bool):
        raise VisualizationPlanError("visualization.needed 必须是布尔值。")
    raw_type = raw.get("type")
    raw_medium = raw.get("medium")
    if raw_type is None and raw_medium is None:
        raise VisualizationPlanError("visualization 至少需要 type 或 medium。")
    parsed_type = (
        _bounded_text(raw_type, MAX_LABEL_LENGTH, "type")
        if raw_type is not None
        else None
    )
    parsed_medium = (
        _bounded_text(raw_medium, MAX_LABEL_LENGTH, "medium")
        if raw_medium is not None
        else None
    )
    return {
        "needed": needed,
        "type": parsed_type or parsed_medium,
        "medium": parsed_medium or parsed_type,
        "genre": _bounded_text(raw.get("genre"), MAX_LABEL_LENGTH, "genre"),
        "rationale": _bounded_text(raw.get("rationale"), MAX_TEXT_LENGTH, "rationale"),
        "learningIntent": _bounded_text(
            raw.get("learningIntent"), MAX_TEXT_LENGTH, "learningIntent"
        ),
    }


def read_visualization_plan(document: Any) -> dict[str, Any] | None:
    """Tolerant read for stored documents and the wire projection."""
    if not isinstance(document, Mapping):
        return None
    raw = document.get("visualization")
    if raw is None:
        return None
    try:
        return parse_visualization_plan(raw)
    except VisualizationPlanError:
        return None


def validate_visualization_plan(raw: Any) -> dict[str, Any]:
    """Strict alias used by the document persistence gate."""
    return parse_visualization_plan(raw)


def _demo_payload_state(data: Mapping[str, Any]) -> tuple[bool, bool]:
    demo = data.get("demo")
    if not isinstance(demo, Mapping):
        return False, False
    parsed_demo, _shape, _reason = parse_demo(demo)
    renderable = parsed_demo is not None
    degradable = (
        demo.get("shape") in (DEMO_SHAPE_MECHANISM, DEMO_SHAPE_PARAM)
        and not renderable
    )
    return renderable, degradable


def validate_plan_consistency(
    data: Mapping[str, Any], plan: Mapping[str, Any] | None
) -> None:
    """Refuse a new explicit plan that contradicts its visual payload."""
    if plan is None:
        return
    has_svg = "svg" in data
    has_scene = "scene" in data
    has_demo, has_degradable_demo = _demo_payload_state(data)
    if plan.get("needed") is True:
        if has_svg or has_scene or has_demo or has_degradable_demo:
            return
        raise VisualizationPlanError(
            "visualization.needed=true 时必须返回 svg、scene 或 mechanism/param demo，"
            "不能只有 steps。"
        )
    if has_svg or has_scene or has_demo:
        raise VisualizationPlanError(
            "visualization.needed=false 时不能返回 svg、scene 或交互图解。"
        )


__all__ = [
    "MAX_LABEL_LENGTH",
    "MAX_TEXT_LENGTH",
    "PLAN_KEYS",
    "VISUALIZATION_CONTRACT_PROMPT",
    "VISUALIZATION_PROMPT",
    "VISUALIZATION_REQUIRED_PROMPT",
    "VISUALIZATION_SHAPE_PROMPT",
    "VisualizationPlanError",
    "parse_visualization_plan",
    "read_visualization_plan",
    "validate_plan_consistency",
    "validate_visualization_plan",
]
