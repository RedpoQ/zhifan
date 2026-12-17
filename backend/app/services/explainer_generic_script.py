"""The frozen runtime of the generic interactive explainer (#132).

Every byte of browser JavaScript the generic iframe runs is this constant: it
reads the declarative ``explainer-data`` JSON node and draws the declared
``process`` / ``trace`` / ``relation`` visualization without writing markup,
loading resources or executing expressions supplied as code. The
``generic formula`` block is the Node-parity twin of
:mod:`app.services.explainer_generic_formula`. Parent channels are the legacy
three plus the inbound ``zhifan:explainer:request-snapshot`` request (the reply
carries the caller's ``requestId``). A desktop build needs one ``script-src``
hash for this constant and one ``style-src`` hash for the generic style block.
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
    var xMin = domain.xMin;
    var xMax = domain.xMax;
    var yMin = domain.yMin;
    var yMax = domain.yMax;
    function toX(value) { return pad + (value - xMin) / (xMax - xMin) * plotWidth; }
    function toY(value) { return pad + (yMax - value) / (yMax - yMin) * plotHeight; }
    function inside(value) { return value >= yMin && value <= yMax; }
    function point(prefix, xValue, yValue) {
      return prefix + genericCoord(toX(xValue)) + "," + genericCoord(toY(yValue));
    }
    var parts = [];
    var inSegment = false;
    var prevX = null;
    var prevY = null;
    var index;
    var key;
    for (index = 0; index <= samples; index += 1) {
      var x = xMin + (xMax - xMin) * index / samples;
      var scope = {};
      for (key in values) {
        if (Object.prototype.hasOwnProperty.call(values, key)) {
          scope[key] = values[key];
        }
      }
      scope[xVariable] = x;
      var y = genericFormulaEvaluate(expression, scope);
      if (y === null) {
        prevX = null;
        prevY = null;
        inSegment = false;
        continue;
      }
      if (prevX === null || prevY === null) {
        if (inside(y)) {
          parts.push(point("M ", x, y));
          inSegment = true;
        } else {
          inSegment = false;
        }
      } else if (inside(prevY)) {
        if (inside(y)) {
          parts.push(point(inSegment ? "L " : "M ", x, y));
          inSegment = true;
        } else {
          var boundary = y > yMax ? yMax : yMin;
          var crossing = (boundary - prevY) / (y - prevY);
          parts.push(point("L ", prevX + crossing * (x - prevX), boundary));
          inSegment = false;
        }
      } else if (inside(y)) {
        var entryBoundary = prevY > yMax ? yMax : yMin;
        var entryCrossing = (entryBoundary - prevY) / (y - prevY);
        var entryX = prevX + entryCrossing * (x - prevX);
        parts.push(point("M ", entryX, entryBoundary));
        if (entryCrossing < 1) {
          parts.push(point("L ", x, y));
        }
        inSegment = true;
      } else {
        if ((prevY > yMax && y < yMin) || (prevY < yMin && y > yMax)) {
          var entryT = (yMax - prevY) / (y - prevY);
          var exitT = (yMin - prevY) / (y - prevY);
          if (entryT > exitT) {
            var swap = entryT;
            entryT = exitT;
            exitT = swap;
          }
          var startX = prevX + entryT * (x - prevX);
          var endX = prevX + exitT * (x - prevX);
          parts.push(point("M ", startX, prevY > yMax ? yMax : yMin));
          if (exitT > entryT) {
            parts.push(point("L ", endX, y > yMax ? yMax : yMin));
          }
        }
        inSegment = false;
      }
      prevX = x;
      prevY = y;
    }
    return parts.join(" ");
  }
  // --- end generic formula ---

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

  function setDisabled(button, disabled) {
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
  function bindStepControls(slider, minValue, maxValue, render) {
    var prevButton = document.getElementById("step-prev");
    var nextButton = document.getElementById("step-next");
    var resetButton = document.getElementById("step-reset");
    function moveTo(nextValue) {
      var clamped = Math.max(minValue, Math.min(maxValue, nextValue));
      if (clamped === Number(slider.value)) { return; }
      slider.value = String(clamped);
      render();
    }
    function stepBy(delta) {
      return function () { moveTo(Number(slider.value) + delta); };
    }
    if (prevButton) { prevButton.addEventListener("click", stepBy(-1)); }
    if (nextButton) { nextButton.addEventListener("click", stepBy(1)); }
    if (resetButton) {
      resetButton.addEventListener("click", function () { moveTo(minValue); });
    }
    if (typeof window.addEventListener === "function") {
      window.addEventListener("keydown", function (event) {
        if (!event || event.metaKey || event.ctrlKey || event.altKey) { return; }
        if (event.target === slider || isTypingTarget(event.target)) { return; }
        if (event.key === "ArrowLeft") {
          if (event.preventDefault) { event.preventDefault(); }
          moveTo(Number(slider.value) - 1);
        } else if (event.key === "ArrowRight") {
          if (event.preventDefault) { event.preventDefault(); }
          moveTo(Number(slider.value) + 1);
        }
      });
    }
    return function (currentValue) {
      setDisabled(prevButton, currentValue <= minValue);
      setDisabled(nextButton, currentValue >= maxValue);
      setDisabled(resetButton, currentValue <= minValue);
    };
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
        processPanelText.textContent =
          "初始状态：点击「下一步」或拖动进度条逐步查看状态演进。";
      } else {
        var current = processSteps[step - 1];
        processPanelTitle.textContent = current.label;
        processPanelText.textContent =
          current.note || (current.from + " → " + current.to);
      }
      syncProcessButtons(step);
      reportHeight();
    };
    var syncProcessButtons = bindStepControls(
      processSlider, 0, processSteps.length, processRender
    );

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
      if (step === 0) { text = "初始状态｜" + text; }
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
      var tiersByPos = {};
      for (cursor = 0; cursor < tracePointers.length; cursor += 1) {
        pointer = tracePointers[cursor];
        group = document.getElementById("trace-pointer-" + pointer.id);
        var badge = document.getElementById("trace-badge-" + pointer.id);
        position = pointerValues[pointer.id];
        if (position === null || position === undefined) {
          if (group) { group.setAttribute("visibility", "hidden"); }
          if (badge) {
            badge.textContent = pointer.label + " = —";
            badge.setAttribute("data-active", "false");
          }
        } else {
          var positionKey = String(position);
          var tier = tiersByPos[positionKey] || 0;
          tiersByPos[positionKey] = tier + 1;
          var yOffset = Math.max(6, 72 - tier * 22);
          if (group) {
            group.setAttribute(
              "transform",
              "translate(" +
                genericCoord(36 + position * traceSlot + traceSlot / 2 - 7) +
                "," + yOffset + ")"
            );
            group.setAttribute("visibility", "visible");
          }
          if (badge) {
            var element = traceElements[position];
            var elementLabel = element ? element.label : "";
            badge.textContent =
              pointer.label + " = " + position + "（" + elementLabel + "）";
            badge.setAttribute("data-active", "true");
          }
        }
      }
      tracePanelTitle.textContent = step.label;
      tracePanelText.textContent = step.note || "";
      traceLabel.textContent = (stepIndex + 1) + " / " + traceSteps.length;
      syncTraceButtons(stepIndex + 1);
      reportHeight();
    };
    var syncTraceButtons = bindStepControls(
      traceSlider, 1, traceSteps.length, traceRender
    );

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
        var varUnit = variable.unit ? " " + variable.unit : "";
        document.getElementById("var-value-" + variable.id).textContent =
          genericFormatNumber(values[variable.id]) + varUnit;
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
        var readoutUnit = readout.unit ? " " + readout.unit : "";
        document.getElementById("readout-" + readout.id).textContent =
          result === null ? "—" : (genericFormatNumber(result) + readoutUnit);
      }
      reportHeight();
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
        var varUnit = variable.unit ? " " + variable.unit : "";
        pairs.push(
          variable.label + "=" +
            genericFormatNumber(values[variable.id]) + varUnit
        );
      }
      for (cursor = 0; cursor < relationReadouts.length; cursor += 1) {
        readout = relationReadouts[cursor];
        result = genericFormulaEvaluate(readout.expression, values);
        var readoutUnit = readout.unit ? " " + readout.unit : "";
        parts.push(
          readout.label + " " +
            (result === null ? "—" : (genericFormatNumber(result) + readoutUnit))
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
    var resetVarsButton = document.getElementById("reset-vars");
    if (resetVarsButton) {
      resetVarsButton.addEventListener("click", function () {
        var resetIndex;
        for (resetIndex = 0; resetIndex < relationVariables.length;
          resetIndex += 1) {
          document.getElementById(
            "var-" + relationVariables[resetIndex].id
          ).value = String(relationVariables[resetIndex].value);
        }
        relationRender();
      });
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

  window.addEventListener("message", function (event) {
    var message = event ? event.data : null;
    if (!message || message.type !== "zhifan:explainer:request-snapshot") { return; }
    if (typeof message.requestId !== "string" || !message.requestId) { return; }
    if (event.source !== window.parent) { return; }
    var values = currentSnapshot();
    if (values) { emitSnapshot(values, message.requestId); }
  });

  window.addEventListener("load", reportHeight);
  window.addEventListener("resize", reportHeight);
  reportHeight();
})();
"""

GENERIC_EXECUTABLE_SCRIPT_SHA256 = hashlib.sha256(
    GENERIC_EXECUTABLE_SCRIPT.encode("utf-8")
).hexdigest()

GENERIC_EXECUTABLE_SCRIPT_LEGACY_SHA256 = frozenset(
    {"9ba9acafdd237f8a15ab84091e8472796e79f7c09df0c54ae40ad4a56b6c8514"}
)
