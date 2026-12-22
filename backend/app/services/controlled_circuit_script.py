"""The one executable script the controlled circuit template iframe runs (#1174).

This module owns **every byte** of the circuit template's JavaScript, exactly as
:mod:`app.services.explainer_demo_script` owns the demo shapes'. It is a frozen
constant: the template interpolates it and nothing else, so a changed script is a
visible diff rather than a widening of what an answer can make the page do. Model
text never reaches it — the script reads the declarative ``explainer-data`` JSON
node the template writes.

Two halves, one page:

* the DOM half reports height to the host frame protocol, fills the title and
  summary, updates the reading cells of one sweep position and emits the existing
  ``zhifan:explainer-snapshot`` / ``zhifan:explainer:snapshot`` messages;
* ``circuitReadings`` is the browser twin of
  :func:`app.services.circuit_network.solve_circuit_network` plus the reading
  strings of :mod:`app.services.circuit_network_presentation`: the same node
  order, the same modified nodal assembly order, the same partial-pivot
  elimination and the same six-decimal formatting, so one drag cannot print a
  number the Python owner would not. It is fenced by the ``circuit math``
  sentinels because ``tests/test_controlled_circuit_template.py`` extracts it
  verbatim and runs it under Node against the Python owner: two implementations
  of one solve are allowed only while a test holds them equal.

Failure semantics are the owner's, not the page's: a swept value outside the
declared resistance range reports ``invalid`` and a singular system reports
``unknown``, and the page then shows dashes plus a sentence and no number at all.
The script never writes a reading it did not solve, never writes a learning fact,
and has no network, storage or cross-origin surface — the iframe runs it under
``sandbox="allow-scripts"`` with ``default-src 'none'``.
"""
from __future__ import annotations

import hashlib

CIRCUIT_SCRIPT = """(function () {
  "use strict";
  var node = document.getElementById("explainer-data");
  if (!node) { return; }
  var data = JSON.parse(node.textContent);

  function fill(template, values) {
    return String(template || "").replace(/\\{(\\w+)\\}/g, function (match, key) {
      if (!Object.prototype.hasOwnProperty.call(values, key)) { return ""; }
      return String(values[key]);
    });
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

  function readingsText() {
    var cells = document.querySelectorAll("[data-reading]");
    var parts = [];
    var index;
    for (index = 0; index < cells.length; index += 1) {
      parts.push(cells[index].getAttribute("data-reading") + " " +
        cells[index].textContent);
    }
    return parts.join("；");
  }

  function emitSnapshot(requestId) {
    var text = readingsText();
    var markdown = fill(data.snapshotTemplate, {
      title: data.title,
      label: data.snapshotLabel,
      readings: text
    });
    var snapshot = {
      step: 1,
      total: 1,
      label: data.snapshotLabel,
      text: text,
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
    window.parent.postMessage(
      { type: "zhifan:explainer-snapshot", snapshot: snapshot }, "*");
    window.parent.postMessage({
      type: "zhifan:explainer:snapshot",
      summary: markdown,
      snapshot: snapshot
    }, "*");
  }

  var snapshotButton = document.getElementById("snapshot");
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

  var titleNode = document.getElementById("title");
  if (titleNode) { titleNode.textContent = data.title; }
  var summaryNode = document.getElementById("summary");
  if (summaryNode) { summaryNode.textContent = data.summary; }

  if (data.status !== "valid") {
    reportHeight();
    return;
  }

  // --- circuit math: the twin of circuit_network.solve_circuit_network and of ---
  // --- the circuit_network_presentation readings; the parity test extracts the ---
  // --- bytes between the sentinels, so one drag cannot drift from the owner. ---
  var CIRCUIT_ZERO_TOLERANCE = 1e-12;
  var CIRCUIT_PIVOT_TOLERANCE = 1e-12;
  var CIRCUIT_MIN_RESISTANCE_OHMS = 0.001;
  var CIRCUIT_MAX_RESISTANCE_OHMS = 1000000;

  function circuitNumber(value) {
    var text = Number(value).toFixed(6);
    text = text.replace(/0+$/, "").replace(/\\.$/, "");
    if (text === "" || text === "-" || text === "-0") { return "0"; }
    return text;
  }

  function circuitSigned(value) {
    return Number(value) > 0 ? "+" + circuitNumber(value) : circuitNumber(value);
  }

  function circuitTidy(value) {
    return Math.abs(Number(value)) < CIRCUIT_ZERO_TOLERANCE ? 0 : Number(value);
  }

  function circuitSolveLinear(matrix, rhs) {
    var size = rhs.length;
    var augmented = [];
    var row;
    var column;
    var cell;
    for (row = 0; row < size; row += 1) {
      augmented.push(matrix[row].slice());
      augmented[row].push(rhs[row]);
    }
    var scale = 0;
    for (row = 0; row < size; row += 1) {
      for (cell = 0; cell < size; cell += 1) {
        if (Math.abs(matrix[row][cell]) > scale) {
          scale = Math.abs(matrix[row][cell]);
        }
      }
    }
    if (scale === 0) { return null; }
    var threshold = CIRCUIT_PIVOT_TOLERANCE * scale;
    for (column = 0; column < size; column += 1) {
      var pivot = column;
      for (row = column + 1; row < size; row += 1) {
        if (Math.abs(augmented[row][column]) > Math.abs(augmented[pivot][column])) {
          pivot = row;
        }
      }
      if (Math.abs(augmented[pivot][column]) <= threshold) { return null; }
      if (pivot !== column) {
        var swap = augmented[column];
        augmented[column] = augmented[pivot];
        augmented[pivot] = swap;
      }
      var pivotValue = augmented[column][column];
      for (row = column + 1; row < size; row += 1) {
        var factor = augmented[row][column] / pivotValue;
        if (factor === 0) { continue; }
        augmented[row][column] = 0;
        for (cell = column + 1; cell <= size; cell += 1) {
          augmented[row][cell] -= factor * augmented[column][cell];
        }
      }
    }
    var solution = [];
    for (row = size - 1; row >= 0; row -= 1) {
      var total = augmented[row][size];
      for (column = row + 1; column < size; column += 1) {
        total -= augmented[row][column] * solution[column];
      }
      solution[row] = total / augmented[row][row];
    }
    return solution;
  }

  function circuitReadings(payload, resistorId, valueOhms) {
    var resistance = Number(valueOhms);
    if (
      !isFinite(resistance) ||
      resistance < CIRCUIT_MIN_RESISTANCE_OHMS ||
      resistance > CIRCUIT_MAX_RESISTANCE_OHMS
    ) {
      return { status: "invalid" };
    }
    var circuit = {
      schema: payload.schema,
      nodes: payload.nodes,
      referenceNodeId: payload.referenceNodeId,
      sources: payload.sources,
      resistors: payload.resistors.map(function (resistor) {
        if (resistor.id !== resistorId) { return resistor; }
        return {
          id: resistor.id,
          fromNodeId: resistor.fromNodeId,
          toNodeId: resistor.toNodeId,
          resistanceOhms: resistance
        };
      })
    };
    var nodeIds = [];
    var nodeIndex = {};
    var nonReference = [];
    var index;
    for (index = 0; index < circuit.nodes.length; index += 1) {
      nodeIds.push(circuit.nodes[index].id);
    }
    var reference = circuit.referenceNodeId;
    for (index = 0; index < nodeIds.length; index += 1) {
      if (nodeIds[index] !== reference) {
        nodeIndex[nodeIds[index]] = nonReference.length;
        nonReference.push(nodeIds[index]);
      }
    }
    var sourceOffset = nonReference.length;
    var size = sourceOffset + circuit.sources.length;
    var matrix = [];
    var rhs = [];
    var row;
    var cell;
    for (row = 0; row < size; row += 1) {
      matrix.push([]);
      for (cell = 0; cell < size; cell += 1) { matrix[row].push(0); }
      rhs.push(0);
    }
    var resistor;
    for (index = 0; index < circuit.resistors.length; index += 1) {
      resistor = circuit.resistors[index];
      var conductance = 1 / Number(resistor.resistanceOhms);
      if (resistor.fromNodeId !== reference) {
        matrix[nodeIndex[resistor.fromNodeId]][nodeIndex[resistor.fromNodeId]] +=
          conductance;
        if (resistor.toNodeId !== reference) {
          matrix[nodeIndex[resistor.fromNodeId]][nodeIndex[resistor.toNodeId]] -=
            conductance;
        }
      }
      if (resistor.toNodeId !== reference) {
        matrix[nodeIndex[resistor.toNodeId]][nodeIndex[resistor.toNodeId]] +=
          conductance;
        if (resistor.fromNodeId !== reference) {
          matrix[nodeIndex[resistor.toNodeId]][nodeIndex[resistor.fromNodeId]] -=
            conductance;
        }
      }
    }
    var source;
    for (index = 0; index < circuit.sources.length; index += 1) {
      source = circuit.sources[index];
      var columnIndex = sourceOffset + index;
      if (source.positiveNodeId !== reference) {
        matrix[nodeIndex[source.positiveNodeId]][columnIndex] -= 1;
      }
      if (source.negativeNodeId !== reference) {
        matrix[nodeIndex[source.negativeNodeId]][columnIndex] += 1;
      }
      if (source.positiveNodeId !== reference) {
        matrix[columnIndex][nodeIndex[source.positiveNodeId]] += 1;
      }
      if (source.negativeNodeId !== reference) {
        matrix[columnIndex][nodeIndex[source.negativeNodeId]] -= 1;
      }
      rhs[columnIndex] = Number(source.voltageVolts);
    }
    var solved = circuitSolveLinear(matrix, rhs);
    if (solved === null) { return { status: "unknown" }; }
    var potentials = {};
    potentials[reference] = 0;
    for (index = 0; index < nodeIds.length; index += 1) {
      if (nodeIds[index] !== reference) {
        potentials[nodeIds[index]] =
          circuitTidy(solved[nodeIndex[nodeIds[index]]]);
      }
    }
    var sourceCurrents = {};
    for (index = 0; index < circuit.sources.length; index += 1) {
      sourceCurrents[circuit.sources[index].id] =
        circuitTidy(solved[sourceOffset + index]);
    }
    var residuals = {};
    for (index = 0; index < nodeIds.length; index += 1) {
      residuals[nodeIds[index]] = 0;
    }
    for (index = 0; index < circuit.resistors.length; index += 1) {
      resistor = circuit.resistors[index];
      var branchCurrent =
        (potentials[resistor.fromNodeId] - potentials[resistor.toNodeId]) /
        Number(resistor.resistanceOhms);
      residuals[resistor.fromNodeId] += branchCurrent;
      residuals[resistor.toNodeId] -= branchCurrent;
    }
    for (index = 0; index < circuit.sources.length; index += 1) {
      source = circuit.sources[index];
      residuals[source.positiveNodeId] -= sourceCurrents[source.id];
      residuals[source.negativeNodeId] += sourceCurrents[source.id];
    }
    var kclResidual = 0;
    for (index = 0; index < nodeIds.length; index += 1) {
      residuals[nodeIds[index]] = circuitTidy(residuals[nodeIds[index]]);
      if (Math.abs(residuals[nodeIds[index]]) > kclResidual) {
        kclResidual = Math.abs(residuals[nodeIds[index]]);
      }
    }
    var nodePotentials = {};
    for (index = 0; index < nodeIds.length; index += 1) {
      var display = circuitNumber(potentials[nodeIds[index]]) + " V";
      if (nodeIds[index] === reference) { display += "（参考地）"; }
      nodePotentials[nodeIds[index]] = display;
    }
    var sources = {};
    var deliveredTotal = 0;
    for (index = 0; index < circuit.sources.length; index += 1) {
      source = circuit.sources[index];
      var voltage = Number(source.voltageVolts);
      var current = sourceCurrents[source.id];
      var deliveredPower = circuitTidy(voltage * current);
      deliveredTotal += deliveredPower;
      sources[source.id] = {
        voltage: circuitNumber(voltage) + " V",
        currentOutOfPositiveTerminal: circuitSigned(current) + " A",
        deliveredPower: circuitNumber(deliveredPower) + " W"
      };
    }
    var resistors = {};
    var absorbedTotal = 0;
    for (index = 0; index < circuit.resistors.length; index += 1) {
      resistor = circuit.resistors[index];
      var resistanceOhms = Number(resistor.resistanceOhms);
      var drop = circuitTidy(
        potentials[resistor.fromNodeId] - potentials[resistor.toNodeId]
      );
      var currentAmps = circuitTidy(drop / resistanceOhms);
      var absorbedPower = circuitTidy(currentAmps * drop);
      absorbedTotal += absorbedPower;
      resistors[resistor.id] = {
        resistance: circuitNumber(resistanceOhms) + " Ω",
        current: circuitSigned(currentAmps) + " A",
        voltageDrop: circuitSigned(drop) + " V",
        powerAbsorbed: circuitNumber(absorbedPower) + " W",
        currentConvention: resistor.fromNodeId + " → " + resistor.toNodeId,
        actualDirection: currentAmps === 0
          ? resistor.fromNodeId + " 与 " + resistor.toNodeId + " 等电势（零电流）"
          : (currentAmps < 0 ? resistor.toNodeId : resistor.fromNodeId) +
            " → " +
            (currentAmps < 0 ? resistor.fromNodeId : resistor.toNodeId),
        arrowDirection: currentAmps > 0
          ? "forward"
          : (currentAmps < 0 ? "reverse" : "zero")
      };
    }
    var kvlResidual = 0;
    for (index = 0; index < circuit.sources.length; index += 1) {
      source = circuit.sources[index];
      var residual = circuitTidy(Math.abs(
        potentials[source.positiveNodeId] -
        potentials[source.negativeNodeId] -
        Number(source.voltageVolts)
      ));
      if (residual > kvlResidual) { kvlResidual = residual; }
    }
    var powerResidual = circuitTidy(Math.abs(deliveredTotal - absorbedTotal));
    return {
      status: "valid",
      readings: {
        nodePotentials: nodePotentials,
        sources: sources,
        resistors: resistors,
        kclResidual: circuitNumber(kclResidual) + " A",
        kvlResidual: circuitNumber(kvlResidual) + " V",
        powerResidual: circuitNumber(powerResidual) + " W"
      }
    };
  }
  // --- end circuit math ---

  function setReading(key, value) {
    var target = document.getElementById("reading-" + key);
    if (target) { target.textContent = value; }
  }

  function applyReadings(readings) {
    var circuit = data.circuit;
    var index;
    var identifier;
    var entry;
    for (index = 0; index < circuit.nodes.length; index += 1) {
      identifier = circuit.nodes[index].id;
      setReading("node-" + identifier, readings.nodePotentials[identifier]);
    }
    for (index = 0; index < circuit.sources.length; index += 1) {
      identifier = circuit.sources[index].id;
      entry = readings.sources[identifier];
      setReading("source-" + identifier + "-voltage", entry.voltage);
      setReading(
        "source-" + identifier + "-current", entry.currentOutOfPositiveTerminal
      );
      setReading("source-" + identifier + "-power", entry.deliveredPower);
    }
    for (index = 0; index < circuit.resistors.length; index += 1) {
      identifier = circuit.resistors[index].id;
      entry = readings.resistors[identifier];
      setReading("resistor-" + identifier + "-resistance", entry.resistance);
      setReading("resistor-" + identifier + "-current", entry.current);
      setReading("resistor-" + identifier + "-drop", entry.voltageDrop);
      setReading("resistor-" + identifier + "-power", entry.powerAbsorbed);
      setReading("resistor-" + identifier + "-direction", entry.actualDirection);
    }
    setReading("check-kcl", readings.kclResidual);
    setReading("check-kvl", readings.kvlResidual);
    setReading("check-power", readings.powerResidual);
  }

  function clearReadings() {
    var cells = document.querySelectorAll("[data-reading]");
    for (var index = 0; index < cells.length; index += 1) {
      cells[index].textContent = "—";
    }
  }

  var slider = document.getElementById("sweep");
  var sweepLabel = document.getElementById("sweep-value");
  var notice = document.getElementById("sweep-notice");

  function render() {
    var value = Number(slider.value);
    if (sweepLabel) { sweepLabel.textContent = circuitNumber(value) + " Ω"; }
    if (value === Number(data.sweep.valueOhms)) {
      applyReadings(data.readings);
      if (notice) { notice.textContent = ""; }
      reportHeight();
      return;
    }
    var solved = circuitReadings(data.circuit, data.sweep.resistorId, value);
    if (solved.status !== "valid") {
      clearReadings();
      if (notice) {
        notice.textContent = solved.status === "unknown"
          ? "R = " + circuitNumber(value) +
            " Ω 时网络方程奇异，没有唯一解；本页不给出读数。"
          : "R = " + circuitNumber(value) + " Ω 超出可求解范围；本页不给出读数。";
      }
      reportHeight();
      return;
    }
    applyReadings(solved.readings);
    if (notice) { notice.textContent = ""; }
    reportHeight();
  }

  if (slider) {
    slider.addEventListener("input", render);
    if (sweepLabel) {
      sweepLabel.textContent = circuitNumber(Number(slider.value)) + " Ω";
    }
  }
  reportHeight();
})();
"""

CIRCUIT_SCRIPT_SHA256 = hashlib.sha256(CIRCUIT_SCRIPT.encode("utf-8")).hexdigest()
