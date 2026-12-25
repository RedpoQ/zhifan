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
    practice_item = central.get("practiceItem")
    if isinstance(practice_item, Mapping) and not isinstance(artifact, Mapping):
        item_id = _text(practice_item.get("itemId")) or "未知题目"
        kind = _text(practice_item.get("kind")) or "未知题型"
        prompt_text = _text(practice_item.get("prompt")) or ""
        attempt_count = practice_item.get("attemptCount")
        attempt_num = (
            attempt_count
            if isinstance(attempt_count, int) and not isinstance(attempt_count, bool)
            else 0
        )
        hint_viewed = bool(practice_item.get("hintViewed"))
        reveal_requested = bool(practice_item.get("revealRequested"))
        lines.append(
            f"当前巩固测验题：{item_id}（题型：{kind}，"
            f"已提交尝试：{attempt_num} 次，"
            f"已看提示：{'是' if hint_viewed else '否'}）"
        )
        if attempt_num == 0 and not reveal_requested:
            lines.append(
                "读取边界：当前题干已按防剧透保护隐藏，请先引导学习者凭自己的理解在中央区完成首次提交，不要猜测题目内容；"
                "如果学习者确实不会，请提示其点击「不会，请教练直接讲」以查看讲解并记为需回看。"
            )
            return "\n".join(lines)
        if prompt_text:
            lines.append(f"题干：{prompt_text}")
        raw_options = practice_item.get("visibleOptions")
        if isinstance(raw_options, list) and raw_options:
            rendered_opts: list[str] = []
            for option in raw_options:
                if not isinstance(option, Mapping):
                    continue
                opt_key = _text(option.get("key"))
                opt_label = _text(option.get("label"))
                if opt_key and opt_label:
                    rendered_opts.append(f"{opt_key}: {opt_label}")
            if rendered_opts:
                lines.append("可见选项：" + " | ".join(rendered_opts))
        if reveal_requested:
            lines.append(
                "读取边界：学习者已明确表示不会并请求直接讲解"
                "（系统已标记为「教练已讲 · 需回看 / 非独立掌握」）；"
                "请直接讲清正确答案、核心原理与易错点，不要反复追问拖延。"
            )
        else:
            lines.append(
                "读取边界：这是学习者已提交尝试后的当前测验题干与可见选项，可结合学习者思路精准复盘错因。"
            )
        return "\n".join(lines)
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
