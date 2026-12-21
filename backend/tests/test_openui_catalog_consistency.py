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
    OPENUI_CATALOG_V2_SPEC,
    OPENUI_MAX_COMPONENTS,
    OPENUI_MAX_TEXT_LENGTH,
    OPENUI_RESULT_STATUSES,
    SKILL_ID,
    OpenUIPropSpec,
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


def test_the_system_prefix_carries_none_of_the_catalog() -> None:
    """#774：稳定前缀不再列按需规程；目录随每轮实际发布上下文出现。"""

    system = build_system_prompt()
    guidance = render_openui_catalog_v2_guidance()

    assert guidance not in system
    for component in OPENUI_CATALOG_V2_COMPONENTS:
        assert f"`{component}` (" not in system, component
    assert "bindSliderId" not in system
    assert "输出与交互工作区要求" not in system
    assert "Catalog v2" not in system
    assert "artifact_create" not in system
    assert f"`{SKILL_ID}`" not in system
    assert "中央工作区" not in system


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

def _strip_ts_comments(text: str) -> str:
    out: list[str] = []
    index = 0
    while index < len(text):
        char = text[index]
        if char in "'\"`":
            quote = char
            out.append(char)
            index += 1
            while index < len(text):
                out.append(text[index])
                if text[index] == "\\":
                    index += 1
                    if index < len(text):
                        out.append(text[index])
                    index += 1
                    continue
                if text[index] == quote:
                    index += 1
                    break
                index += 1
            continue
        if text.startswith("/*", index):
            end = text.find("*/", index + 2)
            assert end != -1, "unterminated block comment"
            index = end + 2
            continue
        if text.startswith("//", index):
            end = text.find("\n", index)
            index = len(text) if end == -1 else end
            continue
        out.append(char)
        index += 1
    return "".join(out)


def _split_top_level(body: str, separator: str = ",") -> list[str]:
    parts: list[str] = []
    start = 0
    depth = 0
    index = 0
    while index < len(body):
        char = body[index]
        if char in "'\"`":
            quote = char
            index += 1
            while index < len(body):
                if body[index] == "\\":
                    index += 2
                    continue
                if body[index] == quote:
                    index += 1
                    break
                index += 1
            continue
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        elif char == separator and depth == 0:
            parts.append(body[start:index])
            start = index + 1
        index += 1
    parts.append(body[start:])
    return [part.strip() for part in parts if part.strip()]


def _top_level_colon(entry: str) -> int:
    depth = 0
    index = 0
    while index < len(entry):
        char = entry[index]
        if char in "'\"`":
            quote = char
            index += 1
            while index < len(entry):
                if entry[index] == "\\":
                    index += 2
                    continue
                if entry[index] == quote:
                    index += 1
                    break
                index += 1
            continue
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        elif char == ":" and depth == 0:
            return index
        index += 1
    raise AssertionError(f"no top-level colon in {entry!r}")


def _frontend_constants(source: str) -> dict[str, int]:
    constants: dict[str, int] = {}
    for name in ("OPENUI_MAX_TEXT_LENGTH", "OPENUI_MAX_COMPONENTS"):
        match = re.search(rf"export const {name} = (\d+)", source)
        assert match, f"{name} not found in catalog.ts"
        constants[name] = int(match.group(1))
    return constants


def _frontend_result_statuses(source: str) -> tuple[str, ...]:
    match = re.search(
        r"export const OPENUI_RESULT_STATUSES = \[(.*?)\] as const", source, re.S
    )
    assert match, "OPENUI_RESULT_STATUSES not found in catalog.ts"
    return tuple(re.findall(r"'([A-Za-z]+)'", match.group(1)))


def _resolve_ts_number(token: str, constants: dict[str, int]) -> int | float:
    raw = token.strip()
    assert raw, "empty number token"
    sign = -1 if raw.startswith("-") else 1
    unsigned = raw[1:].strip() if sign < 0 else raw
    if unsigned in constants:
        return sign * constants[unsigned]
    cleaned = raw.replace("_", "")
    return float(cleaned) if "." in cleaned else int(cleaned)


def _parse_ts_bool(token: str) -> bool:
    value = token.strip()
    assert value in ("true", "false"), value
    return value == "true"


def _call_args(expr: str, name: str) -> list[str]:
    prefix = f"{name}("
    assert expr.startswith(prefix) and expr.endswith(")"), expr
    return _split_top_level(expr[len(prefix) : -1])


def _string_values(expr: str) -> tuple[str, ...]:
    pairs = re.findall(r"'([^']*)'|\"([^\"]*)\"", expr)
    return tuple(first or second for first, second in pairs)


def _parse_ts_record_fields(
    expr: str, constants: dict[str, int]
) -> dict[str, dict[str, object]]:
    body = expr.strip()
    assert body.startswith("{") and body.endswith("}"), body
    fields: dict[str, dict[str, object]] = {}
    for entry in _split_top_level(body[1:-1]):
        colon = _top_level_colon(entry)
        name = entry[:colon].strip()
        raw = entry[colon + 1 :].strip()
        if raw.startswith("recordText("):
            args = _call_args(raw, "recordText")
            required = True if len(args) < 2 else _parse_ts_bool(args[1])
            fields[name] = {
                "kind": "text",
                "required": required,
                "max_length": _resolve_ts_number(args[0], constants),
                "minimum": None,
                "maximum": None,
                "integer": False,
            }
        elif raw.startswith("recordNumber("):
            args = _call_args(raw, "recordNumber")
            required = True if len(args) < 3 else _parse_ts_bool(args[2])
            integer = False if len(args) < 4 else _parse_ts_bool(args[3])
            fields[name] = {
                "kind": "number",
                "required": required,
                "max_length": None,
                "minimum": _resolve_ts_number(args[0], constants),
                "maximum": _resolve_ts_number(args[1], constants),
                "integer": integer,
            }
        else:
            raise AssertionError(f"unknown record field spec: {raw}")
    return fields


def _parse_ts_inline_object(
    expr: str, constants: dict[str, int]
) -> dict[str, object]:
    body = expr.strip()
    assert body.startswith("{") and body.endswith("}"), body
    result: dict[str, object] = {}
    for entry in _split_top_level(body[1:-1]):
        colon = _top_level_colon(entry)
        key = entry[:colon].strip()
        raw = entry[colon + 1 :].strip()
        if raw.startswith("'") or raw.startswith('"'):
            result[key] = raw.strip("'\"")
        elif raw in ("true", "false"):
            result[key] = raw == "true"
        elif raw.startswith("["):
            result[key] = _string_values(raw)
        else:
            result[key] = _resolve_ts_number(raw, constants)
    return result


def _canonical_frontend_prop(
    expr: str,
    constants: dict[str, int],
    statuses: tuple[str, ...],
) -> dict[str, object]:
    canonical: dict[str, object] = {
        "kind": None,
        "required": True,
        "max_length": None,
        "minimum": None,
        "maximum": None,
        "integer": False,
        "values": None,
        "min_items": None,
        "max_items": None,
        "fields": None,
    }
    if expr.startswith("text("):
        args = _call_args(expr, "text")
        canonical.update(
            kind="text",
            required=True if len(args) < 2 else _parse_ts_bool(args[1]),
            max_length=_resolve_ts_number(args[0], constants),
        )
    elif expr.startswith("number("):
        args = _call_args(expr, "number")
        canonical.update(
            kind="number",
            minimum=_resolve_ts_number(args[0], constants),
            maximum=_resolve_ts_number(args[1], constants),
            required=True if len(args) < 3 else _parse_ts_bool(args[2]),
            integer=False if len(args) < 4 else _parse_ts_bool(args[3]),
        )
    elif expr.startswith("textList("):
        args = _call_args(expr, "textList")
        canonical.update(
            kind="text_list",
            min_items=_resolve_ts_number(args[0], constants),
            max_items=_resolve_ts_number(args[1], constants),
            max_length=_resolve_ts_number(args[2], constants),
        )
    elif expr.startswith("enumProp("):
        args = _call_args(expr, "enumProp")
        canonical.update(
            kind="enum", required=False, values=_string_values(args[0])
        )
    elif expr.startswith("records("):
        args = _call_args(expr, "records")
        canonical.update(
            kind="records",
            min_items=_resolve_ts_number(args[0], constants),
            max_items=_resolve_ts_number(args[1], constants),
            fields=_parse_ts_record_fields(args[2], constants),
            required=True if len(args) < 4 else _parse_ts_bool(args[3]),
        )
    elif expr.startswith("{"):
        parsed = _parse_ts_inline_object(expr, constants)
        kind = parsed["kind"]
        canonical.update(
            kind=kind,
            required=bool(parsed["required"]),
            min_items=parsed.get("minItems"),
            max_items=parsed.get("maxItems"),
            max_length=parsed.get("maxLength"),
            values=statuses if kind == "status" else None,
        )
    else:
        raise AssertionError(f"unknown frontend prop spec: {expr}")
    return canonical


def _canonical_backend_prop(spec: OpenUIPropSpec) -> dict[str, object]:
    fields: dict[str, dict[str, object]] | None = None
    if spec.kind == "records":
        fields = {
            name: {
                "kind": field.kind,
                "required": field.required,
                "max_length": field.max_length,
                "minimum": field.minimum,
                "maximum": field.maximum,
                "integer": field.integer,
            }
            for name, field in spec.fields
        }
    return {
        "kind": spec.kind,
        "required": spec.required,
        "max_length": spec.max_length,
        "minimum": spec.minimum,
        "maximum": spec.maximum,
        "integer": spec.integer,
        "values": tuple(spec.values)
        if spec.kind in ("enum", "status")
        else None,
        "min_items": spec.min_items,
        "max_items": spec.max_items,
        "fields": fields,
    }


def _frontend_props_body(block: str) -> str:
    stripped = _strip_ts_comments(block)
    match = re.search(r"props: \{", stripped)
    assert match, "props block not found"
    start = match.end()
    depth = 1
    index = start
    while index < len(stripped) and depth > 0:
        if stripped[index] == "{":
            depth += 1
        elif stripped[index] == "}":
            depth -= 1
        index += 1
    assert depth == 0, "unbalanced props block"
    return stripped[start : index - 1]


def test_structured_prop_specs_match_the_frontend_whitelist() -> None:
    source = _catalog_source()
    constants = _frontend_constants(source)
    statuses = _frontend_result_statuses(source)
    assert OPENUI_MAX_TEXT_LENGTH == constants["OPENUI_MAX_TEXT_LENGTH"]
    assert OPENUI_MAX_COMPONENTS == constants["OPENUI_MAX_COMPONENTS"]
    assert tuple(OPENUI_RESULT_STATUSES) == statuses

    for name in _frontend_component_names(source):
        body = _frontend_props_body(_component_block(source, name))
        frontend_props = {}
        for entry in _split_top_level(body):
            colon = _top_level_colon(entry)
            key = entry[:colon].strip()
            expr = entry[colon + 1 :].strip()
            frontend_props[key] = _canonical_frontend_prop(expr, constants, statuses)
        backend_spec = OPENUI_CATALOG_V2_SPEC[name]
        backend_props = {
            key: _canonical_backend_prop(spec)
            for key, spec in backend_spec.props.items()
        }
        assert set(backend_props) == set(frontend_props), name
        for key in frontend_props:
            assert backend_props[key] == frontend_props[key], (
                f"{name}.{key} 的结构化规格与 catalog.ts 不一致："
                f"backend={backend_props[key]} frontend={frontend_props[key]}"
            )


def test_guidance_component_table_is_byte_identical_to_the_frozen_table() -> None:
    expected = {
        "markdown": {"text": "string<=4000"},
        "steps": {"title?": "string<=200", "steps": "string[] 1..12 <=800"},
        "comparison": {
            "title?": "string<=200",
            "leftLabel": "string<=120",
            "rightLabel": "string<=120",
            "rows": "{label?,left,right}[] 1..12 <=300",
        },
        "slider": {
            "label": "string<=120",
            "min": "number",
            "max": "number>min",
            "step": "number>0",
            "value?": "number min..max",
            "unit?": "string<=16",
            "examples?": "{label,value}[] <=6",
        },
        "hint": {"summary": "string<=200", "body": "string<=4000"},
        "shortAnswer": {
            "prompt": "string<=1000",
            "placeholder?": "string<=200",
            "maxLength?": "int 1..4000",
            "submitLabel?": "string<=60",
            "hint?": "string<=500",
        },
        "choice": {
            "prompt": "string<=1000",
            "options": "string[] 2..8 <=200 (unique)",
            "submitLabel?": "string<=60",
            "hint?": "string<=500",
        },
        "result": {
            "status": "correct|partial|wrong|unknown",
            "title": "string<=200",
            "detail?": "string<=2000",
        },
        "diagram": {
            "title?": "string<=200",
            "layout?": "flow|tree",
            "nodes": "records 2..12 {id:string32,label:string80,group?:string24}",
            "edges?": "records 0..24 {from:node-id,to:node-id,label?:string40}",
        },
        "codeTrace": {
            "title?": "string<=200",
            "language?": "string<=24",
            "code": "string<=2000",
            "steps": "records 1..12 {line:int 1..400 代码行号,note:string300}",
            "bindSliderId?": "同卡片 slider 的 id",
        },
        "plot": {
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
    }
    for name, expected_props in expected.items():
        spec = OPENUI_CATALOG_V2_COMPONENTS[name]
        assert spec["props"] == expected_props, name
