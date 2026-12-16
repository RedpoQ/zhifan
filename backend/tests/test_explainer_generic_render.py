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
from tests.explainer_generic_samples import MODEL_RESPONSES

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
    assert 'aria-label="协议报文与状态演进"' in process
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
    assert "&lt;/script&gt;&lt;img src=x&gt;" in html
    assert "a &lt; b &amp; c &gt; d" in html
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


def _runtime_payload(html: str) -> dict:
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
        "script": GENERIC_EXECUTABLE_SCRIPT,
    }


_RUNTIME_HARNESS = """
const fs = require("fs");
const vm = require("vm");
const payload = JSON.parse(fs.readFileSync(0, "utf8"));
const elements = {};
function makeElement(id) {
  return {
    id: id,
    textContent: "",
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
const window = {
  parent: {
    postMessage(message, origin) { messages.push({ message, origin }); }
  },
  addEventListener() {}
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
) -> dict:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required to execute the frozen generic runtime")
    payload = _runtime_payload(html)
    payload["capture"] = capture
    payload["captureAfter"] = capture_after
    payload["interactions"] = interactions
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
