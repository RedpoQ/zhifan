"""Render the bounded central workbench UI state section for coach prompts."""

from __future__ import annotations

from collections.abc import Mapping

SECTION_CENTRAL_WORKBENCH = "【数据·中央工作区当前状态】"

_TAB_LABELS = {
    "source": "原文对照",
    "draft": "笔记草稿",
    "challenge": "巩固测验",
    "explainer": "建模理解",
}


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def render_central_workbench_section(central: Mapping[str, object] | None) -> str:
    if not isinstance(central, Mapping):
        return ""
    tab = _text(central.get("tab")) or "未知视图"
    lines = [SECTION_CENTRAL_WORKBENCH, f"当前中央视图：{_TAB_LABELS.get(tab, tab)}"]
    artifact = central.get("artifact")
    if not isinstance(artifact, Mapping):
        lines.append("当前中央没有可读取的工件。不要根据旧对话或旧工件猜测中央内容。")
        lines.append("读取边界：只能读取当前线程、当前中央状态，以及下面明确列出的内容。")
        return "\n".join(lines)
    title = _text(artifact.get("title")) or "未命名工件"
    kind = _text(artifact.get("kind")) or "未知类型"
    artifact_id = _text(artifact.get("artifactId")) or "未知身份"
    revision = artifact.get("revision")
    revision_text = f"，修订 {revision}" if isinstance(revision, int) else ""
    lines.append(f"当前工件：{title}（类型：{kind}，身份：{artifact_id}{revision_text}）")
    summary = _text(artifact.get("summary"))
    if summary:
        lines.append(f"可读取的工件摘要：{summary}")
    step = artifact.get("currentStep")
    if isinstance(step, Mapping):
        step_number = step.get("step")
        total = step.get("total")
        label = _text(step.get("label")) or "当前步骤"
        text = _text(step.get("text")) or ""
        lines.append(f"当前可视化步骤：{step_number}/{total} · {label}")
        if text:
            lines.append(f"步骤内容：{text}")
        page = step.get("page")
        if isinstance(page, int):
            lines.append(f"步骤页码：原文 p.{page}")
    lines.append("读取边界：工件摘要和当前步骤属于中央界面状态，不等于资料原文或掌握结论。")
    return "\n".join(lines)
