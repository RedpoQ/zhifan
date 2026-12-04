"""Frozen trusted templates for the interactive explainer demo (#435).

This module owns **every byte** of the explainer iframe: the HTML shells, the
one style block, the one executable script and the SVG geometry of the
``mechanism`` diagram. The model never writes markup here — it returns
declarative JSON (``title``/``summaryMarkdown``/``steps``/``demo``) and a
template turns that JSON into HTML/CSS/JS. ``interactive_explainer_service``
keeps the contract, the parse, the cache and the second-gate validator; the
templates live in their own module because that service is already registered
against the file-size gate (G11) and must not grow further.

Two demo shapes, one renderer set:

* ``steps`` — the paging panel: a native range plus a text panel per step. This
  is the shape for pure definitions and two-definition comparisons, and it is
  what every explainer stored before this change looks like.
* ``mechanism`` — a message/state diagram: 2..4 participants become vertical
  lifelines, each message becomes an arrow with a label, the slider runs
  ``0..N`` and reveals messages one at a time while the per-participant state
  follows ``states[].after``; ``verdicts`` render as the current judgement. The
  user who drags the slider sees the *mechanism* move, not a page turn.

Why the slider differs: a steps demo has no position 0 (there is no step), a
mechanism demo needs one (before the first message nobody is in a protocol
state). Both keep the two existing interactions: the keyboard-usable native
range, and "记录当前步骤到笔记" which posts the same two whitelisted
``window.parent`` messages built from ``snapshotTemplate``.

Safety model (unchanged, and this is the point of the module):

* exactly **one** executable ``<script>`` and **one** ``<style>`` block, both
  frozen constants; the validator in the service full-matches them, so a
  changed freeze is a visible diff, not a silent widening;
* model text only ever reaches the document through (a) an escaped SVG text
  node and (b) the ``application/json`` data node, whose literal escapes
  ``<``/``>``/``&`` so it cannot close its own element;
* no external resource of any kind; the CSP meta stays
  ``default-src 'none'``.

Because both shapes share one script and one style block, a desktop build needs
exactly one ``script-src`` and one ``style-src`` hash
(``frontend/src-tauri/tauri.conf.json``). Changing either freeze means
recomputing that pair in ``tauri.conf.json`` and in
``frontend/src/test/tauri-csp.test.ts``, otherwise the packaged app's own CSP
blocks the iframe.
"""
from __future__ import annotations

import hashlib
import html
import json
from typing import Any, Mapping

#: The head theme variables injected into every generated explainer.
THEME_VARIABLES = (
    "--v2-bg:#f6f4ef;--v2-paper:#ffffff;--v2-ink:#18181b;--v2-muted:#71717a;"
    "--v2-accent:#1d4ed8;--v2-accent-soft:#eff6ff;--v2-border:#e4e2dd"
)

#: The markdown a note gets from the "记录当前步骤到笔记" button. Filled by the
#: frozen script, so the same template serves both demo shapes.
SNAPSHOT_TEMPLATE = "## {title}\n\n- 步骤 {step}/{total}：{label}\n- {text}"


def _js_literal(value: Any) -> str:
    """JSON literal safe to embed inside a ``<script>`` element (data or code)."""
    return (
        json.dumps(value, ensure_ascii=False)
        .replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
    )


def _text(value: Any) -> str:
    """Model text as an HTML text node or attribute value — always escaped."""
    return html.escape(str(value), quote=True)


#: The executable script is frozen: no data is ever interpolated into it. It
#: reads the declarative data from the ``explainer-data`` JSON node and draws
#: whichever shape that node declares (a pre-#435 node has no ``shape`` and is
#: therefore the steps panel, which keeps old cache rows working).
EXECUTABLE_SCRIPT = """(function () {
  "use strict";
  var node = document.getElementById("explainer-data");
  if (!node) { return; }
  var data = JSON.parse(node.textContent);
  var mechanism = data.shape === "mechanism";
  var slider = document.getElementById("step");
  var stepLabel = document.getElementById("step-label");

  function fill(template, values) {
    return template.replace(/\\{(\\w+)\\}/g, function (match, key) {
      return Object.prototype.hasOwnProperty.call(values, key) ? String(values[key]) : "";
    });
  }

  function reportHeight() {
    window.parent.postMessage(
      { type: "zhifan:explainer-height", height: document.body.scrollHeight },
      "*"
    );
  }

  function emitSnapshot(values) {
    var markdown = fill(data.snapshotTemplate, values);
    var snapshot = {
      step: values.step,
      total: values.total,
      label: values.label,
      text: values.text,
      page: values.page,
      markdown: markdown
    };
    window.parent.postMessage(
      { type: "zhifan:explainer-snapshot", snapshot: snapshot },
      "*"
    );
    window.parent.postMessage(
      { type: "zhifan:explainer:snapshot", summary: markdown, snapshot: snapshot },
      "*"
    );
  }

  var currentSnapshot = function () { return null; };

  document.getElementById("title").textContent = data.title;
  document.getElementById("summary").textContent = data.summary;

  if (mechanism) {
    var demo = data.demo;
    var participants = demo.participants;
    var messages = demo.messages;
    var verdicts = demo.verdicts || [];
    var verdictNode = document.getElementById("verdict");
    var stateNodes = {};
    var index;

    for (index = 0; index < participants.length; index += 1) {
      stateNodes[participants[index].id] = document.getElementById(
        "state-" + participants[index].id
      );
    }

    function stateValuesAt(step) {
      var values = {};
      var entry;
      var id;
      for (index = 0; index < demo.states.length; index += 1) {
        entry = demo.states[index];
        if (entry.after > step) { continue; }
        for (id in entry.values) {
          if (Object.prototype.hasOwnProperty.call(entry.values, id)) {
            values[id] = entry.values[id];
          }
        }
      }
      return values;
    }

    function verdictAt(step) {
      var found = { text: "", tone: "" };
      var entry;
      for (index = 0; index < verdicts.length; index += 1) {
        entry = verdicts[index];
        if (entry.after <= step) {
          found.text = entry.text;
          found.tone = entry.tone;
        }
      }
      return found;
    }

    function summarize(values) {
      var parts = [];
      var participant;
      for (index = 0; index < participants.length; index += 1) {
        participant = participants[index];
        parts.push(participant.name + "=" + (values[participant.id] || "—"));
      }
      return parts.join("｜");
    }

    var renderMechanism = function () {
      var step = Number(slider.value);
      var values = stateValuesAt(step);
      var verdict = verdictAt(step);
      var group;
      var participant;
      var stateNode;
      for (index = 1; index <= messages.length; index += 1) {
        group = document.getElementById("msg-" + index);
        if (!group) { continue; }
        group.setAttribute("visibility", index <= step ? "visible" : "hidden");
      }
      for (index = 0; index < participants.length; index += 1) {
        participant = participants[index];
        stateNode = stateNodes[participant.id];
        if (stateNode) { stateNode.textContent = values[participant.id] || "—"; }
      }
      verdictNode.textContent = verdict.text;
      if (verdict.tone) {
        verdictNode.setAttribute("data-tone", verdict.tone);
      } else {
        verdictNode.removeAttribute("data-tone");
      }
      stepLabel.textContent = step + " / " + messages.length;
    };

    currentSnapshot = function () {
      var step = Number(slider.value);
      var values = stateValuesAt(step);
      var verdict = verdictAt(step);
      var label = step === 0 ? "起点" : messages[step - 1].label;
      var text = summarize(values);
      if (step === 0 && verdict.text) { text = verdict.text + "。" + text; }
      return {
        title: data.title,
        step: step,
        total: messages.length,
        label: label,
        text: text,
        page: null
      };
    };

    slider.addEventListener("input", renderMechanism);
    renderMechanism();
  } else {
    var panelTitle = document.getElementById("panel-title");
    var panelText = document.getElementById("panel-text");
    var panelPage = document.getElementById("panel-page");

    var renderSteps = function () {
      var index = Number(slider.value) - 1;
      var step = data.steps[index];
      stepLabel.textContent = (index + 1) + " / " + data.steps.length;
      panelTitle.textContent = step.label;
      panelText.textContent = step.text;
      panelPage.textContent = step.page === null ? "" : "原文 p." + step.page;
    };

    currentSnapshot = function () {
      var index = Number(slider.value) - 1;
      var step = data.steps[index];
      return {
        title: data.title,
        step: index + 1,
        total: data.steps.length,
        label: step.label,
        text: step.text,
        page: step.page
      };
    };

    slider.addEventListener("input", renderSteps);
    renderSteps();
  }

  document.getElementById("snapshot").addEventListener("click", function () {
    var values = currentSnapshot();
    if (values) { emitSnapshot(values); }
  });

  window.addEventListener("load", reportHeight);
  window.addEventListener("resize", reportHeight);
  reportHeight();
})();
"""

#: The exact bytes a CSP ``script-src`` hash must allow for a generated iframe.
EXECUTABLE_SCRIPT_SHA256 = hashlib.sha256(EXECUTABLE_SCRIPT.encode("utf-8")).hexdigest()


#: The style block is a frozen constant too: only the theme variables are
#: substituted, and validation full-matches the rendered bytes. Any other CSS
#: (including an external ``@import``/``url()`` or a conditional rule) is refused
#: before persistence. Both demo shapes share it, so the desktop build needs one
#: ``style-src`` hash.
_STYLE_TEMPLATE = """:root{__THEME__}
*{box-sizing:border-box}
html,body{margin:0;padding:0}
body{background:var(--v2-bg);color:var(--v2-ink);font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;line-height:1.6;padding:20px 24px}
.explainer{max-width:760px;margin:0 auto;background:var(--v2-paper);border:1px solid var(--v2-border);border-radius:12px;padding:24px}
h1{font-size:20px;margin:0 0 8px}
.summary{color:var(--v2-muted);margin:0 0 20px}
.controls{display:flex;align-items:center;gap:12px;margin:16px 0}
input[type=range]{flex:1;accent-color:var(--v2-accent)}
.step-label{min-width:56px;text-align:right;color:var(--v2-muted);font-variant-numeric:tabular-nums}
.panel{border:1px solid var(--v2-border);border-radius:8px;background:var(--v2-accent-soft);padding:14px 16px;margin-bottom:16px}
.panel h2{font-size:15px;margin:0 0 6px;color:var(--v2-accent)}
.panel p{margin:0}
.panel .page{display:block;margin-top:8px;color:var(--v2-muted);font-size:13px}
.panel ul.states{list-style:none;margin:0;padding:0;font-size:13px;color:var(--v2-ink)}
.panel ul.states li{display:flex;justify-content:space-between;gap:12px;padding:2px 0}
.panel ul.states span{font-variant-numeric:tabular-nums;color:var(--v2-muted)}
.panel h2[data-tone=warn]{color:#b45309}
.panel h2[data-tone=ok]{color:#15803d}
.flow{display:block;width:100%;margin-bottom:16px}
.flow text{font-family:inherit}
button{border:1px solid var(--v2-border);background:var(--v2-paper);color:var(--v2-ink);border-radius:8px;padding:8px 14px;cursor:pointer}
button:hover{border-color:var(--v2-accent);color:var(--v2-accent)}
"""


#: Minimal defence-in-depth policy: no network of any kind, inline style/script
#: only (the frozen template needs them). This is belt-and-suspenders in front of
#: the positive allowlist — the generator never emits anything else.
CONTENT_SECURITY_POLICY = (
    "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
    "img-src 'none'; connect-src 'none'; frame-src 'none'; base-uri 'none'; "
    "form-action 'none'"
)


def trusted_style() -> str:
    return _STYLE_TEMPLATE.replace("__THEME__", THEME_VARIABLES)


#: The exact style bytes a CSP ``style-src`` hash must allow for the iframe.
TRUSTED_STYLE_SHA256 = hashlib.sha256(trusted_style().encode("utf-8")).hexdigest()


#: The paging shell. Byte-stable since #391: every explainer stored before #435
#: renders through it, and an old data node (no ``shape``) still drives it.
STEPS_SHELL = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="__CSP__">
<style>__STYLE__</style>
</head>
<body>
<div class="explainer">
<h1 id="title"></h1>
<p class="summary" id="summary"></p>
<div class="controls">
<input type="range" id="step" min="1" max="__MAX__" step="1" value="1" aria-label="步骤">
<span class="step-label" id="step-label">1 / __MAX__</span>
</div>
<div class="panel">
<h2 id="panel-title"></h2>
<p id="panel-text"></p>
<span class="page" id="panel-page"></span>
</div>
<button type="button" id="snapshot">记录当前步骤到笔记</button>
</div>
<script type="application/json" id="explainer-data">__DATA__</script>
<script>__EXECUTABLE_SCRIPT__</script>
</body>
</html>
"""


#: The mechanism shell. ``__SVG__`` and ``__STATES__`` are built from validated
#: JSON by this module; nothing else varies except the count and the data node.
MECHANISM_SHELL = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="__CSP__">
<style>__STYLE__</style>
</head>
<body>
<div class="explainer">
<h1 id="title"></h1>
<p class="summary" id="summary"></p>
<div class="controls">
<input type="range" id="step" min="0" max="__MAX__" step="1" value="0" aria-label="报文进度">
<span class="step-label" id="step-label">0 / __MAX__</span>
</div>
<svg class="flow" viewBox="0 0 __WIDTH__ __HEIGHT__" width="100%" height="__HEIGHT__" role="img" aria-label="报文时序与状态迁移">
__SVG__
</svg>
<div class="panel">
<h2 id="verdict"></h2>
<ul class="states">
__STATES__
</ul>
</div>
<button type="button" id="snapshot">记录当前步骤到笔记</button>
</div>
<script type="application/json" id="explainer-data">__DATA__</script>
<script>__EXECUTABLE_SCRIPT__</script>
</body>
</html>
"""


def render_steps_html(
    *, title: str, summary: str, steps: list[dict[str, Any]], snapshot_template: str
) -> str:
    """Render the trusted paging HTML from declarative data only."""
    data = {
        "shape": "steps",
        "title": title,
        "summary": summary,
        "snapshotTemplate": snapshot_template,
        "steps": steps,
    }
    count = len(steps) if steps else 1
    return (
        STEPS_SHELL
        .replace("__CSP__", CONTENT_SECURITY_POLICY)
        .replace("__STYLE__", trusted_style())
        .replace("__MAX__", str(count))
        .replace("__EXECUTABLE_SCRIPT__", EXECUTABLE_SCRIPT)
        .replace("__DATA__", _js_literal(data))
    )


# SVG geometry. All numbers are computed here, so the diagram is a pure
# function of the validated JSON: two adjacent runs of the same demo produce the
# same bytes, and the message count in the markup equals ``len(messages)``.
# The colour literals mirror THEME_VARIABLES above; SVG presentation attributes
# cannot read the CSS custom properties, so the same palette is spelled twice.
_SVG_WIDTH = 720
_SVG_MARGIN = 84
_MSG_ROW = 58
_HEADER_TOP = 6
_HEADER_HEIGHT = 34
_LIFELINE_TOP = 74
_INK = "#18181b"
_MUTED = "#71717a"
_ACCENT = "#1d4ed8"
_SOFT = "#eff6ff"
_BORDER = "#e4e2dd"


def _lane_x(index: int, count: int) -> int:
    if count <= 1:  # pragma: no cover - the contract requires 2..4 participants
        return _SVG_WIDTH // 2
    span = _SVG_WIDTH - 2 * _SVG_MARGIN
    return _SVG_MARGIN + round(span * index / (count - 1))


def _arrow(from_x: int, to_x: int, y: int) -> str:
    """A horizontal arrow between two lifelines, arrowhead at the target."""
    if from_x == to_x:
        # A participant talking to itself (a timer, a retry): a small loop.
        return (
            f'<path d="M {from_x} {y - 10} C {from_x + 58} {y - 10} '
            f'{from_x + 58} {y - 34} {from_x + 4} {y - 34}" '
            f'fill="none" stroke="{_ACCENT}" stroke-width="1.5"></path>'
            f'<polygon points="{from_x + 2},{y - 34} {from_x + 16},{y - 40} '
            f'{from_x + 16},{y - 28}" fill="{_ACCENT}"></polygon>'
        )
    direction = 1 if to_x > from_x else -1
    tip = to_x
    tail = from_x
    body_end = tip - direction * 10
    return (
        f'<line x1="{tail}" y1="{y}" x2="{body_end}" y2="{y}" '
        f'stroke="{_ACCENT}" stroke-width="1.5"></line>'
        f'<polygon points="{tip},{y} {body_end},{y - 5} {body_end},{y + 5}" '
        f'fill="{_ACCENT}"></polygon>'
    )


def _mechanism_svg(demo: Mapping[str, Any]) -> tuple[str, int]:
    """The diagram markup and its height, from validated participant/message JSON."""
    participants = demo["participants"]
    messages = demo["messages"]
    lanes = [_lane_x(index, len(participants)) for index in range(len(participants))]
    by_id = {participant["id"]: index for index, participant in enumerate(participants)}
    height = _LIFELINE_TOP + _MSG_ROW * len(messages) + 18

    parts: list[str] = []
    for index, participant in enumerate(participants):
        x = lanes[index]
        parts.append(
            f'<rect x="{x - 62}" y="{_HEADER_TOP}" width="124" '
            f'height="{_HEADER_HEIGHT}" rx="8" fill="{_SOFT}" '
            f'stroke="{_BORDER}"></rect>'
            f'<text x="{x}" y="{_HEADER_TOP + 15}" font-size="13" '
            f'font-weight="600" fill="{_INK}" text-anchor="middle">'
            f'{_text(participant["name"])}</text>'
        )
        sub = participant.get("sub")
        if sub:
            parts.append(
                f'<text x="{x}" y="{_HEADER_TOP + 29}" font-size="11" '
                f'fill="{_MUTED}" text-anchor="middle">{_text(sub)}</text>'
            )
        parts.append(
            f'<line x1="{x}" y1="{_LIFELINE_TOP}" x2="{x}" y2="{height}" '
            f'stroke="{_BORDER}" stroke-width="1" stroke-dasharray="4 4"></line>'
        )

    for index, message in enumerate(messages, start=1):
        y = _LIFELINE_TOP + _MSG_ROW * (index - 1) + _MSG_ROW // 2
        from_x = lanes[by_id[message["from"]]]
        to_x = lanes[by_id[message["to"]]]
        parts.append(f'<g id="msg-{index}" data-after="{index}" visibility="hidden">')
        parts.append(_arrow(from_x, to_x, y))
        if from_x == to_x:
            label_x = from_x + 68
            anchor = "start"
        else:
            label_x = (from_x + to_x) // 2
            anchor = "middle"
        parts.append(
            f'<text x="{label_x}" y="{y - 10}" font-size="13" fill="{_INK}" '
            f'text-anchor="{anchor}">{_text(message["label"])}</text>'
        )
        note = message.get("note")
        if note:
            parts.append(
                f'<text x="{label_x}" y="{y + 18}" font-size="11" '
                f'fill="{_MUTED}" text-anchor="{anchor}">{_text(note)}</text>'
            )
        parts.append("</g>")

    return "\n".join(parts), height


def _mechanism_states(demo: Mapping[str, Any]) -> str:
    """One state row per participant; the frozen script fills the value."""
    return "\n".join(
        f'<li><strong>{_text(participant["name"])}</strong>'
        f'<span id="state-{_text(participant["id"])}">—</span></li>'
        for participant in demo["participants"]
    )


def render_mechanism_html(
    *, title: str, summary: str, demo: Mapping[str, Any], snapshot_template: str
) -> str:
    """Render the trusted message/state diagram from validated JSON only.

    ``demo`` must already be the service's validated mechanism shape; the caller
    validates the rendered HTML again before persistence (the second gate).
    """
    svg, height = _mechanism_svg(demo)
    data = {
        "shape": "mechanism",
        "title": title,
        "summary": summary,
        "snapshotTemplate": snapshot_template,
        "demo": demo,
    }
    return (
        MECHANISM_SHELL
        .replace("__CSP__", CONTENT_SECURITY_POLICY)
        .replace("__STYLE__", trusted_style())
        .replace("__WIDTH__", str(_SVG_WIDTH))
        .replace("__HEIGHT__", str(height))
        .replace("__MAX__", str(len(demo["messages"])))
        .replace("__SVG__", svg)
        .replace("__STATES__", _mechanism_states(demo))
        .replace("__EXECUTABLE_SCRIPT__", EXECUTABLE_SCRIPT)
        .replace("__DATA__", _js_literal(data))
    )
