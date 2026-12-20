"""Rendering, escaping and frozen-runtime tests for the generic explainer (#132)."""
from __future__ import annotations

import copy
import json
import re
import shutil
import subprocess

import pytest

from app.services import explainer_document
from app.services.explainer_demo_templates import CONTENT_SECURITY_POLICY
from app.services.explainer_generic_generation import parse_generic_response
from app.services.explainer_generic_script import GENERIC_EXECUTABLE_SCRIPT
from app.services.explainer_generic_templates import (
    build_generic_document,
    render_generic_html,
)
from tests.explainer_generic_samples import (
    EXTENDED_MODEL_RESPONSES,
    MODEL_RESPONSES,
    PROCESS_MODES_MODEL_RESPONSE,
    SUPPLY_DEMAND_MODEL_RESPONSE,
    TRACE_ARRAY_MODEL_RESPONSE,
    VECTOR_MODEL_RESPONSE,
)

_DATA_NODE_RE = re.compile(
    r'<script type="application/json" id="explainer-data">(.*?)</script>',
    re.DOTALL,
)


def _payloads() -> list[dict]:
    return [parse_generic_response(raw) for raw in MODEL_RESPONSES]


def _documents() -> list[dict]:
    return [
        build_generic_document(
            title=payload["title"],
            summary=payload["summaryMarkdown"],
            summary_markdown=payload["summaryMarkdown"],
            scene=payload["scene"],
        )
        for payload in _payloads()
    ]


def test_three_samples_are_accepted_interactive_html_documents() -> None:
    for document in _documents():
        assert document["complexity"] == "interactive"
        assert "demoShape" not in document
        explainer_document.validate_explainer_document(document)
        explainer_document.validate_interactive_html(document["html"])


def test_three_samples_render_three_distinct_visual_forms() -> None:
    process, trace, relation = [document["html"] for document in _documents()]
    assert 'aria-label="角色交互与状态演进"' in process
    assert 'id="msg-1"' in process
    assert 'id="state-client"' in process
    assert 'id="trace-cell-' not in process
    assert 'id="relation-curve"' not in process
    assert 'aria-label="算法执行过程与指针区间"' in trace
    assert 'id="trace-cell-0"' in trace
    assert 'id="trace-pointer-mid"' in trace
    assert 'id="trace-interval"' in trace
    assert 'id="msg-1"' not in trace
    assert 'id="relation-curve"' not in trace
    assert 'aria-label="变量关系与函数图像"' in relation
    assert 'id="relation-curve"' in relation
    assert 'id="var-a"' in relation
    assert 'id="readout-amp"' in relation
    assert 'id="msg-1"' not in relation
    assert 'id="trace-cell-' not in relation
    curve = re.search(r'id="relation-curve" d="([^"]+)"', relation)
    assert curve is not None
    assert curve.group(1).startswith("M ")
    assert curve.group(1).count("L ") > 50
    assert len({process, trace, relation}) == 3


def test_generic_html_is_deterministic() -> None:
    payload = _payloads()[1]
    first = render_generic_html(
        title=payload["title"],
        summary=payload["summaryMarkdown"],
        scene=payload["scene"],
    )
    second = render_generic_html(
        title=payload["title"],
        summary=payload["summaryMarkdown"],
        scene=payload["scene"],
    )
    assert first == second


@pytest.mark.parametrize("index", [0, 1, 2])
def test_generic_html_keeps_the_deny_by_default_csp_and_zero_network(
    index: int,
) -> None:
    html = _documents()[index]["html"]
    csp_meta = (
        '<meta http-equiv="Content-Security-Policy" '
        f'content="{CONTENT_SECURITY_POLICY}">'
    )
    assert html.count(csp_meta) == 1
    assert CONTENT_SECURITY_POLICY in html
    for fragment in (
        "default-src 'none'",
        "style-src 'unsafe-inline'",
        "script-src 'unsafe-inline'",
        "img-src 'none'",
        "connect-src 'none'",
        "frame-src 'none'",
        "base-uri 'none'",
        "form-action 'none'",
    ):
        assert fragment in CONTENT_SECURITY_POLICY
    assert html.count("<script") == 2
    assert html.count("</script>") == 2
    assert html.count("<style>") == 1
    for forbidden in (
        "<link",
        "<iframe",
        "<img",
        "<object",
        "<embed",
        "<a ",
        "src=",
        "href=",
        "url(",
        "http://",
        "https://",
        "fetch(",
        "XMLHttpRequest",
        "WebSocket",
        "document.cookie",
        "localStorage",
        "sessionStorage",
    ):
        assert forbidden not in html
    explainer_document.validate_interactive_html(html)


def test_process_html_escapes_model_text_and_data_node() -> None:
    scene = {
        "kind": "process",
        "entities": [
            {"id": "client", "name": "<b>x</b>", "sub": "</script>"},
            {"id": "server", "name": "服务端 & \"引号\""},
        ],
        "steps": [
            {
                "from": "client",
                "to": "server",
                "label": "</script><img src=x>",
                "note": "a < b & c > d",
            },
            {"from": "server", "to": "client", "label": "ACK"},
        ],
    }
    html = render_generic_html(
        title="<script>alert(1)</script>",
        summary="<img src=x onerror=alert(1)> & \"q\"",
        scene=scene,
    )
    assert "<script>alert(1)</script>" not in html
    assert "<img src=x" not in html
    assert "&lt;b&gt;x&lt;/b&gt;" in html
    assert "&lt;/script&gt;&lt;img…" in html
    assert "a &lt; b &amp; c &gt; d" not in html
    svg = html[html.index("<svg") : html.index("</svg>")]
    assert "a &lt; b &amp; c &gt; d" not in svg
    assert "a < b & c > d" not in html
    data_text = _DATA_NODE_RE.search(html).group(1)
    for raw_character in ("<", ">", "&"):
        assert raw_character not in data_text
    assert html.count("<script") == 2
    assert html.count("</script>") == 2
    explainer_document.validate_interactive_html(html)


def test_trace_and_relation_html_escape_model_text() -> None:
    trace_scene = {
        "kind": "trace",
        "elements": [
            {"label": "</script>"},
            {"label": "a & b"},
        ],
        "pointers": [{"id": "low", "label": "<>"}],
        "steps": [
            {
                "label": "<img src=x>",
                "note": "& < > \" '",
                "pointers": {"low": 0},
                "interval": [0, 1],
                "highlight": [0],
            },
            {
                "label": "step 2",
                "pointers": {"low": 1},
                "interval": [1, 1],
                "highlight": [1],
            },
        ],
    }
    trace_html = render_generic_html(
        title="</script><script>alert(1)</script>",
        summary="<b>摘要</b>",
        scene=trace_scene,
    )
    assert "</script><script>alert(1)</script>" not in trace_html
    assert "&lt;img src=x&gt;" in trace_html
    assert "a &amp; b" in trace_html
    assert trace_html.count("</script>") == 2
    explainer_document.validate_interactive_html(trace_html)
    relation_scene = {
        "kind": "relation",
        "variables": [
            {
                "id": "a",
                "label": "<b>x</b>",
                "min": -3,
                "max": 3,
                "step": 0.1,
                "value": 1,
            }
        ],
        "plot": {"xVariable": "x", "expression": "a * x"},
        "readouts": [
            {"id": "amp", "label": "</script>", "expression": "a"},
        ],
        "domain": {"xMin": -2, "xMax": 2, "yMin": -4, "yMax": 4},
    }
    relation_html = render_generic_html(
        title="<i>关系</i>",
        summary="<u>摘要</u>",
        scene=relation_scene,
    )
    assert "<i>关系</i>" not in relation_html
    assert "&lt;b&gt;x&lt;/b&gt;" in relation_html
    assert "&lt;/script&gt;" in relation_html
    assert relation_html.count("</script>") == 2
    explainer_document.validate_interactive_html(relation_html)


def test_relation_html_renders_python_computed_initial_readouts() -> None:
    relation = _payloads()[2]
    html = render_generic_html(
        title=relation["title"],
        summary=relation["summaryMarkdown"],
        scene=relation["scene"],
    )
    assert 'id="readout-amp">1.5<' in html
    assert 'id="readout-freq">1.2<' in html
    assert 'id="readout-peak">1.92<' in html
    assert 'id="readout-sum">2.7<' in html
    assert 'id="var-value-a">1.5<' in html


def _runtime_payload(html: str, script: str = GENERIC_EXECUTABLE_SCRIPT) -> dict:
    match = _DATA_NODE_RE.search(html)
    assert match is not None
    data_text = match.group(1)
    json.loads(data_text)
    ids = sorted(set(re.findall(r'id="([^"]+)"', html)))
    values: dict[str, str] = {}
    for tag in re.findall(r"<input\b[^>]*>", html, re.DOTALL):
        id_match = re.search(r'id="([^"]+)"', tag)
        value_match = re.search(r'value="([^"]+)"', tag)
        if id_match and value_match:
            values[id_match.group(1)] = value_match.group(1)
    return {
        "ids": ids,
        "values": values,
        "dataText": data_text,
        "script": script,
    }


_RUNTIME_HARNESS = """
const fs = require("fs");
const vm = require("vm");
const payload = JSON.parse(fs.readFileSync(0, "utf8"));
const elements = {};
function makeElement(id) {
  let tagName = "DIV";
  if (id === "step" || id.indexOf("var-") === 0) { tagName = "INPUT"; }
  else if (id.indexOf("step-") === 0) { tagName = "BUTTON"; }
  return {
    id: id,
    tagName: tagName,
    textContent: "",
    disabled: false,
    value: payload.values[id] || "",
    attributes: {},
    listeners: {},
    setAttribute(key, value) { this.attributes[key] = String(value); },
    getAttribute(key) { return this.attributes[key]; },
    removeAttribute(key) { delete this.attributes[key]; },
    addEventListener(type, handler) {
      (this.listeners[type] = this.listeners[type] || []).push(handler);
    },
    trigger(type) {
      const handlers = this.listeners[type] || [];
      for (const handler of handlers) { handler.call(this, { target: this }); }
    }
  };
}
for (const id of payload.ids) { elements[id] = makeElement(id); }
elements["explainer-data"].textContent = payload.dataText;
const messages = [];
const windowListeners = {};
const window = {
  parent: {
    postMessage(message, origin) { messages.push({ message, origin }); }
  },
  addEventListener(type, handler) {
    (windowListeners[type] = windowListeners[type] || []).push(handler);
  }
};
const document = {
  getElementById(id) {
    if (!Object.prototype.hasOwnProperty.call(elements, id)) {
      throw new Error("missing element " + id);
    }
    return elements[id];
  },
  body: { scrollHeight: 640 }
};
const context = {
  document, window, console, JSON, Math, Object, Number, String, Array, isFinite
};
vm.createContext(context);
vm.runInContext(payload.script, context);
for (const item of payload.inbound || []) {
  const event = {
    data: item.data,
    source: item.source === "other" ? { postMessage() {} } : window.parent
  };
  for (const handler of windowListeners["message"] || []) {
    handler.call(window, event);
  }
}
function snapshot(ids) {
  const out = {};
  for (const id of ids) {
    const element = elements[id];
    out[id] = {
      text: element.textContent,
      attributes: Object.assign({}, element.attributes)
    };
  }
  return out;
}
const before = snapshot(payload.capture);
const interactions = payload.interactions.map(function (step) {
  if (step.event === "keydown") {
    const target = step.targetId ? elements[step.targetId] : (step.id ? elements[step.id] : null);
    const event = {
      key: step.key,
      target: target,
      metaKey: false,
      ctrlKey: false,
      altKey: false,
      defaultPrevented: false,
      preventDefault() { this.defaultPrevented = true; }
    };
    const handlers = windowListeners["keydown"] || [];
    for (const handler of handlers) { handler.call(window, event); }
    return { key: step.key, defaultPrevented: event.defaultPrevented };
  }
  const element = elements[step.id];
  if (step.value !== undefined) { element.value = step.value; }
  element.trigger(step.event);
  return element.value;
});
const after = snapshot(payload.captureAfter);
elements["snapshot"].trigger("click");
console.log(JSON.stringify({
  before, after, interactions, messages
}));
"""


def _run_runtime(
    html: str,
    *,
    capture: list[str],
    capture_after: list[str],
    interactions: list[dict],
    script: str = GENERIC_EXECUTABLE_SCRIPT,
    inbound: list[dict] | None = None,
) -> dict:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required to execute the frozen generic runtime")
    payload = _runtime_payload(html, script)
    payload["capture"] = capture
    payload["captureAfter"] = capture_after
    payload["interactions"] = interactions
    payload["inbound"] = inbound or []
    result = subprocess.run(
        [node, "-e", _RUNTIME_HARNESS],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def _message_types(page: dict) -> list[str]:
    return [entry["message"]["type"] for entry in page["messages"]]


def test_process_runtime_moves_slider_and_emits_snapshot() -> None:
    process_html = _documents()[0]["html"]
    page = _run_runtime(
        process_html,
        capture=["panel-title", "panel-text", "step-label", "msg-1", "state-client"],
        capture_after=["panel-title", "panel-text", "step-label", "msg-1", "state-client"],
        interactions=[{"id": "step", "value": "2", "event": "input"}],
    )
    assert page["before"]["panel-title"]["text"] == "起点"
    assert page["before"]["step-label"]["text"] == "0 / 8"
    assert page["before"]["msg-1"]["attributes"]["visibility"] == "hidden"
    assert page["after"]["panel-title"]["text"] == "询问 .com 的服务器"
    assert page["after"]["step-label"]["text"] == "2 / 8"
    assert page["after"]["msg-1"]["attributes"]["visibility"] == "visible"
    assert page["after"]["state-client"]["text"] == "等待应答"
    types = _message_types(page)
    assert types.count("zhifan:explainer-height") == 1
    assert types.count("zhifan:explainer-snapshot") == 1
    assert types.count("zhifan:explainer:snapshot") == 1
    snapshot_messages = [
        entry["message"]
        for entry in page["messages"]
        if entry["message"]["type"] == "zhifan:explainer:snapshot"
    ]
    assert "DNS 解析过程" in snapshot_messages[0]["summary"]


def test_generic_runtime_replies_to_parent_snapshot_requests_with_request_id() -> None:
    process_html = _documents()[0]["html"]
    page = _run_runtime(
        process_html,
        capture=[],
        capture_after=[],
        interactions=[],
        inbound=[
            {"data": {"type": "zhifan:explainer:request-snapshot", "requestId": "req-1"}},
            {"data": {"type": "zhifan:explainer:request-snapshot", "requestId": ""}},
            {
                "data": {
                    "type": "zhifan:explainer:request-snapshot",
                    "requestId": "req-other",
                },
                "source": "other",
            },
            {"data": {"type": "zhifan:explainer:request-snapshot", "requestId": 7}},
            {"data": {"type": "zhifan:other", "requestId": "req-x"}},
        ],
    )
    replies = [
        entry["message"]
        for entry in page["messages"]
        if entry["message"].get("requestId") is not None
    ]
    assert [entry["requestId"] for entry in replies] == ["req-1"]
    reply = replies[0]
    assert reply["type"] == "zhifan:explainer:snapshot"
    assert "DNS 解析过程" in reply["summary"]
    assert reply["snapshot"]["markdown"] == reply["summary"]
    types = _message_types(page)
    assert types.count("zhifan:explainer-snapshot") == 1
    assert types.count("zhifan:explainer:snapshot") == 2
    assert types.count("zhifan:explainer-height") == 1


def test_trace_runtime_moves_pointers_interval_and_highlight() -> None:
    trace_html = _documents()[1]["html"]
    page = _run_runtime(
        trace_html,
        capture=[
            "panel-title",
            "step-label",
            "trace-pointer-mid",
            "trace-interval",
            "trace-cell-3",
            "trace-cell-5",
        ],
        capture_after=[
            "panel-title",
            "step-label",
            "trace-pointer-mid",
            "trace-interval",
            "trace-cell-3",
            "trace-cell-5",
        ],
        interactions=[{"id": "step", "value": "2", "event": "input"}],
    )
    assert page["before"]["panel-title"]["text"] == "取中点"
    assert page["before"]["step-label"]["text"] == "1 / 3"
    assert page["before"]["trace-cell-3"]["attributes"]["fill"] == "#1d4ed8"
    assert page["before"]["trace-cell-5"]["attributes"]["fill"] == "#eff6ff"
    assert page["after"]["panel-title"]["text"] == "命中目标"
    assert page["after"]["step-label"]["text"] == "2 / 3"
    assert page["after"]["trace-cell-3"]["attributes"]["fill"] == "#eff6ff"
    assert page["after"]["trace-cell-5"]["attributes"]["fill"] == "#1d4ed8"
    assert (
        page["before"]["trace-pointer-mid"]["attributes"]["transform"]
        != page["after"]["trace-pointer-mid"]["attributes"]["transform"]
    )
    assert (
        page["before"]["trace-interval"]["attributes"]["x"]
        != page["after"]["trace-interval"]["attributes"]["x"]
    )
    assert "zhifan:explainer:snapshot" in _message_types(page)


def test_relation_runtime_recomputes_curve_and_readouts() -> None:
    relation_html = _documents()[2]["html"]
    page = _run_runtime(
        relation_html,
        capture=[
            "relation-curve",
            "readout-amp",
            "readout-peak",
            "var-value-a",
        ],
        capture_after=[
            "relation-curve",
            "readout-amp",
            "readout-peak",
            "var-value-a",
        ],
        interactions=[{"id": "var-a", "value": "3", "event": "input"}],
    )
    assert page["before"]["readout-amp"]["text"] == "1.5"
    assert page["before"]["readout-peak"]["text"] == "1.92"
    assert page["after"]["readout-amp"]["text"] == "3"
    assert page["after"]["readout-peak"]["text"] == "3.23"
    assert page["after"]["var-value-a"]["text"] == "3"
    assert (
        page["before"]["relation-curve"]["attributes"]["d"]
        != page["after"]["relation-curve"]["attributes"]["d"]
    )
    assert "zhifan:explainer:snapshot" in _message_types(page)


def test_generic_runtime_touches_only_parent_messages() -> None:
    script = GENERIC_EXECUTABLE_SCRIPT
    receivers = re.findall(r"([A-Za-z_][\w.]*)\s*\.\s*postMessage\s*\(", script)
    assert receivers
    assert set(receivers) <= {"window.parent", "parent"}
    message_types = set(re.findall(r"zhifan:[a-zA-Z0-9_:-]+", script))
    assert message_types <= {
        "zhifan:explainer-snapshot",
        "zhifan:explainer:snapshot",
        "zhifan:explainer:request-snapshot",
        "zhifan:explainer:state",
        "zhifan:explainer-height",
    }


def test_relation_scene_with_empty_readouts_still_renders() -> None:
    scene = copy.deepcopy(_payloads()[2]["scene"])
    scene["readouts"] = []
    html = render_generic_html(
        title="无读数", summary="摘要", scene=scene
    )
    explainer_document.validate_interactive_html(html)
    assert 'id="relation-curve"' in html


def test_process_scene_without_states_still_renders() -> None:
    scene = copy.deepcopy(_payloads()[0]["scene"])
    scene.pop("states")
    html = render_generic_html(title="无状态", summary="摘要", scene=scene)
    explainer_document.validate_interactive_html(html)
    assert 'id="msg-1"' in html


def _svg_markup(html: str) -> str:
    return html[html.index("<svg") : html.index("</svg>")]


def _path_coords(path: str) -> list[tuple[float, float]]:
    return [
        tuple(float(value) for value in token.split(","))
        for token in re.findall(r"-?\d+(?:\.\d+)?,-?\d+(?:\.\d+)?", path)
    ]


def test_process_uses_generic_wording_panel_first_compact_and_short_svg_labels() -> None:
    long_label = "写入缓存并重置 TTL=60s，同时返回 v=108"
    long_note = "一次 MISS 换来接下来一段时间的 HIT；" * 4
    scene = {
        "kind": "process",
        "entities": [
            {"id": "app", "name": "应用服务"},
            {"id": "cache", "name": "Redis 缓存"},
            {"id": "db", "name": "主数据库"},
            {"id": "mq", "name": "延迟队列"},
        ],
        "steps": [
            {"from": "app", "to": "cache", "label": long_label, "note": long_note}
        ]
        + [
            {"from": "cache", "to": "db", "label": f"步骤 {index}", "note": f"状态变化 {index}"}
            for index in range(2, 11)
        ],
        "states": [
            {"after": 1, "values": {"app": "写请求", "cache": "旧值", "db": "写入中", "mq": "待投递"}}
        ],
    }
    html = render_generic_html(title="缓存失效", summary="四角色十步流程", scene=scene)
    explainer_document.validate_interactive_html(html)
    assert "报文" not in html
    assert "协议报文" not in html
    assert 'aria-label="步骤进度"' in html
    assert 'aria-label="角色交互与状态演进"' in html
    assert 'class="explainer density-compact"' in html
    assert html.index('class="panel"') < html.index('<svg class="flow"')
    assert 'aria-live="polite"' in html
    assert ":focus-visible" in html
    assert 'id="step-prev"' in html
    assert 'id="step-next"' in html
    assert 'id="step-reset"' in html
    assert 'id="step-prev" disabled' in html
    assert 'id="step-reset" disabled' in html
    svg = _svg_markup(html)
    assert long_note not in svg
    assert long_label not in svg
    assert long_label[:13] + "…" in svg
    data = json.loads(_DATA_NODE_RE.search(html).group(1))
    assert data["scene"]["steps"][0]["label"] == long_label
    assert data["scene"]["steps"][0]["note"] == long_note
    page = _run_runtime(
        html,
        capture=["panel-title", "panel-text", "step-label", "step-prev", "step-reset"],
        capture_after=["panel-title", "panel-text", "step-label", "step-prev", "step-next"],
        interactions=[{"id": "step-next", "event": "click"}, {"id": "step", "value": "1", "event": "input"}],
    )
    assert page["before"]["panel-title"]["text"] == "起点"
    assert "报文" not in page["before"]["panel-text"]["text"]
    assert "初始状态" in page["before"]["panel-text"]["text"]
    assert "disabled" in page["before"]["step-prev"]["attributes"]
    assert page["after"]["panel-title"]["text"] == long_label
    assert page["after"]["panel-text"]["text"] == long_note
    assert page["after"]["step-label"]["text"] == "1 / 10"
    assert "disabled" not in page["after"]["step-prev"]["attributes"]
    assert "disabled" not in page["after"]["step-next"]["attributes"]


def test_process_initial_state_copy_matches_between_python_template_and_script() -> None:
    from app.services import explainer_generic_templates as templates

    assert f'"{templates._PROCESS_INITIAL_TEXT}"' in GENERIC_EXECUTABLE_SCRIPT


def test_process_controls_keyboard_and_reset_work_without_hijacking_inputs() -> None:
    html = _documents()[0]["html"]
    page = _run_runtime(
        html,
        capture=["step-label", "panel-title", "step-prev", "step-next", "step-reset"],
        capture_after=["step-label", "panel-title", "step-prev", "step-next", "step-reset"],
        interactions=[
            {"id": "step-next", "event": "click"},
            {"event": "keydown", "key": "ArrowRight", "targetId": "title"},
            {"id": "step-prev", "event": "click"},
        ],
    )
    assert page["after"]["step-label"]["text"] == "1 / 8"
    assert page["after"]["panel-title"]["text"] == "查询 example.com"
    assert "disabled" not in page["after"]["step-prev"]["attributes"]
    assert "disabled" not in page["after"]["step-next"]["attributes"]
    keyed = _run_runtime(
        html,
        capture=["step-label", "step-prev", "step-next"],
        capture_after=["step-label", "step-prev", "step-next"],
        interactions=[{"event": "keydown", "key": "ArrowRight", "targetId": "title"}],
    )
    assert keyed["before"]["step-label"]["text"] == "0 / 8"
    assert keyed["after"]["step-label"]["text"] == "1 / 8"
    assert "disabled" not in keyed["after"]["step-prev"]["attributes"]
    skipped = _run_runtime(
        html,
        capture=["step-label"],
        capture_after=["step-label"],
        interactions=[{"event": "keydown", "key": "ArrowRight", "targetId": "step"}],
    )
    assert skipped["after"]["step-label"]["text"] == "0 / 8"
    reset = _run_runtime(
        html,
        capture=["step-label", "step-prev", "step-reset"],
        capture_after=["step-label", "step-prev", "step-reset"],
        interactions=[
            {"event": "keydown", "key": "ArrowRight", "targetId": "title"},
            {"id": "step-reset", "event": "click"},
        ],
    )
    assert reset["after"]["step-label"]["text"] == "0 / 8"
    assert "disabled" in reset["after"]["step-prev"]["attributes"]
    assert "disabled" in reset["after"]["step-reset"]["attributes"]


def test_trace_stacks_colocated_pointers_with_distinct_colors_and_badges() -> None:
    scene = {
        "kind": "trace",
        "elements": [{"label": "5"}, {"label": "2"}, {"label": "8"}, {"label": "1"}],
        "pointers": [
            {"id": "l", "label": "l"},
            {"id": "hole", "label": "坑位"},
            {"id": "r", "label": "r"},
            {"id": "q", "label": "q"},
        ],
        "steps": [
            {
                "label": "初始化",
                "note": "l 与坑位同在 0",
                "pointers": {"l": 0, "hole": 0, "r": 3},
                "interval": [0, 3],
                "highlight": [0],
            },
            {
                "label": "右指针扫描",
                "note": "找到小于基准的值",
                "pointers": {"l": 0, "hole": 0, "r": 1},
                "interval": [0, 3],
                "highlight": [1],
            },
        ],
    }
    html = render_generic_html(title="快速排序", summary="双指针分区", scene=scene)
    explainer_document.validate_interactive_html(html)
    assert "aria-live=\"polite\"" in html
    assert ":focus-visible" in html
    svg = _svg_markup(html)
    l_match = re.search(r'id="trace-pointer-l"[^>]*transform="translate\(([^)]+)\)"', svg)
    hole_match = re.search(r'id="trace-pointer-hole"[^>]*transform="translate\(([^)]+)\)"', svg)
    assert l_match and hole_match
    l_x, l_y = (float(value) for value in l_match.group(1).split(","))
    hole_x, hole_y = (float(value) for value in hole_match.group(1).split(","))
    assert abs(l_x - hole_x) < 0.2
    assert abs(l_y - hole_y) >= 20.0
    assert 'fill="#1d4ed8"' in svg
    assert 'fill="#b45309"' in svg
    assert 'id="trace-badge-l"' in html
    assert 'id="trace-badge-hole"' in html
    assert 'id="trace-badge-q"' in html
    page = _run_runtime(
        html,
        capture=[
            "trace-pointer-l",
            "trace-pointer-hole",
            "trace-badge-l",
            "trace-badge-hole",
            "trace-badge-q",
            "panel-title",
            "panel-text",
            "step-label",
        ],
        capture_after=[
            "trace-pointer-l",
            "trace-pointer-hole",
            "trace-badge-r",
            "trace-badge-q",
            "panel-title",
            "panel-text",
            "step-label",
        ],
        interactions=[{"id": "step-next", "event": "click"}],
    )
    assert (
        page["before"]["trace-pointer-l"]["attributes"]["transform"]
        != page["before"]["trace-pointer-hole"]["attributes"]["transform"]
    )
    assert "l = 0（5）" in page["before"]["trace-badge-l"]["text"]
    assert "坑位 = 0（5）" in page["before"]["trace-badge-hole"]["text"]
    assert page["before"]["trace-badge-q"]["attributes"]["data-active"] == "false"
    assert "q = —" in page["before"]["trace-badge-q"]["text"]
    assert page["after"]["panel-title"]["text"] == "右指针扫描"
    assert page["after"]["panel-text"]["text"] == "找到小于基准的值"
    assert page["after"]["step-label"]["text"] == "2 / 2"
    assert "r = 1（2）" in page["after"]["trace-badge-r"]["text"]
    assert page["after"]["trace-badge-q"]["attributes"]["data-active"] == "false"
    assert (
        page["after"]["trace-pointer-l"]["attributes"]["transform"]
        != page["after"]["trace-pointer-hole"]["attributes"]["transform"]
    )
    keyed = _run_runtime(
        html,
        capture=["step-label"],
        capture_after=["step-label"],
        interactions=[
            {"event": "keydown", "key": "ArrowRight", "targetId": "title"},
            {"id": "step-reset", "event": "click"},
        ],
    )
    assert keyed["after"]["step-label"]["text"] == "1 / 2"
    moved = _run_runtime(
        html,
        capture=["step-label"],
        capture_after=["step-label"],
        interactions=[{"event": "keydown", "key": "ArrowRight", "targetId": "title"}],
    )
    assert moved["before"]["step-label"]["text"] == "1 / 2"
    assert moved["after"]["step-label"]["text"] == "2 / 2"


def test_relation_renders_ticks_zero_axes_labels_units_and_resets_defaults() -> None:
    scene = {
        "kind": "relation",
        "variables": [
            {"id": "a", "label": "系数 a", "min": -2, "max": 2, "step": 0.5, "value": 1, "unit": "m"}
        ],
        "plot": {"xVariable": "t", "xLabel": "时间 t (s)", "yLabel": "位置 y (m)", "expression": "a * t^2"},
        "readouts": [{"id": "val", "label": "当前系数", "expression": "a", "unit": "m"}],
        "domain": {"xMin": -4, "xMax": 4, "yMin": -2, "yMax": 6},
    }
    html = render_generic_html(title="运动关系", summary="单变量曲线", scene=scene)
    explainer_document.validate_interactive_html(html)
    assert "时间 t (s)" in html
    assert "位置 y (m)" in html
    assert 'id="reset-vars"' in html
    assert 'aria-live="polite"' in html
    assert ":focus-visible" in html
    assert 'stroke="#94a3b8"' in html
    assert "范围 [-2 .. 2] m · 默认 1 m" in html
    assert 'id="var-value-a">1 m<' in html
    tag = re.search(r'<input[^>]*id="var-a"[^>]*>', html).group(0)
    assert 'min="-2"' in tag
    assert 'max="2"' in tag
    assert 'step="0.5"' in tag
    assert 'value="1"' in tag
    page = _run_runtime(
        html,
        capture=["var-value-a", "readout-val", "relation-curve"],
        capture_after=["var-value-a", "readout-val", "relation-curve"],
        interactions=[
            {"id": "var-a", "value": "2", "event": "input"},
            {"id": "reset-vars", "event": "click"},
        ],
    )
    assert page["before"]["var-value-a"]["text"] == "1 m"
    assert page["before"]["readout-val"]["text"] == "1 m"
    assert page["after"]["var-value-a"]["text"] == "1 m"
    assert page["after"]["readout-val"]["text"] == "1 m"
    assert (
        page["before"]["relation-curve"]["attributes"]["d"]
        == page["after"]["relation-curve"]["attributes"]["d"]
    )
    changed = _run_runtime(
        html,
        capture=["var-value-a", "readout-val"],
        capture_after=["var-value-a", "readout-val"],
        interactions=[{"id": "var-a", "value": "2", "event": "input"}],
    )
    assert changed["after"]["var-value-a"]["text"] == "2 m"
    assert changed["after"]["readout-val"]["text"] == "2 m"


def test_relation_phase_slider_aligns_bounds_and_never_drifts_to_minus_zero_point_zero_four() -> None:
    scene = {
        "kind": "relation",
        "variables": [
            {"id": "p", "label": "初相 φ", "min": -3.14, "max": 3.14, "step": 0.1, "value": 0}
        ],
        "plot": {"xVariable": "x", "expression": "sin(x + p)"},
        "readouts": [{"id": "phase", "label": "平移量 φ", "expression": "p"}],
        "domain": {"xMin": -6, "xMax": 6, "yMin": -2, "yMax": 2},
    }
    html = render_generic_html(title="正弦", summary="相位", scene=scene)
    explainer_document.validate_interactive_html(html)
    tag = re.search(r'<input[^>]*id="var-p"[^>]*>', html).group(0)
    assert 'min="-3.1"' in tag
    assert 'max="3.1"' in tag
    assert 'step="0.1"' in tag
    assert 'value="0"' in tag
    assert "范围 [-3.1 .. 3.1] · 默认 0" in html
    assert 'id="var-value-p">0<' in html
    assert "-0.04" not in html
    page = _run_runtime(
        html,
        capture=["var-value-p", "readout-phase"],
        capture_after=["var-value-p", "readout-phase"],
        interactions=[{"id": "var-p", "value": "0", "event": "input"}],
    )
    assert page["after"]["var-value-p"]["text"] == "0"
    assert page["after"]["readout-phase"]["text"] == "0"


def test_relation_curve_html_clips_out_of_range_without_flat_top_line() -> None:
    scene = {
        "kind": "relation",
        "variables": [
            {"id": "a", "label": "二次项", "min": 1, "max": 3, "step": 0.5, "value": 1}
        ],
        "plot": {"xVariable": "x", "expression": "a * x^2"},
        "readouts": [{"id": "v", "label": "值", "expression": "a"}],
        "domain": {"xMin": -8, "xMax": 8, "yMin": -8, "yMax": 8},
    }
    html = render_generic_html(title="抛物线", summary="越界裁剪", scene=scene)
    explainer_document.validate_interactive_html(html)
    match = re.search(r'id="relation-curve" d="([^"]+)"', html)
    assert match is not None
    coords = _path_coords(match.group(1))
    assert coords
    assert all(48.0 <= point[1] <= 312.0 for point in coords)
    top_edge = [point for point in coords if abs(point[1] - 48.0) < 0.05]
    assert len(top_edge) <= 2
    assert match.group(1).count("L ") < 60


def test_steps_fallback_shell_exposes_controls_keyboard_live_region_and_reset() -> None:
    from app.services.explainer_demo_script import EXECUTABLE_SCRIPT
    from app.services.explainer_demo_templates import (
        SNAPSHOT_TEMPLATE,
        render_steps_html,
    )

    html = render_steps_html(
        title="降级分步讲解",
        summary="按步阅读",
        steps=[
            {"label": "第 1 步", "text": "起点说明", "page": None},
            {"label": "第 2 步", "text": "第二步说明", "page": 2},
        ],
        snapshot_template=SNAPSHOT_TEMPLATE,
    )
    explainer_document.validate_interactive_html(html)
    assert 'id="step-prev"' in html
    assert 'id="step-next"' in html
    assert 'id="step-reset"' in html
    assert 'aria-live="polite"' in html
    assert ":focus-visible" in html
    page = _run_runtime(
        html,
        script=EXECUTABLE_SCRIPT,
        capture=["step-label", "panel-title", "panel-text", "step-prev", "step-next", "step-reset"],
        capture_after=["step-label", "panel-title", "panel-text", "step-prev", "step-next", "step-reset"],
        interactions=[{"id": "step-next", "event": "click"}],
    )
    assert page["before"]["step-label"]["text"] == "1 / 2"
    assert page["before"]["panel-title"]["text"] == "第 1 步"
    assert "disabled" in page["before"]["step-prev"]["attributes"]
    assert "disabled" in page["before"]["step-reset"]["attributes"]
    assert page["after"]["step-label"]["text"] == "2 / 2"
    assert page["after"]["panel-title"]["text"] == "第 2 步"
    assert page["after"]["panel-text"]["text"] == "第二步说明"
    assert "disabled" in page["after"]["step-next"]["attributes"]
    assert "disabled" not in page["after"]["step-prev"]["attributes"]
    assert "disabled" not in page["after"]["step-reset"]["attributes"]
    keyed = _run_runtime(
        html,
        script=EXECUTABLE_SCRIPT,
        capture=["step-label"],
        capture_after=["step-label"],
        interactions=[{"event": "keydown", "key": "ArrowRight", "targetId": "title"}],
    )
    assert keyed["after"]["step-label"]["text"] == "2 / 2"
    skipped = _run_runtime(
        html,
        script=EXECUTABLE_SCRIPT,
        capture=["step-label"],
        capture_after=["step-label"],
        interactions=[{"event": "keydown", "key": "ArrowRight", "targetId": "step"}],
    )
    assert skipped["after"]["step-label"]["text"] == "1 / 2"
    reset = _run_runtime(
        html,
        script=EXECUTABLE_SCRIPT,
        capture=["step-label", "step-prev", "step-reset"],
        capture_after=["step-label", "step-prev", "step-reset"],
        interactions=[
            {"id": "step-next", "event": "click"},
            {"id": "step-reset", "event": "click"},
        ],
    )
    assert reset["after"]["step-label"]["text"] == "1 / 2"
    assert "disabled" in reset["after"]["step-prev"]["attributes"]
    assert "disabled" in reset["after"]["step-reset"]["attributes"]


def _render_extended(raw: str) -> tuple[dict, str]:
    payload = parse_generic_response(raw)
    html = render_generic_html(
        title=payload["title"],
        summary=payload["summaryMarkdown"],
        scene=payload["scene"],
    )
    explainer_document.validate_interactive_html(html)
    return payload, html


def test_extended_samples_render_and_validate() -> None:
    rendered = [_render_extended(raw)[1] for raw in EXTENDED_MODEL_RESPONSES]
    relation_html, vector_html, process_html, trace_html = rendered
    assert 'id="relation-curve-supply"' in relation_html
    assert 'id="relation-legend"' in relation_html
    assert "均衡点" in relation_html
    assert 'id="relation-keypoint-value-eq">x = 4, y = 6<' in relation_html
    assert 'aria-label="平面向量与二维坐标"' in vector_html
    assert 'id="vector-arrow-line"' in vector_html
    assert 'id="vector-comp-x"' in vector_html
    assert 'id="vector-comp-y"' in vector_html
    assert 'id="vector-magnitude">5<' in vector_html
    assert 'id="vector-angle">53.13°<' in vector_html
    assert 'id="mode-controls"' in process_html
    assert 'id="mode-0"' in process_html
    assert 'aria-pressed="true"' in process_html
    assert 'id="mode-0-msg-1"' in process_html
    assert 'id="mode-1-msg-1"' in process_html
    assert 'id="trace-value-0"' in trace_html
    assert len(set(rendered)) == 4


def test_relation_legend_wraps_inside_the_viewbox_for_four_curves() -> None:
    payload = parse_generic_response(SUPPLY_DEMAND_MODEL_RESPONSE)
    scene = copy.deepcopy(payload["scene"])
    scene.pop("keypoints", None)
    scene["plot"]["label"] = "主曲线" + "甲" * 13
    scene["series"] = [
        {"id": "s1", "label": "系列一" + "乙" * 13, "expression": "c + p"},
        {"id": "s2", "label": "系列二" + "丙" * 13, "expression": "a - p"},
        {"id": "s3", "label": "系列三" + "丁" * 13, "expression": "p"},
    ]
    html = render_generic_html(
        title=payload["title"],
        summary=payload["summaryMarkdown"],
        scene=scene,
    )
    explainer_document.validate_interactive_html(html)
    start = html.index('<g id="relation-legend">')
    end = html.index("</g>", start) + len("</g>")
    legend = html[start:end]
    line_ys = {
        float(match.group(2))
        for match in re.finditer(
            r'<line x1="([0-9.]+)" y1="([0-9.]+)" x2="([0-9.]+)" y2="([0-9.]+)"',
            legend,
        )
    }
    assert len(line_ys) >= 2
    xs = [float(value) for value in re.findall(r'x[12]?="([0-9.]+)"', legend)]
    assert xs
    assert max(xs) <= 720.0 - 48.0


def test_relation_multi_curve_runtime_recomputes_series_and_keypoint() -> None:
    _payload, html = _render_extended(SUPPLY_DEMAND_MODEL_RESPONSE)
    page = _run_runtime(
        html,
        capture=[
            "relation-curve",
            "relation-curve-supply",
            "relation-keypoint-value-eq",
            "relation-keypoint-eq-0",
            "relation-keypoint-dot-eq-0",
            "readout-demand0",
        ],
        capture_after=[
            "relation-curve",
            "relation-curve-supply",
            "relation-keypoint-value-eq",
            "relation-keypoint-eq-0",
            "relation-keypoint-dot-eq-0",
            "readout-demand0",
        ],
        interactions=[{"id": "var-a", "value": "12", "event": "input"}],
    )
    assert page["before"]["relation-keypoint-value-eq"]["text"] == "x = 4, y = 6"
    assert page["before"]["relation-keypoint-eq-0"]["attributes"]["visibility"] == "visible"
    assert page["before"]["readout-demand0"]["text"] == "10"
    assert page["after"]["relation-keypoint-value-eq"]["text"] == "x = 5, y = 7"
    assert page["after"]["readout-demand0"]["text"] == "12"
    assert (
        page["before"]["relation-curve"]["attributes"]["d"]
        != page["after"]["relation-curve"]["attributes"]["d"]
    )
    assert (
        page["before"]["relation-keypoint-dot-eq-0"]["attributes"]["points"]
        != page["after"]["relation-keypoint-dot-eq-0"]["attributes"]["points"]
    )
    assert "zhifan:explainer:snapshot" in _message_types(page)
    shifted = _run_runtime(
        html,
        capture=[
            "relation-curve",
            "relation-curve-supply",
            "relation-keypoint-value-eq",
        ],
        capture_after=[
            "relation-curve",
            "relation-curve-supply",
            "relation-keypoint-value-eq",
        ],
        interactions=[{"id": "var-c", "value": "4", "event": "input"}],
    )
    assert shifted["after"]["relation-keypoint-value-eq"]["text"] == "x = 3, y = 7"
    assert (
        shifted["before"]["relation-curve-supply"]["attributes"]["d"]
        != shifted["after"]["relation-curve-supply"]["attributes"]["d"]
    )
    assert (
        shifted["before"]["relation-curve"]["attributes"]["d"]
        == shifted["after"]["relation-curve"]["attributes"]["d"]
    )


def test_relation_keypoint_without_intersection_is_honest() -> None:
    scene = {
        "kind": "relation",
        "variables": [
            {"id": "a", "label": "需求强度", "min": 6, "max": 14, "step": 0.5, "value": 10}
        ],
        "plot": {
            "xVariable": "p",
            "expression": "a - p",
            "id": "main",
            "label": "需求",
        },
        "series": [{"id": "supply", "label": "供给", "expression": "2 + p"}],
        "keypoints": [{"id": "eq", "label": "均衡点", "curves": ["main", "supply"]}],
        "domain": {"xMin": 0, "xMax": 20, "yMin": 0, "yMax": 5},
    }
    html = render_generic_html(title="无交点", summary="交点在图外", scene=scene)
    explainer_document.validate_interactive_html(html)
    assert 'id="relation-keypoint-value-eq">无交点<' in html
    assert 'id="relation-keypoint-eq-0" visibility="hidden"' in html


def test_vector_runtime_recomputes_arrow_magnitude_and_angle() -> None:
    _payload, html = _render_extended(VECTOR_MODEL_RESPONSE)
    page = _run_runtime(
        html,
        capture=[
            "vector-magnitude",
            "vector-angle",
            "vector-arrow-line",
            "vector-arrow-head",
            "vector-comp-x",
            "vector-comp-y",
            "var-value-vx",
        ],
        capture_after=[
            "vector-magnitude",
            "vector-angle",
            "vector-arrow-line",
            "vector-arrow-head",
            "vector-comp-x",
            "vector-comp-y",
            "var-value-vx",
        ],
        interactions=[{"id": "var-vx", "value": "0", "event": "input"}],
    )
    assert page["before"]["vector-magnitude"]["text"] == "5"
    assert page["before"]["vector-angle"]["text"] == "53.13°"
    assert page["before"]["var-value-vx"]["text"] == "3"
    assert page["after"]["vector-magnitude"]["text"] == "4"
    assert page["after"]["vector-angle"]["text"] == "90°"
    assert page["after"]["var-value-vx"]["text"] == "0"
    assert (
        page["before"]["vector-arrow-line"]["attributes"]["x2"]
        != page["after"]["vector-arrow-line"]["attributes"]["x2"]
    )
    assert (
        page["before"]["vector-arrow-head"]["attributes"]["points"]
        != page["after"]["vector-arrow-head"]["attributes"]["points"]
    )
    assert page["before"]["vector-comp-x"]["attributes"]["x2"] != page["after"]["vector-comp-x"]["attributes"]["x2"]
    assert "zhifan:explainer:snapshot" in _message_types(page)
    reset = _run_runtime(
        html,
        capture=["vector-magnitude", "vector-angle", "var-value-vx"],
        capture_after=["vector-magnitude", "vector-angle", "var-value-vx"],
        interactions=[
            {"id": "var-vx", "value": "0", "event": "input"},
            {"id": "reset-vars", "event": "click"},
        ],
    )
    assert reset["after"]["vector-magnitude"]["text"] == "5"
    assert reset["after"]["vector-angle"]["text"] == "53.13°"
    assert reset["after"]["var-value-vx"]["text"] == "3"


def test_vector_radian_unit_renders_rad_suffix() -> None:
    scene = json.loads(VECTOR_MODEL_RESPONSE)["scene"]
    scene["vector"]["angleUnit"] = "rad"
    html = render_generic_html(title="弧度向量", summary="弧度", scene=scene)
    explainer_document.validate_interactive_html(html)
    assert 'id="vector-angle">0.93 rad<' in html


def test_process_modes_runtime_switches_preset_and_resets_steps() -> None:
    _payload, html = _render_extended(PROCESS_MODES_MODEL_RESPONSE)
    assert 'id="mode-0" aria-pressed="true"' in html
    assert 'id="mode-1" aria-pressed="false"' in html
    page = _run_runtime(
        html,
        capture=[
            "panel-title",
            "step-label",
            "mode-0",
            "mode-1",
            "mode-2",
            "mode-0-msg-1",
            "mode-1-msg-1",
            "state-left",
            "state-out",
        ],
        capture_after=[
            "panel-title",
            "step-label",
            "mode-0",
            "mode-1",
            "mode-2",
            "mode-0-msg-1",
            "mode-1-msg-1",
            "state-left",
            "state-out",
        ],
        interactions=[
            {"id": "mode-1", "event": "click"},
            {"id": "step-next", "event": "click"},
        ],
    )
    assert page["before"]["panel-title"]["text"] == "INNER JOIN · 起点"
    assert page["before"]["step-label"]["text"] == "0 / 2"
    assert page["before"]["mode-0"]["attributes"]["aria-pressed"] == "true"
    assert page["after"]["mode-0"]["attributes"]["aria-pressed"] == "false"
    assert page["after"]["mode-1"]["attributes"]["aria-pressed"] == "true"
    assert page["after"]["mode-2"]["attributes"]["aria-pressed"] == "false"
    assert page["after"]["panel-title"]["text"] == "LEFT JOIN · 按 user_id 匹配"
    assert page["after"]["step-label"]["text"] == "1 / 2"
    assert page["after"]["mode-1-msg-1"]["attributes"]["visibility"] == "visible"
    assert page["after"]["mode-0-msg-1"]["attributes"]["visibility"] == "hidden"
    assert page["after"]["state-left"]["text"] == "保留 3 行"
    assert page["after"]["state-out"]["text"] == "—"
    reset = _run_runtime(
        html,
        capture=["panel-title", "step-label", "mode-0", "mode-2"],
        capture_after=["panel-title", "step-label", "mode-0", "mode-2"],
        interactions=[
            {"id": "step", "value": "2", "event": "input"},
            {"id": "mode-2", "event": "click"},
        ],
    )
    assert reset["after"]["panel-title"]["text"] == "RIGHT JOIN · 起点"
    assert reset["after"]["step-label"]["text"] == "0 / 2"
    assert reset["after"]["mode-2"]["attributes"]["aria-pressed"] == "true"
    assert reset["after"]["mode-0"]["attributes"]["aria-pressed"] == "false"


def test_trace_runtime_updates_array_values_for_swap_and_array_steps() -> None:
    _payload, html = _render_extended(TRACE_ARRAY_MODEL_RESPONSE)
    initial = _run_runtime(
        html,
        capture=["trace-value-0", "trace-value-1", "trace-value-2", "trace-value-3"],
        capture_after=["trace-value-0"],
        interactions=[],
    )
    assert [initial["before"][f"trace-value-{index}"]["text"] for index in range(4)] == [
        "4",
        "2",
        "7",
        "1",
    ]
    swapped = _run_runtime(
        html,
        capture=["trace-value-0", "trace-value-1", "trace-value-2", "trace-value-3", "trace-badge-j", "panel-title"],
        capture_after=["trace-value-0", "trace-value-1", "trace-value-2", "trace-value-3", "trace-badge-j", "panel-title"],
        interactions=[{"id": "step", "value": "2", "event": "input"}],
    )
    assert [swapped["after"][f"trace-value-{index}"]["text"] for index in range(4)] == [
        "1",
        "2",
        "7",
        "4",
    ]
    assert swapped["after"]["trace-badge-j"]["text"] == "j = 3（4）"
    assert swapped["after"]["panel-title"]["text"] == "右指针找到 1"
    final = _run_runtime(
        html,
        capture=["trace-value-1", "trace-value-2", "trace-value-3", "trace-cell-2"],
        capture_after=["trace-value-1", "trace-value-2", "trace-value-3", "trace-cell-2"],
        interactions=[{"id": "step", "value": "4", "event": "input"}],
    )
    assert [final["after"][f"trace-value-{index}"]["text"] for index in (1, 2, 3)] == [
        "2",
        "4",
        "7",
    ]
    assert final["after"]["trace-cell-2"]["attributes"]["fill"] == "#1d4ed8"
