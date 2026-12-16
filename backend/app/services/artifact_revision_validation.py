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

from app.services.agent.openui_catalog import OPENUI_CATALOG_V2_COMPONENTS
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


def validate_revision_document(kind: str, document: Any) -> None:
    if kind == "interactive_html":
        validate_explainer_document(document)
        return
    if kind not in ("openui", "lesson"):
        raise ValueError(f"不支持编辑该工件类型：{kind}")
    components = openui_components(document)
    if components is None or not components:
        raise ValueError("交互内容必须是非空的组件数组。")
    seen: set[str] = set()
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
        props = block.get("props")
        if props is not None and not isinstance(props, Mapping):
            raise ValueError(f"组件 {component_id} 的 props 必须是对象。")


def submission_component_issue(
    document: Any, component_id: str, _answer_kind: object = None
) -> str | None:
    components = openui_components(document)
    if components is None:
        return None
    node = next((item for item in components if item.get("id") == component_id), None)
    if node is None:
        return None
    component = node.get("component")
    if str(component) not in SUBMITTABLE_COMPONENT_KINDS:
        return "该交互组件不是正式作答控件，拖动或调参不会记为作答。"
    return None
