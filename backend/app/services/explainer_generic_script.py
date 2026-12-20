"""The frozen runtime of the generic interactive explainer (#132, #886).

Every byte of browser JavaScript the generic iframe runs is this constant: it
reads the declarative ``explainer-data`` JSON node and draws the declared
``process`` / ``trace`` / ``relation`` / ``vector`` visualization without
writing markup, loading resources or executing expressions supplied as code.
The formula twin lives in :mod:`app.services.explainer_generic_script_formula`
and the relation/vector branches in
:mod:`app.services.explainer_generic_script_graph`; this module assembles the
frozen constant and pins its hashes. Parent channels are the legacy three plus
the inbound ``zhifan:explainer:request-snapshot`` request (the reply carries the
caller's ``requestId``). A desktop build needs one ``script-src`` hash for this
constant and one ``style-src`` hash for the generic style block.
"""
from __future__ import annotations

import hashlib

from app.services.explainer_generic_script_formula import GENERIC_SCRIPT_FORMULA
from app.services.explainer_generic_script_graph import GENERIC_SCRIPT_GRAPH

_SCRIPT_PREFIX = """(function () {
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

"""
_SCRIPT_MIDDLE = """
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
    function upperBound() {
      return typeof maxValue === "function" ? maxValue() : maxValue;
    }
    function moveTo(nextValue) {
      var clamped = Math.max(minValue, Math.min(upperBound(), nextValue));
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
      setDisabled(nextButton, currentValue >= upperBound());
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

  if (kind === "process") {
    var processEntities = scene.entities || [];
    var processModes = [];
    var processModeCursor;
    if (scene.modes && scene.modes.length) {
      for (
        processModeCursor = 0;
        processModeCursor < scene.modes.length;
        processModeCursor += 1
      ) {
        var processModeEntry = scene.modes[processModeCursor];
        processModes.push({
          label: processModeEntry.label,
          steps: processModeEntry.steps || [],
          states: processModeEntry.states || [],
          prefix: "mode-" + processModeCursor + "-msg-"
        });
      }
    } else {
      processModes.push({
        label: null,
        steps: scene.steps || [],
        states: scene.states || [],
        prefix: "msg-"
      });
    }
    var processActiveMode = 0;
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
    function processMode() { return processModes[processActiveMode]; }
    function processStateAt(states, step) {
      var values = {};
      var entry;
      var entryIndex;
      var entityId;
      for (entryIndex = 0; entryIndex < states.length; entryIndex += 1) {
        entry = states[entryIndex];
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
      var mode = processMode();
      var steps = mode.steps;
      var step = Number(processSlider.value);
      var values = processStateAt(mode.states, step);
      var cursor;
      var group;
      var stateNode;
      var modeIndex;
      for (modeIndex = 0; modeIndex < processModes.length; modeIndex += 1) {
        var modeDef = processModes[modeIndex];
        for (cursor = 1; cursor <= modeDef.steps.length; cursor += 1) {
          group = document.getElementById(modeDef.prefix + cursor);
          if (group) {
            var visible = modeIndex === processActiveMode && cursor <= step;
            group.setAttribute("visibility", visible ? "visible" : "hidden");
          }
        }
      }
      for (cursor = 0; cursor < processEntities.length; cursor += 1) {
        processEntity = processEntities[cursor];
        stateNode = processStateNodes[processEntity.id];
        if (stateNode) {
          stateNode.textContent = values[processEntity.id] || "—";
        }
      }
      processLabel.textContent = step + " / " + steps.length;
      if (step === 0) {
        processPanelTitle.textContent = mode.label ? mode.label + " · 起点" : "起点";
        processPanelText.textContent =
          "初始状态：点击「下一步」或拖动进度条逐步查看状态演进。";
      } else {
        var current = steps[step - 1];
        processPanelTitle.textContent = mode.label
          ? mode.label + " · " + current.label
          : current.label;
        processPanelText.textContent =
          current.note || (current.from + " → " + current.to);
      }
      syncProcessButtons(step);
      reportHeight();
    };
    var syncProcessButtons = bindStepControls(
      processSlider,
      0,
      function () { return processMode().steps.length; },
      processRender
    );

    currentSnapshot = function () {
      var mode = processMode();
      var steps = mode.steps;
      var step = Number(processSlider.value);
      var values = processStateAt(mode.states, step);
      var parts = [];
      var cursor;
      for (cursor = 0; cursor < processEntities.length; cursor += 1) {
        processEntity = processEntities[cursor];
        parts.push(
          processEntity.name + "=" + (values[processEntity.id] || "—")
        );
      }
      var stepLabel = step === 0 ? "起点" : steps[step - 1].label;
      var label = mode.label ? mode.label + " · " + stepLabel : stepLabel;
      var text = parts.join("｜");
      if (step === 0) { text = "初始状态｜" + text; }
      if (mode.label) { text = mode.label + "｜" + text; }
      return {
        title: data.title,
        step: step,
        total: steps.length,
        label: label,
        text: text,
        page: null
      };
    };

    if (scene.modes && scene.modes.length) {
      for (
        processModeCursor = 0;
        processModeCursor < processModes.length;
        processModeCursor += 1
      ) {
        (function (modeIndex) {
          var button = document.getElementById("mode-" + modeIndex);
          if (!button) { return; }
          button.setAttribute(
            "aria-pressed", modeIndex === processActiveMode ? "true" : "false"
          );
          button.addEventListener("click", function () {
            processActiveMode = modeIndex;
            processSlider.value = "0";
            processSlider.setAttribute(
              "max", String(processMode().steps.length)
            );
            for (
              var buttonIndex = 0;
              buttonIndex < processModes.length;
              buttonIndex += 1
            ) {
              var other = document.getElementById("mode-" + buttonIndex);
              if (other) {
                other.setAttribute(
                  "aria-pressed", buttonIndex === modeIndex ? "true" : "false"
                );
              }
            }
            processRender();
          });
        })(processModeCursor);
      }
    }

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
    var traceStepArrays = [];
    var traceArrayState = [];
    var traceHasArrays = false;
    var traceArrayCursor;
    for (
      traceArrayCursor = 0;
      traceArrayCursor < traceElements.length;
      traceArrayCursor += 1
    ) {
      traceArrayState.push(traceElements[traceArrayCursor].label);
    }
    for (
      traceArrayCursor = 0;
      traceArrayCursor < traceSteps.length;
      traceArrayCursor += 1
    ) {
      var traceDeclared = traceSteps[traceArrayCursor];
      if (traceDeclared.array) {
        traceArrayState = traceDeclared.array.slice();
        traceHasArrays = true;
      } else if (traceDeclared.swap) {
        var traceSwapLeft = traceDeclared.swap[0];
        var traceSwapRight = traceDeclared.swap[1];
        var traceSwapTemp = traceArrayState[traceSwapLeft];
        traceArrayState[traceSwapLeft] = traceArrayState[traceSwapRight];
        traceArrayState[traceSwapRight] = traceSwapTemp;
        traceHasArrays = true;
      }
      traceStepArrays.push(traceArrayState.slice());
    }

    var traceRender = function () {
      var stepIndex = Number(traceSlider.value) - 1;
      var step = traceSteps[stepIndex];
      var traceArray = traceStepArrays[stepIndex] || [];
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
        if (cellText) {
          cellText.textContent = traceArray[cursor] || "";
          cellText.setAttribute("fill", active ? "#ffffff" : "#18181b");
        }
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
            var elementLabel = traceArray[position] || "";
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
      if (traceHasArrays) {
        var snapshotArray = traceStepArrays[stepIndex] || [];
        if (snapshotArray.length > 0) {
          text = (text ? text + "｜" : "") + "数组 [" + snapshotArray.join(", ") + "]";
        }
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
"""
_SCRIPT_SUFFIX = """  var snapshotButton = document.getElementById("snapshot");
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

GENERIC_EXECUTABLE_SCRIPT = (
    _SCRIPT_PREFIX
    + GENERIC_SCRIPT_FORMULA
    + _SCRIPT_MIDDLE
    + GENERIC_SCRIPT_GRAPH
    + _SCRIPT_SUFFIX
)

GENERIC_EXECUTABLE_SCRIPT_SHA256 = hashlib.sha256(
    GENERIC_EXECUTABLE_SCRIPT.encode("utf-8")
).hexdigest()

GENERIC_EXECUTABLE_SCRIPT_LEGACY_SHA256 = frozenset(
    {
        "9ba9acafdd237f8a15ab84091e8472796e79f7c09df0c54ae40ad4a56b6c8514",
        "240856d04e854a40d3a50436700e0e1c8b4b1aec6dcd7a65657c03cb808055b1",
        "029347aad65cdf601ee29ce4cfed588369a5f6f9b6f9a5076644cfd2b619febd",
    }
)
