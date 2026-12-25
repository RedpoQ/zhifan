"""Structural guards for artifact revisions and interactive submissions.

The OpenUI component whitelist is the catalog the model is given
(``agent.openui_catalog``); the explainer document contract is the existing
validator in ``explainer_document``. This module only reads those owners and
reports an issue, so it is not a second catalog or a second explainer contract.
The frontend ``decodeOpenUIArtifact`` / ``validateOpenUIDocument`` remains the
owner of semantic component validation; these guards refuse an edit or a
submission that cannot name a real component of a stored revision.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from app.services.agent.openui_catalog import (
    OPENUI_CATALOG_V2_COMPONENTS,
    OPENUI_MAX_COMPONENTS,
    validate_openui_component_props,
    validate_openui_slider_references,
)
from app.services.explainer_document import validate_explainer_document

SUBMITTABLE_COMPONENT_KINDS = {
    "shortAnswer": "short-answer",
    "choice": "choice",
}


def openui_components(document: Any) -> list[Mapping[str, Any]] | None:
    if isinstance(document, Mapping) and "root" in document:
        root = document.get("root")
        if isinstance(root, Mapping):
            document = root.get("components")
    if isinstance(document, Mapping):
        document = document.get("components")
    if not isinstance(document, Sequence) or isinstance(document, (str, bytes)):
        return None
    return [item for item in document if isinstance(item, Mapping)]


def _component_props(block: Mapping[str, Any]) -> Any:
    if "props" in block:
        return block["props"]
    return {
        key: value for key, value in block.items() if key not in ("id", "component")
    }


def _document_props_entries(
    components: Sequence[Mapping[str, Any]],
) -> list[tuple[str, str, Mapping[str, Any]]]:
    entries: list[tuple[str, str, Mapping[str, Any]]] = []
    for index, block in enumerate(components, start=1):
        component = block.get("component")
        if (
            not isinstance(component, str)
            or component not in OPENUI_CATALOG_V2_COMPONENTS
        ):
            continue
        component_id = block.get("id")
        label = (
            component_id
            if isinstance(component_id, str) and component_id.strip()
            else f"#{index}"
        )
        props = _component_props(block)
        if not isinstance(props, Mapping):
            raise ValueError(f"组件 {label} 的 props 必须是对象。")
        validate_openui_component_props(component, props, component_id=label)
        entries.append((label, component, props))
    validate_openui_slider_references(entries)
    return entries


def validate_revision_document(kind: str, document: Any) -> None:
    if kind == "interactive_html":
        validate_explainer_document(document)
        return
    if kind not in ("openui", "lesson"):
        raise ValueError(f"不支持编辑该工件类型：{kind}")
    components = openui_components(document)
    if components is None or not components:
        raise ValueError("交互内容必须是非空的组件数组。")
    if len(components) > OPENUI_MAX_COMPONENTS:
        raise ValueError(f"交互内容组件数量超过上限 {OPENUI_MAX_COMPONENTS}。")
    seen: set[str] = set()
    entries: list[tuple[str, str, Mapping[str, Any]]] = []
    for index, block in enumerate(components, start=1):
        component_id = block.get("id")
        if not isinstance(component_id, str) or not component_id.strip():
            raise ValueError(f"第 {index} 个组件缺少 id。")
        if component_id in seen:
            raise ValueError(f"组件 id 重复：{component_id}")
        seen.add(component_id)
        component = block.get("component")
        if (
            not isinstance(component, str)
            or component not in OPENUI_CATALOG_V2_COMPONENTS
        ):
            raise ValueError(f"组件不在 OpenUI v2 白名单内：{component!r}")
        props = _component_props(block)
        if not isinstance(props, Mapping):
            raise ValueError(f"组件 {component_id} 的 props 必须是对象。")
        validate_openui_component_props(component, props, component_id=component_id)
        entries.append((component_id, component, props))
    validate_openui_slider_references(entries)


def submission_component_issue(
    *,
    kind: str,
    document: Any,
    component_id: str,
    answer_kind: object = None,
) -> str | None:
    """Why a submission cannot name this component, or ``None`` when it can.

    The submission must name a real, submittable component of the revision it
    targets: an interactive_html explainer has no component submission surface,
    and a component id that is not in the stored OpenUI structure never existed.
    The answer kind must match the component's declared capability.
    """
    if kind == "interactive_html":
        return "交互讲解不接收组件作答。"
    if kind not in ("openui", "lesson"):
        return f"不支持提交该工件类型：{kind}"
    components = openui_components(document)
    if components is None:
        return "交互内容不是可识别的组件数组，无法核对应答组件。"
    node = next((item for item in components if item.get("id") == component_id), None)
    if node is None:
        return "组件不在当前修订的交互内容里。"
    component = node.get("component")
    expected_kind = SUBMITTABLE_COMPONENT_KINDS.get(str(component))
    if expected_kind is None:
        return "该交互组件不是正式作答控件，拖动或调参不会记为作答。"
    if answer_kind is not None and answer_kind != expected_kind:
        return "回答类型与组件类型不匹配。"
    try:
        _document_props_entries(components)
    except ValueError as exc:
        return f"交互内容结构不合法：{exc}"
    return None
