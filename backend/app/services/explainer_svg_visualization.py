"""Static inline SVG explainer validation, trusted shell and frozen bridge (#1017).

The model may return one self-contained inline SVG for structural topics. This
module refuses anything outside a static presentation-only allowlist, then wraps
the canonical SVG in the same trusted CSP/style shell and frozen height/snapshot
bridge the other explainer iframes use. The model never writes the shell, the
style, the CSP meta or the executable script.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
import xml.etree.ElementTree as ET
from collections.abc import Mapping
from typing import Any

from app.services.explainer_answer_fields import parse_answer_fields
from app.services.explainer_demo_templates import (
    CONTENT_SECURITY_POLICY,
    SNAPSHOT_TEMPLATE,
    trusted_style,
)
from app.services.explainer_visualization_plan import parse_visualization_plan

SVG_VISUALIZATION_SHAPE = "svg_visualization"
MAX_SVG_CHARS = 60000
MAX_SVG_ELEMENTS = 500
MAX_SVG_TEXT_CHARS = 20000
MAX_SVG_ATTR_VALUE_CHARS = 4000

SVG_VISUALIZATION_SCRIPT = """(function () {
  "use strict";
  var node = document.getElementById("zhifan-shell:explainer-data");
  if (!node) { return; }
  var data = JSON.parse(node.textContent);
  var titleNode = document.getElementById("zhifan-shell:title");
  if (titleNode) { titleNode.textContent = data.title; }
  var summaryNode = document.getElementById("zhifan-shell:summary");
  if (summaryNode) { summaryNode.textContent = data.summary; }

  function fill(template, values) {
    return String(template || "").replace(/\\{(\\w+)\\}/g, function (match, key) {
      return Object.prototype.hasOwnProperty.call(values, key)
        ? String(values[key])
        : "";
    });
  }

  function snapshotMarkdown() {
    return fill(data.snapshotTemplate, {
      title: data.title,
      summary: data.summary,
      step: 1,
      total: 1,
      label: "图解",
      text: data.summary,
      page: ""
    });
  }

  function emitSnapshot(requestId) {
    var markdown = snapshotMarkdown();
    var snapshot = {
      step: 1,
      total: 1,
      label: "图解",
      text: data.summary,
      page: null,
      markdown: markdown
    };
    if (typeof requestId === "string") {
      window.parent.postMessage({
        type: "zhifan:explainer:snapshot",
        summary: markdown,
        snapshot: snapshot,
        requestId: requestId
      }, "*");
      return;
    }
    window.parent.postMessage({
      type: "zhifan:explainer-snapshot",
      snapshot: snapshot
    }, "*");
    window.parent.postMessage({
      type: "zhifan:explainer:snapshot",
      summary: markdown,
      snapshot: snapshot
    }, "*");
  }

  function emitState() {
    window.parent.postMessage({
      type: "zhifan:explainer:state",
      snapshot: {
        title: data.title,
        step: 1,
        total: 1,
        label: "图解",
        text: data.summary || data.title || "静态图解",
        page: null
      }
    }, "*");
  }

  var lastReportedHeight = 0;
  function reportHeight() {
    var measured = document.body.scrollHeight;
    if (!measured || measured === lastReportedHeight) { return; }
    lastReportedHeight = measured;
    window.parent.postMessage(
      { type: "zhifan:explainer-height", height: measured },
      "*"
    );
  }

  var snapshotButton = document.getElementById("zhifan-shell:snapshot");
  if (snapshotButton) {
    snapshotButton.addEventListener("click", function () { emitSnapshot(); });
  }

  window.addEventListener("message", function (event) {
    var message = event ? event.data : null;
    if (!message || message.type !== "zhifan:explainer:request-snapshot") { return; }
    if (typeof message.requestId !== "string" || !message.requestId) { return; }
    if (event.source !== window.parent) { return; }
    emitSnapshot(message.requestId);
  });

  window.addEventListener("load", reportHeight);
  window.addEventListener("resize", reportHeight);
  emitState();
  reportHeight();
})();
"""

SVG_VISUALIZATION_SCRIPT_SHA256 = hashlib.sha256(
    SVG_VISUALIZATION_SCRIPT.encode("utf-8")
).hexdigest()
SVG_VISUALIZATION_SCRIPT_LEGACY_SHA256 = frozenset(
    {
        "79007aa2fd4d31a7199e2fec6c5b11e93b335f43428521d0adc96a8425fce1eb",
        "add42b73a13c8a8b5aa0797875518ae0d00a1757038b5bdd4a5af7ea31633b9a",
    }
)

SVG_SHELL = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="__CSP__">
<style>__STYLE__</style>
</head>
<body>
<div class="explainer">
<h1 id="zhifan-shell:title"></h1>
<p class="summary" id="zhifan-shell:summary"></p>
<div class="panel" role="img" aria-label="__ARIA__">
__SVG__
</div>
<div class="actions">
<button type="button" id="zhifan-shell:snapshot">记录图解到笔记</button>
</div>
</div>
<script type="application/json" id="zhifan-shell:explainer-data">__DATA__</script>
<script>__EXECUTABLE_SCRIPT__</script>
</body>
</html>
"""

_SVG_NAMESPACE = "http://www.w3.org/2000/svg"
_ALLOWED_SVG_TAGS = frozenset(
    {
        "svg",
        "g",
        "rect",
        "circle",
        "ellipse",
        "line",
        "polyline",
        "polygon",
        "path",
        "text",
        "tspan",
        "title",
        "desc",
    }
)
_ALLOWED_SVG_ATTRS = frozenset(
    {
        "id",
        "class",
        "role",
        "aria-label",
        "aria-hidden",
        "aria-labelledby",
        "aria-describedby",
        "viewBox",
        "width",
        "height",
        "preserveAspectRatio",
        "x",
        "y",
        "x1",
        "y1",
        "x2",
        "y2",
        "cx",
        "cy",
        "r",
        "rx",
        "ry",
        "d",
        "points",
        "dx",
        "dy",
        "fill",
        "fill-opacity",
        "fill-rule",
        "stroke",
        "stroke-width",
        "stroke-dasharray",
        "stroke-linecap",
        "stroke-linejoin",
        "stroke-opacity",
        "opacity",
        "font-size",
        "font-weight",
        "font-family",
        "text-anchor",
        "dominant-baseline",
        "transform",
        "visibility",
    }
)
_ATTR_BY_LOWER = {name.lower(): name for name in _ALLOWED_SVG_ATTRS}
SVG_ALLOWED_TAGS = _ALLOWED_SVG_TAGS
SVG_ALLOWED_ATTRS = frozenset(name.lower() for name in _ALLOWED_SVG_ATTRS)
_FORBIDDEN_VALUE_TOKENS = (
    "url(",
    "javascript:",
    "http://",
    "https://",
    "data:",
    "//",
    "expression(",
    "import",
    "@",
)
_EXPLICIT_REJECTED_ATTRS = frozenset({"style", "href", "xlink:href", "src"})
_ARIA_IDREF_ATTRS = frozenset({"aria-labelledby", "aria-describedby"})
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_CLASS_RE = re.compile(r"^[A-Za-z0-9 _-]{0,120}$")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_VIEW_BOX_SPLIT_RE = re.compile(r"[\s,]+")


def _js_literal(value: Any) -> str:
    return (
        json.dumps(value, ensure_ascii=False)
        .replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
    )


def _local_tag(tag: Any) -> str:
    if not isinstance(tag, str) or not tag:
        raise ValueError("SVG 元素标签无效。")
    if tag.startswith("{"):
        namespace, _, local = tag[1:].partition("}")
        if namespace != _SVG_NAMESPACE:
            raise ValueError("SVG 含不支持的命名空间。")
        return local
    return tag


def _check_attribute_value(name: str, value: str) -> None:
    if not isinstance(value, str):
        raise ValueError(f"SVG 属性 {name} 的值无效。")
    if len(value) > MAX_SVG_ATTR_VALUE_CHARS:
        raise ValueError(f"SVG 属性 {name} 过长。")
    if _CONTROL_RE.search(value):
        raise ValueError(f"SVG 属性 {name} 含控制字符。")
    lowered = value.strip().lower()
    for token in _FORBIDDEN_VALUE_TOKENS:
        if token in lowered:
            raise ValueError(f"SVG 属性 {name} 含禁用内容：{token}")
    if name == "id" and not _ID_RE.match(value.strip()):
        raise ValueError("SVG id 只允许字母、数字、下划线与连字符。")
    if name in _ARIA_IDREF_ATTRS:
        tokens = value.split()
        if not tokens or any(not _ID_RE.match(token) for token in tokens):
            raise ValueError(f"SVG 属性 {name} 只能引用合法的 SVG id。")
    if name == "class" and not _CLASS_RE.match(value.strip()):
        raise ValueError("SVG class 只允许字母、数字、空格、下划线与连字符。")


def _viewbox_from_text(value: str) -> tuple[float, float, float, float]:
    parts = [part for part in _VIEW_BOX_SPLIT_RE.split(value.strip()) if part]
    if len(parts) != 4:
        raise ValueError("SVG viewBox 必须是四个数字。")
    try:
        numbers = [float(part) for part in parts]
    except ValueError as exc:
        raise ValueError("SVG viewBox 必须是四个数字。") from exc
    if any(
        number != number or number in (float("inf"), float("-inf"))
        for number in numbers
    ):
        raise ValueError("SVG viewBox 必须是有限数字。")
    width, height = numbers[2], numbers[3]
    if width <= 0 or height <= 0 or width > 4000 or height > 4000:
        raise ValueError("SVG viewBox 宽高必须在 0..4000 之间。")
    return numbers[0], numbers[1], width, height


def _length_number(value: Any) -> float | None:
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*(?:px)?\s*", value)
    if not match:
        return None
    number = float(match.group(1))
    if number != number or number <= 0 or number > 4000:
        return None
    return number


def _format_number(value: float) -> str:
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    return text or "0"


def _collect_attributes(element: ET.Element, *, root: bool) -> dict[str, str]:
    attributes: dict[str, str] = {}
    for raw_name, raw_value in element.attrib.items():
        if "}" in raw_name or ":" in raw_name:
            raise ValueError(f"不允许的 SVG 属性 {raw_name}")
        lowered = raw_name.lower()
        if lowered.startswith("on"):
            raise ValueError(f"SVG 不允许事件属性 {raw_name}")
        if lowered in _EXPLICIT_REJECTED_ATTRS:
            raise ValueError(f"SVG 不允许属性 {raw_name}")
        canonical = _ATTR_BY_LOWER.get(lowered)
        if canonical is None:
            raise ValueError(f"不允许的 SVG 属性 {raw_name}")
        _check_attribute_value(canonical, raw_value)
        if root and canonical in {"width", "height", "viewBox"}:
            continue
        attributes[canonical] = raw_value.strip()
    return attributes


def _serialize_element(element: ET.Element, attributes: Mapping[str, str]) -> str:
    tag = _local_tag(element.tag)
    parts = [f"<{tag}"]
    for name in sorted(attributes):
        parts.append(f' {name}="{html.escape(attributes[name], quote=True)}"')
    children = list(element)
    text = element.text or ""
    if not children and not text:
        parts.append("/>")
        return "".join(parts)
    parts.append(">")
    if text:
        parts.append(html.escape(text, quote=False))
    for child in children:
        parts.append(_serialize_element(child, _collect_attributes(child, root=False)))
        if child.tail:
            parts.append(html.escape(child.tail, quote=False))
    parts.append(f"</{tag}>")
    return "".join(parts)


def _walk_element(element: ET.Element, state: dict[str, int]) -> None:
    tag = _local_tag(element.tag)
    if tag not in _ALLOWED_SVG_TAGS:
        raise ValueError(f"不允许的 SVG 标签 <{tag}>")
    state["elements"] += 1
    if state["elements"] > MAX_SVG_ELEMENTS:
        raise ValueError("SVG 元素数量超过上限。")
    text = element.text or ""
    tail = element.tail or ""
    if _CONTROL_RE.search(text) or _CONTROL_RE.search(tail):
        raise ValueError("SVG 文本含控制字符。")
    state["text"] += len(text) + len(tail)
    if state["text"] > MAX_SVG_TEXT_CHARS:
        raise ValueError("SVG 文本长度超过上限。")
    for child in list(element):
        _walk_element(child, state)


def validate_inline_svg(raw: Any) -> str:
    """Refuse anything outside the static SVG allowlist; return canonical markup."""
    if not isinstance(raw, str):
        raise ValueError("svg 必须是字符串。")
    source = raw.strip()
    if not source:
        raise ValueError("svg 不能为空。")
    if len(source) > MAX_SVG_CHARS:
        raise ValueError("svg 超过长度上限。")
    if _CONTROL_RE.search(source):
        raise ValueError("svg 含控制字符。")
    lowered = source.lower()
    if "<!doctype" in lowered or "<!entity" in lowered or "<![" in lowered:
        raise ValueError("svg 不允许 DOCTYPE、实体或 CDATA。")
    if "<!--" in source or "<?" in source:
        raise ValueError("svg 不允许注释或 XML 声明。")
    try:
        root = ET.fromstring(source)
    except ET.ParseError as exc:
        raise ValueError(f"svg 不是合法的 XML 片段：{exc}") from exc
    if _local_tag(root.tag) != "svg":
        raise ValueError("svg 根元素必须是 <svg>。")
    state = {"elements": 0, "text": 0}
    _walk_element(root, state)
    root_attrs = _collect_attributes(root, root=True)
    raw_view_box = next(
        (value for key, value in root.attrib.items() if key.lower() == "viewbox"),
        None,
    )
    if raw_view_box is not None:
        numbers = _viewbox_from_text(str(raw_view_box))
        view_box = " ".join(_format_number(number) for number in numbers)
    else:
        width = _length_number(
            next(
                (value for key, value in root.attrib.items() if key.lower() == "width"),
                None,
            )
        )
        height = _length_number(
            next(
                (
                    value
                    for key, value in root.attrib.items()
                    if key.lower() == "height"
                ),
                None,
            )
        )
        if width is None or height is None:
            raise ValueError("SVG 根元素必须提供 viewBox 或数值 width/height。")
        view_box = f"0 0 {_format_number(width)} {_format_number(height)}"
    shell_attrs = dict(root_attrs)
    shell_attrs["viewBox"] = view_box
    shell_attrs["width"] = "100%"
    shell_attrs["preserveAspectRatio"] = shell_attrs.get(
        "preserveAspectRatio", "xMidYMid meet"
    )
    existing_classes = [
        item for item in shell_attrs.get("class", "").split() if item and item != "flow"
    ]
    shell_attrs["class"] = " ".join([*existing_classes, "flow"])
    if not _CLASS_RE.match(shell_attrs["class"]):
        raise ValueError("SVG class 只允许字母、数字、空格、下划线与连字符。")
    return _serialize_element(root, shell_attrs)


def strip_material_anchors(raw: Any, pattern: re.Pattern[str]) -> str:
    """Remove no-material page anchors from canonical SVG text and attributes."""
    canonical = validate_inline_svg(raw)
    root = ET.fromstring(canonical)
    for element in root.iter():
        if element.text and pattern.search(element.text):
            element.text = pattern.sub("", element.text)
        if element.tail and pattern.search(element.tail):
            element.tail = pattern.sub("", element.tail)
        for name, value in list(element.attrib.items()):
            if pattern.search(value):
                element.attrib[name] = pattern.sub("", value).strip()
    if pattern.search("".join(root.itertext())):
        raise ValueError("SVG 文本含跨节点原文页锚点。")
    for element in root.iter():
        for value in element.attrib.values():
            if pattern.search(value):
                raise ValueError("SVG 属性含原文页锚点。")
    return validate_inline_svg(ET.tostring(root, encoding="unicode"))


def parse_svg_answer(data: Mapping[str, Any]) -> dict[str, Any]:
    """One validated SVG answer with its explicit visualization plan."""
    if "scene" in data:
        raise ValueError("同一答案不能同时返回 svg 与 scene。")
    if "visualization" not in data:
        raise ValueError("svg 图解必须同时返回 visualization 计划。")
    plan = parse_visualization_plan(data.get("visualization"))
    if not plan["needed"]:
        raise ValueError("visualization.needed=false 时不能返回 svg。")
    title, summary_markdown = parse_answer_fields(data)
    canonical = validate_inline_svg(data.get("svg"))
    return {
        "title": title,
        "summaryMarkdown": summary_markdown,
        "svg": canonical,
        "visualization": plan,
    }


def render_svg_visualization_html(
    *,
    title: str,
    summary: str,
    svg: str,
    snapshot_template: str = SNAPSHOT_TEMPLATE,
) -> str:
    """Wrap a validated SVG in the fixed trusted shell."""
    canonical = validate_inline_svg(svg)
    data = {
        "shape": SVG_VISUALIZATION_SHAPE,
        "title": title,
        "summary": summary,
        "snapshotTemplate": snapshot_template,
    }
    values = {
        "__CSP__": CONTENT_SECURITY_POLICY,
        "__STYLE__": trusted_style(),
        "__ARIA__": html.escape(title, quote=True),
        "__SVG__": canonical,
        "__DATA__": _js_literal(data),
        "__EXECUTABLE_SCRIPT__": SVG_VISUALIZATION_SCRIPT,
    }
    return re.sub(r"__[A-Z_]+__", lambda match: values[match.group(0)], SVG_SHELL)


__all__ = [
    "MAX_SVG_ATTR_VALUE_CHARS",
    "MAX_SVG_CHARS",
    "MAX_SVG_ELEMENTS",
    "MAX_SVG_TEXT_CHARS",
    "SVG_ALLOWED_ATTRS",
    "SVG_ALLOWED_TAGS",
    "SVG_SHELL",
    "SVG_VISUALIZATION_SCRIPT",
    "SVG_VISUALIZATION_SCRIPT_LEGACY_SHA256",
    "SVG_VISUALIZATION_SCRIPT_SHA256",
    "SVG_VISUALIZATION_SHAPE",
    "parse_svg_answer",
    "render_svg_visualization_html",
    "strip_material_anchors",
    "validate_inline_svg",
]
