"""The on-demand Skill document for choosing a Learning UI expression (#1176).

Why this module exists next to :mod:`app.services.learning_ui_selection`: the
selection service owns the closed intent vocabulary, the capability negotiation
and the auditable record, while this leaf owns one thing only — the prose a
model loads on demand when it needs to decide *when* to draw and *when not to*.
Splitting the document keeps the selection module under the G11 line ceiling
without dropping a check, the same way ``learning_ui_renderer_text.py`` sits
beside the renderer owner.

What the document must never do: run a computation, render HTML/CSS/JS/SVG,
write storage, name a capability id list of its own, replace the capability
registry, or replace Activity / Observation facts. It is published into one
run's private skill directory with the same mechanism as
``openui_catalog.publish`` so the resident system prefix stays byte-identical.
"""

from __future__ import annotations

import os
from pathlib import Path

from app.services.agent.run_credential_delivery import write_private_text

SKILL_ID = "learning-ui-selection"
SKILL_SUMMARY = (
    "按学习意图选择 Learning UI 表达方式前要读的选型规则"
    "（何时画图、何时退回文字）。"
)
SKILL_HEADER = (
    "## Learning UI 表达方式选择（按需加载；选择的是注册能力，不是渲染代码）"
)
SKILL_WHEN_RULES: tuple[tuple[str, str], ...] = (
    (
        "什么时候选 OpenUI",
        "需要可交互的卡片、滑杆、选择或短答提交、对比表、步骤卡、代码轨迹"
        "或结构图，并且对应能力已在能力注册表中登记时；选的是注册能力 id，"
        "组件与属性以本轮发布的 openui-card-catalog 规程为准，不自行发明组件。",
    ),
    (
        "什么时候选参数探索",
        "某个数值参数连续变化会改变曲线、几何或状态读数，且该能力登记了"
        "确定性 compute_owner 时；数字先由所有者算好，界面只跟随本地参数，"
        "不把每次拖动写成学习事实。",
    ),
    (
        "什么时候选受控 HTML",
        "主题需要既有受控模板（冻结 iframe 里的步骤、机制或电路模板）已覆盖的"
        "交互，且只能传模板合同接受的字段；不生成 HTML/CSS/JS，不改 CSP 或"
        "sandbox。",
    ),
    (
        "什么时候选 SVG",
        "只需要静态、非交互的结构示意或关系图（受控 Mermaid 或静态 SVG 白名单），"
        "数据是结构化的节点与边而不是脚本时；不手写 SVG 源码、不外链图片。",
    ),
    (
        "什么时候退回纯文字",
        "没有可用的注册能力、能力约束不满足、渲染失败，或主题本身不需要图形"
        "（纯定义辨析、单句结论、简短反馈）时；文字保留学习目的、关键内容与"
        "结论，不丢步骤。",
    ),
    (
        "什么时候不要画图",
        "纯定义辨析、纯文字概念、单一事实或答案确认、学习者只想直接要答案，"
        "以及任何会暗示已掌握的评分或等级展示时，不要画图；Concept Map 与"
        " Activity 完成都不是掌握结论，也不因 Activity 完成而升级成掌握。",
    ),
)
SKILL_BOUNDARY = (
    "使用边界：这份规程只说明选择规则，不做运行时计算、不直接渲染、不写库、"
    "不替代能力注册表，也不替代 Activity / Observation 事实；选择结果由服务按"
    "统一 LearningWorkspaceProjection、当前 Activity / Objective 与学习意图给出，"
    "并记录 revision/stamp、选中能力、renderer、fallback chain、unmet "
    "requirements 与选择原因。跨 thread、objective 或 source revision 的选择"
    "会被拒绝。"
)


def render_learning_ui_selection_guidance() -> str:
    """The on-demand Skill body: six "when" rules, then the usage boundary."""

    lines = [
        SKILL_HEADER,
        "按学习意图选择一种表达方式；只从已登记的能力里选，不写渲染代码。",
    ]
    for index, (title, body) in enumerate(SKILL_WHEN_RULES, start=1):
        lines.append(f"{index}. **{title}**：{body}")
    lines.append(SKILL_BOUNDARY)
    return "\n".join(lines)


def publish(directory: Path) -> str:
    """Write the selection Skill into one run's private skill directory.

    Written where the run's other skill bodies live, so DSH's ``skill`` tool
    serves it with no new tool, no new endpoint and no change to the resident
    system prefix. The directory is created by the caller, which owns its mode
    and lifetime.
    """

    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(directory, 0o700)
    write_private_text(
        directory / f"{SKILL_ID}.md",
        f"---\nname: {SKILL_ID}\ndescription: {SKILL_SUMMARY}\n---\n"
        f"{render_learning_ui_selection_guidance()}\n",
    )
    return SKILL_ID


__all__ = [
    "SKILL_BOUNDARY",
    "SKILL_HEADER",
    "SKILL_ID",
    "SKILL_SUMMARY",
    "SKILL_WHEN_RULES",
    "publish",
    "render_learning_ui_selection_guidance",
]
