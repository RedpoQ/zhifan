"""The one executable script the trusted explainer iframe runs (#435, #456).

This module owns **every byte** of the iframe's JavaScript. It is a frozen
constant: the service full-matches it against the generated document, so a
changed script is a visible diff rather than a silent widening of what a model
answer can make the page do. Model text never reaches it — the script reads the
declarative ``explainer-data`` JSON node and draws whichever demo shape that node
declares:

* no ``shape`` (any row stored before #435) or ``steps`` — the paging panel;
* ``mechanism`` — reveal messages one at a time, per-participant state follows;
* ``param`` — one slider per coefficient; the curve, the vertex, the axis of
  symmetry, the discriminant and the roots are recomputed in the same frame.

``paramReadings`` and ``fmtNumber`` are the browser twins of
``explainer_param_demo.quadratic_readings`` / ``format_number``. They are marked
with the ``param math`` sentinels because
``tests/test_interactive_explainer.py`` extracts them verbatim and runs them
under Node against the Python implementation: two implementations of one formula
are allowed only while a test holds them equal.

Why it moved out of ``explainer_demo_templates``: that module hit the G11
file-size cap when the param branch landed. The split follows the invariant
rather than the cap — one module owns the executable bytes, the other owns the
shells and the style block — and the bytes themselves are unchanged by the move.
A desktop build still needs exactly one ``script-src`` and one ``style-src``
hash (``frontend/src-tauri/tauri.conf.json``).
"""
from __future__ import annotations

import hashlib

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
  var param = data.shape === "param";
  var slider = document.getElementById("step");
  var stepLabel = document.getElementById("step-label");

  function fill(template, values) {
    return template.replace(/\\{(\\w+)\\}/g, function (match, key) {
      return Object.prototype.hasOwnProperty.call(values, key) ? String(values[key]) : "";
    });
  }

  // --- param math: the twin of explainer_param_demo.quadratic_readings. ---
  // Pure, DOM-free, and extracted verbatim by the parity test, so the numbers
  // drawn on the first drag and the numbers drawn in the initial HTML cannot
  // disagree. Shape: y = a(x-h)^2 + k, i.e. b = -2ah, c = ah^2 + k, D = b^2 - 4ac.
  function fmtNumber(value) {
    var text = (Math.round(value * 100) / 100).toFixed(2);
    text = text.replace(/0+$/, "").replace(/\\.$/, "");
    return text === "" || text === "-0" ? "0" : text;
  }

  function paramReadings(values) {
    var a = Number(values.a);
    var h = Number(values.h);
    var k = Number(values.k);
    var b = -2 * a * h;
    var c = a * h * h + k;
    var readings = {
      a: a, h: h, k: k, b: b, c: c,
      isQuadratic: Math.abs(a) > 0.000000001,
      vertex: [h, k],
      axis: h,
      discriminant: b * b - 4 * a * c,
      roots: [],
      yIntercept: [0, c]
    };
    if (readings.isQuadratic && readings.discriminant >= 0) {
      var root = Math.sqrt(readings.discriminant);
      readings.roots = [(-b - root) / (2 * a), (-b + root) / (2 * a)];
      readings.roots.sort(function (first, second) { return first - second; });
      if (Math.abs(readings.roots[0] - readings.roots[1]) <= 0.000000001) {
        readings.roots = [readings.roots[0]];
      }
    }
    return readings;
  }
  // --- end param math ---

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

  function setStepButton(button, disabled) {
    if (!button) { return; }
    button.disabled = disabled;
    if (disabled) { button.setAttribute("disabled", ""); }
    else { button.removeAttribute("disabled"); }
  }

  function isTypingTarget(target) {
    if (!target) { return false; }
    var tag = target.tagName ? String(target.tagName).toLowerCase() : "";
    if (tag === "input" || tag === "textarea" || tag === "select") { return true; }
    return Boolean(target.isContentEditable);
  }

  function emitSnapshot(values, requestId) {
    var markdown = fill(data.snapshotTemplate, values);
    var snapshot = { step: values.step, total: values.total, label: values.label,
      text: values.text, page: values.page, markdown: markdown };
    if (typeof requestId === "string") {
      window.parent.postMessage({ type: "zhifan:explainer:snapshot",
        summary: markdown, snapshot: snapshot, requestId: requestId }, "*");
      return;
    }
    window.parent.postMessage(
      { type: "zhifan:explainer-snapshot", snapshot: snapshot }, "*");
    window.parent.postMessage({ type: "zhifan:explainer:snapshot",
      summary: markdown, snapshot: snapshot }, "*");
  }

  function emitState(values) {
    if (!values) { return; }
    window.parent.postMessage({ type: "zhifan:explainer:state", snapshot: {
      title: values.title || data.title,
      step: values.step, total: values.total, label: values.label,
      text: values.text, page: values.page
    } }, "*");
  }

  var currentSnapshot = function () { return null; };

  document.getElementById("title").textContent = data.title;
  document.getElementById("summary").textContent = data.summary;

  if (param) {
    var paramDemo = data.demo;
    var geom = data.geom;
    var domain = paramDemo.domain;
    var params = paramDemo.params;
    var readouts = paramDemo.readouts;
    var labels = data.readoutLabels || {};
    var pad = geom.pad;
    var plotWidth = geom.width - pad * 2;
    var plotHeight = geom.height - pad * 2;
    var notice = document.getElementById("param-notice");
    var symmetry = document.getElementById("param-symmetry");
    var symmetryLine = document.getElementById("param-symmetry-line");
    var symmetryLabel = document.getElementById("param-symmetry-label");
    var curveGroup = document.getElementById("param-curve-group");
    var curve = document.getElementById("param-curve");
    var vertexGroup = document.getElementById("param-vertex-group");
    var vertex = document.getElementById("param-vertex");
    var vertexLabel = document.getElementById("param-vertex-label");
    var rootsGroup = document.getElementById("param-roots");

    function px(x) {
      return pad + (x - domain.xMin) / (domain.xMax - domain.xMin) * plotWidth;
    }

    function py(y) {
      return pad + (domain.yMax - y) / (domain.yMax - domain.yMin) * plotHeight;
    }

    function coord(value) { return value.toFixed(1); }

    function place(node, x, y, anchor) {
      node.setAttribute("x", coord(x));
      node.setAttribute("y", coord(y));
      node.setAttribute("text-anchor", anchor);
    }

    function paramValues() {
      var values = {};
      var cursor;
      for (cursor = 0; cursor < params.length; cursor += 1) {
        values[params[cursor].id] = Number(
          document.getElementById("param-" + params[cursor].id).value
        );
      }
      return values;
    }

    function pointText(pair) {
      return "(" + fmtNumber(pair[0]) + ", " + fmtNumber(pair[1]) + ")";
    }

    function readoutText(key, readings) {
      if (key === "vertex") {
        return readings.isQuadratic ? pointText(readings.vertex) : "—";
      }
      if (key === "axis") {
        return readings.isQuadratic ? "x = " + fmtNumber(readings.axis) : "—";
      }
      if (key === "discriminant") {
        return readings.isQuadratic ? "Δ = " + fmtNumber(readings.discriminant) : "—";
      }
      if (key === "roots") {
        if (!readings.isQuadratic) { return "—"; }
        if (readings.roots.length === 2) {
          return "x₁ = " + fmtNumber(readings.roots[0]) +
            ", x₂ = " + fmtNumber(readings.roots[1]);
        }
        if (readings.roots.length === 1) {
          return "x = " + fmtNumber(readings.roots[0]) + "（重根）";
        }
        return "无实根（Δ < 0）";
      }
      return pointText(readings.yIntercept);
    }

    function curveData(readings) {
      var samples = 96;
      var parts = [];
      var cursor;
      var x;
      var y;
      for (cursor = 0; cursor <= samples; cursor += 1) {
        x = domain.xMin + (domain.xMax - domain.xMin) * cursor / samples;
        y = readings.a * (x - readings.h) * (x - readings.h) + readings.k;
        parts.push(coord(px(x)) + "," + coord(py(y)));
      }
      return "M " + parts.join(" L ");
    }

    var renderParam = function () {
      var values = paramValues();
      var readings = paramReadings(values);
      var x;
      var y;
      var anchor;
      var cursor;
      var rootNode;
      var rootLabel;

      for (cursor = 0; cursor < params.length; cursor += 1) {
        document.getElementById("param-value-" + params[cursor].id).textContent =
          fmtNumber(values[params[cursor].id]);
      }

      curve.setAttribute("d", curveData(readings));

      x = px(readings.vertex[0]);
      y = py(readings.vertex[1]);
      vertex.setAttribute("x", coord(x - 4));
      vertex.setAttribute("y", coord(y - 4));
      anchor = x + 79 > geom.width - pad ? "end" : "start";
      place(vertexLabel, anchor === "end" ? x - 9 : x + 9, y - 9, anchor);
      vertexLabel.textContent = "顶点 " + pointText(readings.vertex);

      x = px(readings.axis);
      symmetryLine.setAttribute("x1", coord(x));
      symmetryLine.setAttribute("x2", coord(x));
      symmetryLabel.textContent = "x = " + fmtNumber(readings.axis);
      anchor = x + 66 > geom.width - pad ? "end" : "start";
      place(symmetryLabel, anchor === "end" ? x - 6 : x + 6, pad + 14, anchor);

      for (cursor = 0; cursor < 2; cursor += 1) {
        rootNode = document.getElementById("param-root-" + (cursor + 1));
        rootLabel = document.getElementById("param-root-" + (cursor + 1) + "-label");
        if (cursor < readings.roots.length) {
          rootNode.setAttribute("x", coord(px(readings.roots[cursor]) - 3.5));
          rootNode.setAttribute("y", coord(py(0) - 3.5));
          place(rootLabel, px(readings.roots[cursor]), py(0) + 18, "middle");
          rootLabel.textContent = "x = " + fmtNumber(readings.roots[cursor]);
        } else {
          rootNode.setAttribute("x", "0");
          rootNode.setAttribute("y", "0");
          place(rootLabel, 0, 0, "middle");
          rootLabel.textContent = "";
        }
      }

      var markerVisibility = readings.isQuadratic ? "visible" : "hidden";
      curveGroup.setAttribute("visibility", markerVisibility);
      vertexGroup.setAttribute("visibility", markerVisibility);
      symmetry.setAttribute("visibility", markerVisibility);
      rootsGroup.setAttribute(
        "visibility", readings.roots.length === 2 ? "visible" : "hidden"
      );

      for (cursor = 0; cursor < readouts.length; cursor += 1) {
        document.getElementById("readout-" + readouts[cursor]).textContent =
          readoutText(readouts[cursor], readings);
      }
      notice.textContent = readings.isQuadratic
        ? ""
        : "a = 0：这不是二次函数，图像是一条水平直线 y = " + fmtNumber(readings.k) + "。";
    };

    currentSnapshot = function () {
      var values = paramValues();
      var readings = paramReadings(values);
      var pair = [];
      var parts = [];
      var cursor;
      for (cursor = 0; cursor < params.length; cursor += 1) {
        pair.push(params[cursor].label + "=" + fmtNumber(values[params[cursor].id]));
      }
      for (cursor = 0; cursor < readouts.length; cursor += 1) {
        parts.push(labels[readouts[cursor]] + " " + readoutText(readouts[cursor], readings));
      }
      return {
        title: data.title,
        step: 1,
        total: 1,
        label: "当前参数",
        text: pair.join(", ") + "｜" + parts.join("｜"),
        page: null
      };
    };

    for (var cursor = 0; cursor < params.length; cursor += 1) {
      document
        .getElementById("param-" + params[cursor].id)
        .addEventListener("input", renderParam);
    }
    renderParam();
  } else if (mechanism) {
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
    var stepPrev = document.getElementById("step-prev");
    var stepNext = document.getElementById("step-next");
    var stepReset = document.getElementById("step-reset");
    var stepTo = function (nextValue) {
      var clamped = Math.max(1, Math.min(data.steps.length, nextValue));
      if (clamped === Number(slider.value)) { return; }
      slider.value = String(clamped);
      renderSteps();
    };
    var renderSteps = function () {
      var stepValue = Number(slider.value);
      var index = stepValue - 1;
      var step = data.steps[index];
      stepLabel.textContent = stepValue + " / " + data.steps.length;
      panelTitle.textContent = step.label;
      panelText.textContent = step.text;
      panelPage.textContent = step.page === null ? "" : "原文 p." + step.page;
      setStepButton(stepPrev, stepValue <= 1);
      setStepButton(stepNext, stepValue >= data.steps.length);
      setStepButton(stepReset, stepValue <= 1);
      reportHeight();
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

    if (stepPrev) {
      stepPrev.addEventListener("click", function () {
        stepTo(Number(slider.value) - 1);
      });
    }
    if (stepNext) {
      stepNext.addEventListener("click", function () {
        stepTo(Number(slider.value) + 1);
      });
    }
    if (stepReset) {
      stepReset.addEventListener("click", function () { stepTo(1); });
    }
    window.addEventListener("keydown", function (event) {
      if (!event || event.metaKey || event.ctrlKey || event.altKey) { return; }
      if (event.target === slider || isTypingTarget(event.target)) { return; }
      if (event.key === "ArrowLeft") {
        if (event.preventDefault) { event.preventDefault(); }
        stepTo(Number(slider.value) - 1);
      } else if (event.key === "ArrowRight") {
        if (event.preventDefault) { event.preventDefault(); }
        stepTo(Number(slider.value) + 1);
      }
    });
    slider.addEventListener("input", renderSteps);
    renderSteps();
  }

  document.getElementById("snapshot").addEventListener("click", function () {
    var values = currentSnapshot();
    if (values) { emitSnapshot(values); }
  });

  window.addEventListener("message", function (event) {
    var message = event ? event.data : null;
    if (!message || message.type !== "zhifan:explainer:request-snapshot") { return; }
    if (typeof message.requestId !== "string" || !message.requestId) { return; }
    if (event.source !== window.parent) { return; }
    var values = currentSnapshot();
    if (values) { emitSnapshot(values, message.requestId); }
  });

  function reportState() { emitState(currentSnapshot()); }
  if (document.querySelectorAll) {
    var stateInputs = document.querySelectorAll("input[type=range]");
    for (
      var stateInputIndex = 0;
      stateInputIndex < stateInputs.length;
      stateInputIndex += 1
    ) {
      stateInputs[stateInputIndex].addEventListener("input", reportState);
    }
    var stateButtons = document.querySelectorAll("button");
    for (
      var stateButtonIndex = 0;
      stateButtonIndex < stateButtons.length;
      stateButtonIndex += 1
    ) {
      stateButtons[stateButtonIndex].addEventListener("click", reportState);
    }
  }
  window.addEventListener("keydown", reportState);
  reportState();

  window.addEventListener("load", reportHeight);
  window.addEventListener("resize", reportHeight);
  reportHeight();
})();
"""

#: The exact bytes a CSP ``script-src`` hash must allow for a generated iframe.
EXECUTABLE_SCRIPT_SHA256 = hashlib.sha256(EXECUTABLE_SCRIPT.encode("utf-8")).hexdigest()
