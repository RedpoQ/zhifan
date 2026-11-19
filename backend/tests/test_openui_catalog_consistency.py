"""Catalog v2 consistency: the prompt JSON, the frontend whitelist, and the runtime.

What this file proves, and what it does **not**:

* the v2 component/prop table the model is told about is byte-derived from
  ``backend/app/services/agent/prompt.py``, and it is compared here against the
  real frontend whitelist ``frontend/src/lib/workspace/openui/catalog.ts`` — add
  a component or rename a prop on one side and this test fails;
* the v1 guidance section is still delivered verbatim before the v2 section (it
  is #130's job to align its property names, so this file must not rewrite it);
* the v2 section is actually appended to the system prompt the native runtime
  sends (captured at the HTTP boundary in ``test_agent_native_runtime.py``), and
  the rule "纯定义辨析不要硬画图" is part of that text;
* the runtime never reads ``.agents/skills/**`` from disk: the desktop package
  ships only ``backend/``, and the DSH convergence patch disables its skill /
  instruction loaders. Nothing here claims a real model follows the prompt —
  that requires a real provider and is explicitly out of scope.
"""

from __future__ import annotations

import json
import re
import types
from pathlib import Path

from app.services.agent import prompt as prompt_module
from app.services.agent.prompt import (
    OPENUI_CATALOG_V2_COMPONENTS,
    OPENUI_CATALOG_V2_RULES,
    STRUCTURED_TEACHING_GUIDANCE,
    build_system_prompt,
    render_openui_catalog_v2_guidance,
)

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


def test_v1_section_is_kept_before_the_v2_section() -> None:
    # #130 负责对齐 v1 段的属性名；这里只保证引入点是“追加”，不是“重写”。
    assert STRUCTURED_TEACHING_GUIDANCE.startswith("输出与交互工作区要求：")
    assert "artifact_create" in STRUCTURED_TEACHING_GUIDANCE
    guidance = render_openui_catalog_v2_guidance()
    assert guidance.index("Catalog v2") >= 0
    assert "bindSliderId" in guidance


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


def test_system_prompt_appends_the_v2_section_for_the_native_runtime() -> None:
    request = types.SimpleNamespace(context={}, user_input="教我二分查找")
    system = build_system_prompt(request)  # type: ignore[arg-type]

    assert render_openui_catalog_v2_guidance() in system
    assert system.index(STRUCTURED_TEACHING_GUIDANCE) < system.index("Catalog v2")
    assert "artifact_create" in system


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
