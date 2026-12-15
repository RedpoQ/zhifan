"""The frozen runtime of the generic interactive explainer (#132).

Every byte of browser JavaScript the generic iframe runs is this constant. It
reads the declarative ``explainer-data`` JSON node and draws whichever generic
visualization the node declares: ``process`` moves a sequence diagram one message
at a time, ``trace`` moves algorithm pointers over an array, ``relation``
recomputes a curve and readouts from sliders. It never writes markup, never
loads a resource and never executes an expression supplied as code.

The ``generic formula`` sentinel block is the browser twin of
:mod:`app.services.explainer_generic_formula`: the parity test extracts it
verbatim and runs it under Node against the Python owner, so the first paint
(rendered in Python) and every later frame (evaluated here) cannot disagree.
The parent-window channels are the same three the legacy frozen script uses.
A desktop build still needs one ``script-src`` hash for this constant and one
``style-src`` hash for the generic style block.
"""
from __future__ import annotations

import hashlib

GENERIC_EXECUTABLE_SCRIPT = """(function () {
  "use strict";
  var node = document.getElementById("explainer-data");
  if (!node) { return; }
  var data = JSON.parse(node.textContent);
  var scene = data.scene || {};
  var kind = data.kind;

  function fill(template, values) {
    return template.replace(/\\{(\\w+)\\}/g, function (match, key) {
      return Object.prototype.hasOwnProperty.call(values, key)
        ? String(values[key])
        : "";
    });
  }

  // --- generic formula: the twin of explainer_generic_formula. ---
  function genericFormulaTokens(text) {
    var tokens = [];
    var index = 0;
    while (index < text.length) {
      var ch = text.charAt(index);
      if (ch === " " || ch === "\\t" || ch === "\\n" || ch === "\\r") {
        index += 1;
        continue;
      }
      if ((ch >= "0" && ch <= "9") || ch === ".") {
        var start = index;
        var dots = 0;
        while (index < text.length) {
          var digit = text.charAt(index);
          if (digit === ".") {
            dots += 1;
            index += 1;
          } else if (digit >= "0" && digit <= "9") {
            index += 1;
          } else {
            break;
          }
        }
        var raw = text.slice(start, index);
        if (
          dots > 1 ||
          raw.charAt(0) === "." ||
          raw.charAt(raw.length - 1) === "."
        ) {
          return null;
        }
        tokens.push({ kind: "num", value: raw });
        continue;
      }
      if (ch >= "a" && ch <= "z") {
        var identStart = index;
        while (index < text.length) {
          var letter = text.charAt(index);
          if (
            (letter >= "a" && letter <= "z") ||
            (letter >= "0" && letter <= "9") ||
            letter === "_"
          ) {
            index += 1;
          } else {
            break;
          }
        }
        tokens.push({ kind: "ident", value: text.slice(identStart, index) });
        continue;
      }
      if (
        ch === "+" || ch === "-" || ch === "*" || ch === "/" ||
        ch === "^" || ch === "(" || ch === ")"
      ) {
        tokens.push({ kind: "op", value: ch });
        index += 1;
        continue;
      }
      return null;
    }
    if (tokens.length === 0 || tokens.length > 160) { return null; }
    return tokens;
  }

  function genericFormulaPeek(state) {
    return state.pos < state.tokens.length ? state.tokens[state.pos] : null;
  }

  function genericFormulaExpression(state, depth) {
    if (depth > 24) { throw "formula"; }
    var node = genericFormulaTerm(state, depth + 1);
    while (true) {
      var token = genericFormulaPeek(state);
      if (!token || token.kind !== "op") { return node; }
      if (token.value !== "+" && token.value !== "-") { return node; }
      state.pos += 1;
      node = {
        kind: "bin",
        op: token.value,
        left: node,
        right: genericFormulaTerm(state, depth + 1)
      };
    }
  }

  function genericFormulaTerm(state, depth) {
    var node = genericFormulaUnary(state, depth);
    while (true) {
      var token = genericFormulaPeek(state);
      if (!token || token.kind !== "op") { return node; }
      if (token.value !== "*" && token.value !== "/") { return node; }
      state.pos += 1;
      node = {
        kind: "bin",
        op: token.value,
        left: node,
        right: genericFormulaUnary(state, depth)
      };
    }
  }

  function genericFormulaUnary(state, depth) {
    if (depth > 24) { throw "formula"; }
    var token = genericFormulaPeek(state);
    if (token && token.kind === "op" && token.value === "-") {
      state.pos += 1;
      return { kind: "neg", value: genericFormulaUnary(state, depth + 1) };
    }
    if (token && token.kind === "op" && token.value === "+") {
      state.pos += 1;
      return genericFormulaUnary(state, depth + 1);
    }
    return genericFormulaPower(state, depth);
  }

  function genericFormulaPower(state, depth) {
    var node = genericFormulaPrimary(state, depth);
    var token = genericFormulaPeek(state);
    if (token && token.kind === "op" && token.value === "^") {
      state.pos += 1;
      return {
        kind: "bin",
        op: "^",
        left: node,
        right: genericFormulaUnary(state, depth + 1)
      };
    }
    return node;
  }

  function genericFormulaPrimary(state, depth) {
    if (depth > 24) { throw "formula"; }
    var token = genericFormulaPeek(state);
    if (!token) { throw "formula"; }
    state.pos += 1;
    if (token.kind === "num") {
      return { kind: "num", value: Number(token.value) };
    }
    if (token.kind === "ident") {
      var following = genericFormulaPeek(state);
      if (following && following.kind === "op" && following.value === "(") {
        var name = token.value;
        if (
          name !== "sin" && name !== "cos" && name !== "sqrt" && name !== "abs"
        ) {
          throw "formula";
        }
        state.pos += 1;
        var argument = genericFormulaExpression(state, depth + 1);
        var closing = genericFormulaPeek(state);
        if (!closing || closing.kind !== "op" || closing.value !== ")") {
          throw "formula";
        }
        state.pos += 1;
        return { kind: "call", name: name, argument: argument };
      }
      return { kind: "var", name: token.value };
    }
    if (token.kind === "op" && token.value === "(") {
      var inner = genericFormulaExpression(state, depth + 1);
      var close = genericFormulaPeek(state);
      if (!close || close.kind !== "op" || close.value !== ")") {
        throw "formula";
      }
      state.pos += 1;
      return inner;
    }
    throw "formula";
  }

  function genericFormulaNode(node, values) {
    if (node.kind === "num") { return node.value; }
    if (node.kind === "var") {
      if (!values || !Object.prototype.hasOwnProperty.call(values, node.name)) {
        throw "formula";
      }
      return Number(values[node.name]);
    }
    if (node.kind === "neg") {
      return -genericFormulaNode(node.value, values);
    }
    if (node.kind === "call") {
      var argument = genericFormulaNode(node.argument, values);
      if (node.name === "sin") { return Math.sin(argument); }
      if (node.name === "cos") { return Math.cos(argument); }
      if (node.name === "abs") { return Math.abs(argument); }
      if (argument < 0) { throw "formula"; }
      return Math.sqrt(argument);
    }
    var left = genericFormulaNode(node.left, values);
    var right = genericFormulaNode(node.right, values);
    if (node.op === "+") { return left + right; }
    if (node.op === "-") { return left - right; }
    if (node.op === "*") { return left * right; }
    if (node.op === "/") {
      if (right === 0) { throw "formula"; }
      return left / right;
    }
    if (left === 0 && right <= 0) { throw "formula"; }
    if (left < 0 && Math.floor(right) !== right) { throw "formula"; }
    return Math.pow(left, right);
  }

  function genericFormulaEvaluate(text, values) {
    try {
      if (typeof text !== "string" || text.length > 200) { return null; }
      var tokens = genericFormulaTokens(text);
      if (!tokens) { return null; }
      var state = { tokens: tokens, pos: 0 };
      var parsed = genericFormulaExpression(state, 0);
      if (state.pos !== tokens.length) { return null; }
      var result = genericFormulaNode(parsed, values);
      if (
        typeof result !== "number" ||
        !isFinite(result) ||
        Math.abs(result) > 1000000000
      ) {
        return null;
      }
      return result;
    } catch (error) {
      return null;
    }
  }

  function genericFormatNumber(value) {
    var rounded = Math.round(value * 100) / 100;
    if (rounded === 0) { rounded = 0; }
    var text = rounded.toFixed(2);
    text = text.replace(/0+$/, "").replace(/\\.$/, "");
    return text === "" || text === "-0" ? "0" : text;
  }

  function genericCoord(value) {
    var rounded = Math.round(value * 10) / 10;
    if (rounded === 0) { rounded = 0; }
    return rounded.toFixed(1);
  }

  function genericRelationPath(expression, xVariable, values, domain) {
    var width = 720;
    var height = 360;
    var pad = 48;
    var samples = 96;
    var plotWidth = width - pad * 2;
    var plotHeight = height - pad * 2;
    var parts = [];
    var inSegment = false;
    var index;
    var key;
    for (index = 0; index <= samples; index += 1) {
      var x = domain.xMin + (domain.xMax - domain.xMin) * index / samples;
      var scope = {};
      for (key in values) {
        if (Object.prototype.hasOwnProperty.call(values, key)) {
          scope[key] = values[key];
        }
      }
      scope[xVariable] = x;
      var y = genericFormulaEvaluate(expression, scope);
      if (y === null) {
        inSegment = false;
        continue;
      }
      var pixelY =
        pad + (domain.yMax - y) / (domain.yMax - domain.yMin) * plotHeight;
      if (pixelY < pad) { pixelY = pad; }
      if (pixelY > height - pad) { pixelY = height - pad; }
      var pixelX =
        pad + (x - domain.xMin) / (domain.xMax - domain.xMin) * plotWidth;
      parts.push(
        (inSegment ? "L " : "M ") + genericCoord(pixelX) + "," + genericCoord(pixelY)
      );
      inSegment = true;
    }
    return parts.join(" ");
  }
  // --- end generic formula ---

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

  if (kind === "process") {
    var processEntities = scene.entities || [];
    var processSteps = scene.steps || [];
    var processStates = scene.states || [];
    var processSlider = document.getElementById("step");
    var processLabel = document.getElementById("step-label");
    var processPanelTitle = document.getElementById("panel-title");
    var processPanelText = document.getElementById("panel-text");
    var processStateNodes = {};
    var processIndex;
    var processEntity;
    for (processIndex = 0; processIndex < processEntities.length; processIndex += 1) {
      processEntity = processEntities[processIndex];
      processStateNodes[processEntity.id] =
        document.getElementById("state-" + processEntity.id);
    }

    function processStateAt(step) {
      var values = {};
      var entry;
      var entryIndex;
      var entityId;
      for (entryIndex = 0; entryIndex < processStates.length; entryIndex += 1) {
        entry = processStates[entryIndex];
        if (entry.after > step) { continue; }
        for (entityId in entry.values) {
          if (Object.prototype.hasOwnProperty.call(entry.values, entityId)) {
            values[entityId] = entry.values[entityId];
          }
        }
      }
      return values;
    }

    var processRender = function () {
      var step = Number(processSlider.value);
      var values = processStateAt(step);
      var cursor;
      var group;
      var stateNode;
      for (cursor = 1; cursor <= processSteps.length; cursor += 1) {
        group = document.getElementById("msg-" + cursor);
        if (group) {
          group.setAttribute("visibility", cursor <= step ? "visible" : "hidden");
        }
      }
      for (cursor = 0; cursor < processEntities.length; cursor += 1) {
        processEntity = processEntities[cursor];
        stateNode = processStateNodes[processEntity.id];
        if (stateNode) {
          stateNode.textContent = values[processEntity.id] || "—";
        }
      }
      processLabel.textContent = step + " / " + processSteps.length;
      if (step === 0) {
        processPanelTitle.textContent = "起点";
        processPanelText.textContent = "尚未发出任何报文。";
      } else {
        var current = processSteps[step - 1];
        processPanelTitle.textContent = current.label;
        processPanelText.textContent =
          current.note || (current.from + " → " + current.to);
      }
    };

    currentSnapshot = function () {
      var step = Number(processSlider.value);
      var values = processStateAt(step);
      var parts = [];
      var cursor;
      for (cursor = 0; cursor < processEntities.length; cursor += 1) {
        processEntity = processEntities[cursor];
        parts.push(
          processEntity.name + "=" + (values[processEntity.id] || "—")
        );
      }
      var label = step === 0 ? "起点" : processSteps[step - 1].label;
      var text = parts.join("｜");
      if (step === 0) { text = "尚未发出任何报文。｜" + text; }
      return {
        title: data.title,
        step: step,
        total: processSteps.length,
        label: label,
        text: text,
        page: null
      };
    };

    processSlider.addEventListener("input", processRender);
    processRender();
  } else if (kind === "trace") {
    var traceElements = scene.elements || [];
    var tracePointers = scene.pointers || [];
    var traceSteps = scene.steps || [];
    var traceSlider = document.getElementById("step");
    var traceLabel = document.getElementById("step-label");
    var tracePanelTitle = document.getElementById("panel-title");
    var tracePanelText = document.getElementById("panel-text");
    var traceCellCount = traceElements.length;
    var traceSlot = (720 - 72) / traceCellCount;

    var traceRender = function () {
      var stepIndex = Number(traceSlider.value) - 1;
      var step = traceSteps[stepIndex];
      var intervalNode = document.getElementById("trace-interval");
      var intervalGroup = document.getElementById("trace-interval-group");
      var cursor;
      var pointer;
      var group;
      var position;
      if (intervalNode && intervalGroup) {
        if (step.interval) {
          intervalNode.setAttribute(
            "x", genericCoord(36 + step.interval[0] * traceSlot + 1)
          );
          var intervalWidth =
            (step.interval[1] - step.interval[0] + 1) * traceSlot - 2;
          intervalNode.setAttribute("width", genericCoord(intervalWidth));
          intervalGroup.setAttribute("visibility", "visible");
        } else {
          intervalGroup.setAttribute("visibility", "hidden");
        }
      }
      var highlight = step.highlight || [];
      for (cursor = 0; cursor < traceCellCount; cursor += 1) {
        var cell = document.getElementById("trace-cell-" + cursor);
        var cellText = document.getElementById("trace-value-" + cursor);
        var active = highlight.indexOf(cursor) !== -1;
        if (cell) { cell.setAttribute("fill", active ? "#1d4ed8" : "#eff6ff"); }
        if (cellText) { cellText.setAttribute("fill", active ? "#ffffff" : "#18181b"); }
      }
      var pointerValues = step.pointers || {};
      for (cursor = 0; cursor < tracePointers.length; cursor += 1) {
        pointer = tracePointers[cursor];
        group = document.getElementById("trace-pointer-" + pointer.id);
        if (!group) { continue; }
        position = pointerValues[pointer.id];
        if (position === null || position === undefined) {
          group.setAttribute("visibility", "hidden");
        } else {
          group.setAttribute(
            "transform",
            "translate(" +
              genericCoord(36 + position * traceSlot + traceSlot / 2 - 7) +
              ",12)"
          );
          group.setAttribute("visibility", "visible");
        }
      }
      tracePanelTitle.textContent = step.label;
      tracePanelText.textContent = step.note || "";
      traceLabel.textContent = (stepIndex + 1) + " / " + traceSteps.length;
    };

    currentSnapshot = function () {
      var stepIndex = Number(traceSlider.value) - 1;
      var step = traceSteps[stepIndex];
      var values = step.pointers || {};
      var parts = [];
      var cursor;
      var pointer;
      for (cursor = 0; cursor < tracePointers.length; cursor += 1) {
        pointer = tracePointers[cursor];
        if (values[pointer.id] === null || values[pointer.id] === undefined) {
          continue;
        }
        parts.push(pointer.label + "=" + values[pointer.id]);
      }
      var text = step.note || "";
      if (parts.length > 0) {
        text = (text ? text + "｜" : "") + parts.join("｜");
      }
      return {
        title: data.title,
        step: stepIndex + 1,
        total: traceSteps.length,
        label: step.label,
        text: text,
        page: null
      };
    };

    traceSlider.addEventListener("input", traceRender);
    traceRender();
  } else if (kind === "relation") {
    var relationScene = scene;
    var relationVariables = relationScene.variables || [];
    var relationReadouts = relationScene.readouts || [];
    var relationDomain = relationScene.domain;
    var relationPlot = relationScene.plot;

    function relationValues() {
      var values = {};
      var cursor;
      var variable;
      for (cursor = 0; cursor < relationVariables.length; cursor += 1) {
        variable = relationVariables[cursor];
        values[variable.id] = Number(
          document.getElementById("var-" + variable.id).value
        );
      }
      return values;
    }

    var relationRender = function () {
      var values = relationValues();
      var cursor;
      var variable;
      var readout;
      var result;
      var curve = document.getElementById("relation-curve");
      for (cursor = 0; cursor < relationVariables.length; cursor += 1) {
        variable = relationVariables[cursor];
        document.getElementById("var-value-" + variable.id).textContent =
          genericFormatNumber(values[variable.id]);
      }
      if (curve) {
        curve.setAttribute(
          "d",
          genericRelationPath(
            relationPlot.expression,
            relationPlot.xVariable,
            values,
            relationDomain
          )
        );
      }
      for (cursor = 0; cursor < relationReadouts.length; cursor += 1) {
        readout = relationReadouts[cursor];
        result = genericFormulaEvaluate(readout.expression, values);
        document.getElementById("readout-" + readout.id).textContent =
          result === null ? "—" : genericFormatNumber(result);
      }
    };

    currentSnapshot = function () {
      var values = relationValues();
      var pairs = [];
      var parts = [];
      var cursor;
      var variable;
      var readout;
      var result;
      for (cursor = 0; cursor < relationVariables.length; cursor += 1) {
        variable = relationVariables[cursor];
        pairs.push(variable.label + "=" + genericFormatNumber(values[variable.id]));
      }
      for (cursor = 0; cursor < relationReadouts.length; cursor += 1) {
        readout = relationReadouts[cursor];
        result = genericFormulaEvaluate(readout.expression, values);
        parts.push(
          readout.label + " " + (result === null ? "—" : genericFormatNumber(result))
        );
      }
      var text = pairs.join(", ");
      if (parts.length > 0) { text = text + "｜" + parts.join("｜"); }
      return {
        title: data.title,
        step: 1,
        total: 1,
        label: "当前参数",
        text: text,
        page: null
      };
    };

    for (var relationCursor = 0; relationCursor < relationVariables.length;
      relationCursor += 1) {
      document
        .getElementById("var-" + relationVariables[relationCursor].id)
        .addEventListener("input", relationRender);
    }
    relationRender();
  }

  var snapshotButton = document.getElementById("snapshot");
  if (snapshotButton) {
    snapshotButton.addEventListener("click", function () {
      var values = currentSnapshot();
      if (values) { emitSnapshot(values); }
    });
  }

  window.addEventListener("load", reportHeight);
  window.addEventListener("resize", reportHeight);
  reportHeight();
})();
"""

GENERIC_EXECUTABLE_SCRIPT_SHA256 = hashlib.sha256(
    GENERIC_EXECUTABLE_SCRIPT.encode("utf-8")
).hexdigest()
