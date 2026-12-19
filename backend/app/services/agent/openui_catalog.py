"""The interactive-card catalog as a document the model loads on demand (#758).

The card writers' full component spec used to be appended to the run's system
prompt on every run, whether or not that run produced a card. That made the
prefix — the one part every turn of every session shares — the largest variable
part of a run, and it grew the prompt a learner paid for before saying anything.

So the spec is a *document*, not a prefix. A run that can write cards publishes
it into the run's skill directory, and the per-turn prompt directory names it;
the body arrives as a tool result when the model loads it with the ``skill``
tool, before it writes a card. A run that never writes a card never pays for it,
and the prefix stays byte-identical across turns
(``test_coach_prefix_stability.py``).

What must not drift: this table is what the frontend catalog accepts, and
``test_openui_catalog_consistency.py`` parses ``frontend/.../catalog.ts`` and
compares names, props and capability here, so changing one side alone fails.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from app.services.agent.run_credential_delivery import write_private_text

OPENUI_CATALOG_V2_VERSION = 2

SKILL_ID = "openui-card-catalog"

SKILL_SUMMARY = "投放中央交互卡前要读的组件白名单与属性规格（v2）。"

OPENUI_CATALOG_V2_COMPONENTS: dict[str, dict[str, object]] = {
    "markdown": {"capability": "display", "props": {"text": "string<=4000"}},
    "steps": {
        "capability": "display",
        "props": {"title?": "string<=200", "steps": "string[] 1..12 <=800"},
    },
    "comparison": {
        "capability": "display",
        "props": {
            "title?": "string<=200",
            "leftLabel": "string<=120",
            "rightLabel": "string<=120",
            "rows": "{label?,left,right}[] 1..12 <=300",
        },
    },
    "slider": {
        "capability": "local",
        "props": {
            "label": "string<=120",
            "min": "number",
            "max": "number>min",
            "step": "number>0",
            "value?": "number min..max",
            "unit?": "string<=16",
            "examples?": "{label,value}[] <=6",
        },
    },
    "hint": {
        "capability": "local",
        "props": {"summary": "string<=200", "body": "string<=4000"},
    },
    "shortAnswer": {
        "capability": "submit",
        "props": {
            "prompt": "string<=1000",
            "placeholder?": "string<=200",
            "maxLength?": "int 1..4000",
            "submitLabel?": "string<=60",
            "hint?": "string<=500",
        },
    },
    "choice": {
        "capability": "submit",
        "props": {
            "prompt": "string<=1000",
            "options": "string[] 2..8 <=200 (unique)",
            "submitLabel?": "string<=60",
            "hint?": "string<=500",
        },
    },
    "result": {
        "capability": "display",
        "props": {
            "status": "correct|partial|wrong|unknown",
            "title": "string<=200",
            "detail?": "string<=2000",
        },
    },
    "diagram": {
        "capability": "display",
        "props": {
            "title?": "string<=200",
            "layout?": "flow|tree",
            "nodes": "records 2..12 {id:string32,label:string80,group?:string24}",
            "edges?": "records 0..24 {from:node-id,to:node-id,label?:string40}",
        },
    },
    "codeTrace": {
        "capability": "display",
        "props": {
            "title?": "string<=200",
            "language?": "string<=24",
            "code": "string<=2000",
            "steps": "records 1..12 {line:int 1..400 代码行号,note:string300}",
            "bindSliderId?": "同卡片 slider 的 id",
        },
    },
    "plot": {
        "capability": "display",
        "props": {
            "title?": "string<=200",
            "xLabel?": "string<=60",
            "yLabel?": "string<=60",
            "xMin": "number",
            "xMax": "number>xMin",
            "yMin": "number",
            "yMax": "number>yMin",
            "seriesLabel?": "string<=60",
            "points": "records 1..120 {x:number,y:number 在坐标范围内}",
            "bindSliderId?": "同卡片 slider 的 id（波形就是 x 为时间的退化情形）",
        },
    },
}

OPENUI_CATALOG_V2_RULES: tuple[str, ...] = (
    "只在概念有结构（流程 / 层级 / 因果 / 依赖）、代码逐行执行或数值随参数变化时"
    "才用 diagram / codeTrace / plot；纯**定义辨析**"
    "（例如“这两条定义的区别”“这个术语指什么”）"
    "优先用 comparison 或 markdown，不要硬画图。",
    (
        "只选一种主形态，三类主题与图形一一对应：流程 / 依赖用 diagram，"
        "执行轨迹用 codeTrace，曲线 / 参数变化用 plot；"
        "同一主题不要重复堆多个图形组件，需要联动时用同一张卡片里的 "
        "slider + bindSliderId。"
    ),
    "图形组件只接收结构化数据（节点与边、点坐标、代码行号）；"
    "不要生成或解析 SVG、HTML、脚本，也不要输出 data URI。"
    "后端不生成、不解析 SVG，图形由前端按数据绘制。",
    "bindSliderId 只能填**同一张卡片里** slider 组件的 id：plot 用它标出横轴当前值，"
    "codeTrace 用它选择当前步骤（联动值四舍五入后夹到 0..步骤数-1，0 就是第一个步骤）。"
    "联动值会被夹到该 slider 的 min..max；它只改本地显示，不产生提交。",
    "数值边界由你给准：slider 的 min<max 且 value 在区间内；"
    "plot 的 xMin<xMax、yMin<yMax，points 必须落在范围内；"
    "codeTrace 的 steps[].line 是 1 起的代码行号且不能超过代码行数。",
    "v1 旧卡片仍会渲染，但**新建**卡片一律用 v2 组件与属性名；属性名以本表为准。",
)


def render_openui_catalog_v2_guidance() -> str:
    """The on-demand document body: components, then the rules that shape use."""

    lines = [
        "## 交互卡 Catalog v2（与前端白名单一致；属性名以本表为准）",
        '每个 block 的形状仍是 {"id": "el_1", "component": "<类型>", "props": {...}}；'
        "capability：display 只展示，local 只改本地显示，submit 才可能产生作答记录。",
        "组件：",
    ]
    for name, spec in OPENUI_CATALOG_V2_COMPONENTS.items():
        props = json.dumps(spec["props"], ensure_ascii=False, separators=(",", ":"))
        lines.append(f"- `{name}` ({spec['capability']}): {props}")
    lines.append("约束：")
    for index, rule in enumerate(OPENUI_CATALOG_V2_RULES, start=1):
        lines.append(f"{index}. {rule}")
    return "\n".join(lines)


def publish(directory: Path) -> str:
    """Write the catalog into one run's private skill directory, and return its id.

    Written where the run's other skill bodies live, so DSH's ``skill`` tool
    serves it with no new tool, no new endpoint and no change to the prefix. The
    directory is created by the caller, which owns its mode and lifetime.
    """

    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(directory, 0o700)
    write_private_text(
        directory / f"{SKILL_ID}.md",
        f"---\nname: {SKILL_ID}\ndescription: {SKILL_SUMMARY}\n---\n"
        f"{render_openui_catalog_v2_guidance()}\n",
    )
    return SKILL_ID


__all__ = [
    "OPENUI_CATALOG_V2_COMPONENTS",
    "OPENUI_CATALOG_V2_RULES",
    "OPENUI_CATALOG_V2_VERSION",
    "SKILL_ID",
    "SKILL_SUMMARY",
    "publish",
    "render_openui_catalog_v2_guidance",
]
