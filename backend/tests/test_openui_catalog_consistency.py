"""Catalog v2 consistency: the prompt JSON, the frontend whitelist, and the runtime.

What this file proves, and what it does **not**:

* the v2 component/prop table the model is told about lives in
  ``backend/app/services/agent/openui_catalog.py`` — the single on-demand
  document, not the L0 prefix (#758) — and it is compared here against the real
  frontend whitelist ``frontend/src/lib/workspace/openui/catalog.ts``: add a
  component or rename a prop on one side and this test fails;
* the catalog is a **document**, published into the run's skill directory so the
  model loads it as a tool result when it writes a card, and the L0 prefix names
  it in one directory line without carrying the spec;
* the rule "纯定义辨析不要硬画图" is part of that document;
* the runtime never reads ``.agents/skills/**`` from disk: the desktop package
  ships only ``backend/``, and the DSH convergence patch disables its skill /
  instruction loaders. Nothing here claims a real model follows the prompt —
  that requires a real provider and is explicitly out of scope.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from app.services.agent import openui_catalog, prompt as prompt_module
from app.services.agent.openui_catalog import (
    OPENUI_CATALOG_V2_COMPONENTS,
    OPENUI_CATALOG_V2_RULES,
    SKILL_ID,
    publish,
    render_openui_catalog_v2_guidance,
)
from app.services.agent.prompt import build_system_prompt

REPO_ROOT = Path(__file__).resolve().parents[2]
CATALOG_TS = REPO_ROOT / "frontend" / "src" / "lib" / "workspace" / "openui" / "catalog.ts"
APP_DIR = Path(prompt_module.__file__).resolve().parents[2]


def _catalog_source() -> str:
    return CATALOG_TS.read_text(encoding="utf-8")


def _frontend_component_names(source: str) -> list[str]:
    match = re.search(
        r"export const OPENUI_COMPONENT_NAMES: readonly OpenUIComponentName\[\] = \[(.*?)\]",
        source,
        re.S,
    )
    assert match, "OPENUI_COMPONENT_NAMES block not found"
    return re.findall(r"'([A-Za-z]+)'", match.group(1))


def _component_block(source: str, name: str) -> str:
    match = re.search(rf"\n  {name}: \{{\n", source)
    assert match, f"catalog component {name!r} not found in catalog.ts"
    start = match.end()
    depth = 1
    index = start
    while index < len(source) and depth > 0:
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
        index += 1
    assert depth == 0, f"unbalanced braces for component {name!r}"
    return source[start : index - 1]


def _frontend_prop_names(block: str) -> set[str]:
    match = re.search(r"props: \{", block)
    assert match, "props block not found"
    body = block[match.end() :]
    keys: set[str] = set()
    depth = 0
    index = 0
    while index < len(body):
        char = body[index]
        if char == "{":
            depth += 1
        elif char == "}":
            if depth == 0:
                break
            depth -= 1
        elif char in "'\"":
            quote = char
            index += 1
            while index < len(body) and body[index] != quote:
                if body[index] == "\\":
                    index += 1
                index += 1
        elif depth == 0 and (char.isalpha() or char == "_"):
            end = index
            while end < len(body) and (body[end].isalnum() or body[end] == "_"):
                end += 1
            identifier = body[index:end]
            lookahead = end
            while lookahead < len(body) and body[lookahead] in " \t":
                lookahead += 1
            if lookahead < len(body) and body[lookahead] == ":":
                keys.add(identifier)
            index = end
            continue
        index += 1
    return keys


def _normalized_prompt_props(props: dict[str, object]) -> set[str]:
    # The prompt table marks optional props with a trailing ``?``; the frontend
    # whitelist expresses optionality in the prop spec itself.
    return {key.rstrip("?") for key in props}


def test_v2_component_and_prop_tables_match_the_frontend_whitelist() -> None:
    source = _catalog_source()
    frontend_names = _frontend_component_names(source)

    assert list(OPENUI_CATALOG_V2_COMPONENTS) == frontend_names, (
        "prompt 组件顺序/集合必须与 catalog.ts 的 OPENUI_COMPONENT_NAMES 一致"
    )

    for name in frontend_names:
        block = _component_block(source, name)
        capability = re.search(r"capability: '(\w+)'", block)
        assert capability, f"capability missing for {name}"
        assert OPENUI_CATALOG_V2_COMPONENTS[name]["capability"] == capability.group(1), (
            f"{name} 的 capability 与前端不一致"
        )

        frontend_props = _frontend_prop_names(block)
        prompt_props = _normalized_prompt_props(
            OPENUI_CATALOG_V2_COMPONENTS[name]["props"]  # type: ignore[arg-type]
        )
        assert prompt_props == frontend_props, (
            f"{name} 的属性名与 catalog.ts 不一致："
            f"prompt-only={sorted(prompt_props - frontend_props)} "
            f"frontend-only={sorted(frontend_props - prompt_props)}"
        )


def test_the_catalog_document_is_published_where_the_model_loads_it(tmp_path: Path) -> None:
    """按需加载的入口是 skill 工具：文档必须落到这次 run 的私有 skill 目录里。"""

    skill_id = publish(tmp_path)
    assert skill_id == SKILL_ID
    document = (tmp_path / f"{SKILL_ID}.md").read_text(encoding="utf-8")
    assert document.startswith(f"---\nname: {SKILL_ID}\n")
    assert openui_catalog.SKILL_SUMMARY in document
    guidance = render_openui_catalog_v2_guidance()
    assert guidance in document
    assert guidance.index("Catalog v2") >= 0
    assert "bindSliderId" in guidance
    assert (tmp_path.stat().st_mode & 0o077) == 0


def test_v2_guidance_contains_the_no_forced_diagram_rule() -> None:
    guidance = render_openui_catalog_v2_guidance()
    assert "不要硬画图" in guidance
    assert "定义辨析" in guidance
    # 纯定义辨析的替代品必须写在同一条规则里，否则模型只看到“不要”，没有“用什么”。
    assert "comparison" in OPENUI_CATALOG_V2_RULES[0]
    assert "后端不生成、不解析 SVG" in guidance

    for name in ("diagram", "codeTrace", "plot"):
        assert f"`{name}`" in guidance


def test_v2_component_table_is_json_serializable_and_bounded() -> None:
    payload = json.dumps(OPENUI_CATALOG_V2_COMPONENTS, ensure_ascii=False)
    assert payload
    guidance = render_openui_catalog_v2_guidance()
    # 提示词不是无界文档：组件表 + 5 条规则必须保持在一页以内。
    assert len(guidance) < 8000


def test_both_explainer_owners_name_the_same_three_topic_classes() -> None:
    from app.services import interactive_explainer_service as explainer

    openui = render_openui_catalog_v2_guidance()
    explainer_prompt = explainer._MODEL_PROMPT
    for openui_token, explainer_token in (
        ("流程 / 依赖用 diagram", "流程→process"),
        ("执行轨迹用 codeTrace", "轨迹→trace"),
        ("曲线 / 参数变化用 plot", "曲线→relation"),
    ):
        assert openui_token in openui
        assert explainer_token in explainer_prompt


def test_v2_guidance_maps_three_topic_classes_to_trusted_graphics() -> None:
    guidance = render_openui_catalog_v2_guidance()
    for token in (
        "流程 / 依赖用 diagram",
        "执行轨迹用 codeTrace",
        "曲线 / 参数变化用 plot",
        "同一主题不要重复堆多个图形组件",
    ):
        assert token in guidance


def test_the_system_prefix_names_the_catalog_and_carries_none_of_it() -> None:
    """#758：v1 段删除，v2 只留目录行——前缀不再为“可能画卡”付费。"""

    system = build_system_prompt()
    guidance = render_openui_catalog_v2_guidance()

    assert guidance not in system
    for component in OPENUI_CATALOG_V2_COMPONENTS:
        assert f"`{component}` (" not in system, component
    assert "bindSliderId" not in system
    assert "输出与交互工作区要求" not in system
    assert "Catalog v2" not in system
    assert "artifact_create" not in system
    assert f"`{SKILL_ID}`" in system
    assert "中央工作区" in system
    assert f"`{SKILL_ID}`" not in build_system_prompt(include_artifacts=False)


def test_runtime_never_reads_skill_files_from_disk() -> None:
    # 桌面发行包只带 backend/：任何在运行期读取仓库根 .agents/skills 的实现都会在
    # 打包后消失。运行时的“skill”只能是编译进 prompt 的常量。
    offenders: list[str] = []
    for path in sorted(APP_DIR.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        for marker in (".agents/skills", ".agents\\skills", "SKILL.md"):
            if marker in text:
                offenders.append(f"{path.relative_to(APP_DIR)}: {marker}")
    assert offenders == []


def test_backend_does_not_generate_or_parse_svg() -> None:
    modules = [
        REPO_ROOT / "backend" / "app" / "services" / "agent" / "tools" / "artifacts.py",
        REPO_ROOT / "backend" / "app" / "services" / "artifact_service.py",
    ]
    for module in modules:
        text = module.read_text(encoding="utf-8").lower()
        assert "<svg" not in text, f"{module.name} must not build SVG markup"
        assert "xml.etree" not in text, f"{module.name} must not parse XML/SVG"
        assert "svgwrite" not in text
