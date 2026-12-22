"""What one interactive explainer document may contain, and what keeps it safe.

The explainer service orchestrates a request: resolve the binding, ask the model,
persist the single cache record, project the DTO. *This* module answers one
question for it — is this document allowed to become an artifact — and it owns
the closed sets the answer is phrased in.

It has its own file because it is the second gate in front of persistence and it
depends on nothing in the service: the allowlist, the parser, the frozen-script
full match and the two closed sets (``complexity``, ``materialScope``) are read
by the template module's output and by the service's write path, and the service
is registered against the file-size gate (G11). Splitting here keeps that gate
honest instead of raising a ceiling to fit a validator.

What it is **not**: an obfuscation-proof sandbox. The generator is the only
producer and this is defence in depth — the tag/attribute allowlist, the exact
frozen ``<script>``, the trusted CSP meta and the trusted style block. Acceptance
tests assert that the obvious dangerous input is refused, never that evasion
fails.

The parent-window message types live here because the only reader that cares is
the frozen script full match: a cached row may send exactly these three to
``window.parent`` and may listen for the one snapshot request below.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from html.parser import HTMLParser
from typing import Any

from app.services.controlled_circuit_script import (
    CIRCUIT_SCRIPT,
    CIRCUIT_SCRIPT_SHA256,
)
from app.services.controlled_circuit_template import (
    validate_controlled_circuit_data_node,
)
from app.services.explainer_demo_contract import (
    DEMO_SHAPE_MECHANISM,
    DEMO_SHAPE_PARAM,
    DEMO_SHAPE_SVG,
    validate_data_demo,
    validate_demo_fields,
)
from app.services.explainer_demo_script import EXECUTABLE_SCRIPT
from app.services.explainer_demo_templates import (
    CONTENT_SECURITY_POLICY,
    TRUSTED_STYLE_PREVIOUS_SHA256,
    trusted_style,
)
from app.services.explainer_generic_contract import validate_generic_data
from app.services.explainer_generic_script import (
    GENERIC_EXECUTABLE_SCRIPT,
    GENERIC_EXECUTABLE_SCRIPT_LEGACY_SHA256,
)
from app.services.explainer_generic_templates import generic_trusted_style
from app.services.explainer_svg_visualization import (
    SVG_ALLOWED_ATTRS,
    SVG_ALLOWED_TAGS,
    SVG_VISUALIZATION_SCRIPT,
    SVG_VISUALIZATION_SCRIPT_LEGACY_SHA256,
    SVG_VISUALIZATION_SHAPE,
)
from app.services.explainer_visualization_plan import validate_visualization_plan

COMPLEXITY_INTERACTIVE = "interactive"
COMPLEXITY_STATIC = "static_card"
COMPLEXITIES = (COMPLEXITY_INTERACTIVE, COMPLEXITY_STATIC)

#: Whether an explainer is grounded in the user's material. ``material`` means a
#: current learning unit was resolved (原文引用/页码可用); ``none`` means the
#: thread has no bound material and the explanation is general knowledge.
MATERIAL_SCOPE_MATERIAL = "material"
MATERIAL_SCOPE_NONE = "none"
MATERIAL_SCOPES = (MATERIAL_SCOPE_MATERIAL, MATERIAL_SCOPE_NONE)

SNAPSHOT_MESSAGE_TYPE = "zhifan:explainer-snapshot"
HEIGHT_MESSAGE_TYPE = "zhifan:explainer-height"
PARENT_SNAPSHOT_MESSAGE_TYPE = "zhifan:explainer:snapshot"
PARENT_SNAPSHOT_REQUEST_TYPE = "zhifan:explainer:request-snapshot"
STATE_MESSAGE_TYPE = "zhifan:explainer:state"

# ---------------------------------------------------------------------------
# Strict static validation (positive allowlist + frozen script full match)
# ---------------------------------------------------------------------------

_ALLOWED_TAGS = {
    "html", "head", "meta", "title", "style", "body",
    "div", "h1", "h2", "h3", "p", "span", "strong", "em",
    "ul", "ol", "li", "br", "button", "input", "label", "section",
    "script", "table", "thead", "tbody", "tr", "th", "td",
    "svg", "g", "line", "rect", "circle", "ellipse", "polyline",
    "polygon", "path", "text", "tspan", "desc",
}

_GLOBAL_ATTRS = {
    "id", "class", "role", "title", "aria-label", "aria-live", "aria-pressed", "lang",
}

#: Presentation attributes are allowed instead of a ``style`` attribute: the
#: style block is frozen, and the generator computes every coordinate.
_TAG_ATTRS: dict[str, set[str]] = {
    "meta": {"charset", "name", "content", "http-equiv"},
    "input": {"type", "min", "max", "step", "value"},
    "button": {"type", "disabled"},
    "span": {"data-active"},
    "script": {"type"},
    "svg": {"viewbox", "width", "height", "preserveaspectratio"},
    "g": {
        "data-after", "visibility", "transform", "fill", "stroke",
        "stroke-width", "opacity",
    },
    "line": {
        "x1", "y1", "x2", "y2", "stroke", "stroke-width",
        "stroke-dasharray", "stroke-linecap", "stroke-linejoin", "opacity",
    },
    "rect": {
        "x", "y", "width", "height", "rx", "ry", "fill", "stroke",
        "stroke-width", "stroke-dasharray", "opacity", "fill-opacity",
        "stroke-opacity",
    },
    "circle": {
        "cx", "cy", "r", "fill", "stroke", "stroke-width",
        "stroke-dasharray", "fill-opacity", "stroke-opacity", "opacity",
    },
    "ellipse": {
        "cx", "cy", "rx", "ry", "fill", "stroke", "stroke-width",
        "stroke-dasharray", "fill-opacity", "stroke-opacity", "opacity",
    },
    "polyline": {
        "points", "fill", "stroke", "stroke-width", "stroke-linejoin",
        "stroke-linecap", "opacity",
    },
    "polygon": {
        "points", "fill", "stroke", "stroke-width", "opacity",
        "fill-opacity",
    },
    "path": {
        "d", "fill", "stroke", "stroke-width", "stroke-dasharray",
        "stroke-linecap", "stroke-linejoin", "opacity", "fill-opacity",
        "fill-rule",
    },
    "text": {
        "x", "y", "dx", "dy", "font-size", "font-weight", "font-family",
        "fill", "stroke", "text-anchor", "dominant-baseline", "opacity",
    },
    "tspan": {
        "x", "y", "dx", "dy", "font-size", "font-weight",
        "fill", "text-anchor", "dominant-baseline",
    },
}

_FORBIDDEN_CSS_TOKENS = (
    "@import", "url(", "expression(", "behavior:", "javascript:",
    "http://", "https://", "//", "data:",
)

_POST_MESSAGE_RE = re.compile(r"(?P<receiver>[A-Za-z_][\w.]*)\s*\.\s*postMessage\s*\(")
_MESSAGE_TYPE_RE = re.compile(r"zhifan:[a-zA-Z0-9_:-]+")


class ExplainerHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.errors: list[str] = []
        self.executable_scripts: list[str] = []
        self.data_scripts: list[str] = []
        self.styles: list[str] = []
        self.csp_metas: list[tuple[str | None, bool]] = []
        self._assets_started = False
        self._in_executable_script = False
        self._in_data_script = False
        self._in_style = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        keys = [key.lower() for key, _value in attrs]
        if len(keys) != len(set(keys)):
            self.errors.append(f"<{tag}> 存在重复属性")
        attr_map = {key.lower(): value for key, value in attrs}
        if tag not in _ALLOWED_TAGS:
            self.errors.append(f"不允许的标签 <{tag}>")
        allowed = _TAG_ATTRS.get(tag, set()) | _GLOBAL_ATTRS
        if tag in SVG_ALLOWED_TAGS:
            allowed = allowed | SVG_ALLOWED_ATTRS
        for key in attr_map:
            if key not in allowed:
                self.errors.append(f"<{tag}> 不允许属性 {key}")
        if tag == "meta":
            http_equiv = attr_map.get("http-equiv")
            if http_equiv is not None:
                if str(http_equiv).strip().lower() != "content-security-policy":
                    self.errors.append(
                        f"meta http-equiv 只允许 Content-Security-Policy，收到 {http_equiv}"
                    )
                else:
                    self.csp_metas.append((attr_map.get("content"), self._assets_started))
        if tag == "input":
            if attr_map.get("type") not in (None, "range"):
                self.errors.append("input 只允许 type=range")
        if tag == "button":
            if attr_map.get("type") not in (None, "button"):
                self.errors.append("button 只允许 type=button")
        if tag == "script":
            if attr_map.get("src"):
                self.errors.append("script 不允许 src 外链")
            script_type = attr_map.get("type")
            if script_type in (None, "text/javascript"):
                self._in_executable_script = True
            elif script_type == "application/json":
                self._in_data_script = True
            else:
                self.errors.append("script type 只允许 application/json 或 text/javascript")
        elif tag == "style":
            self._in_style = True
        if tag in ("style", "script"):
            self._assets_started = True

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "script":
            self._in_executable_script = False
            self._in_data_script = False
        elif tag == "style":
            self._in_style = False

    def handle_data(self, data: str) -> None:
        if self._in_executable_script:
            self.executable_scripts.append(data)
        elif self._in_data_script:
            self.data_scripts.append(data)
        elif self._in_style:
            self.styles.append(data)


def _validate_script_channels(script: str) -> None:
    receivers = [match.group("receiver") for match in _POST_MESSAGE_RE.finditer(script)]
    for receiver in receivers:
        if receiver not in ("window.parent", "parent"):
            raise ValueError(f"postMessage 只允许发给父窗，收到 {receiver}")
    allowed_types = (
        SNAPSHOT_MESSAGE_TYPE,
        PARENT_SNAPSHOT_MESSAGE_TYPE,
        PARENT_SNAPSHOT_REQUEST_TYPE,
        HEIGHT_MESSAGE_TYPE,
        STATE_MESSAGE_TYPE,
    )
    for message_type in _MESSAGE_TYPE_RE.findall(script):
        if message_type not in allowed_types:
            raise ValueError(f"不支持的 postMessage 类型：{message_type}")


def _validate_executable_script(script: str) -> None:
    """Positive freeze: the executable script must match the constant byte-for-byte."""
    if script != EXECUTABLE_SCRIPT:
        raise ValueError("可执行 script 与固定可信脚本不一致。")
    _validate_script_channels(script)


_GENERIC_SCRIPT_FORBIDDEN_TOKENS = (
    "eval(",
    "new Function",
    "fetch(",
    "XMLHttpRequest",
    "WebSocket",
    "document.cookie",
    "localStorage",
    "sessionStorage",
    "import(",
)


def _validate_generic_executable_script(script: str) -> None:
    if script != GENERIC_EXECUTABLE_SCRIPT:
        digest = hashlib.sha256(script.encode("utf-8")).hexdigest()
        if digest not in GENERIC_EXECUTABLE_SCRIPT_LEGACY_SHA256:
            raise ValueError("可执行 script 与固定可信脚本不一致。")
    _validate_script_channels(script)
    for token in _GENERIC_SCRIPT_FORBIDDEN_TOKENS:
        if token in script:
            raise ValueError(f"通用脚本含禁用内容：{token}")


def _validate_svg_executable_script(script: str) -> None:
    if script != SVG_VISUALIZATION_SCRIPT:
        digest = hashlib.sha256(script.encode("utf-8")).hexdigest()
        if digest not in SVG_VISUALIZATION_SCRIPT_LEGACY_SHA256:
            raise ValueError("可执行 script 与固定可信脚本不一致。")
    _validate_script_channels(script)
    for token in _GENERIC_SCRIPT_FORBIDDEN_TOKENS:
        if token in script:
            raise ValueError(f"SVG 脚本含禁用内容：{token}")


def _validate_circuit_executable_script(script: str) -> None:
    if script != CIRCUIT_SCRIPT:
        digest = hashlib.sha256(script.encode("utf-8")).hexdigest()
        if digest != CIRCUIT_SCRIPT_SHA256:
            raise ValueError("可执行 script 与固定可信脚本不一致。")
    _validate_script_channels(script)
    for token in _GENERIC_SCRIPT_FORBIDDEN_TOKENS:
        if token in script:
            raise ValueError(f"电路模板脚本含禁用内容：{token}")


def _validate_circuit_data_script(raw: str) -> None:
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("explainer-data 必须是合法 JSON。") from exc
    try:
        validate_controlled_circuit_data_node(parsed)
    except ValueError as exc:
        raise ValueError(f"circuit explainer-data 不合法：{exc}") from exc


def _validate_svg_data_script(raw: str) -> None:
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("explainer-data 必须是合法 JSON。") from exc
    if not isinstance(parsed, Mapping):
        raise ValueError("explainer-data 必须是 JSON 对象。")
    if frozenset(parsed) != frozenset(
        {"shape", "title", "summary", "snapshotTemplate"}
    ):
        raise ValueError("svg explainer-data 字段不合法。")
    if parsed.get("shape") != SVG_VISUALIZATION_SHAPE:
        raise ValueError("svg explainer-data 的 shape 不合法。")
    for key in ("title", "summary", "snapshotTemplate"):
        value = parsed.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"svg explainer-data 缺少 {key}。")


def _generic_data_uses_extended_features(data: Mapping[str, Any]) -> bool:
    """Whether a validated generic data node needs the current runtime."""
    kind = data.get("kind")
    scene = data.get("scene")
    if not isinstance(scene, Mapping):
        return False
    if kind == "vector":
        return True
    if kind == "process":
        return "modes" in scene
    if kind == "trace":
        steps = scene.get("steps")
        return isinstance(steps, list) and any(
            isinstance(step, Mapping) and ("array" in step or "swap" in step)
            for step in steps
        )
    if kind == "relation":
        return bool(scene.get("series")) or bool(scene.get("keypoints"))
    return False


def _validate_generic_data_script(raw: str, *, legacy_script: bool = False) -> None:
    try:
        raw_data = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("explainer-data 必须是合法 JSON。") from exc
    if not isinstance(raw_data, Mapping):
        raise ValueError("explainer-data 必须是 JSON 对象。")
    try:
        data = validate_generic_data(raw_data)
    except ValueError as exc:
        raise ValueError(f"generic explainer-data 不合法：{exc}") from exc
    if legacy_script and _generic_data_uses_extended_features(data):
        raise ValueError("generic explainer-data 使用了旧脚本不支持的能力。")


def _validate_data_script(raw: str) -> None:
    """The declarative data node must be valid JSON with the shape it declares."""
    try:
        data = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("explainer-data 必须是合法 JSON。") from exc
    if not isinstance(data, Mapping):
        raise ValueError("explainer-data 必须是 JSON 对象。")
    if not isinstance(data.get("title"), str):
        raise ValueError("explainer-data 缺少 title。")
    if data.get("shape") in (DEMO_SHAPE_MECHANISM, DEMO_SHAPE_PARAM):
        validate_data_demo(data)
        return
    if not isinstance(data.get("steps"), list):
        raise ValueError("explainer-data 缺少 title 或 steps。")


def _is_known_style(style: str, current: str) -> bool:
    if style == current:
        return True
    digest = hashlib.sha256(style.encode("utf-8")).hexdigest()
    return digest == TRUSTED_STYLE_PREVIOUS_SHA256


def _validate_style(style: str) -> None:
    """Positive freeze: the style block must match the trusted template exactly."""
    if not _is_known_style(style, trusted_style()):
        raise ValueError("style 与固定可信样式不一致。")
    # Keep the explicit token denials as belt-and-suspenders documentation.
    for token in _FORBIDDEN_CSS_TOKENS:
        if token in style:
            raise ValueError(f"style 含禁用内容：{token}")


def _validate_generic_style(style: str) -> None:
    if not _is_known_style(style, generic_trusted_style()):
        raise ValueError("style 与固定可信样式不一致。")
    for token in _FORBIDDEN_CSS_TOKENS:
        if token in style:
            raise ValueError(f"style 含禁用内容：{token}")


def _validate_csp_meta(parser: ExplainerHTMLParser) -> None:
    """Exactly one CSP meta, byte-equal to the trusted policy, before assets."""
    if not parser.csp_metas:
        raise ValueError("缺少 Content-Security-Policy meta。")
    if len(parser.csp_metas) > 1:
        raise ValueError("Content-Security-Policy meta 只能出现一次。")
    content, assets_started = parser.csp_metas[0]
    if content != CONTENT_SECURITY_POLICY:
        raise ValueError("Content-Security-Policy meta 与可信策略不一致。")
    if assets_started:
        raise ValueError("Content-Security-Policy meta 必须位于 style/script 之前。")


def validate_interactive_html(html: str) -> None:
    """Refuse anything the frozen template would not emit (defense in depth).

    Acceptance verifies *defence logic*: external scripts/resources,
    ``fetch``/``XMLHttpRequest``/``WebSocket``, ``document.cookie`` and
    ``parent``/``top`` overreach are refused by the tag/attribute allowlist and
    the frozen-script full match. It is not an obfuscation-proof sandbox — the
    generator is the only producer, and this validator is the second gate in
    front of persistence.
    """
    if not isinstance(html, str) or not html.strip():
        raise ValueError("html 不能为空。")
    parser = ExplainerHTMLParser()
    try:
        parser.feed(html)
        parser.close()
    except Exception as exc:  # pragma: no cover - parser is tolerant by design
        raise ValueError(f"HTML 无法解析：{exc}") from exc
    if parser.errors:
        raise ValueError("；".join(parser.errors))
    _validate_csp_meta(parser)
    if len(parser.executable_scripts) != 1:
        raise ValueError("必须且只能有一个可执行 <script> 元素。")
    if len(parser.data_scripts) != 1:
        raise ValueError("必须且只能有一个 explainer-data <script> 元素。")
    if len(parser.styles) != 1:
        raise ValueError("必须且只能有一个 <style> 元素。")
    script = parser.executable_scripts[0]
    raw_data = parser.data_scripts[0]
    script_digest = hashlib.sha256(script.encode("utf-8")).hexdigest()
    if (
        script == SVG_VISUALIZATION_SCRIPT
        or script_digest in SVG_VISUALIZATION_SCRIPT_LEGACY_SHA256
    ):
        _validate_svg_executable_script(script)
        _validate_svg_data_script(raw_data)
        for style in parser.styles:
            _validate_style(style)
        return
    legacy_generic = (
        script != GENERIC_EXECUTABLE_SCRIPT
        and script_digest in GENERIC_EXECUTABLE_SCRIPT_LEGACY_SHA256
    )
    if script == GENERIC_EXECUTABLE_SCRIPT or legacy_generic:
        _validate_generic_executable_script(script)
        _validate_generic_data_script(raw_data, legacy_script=legacy_generic)
        for style in parser.styles:
            _validate_generic_style(style)
        return
    if script == CIRCUIT_SCRIPT or script_digest == CIRCUIT_SCRIPT_SHA256:
        _validate_circuit_executable_script(script)
        _validate_circuit_data_script(raw_data)
        for style in parser.styles:
            _validate_style(style)
        return
    _validate_executable_script(script)
    _validate_data_script(raw_data)
    for style in parser.styles:
        _validate_style(style)


def validate_explainer_document(document: Any) -> None:
    """The full interactive_html ``document`` shape, before persistence."""
    if not isinstance(document, Mapping):
        raise ValueError("interactive_html 的 document 必须是对象。")
    complexity = document.get("complexity")
    if complexity not in COMPLEXITIES:
        raise ValueError("complexity 必须是 interactive 或 static_card。")
    material_scope = document.get("materialScope")
    if material_scope is not None and material_scope not in MATERIAL_SCOPES:
        raise ValueError("materialScope 必须是 material 或 none。")
    summary_markdown = document.get("summaryMarkdown")
    if not isinstance(summary_markdown, str) or not summary_markdown.strip():
        raise ValueError("summaryMarkdown 不能为空。")
    fallback_blocks = document.get("fallbackBlocks")
    if not isinstance(fallback_blocks, list) or any(
        not isinstance(block, Mapping) for block in fallback_blocks
    ):
        raise ValueError("fallbackBlocks 必须是对象数组。")
    text_alternative = document.get("textAlternative")
    if text_alternative is not None and (
        not isinstance(text_alternative, str) or not text_alternative.strip()
    ):
        raise ValueError("textAlternative 必须是非空字符串。")
    retry_reason = document.get("fallbackRetryReason")
    if retry_reason is not None and (
        not isinstance(retry_reason, str) or not retry_reason.strip()
    ):
        raise ValueError("fallbackRetryReason 必须是非空字符串。")
    template = document.get("stateSnapshotTemplate")
    if not isinstance(template, str):
        raise ValueError("stateSnapshotTemplate 必须是字符串。")
    html = document.get("html")
    if not isinstance(html, str):
        raise ValueError("html 必须是字符串。")
    if complexity == COMPLEXITY_INTERACTIVE and not html.strip():
        raise ValueError("interactive 的 html 不能为空。")
    validate_demo_fields(document, complexity=complexity, has_html=bool(html.strip()))
    visualization = document.get("visualization")
    if visualization is not None:
        try:
            validate_visualization_plan(visualization)
        except ValueError as exc:
            raise ValueError(f"visualization 不合法：{exc}") from exc
    if document.get("demoShape") == DEMO_SHAPE_SVG and (
        not isinstance(visualization, Mapping) or not visualization.get("needed")
    ):
        raise ValueError("svg 演示必须带 needed=true 的 visualization 计划。")
    if html.strip():
        validate_interactive_html(html)
