"""The one executable script the controlled circuit template iframe runs (#1174).

This module owns **every byte** of the circuit template's JavaScript, exactly as
:mod:`app.services.explainer_demo_script` owns the demo shapes'. It is a frozen
constant: the template interpolates it and nothing else, so a changed script is a
visible diff rather than a widening of what an answer can make the page do. Model
text never reaches it — the script reads the declarative ``explainer-data`` JSON
node the template writes.

The script **computes and formats nothing**. Every reading string it writes into
the page was produced by the circuit owners on the Python side and shipped in the
data node's ``frames``; the slider only selects a frame and inserts its strings.
That is deliberate: ``f"{value:.6f}"`` rounds half to even and JavaScript's
``toFixed`` rounds half away from zero, so a second formatter in the browser
would print a different string than the owner for a value such as
``122.0703125`` (``122.070312`` against ``122.070313``). With no arithmetic and no
number formatting here, that class of drift cannot exist.

What is left is the DOM half: report height to the host frame protocol, fill the
title and summary, write one frame's reading cells, clear them with dashes and a
sentence when a frame is not solvable, and emit the existing
``zhifan:explainer-snapshot`` / ``zhifan:explainer:snapshot`` messages. A frame
that the owner classified as ``invalid`` or ``unknown`` carries no readings at
all, so the page cannot show a number it was not given.

The script never writes a learning fact and has no network, storage or
cross-origin surface — the iframe runs it under ``sandbox="allow-scripts"`` with
``default-src 'none'``.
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

  function readingRows() {
    return document.querySelectorAll("li.reading");
  }

  function readingsText() {
    var rows = readingRows();
    var parts = [];
    var index;
    var label;
    var cell;
    for (index = 0; index < rows.length; index += 1) {
      label = rows[index].querySelector("strong");
      cell = rows[index].querySelector("span");
      parts.push(
        (label ? label.textContent : "") + " " + (cell ? cell.textContent : "")
      );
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

  function setReading(key, value) {
    var target = document.getElementById("reading-" + key);
    if (target) { target.textContent = value; }
  }

  function applyReadings(readings) {
    var index;
    var identifier;
    var entry;
    var nodeIds = Object.keys(readings.nodePotentials);
    for (index = 0; index < nodeIds.length; index += 1) {
      identifier = nodeIds[index];
      setReading("node-" + identifier, readings.nodePotentials[identifier]);
    }
    var sourceIds = Object.keys(readings.sources);
    for (index = 0; index < sourceIds.length; index += 1) {
      identifier = sourceIds[index];
      entry = readings.sources[identifier];
      setReading("source-" + identifier + "-voltage", entry.voltage);
      setReading(
        "source-" + identifier + "-current", entry.currentOutOfPositiveTerminal
      );
      setReading("source-" + identifier + "-power", entry.deliveredPower);
    }
    var resistorIds = Object.keys(readings.resistors);
    for (index = 0; index < resistorIds.length; index += 1) {
      identifier = resistorIds[index];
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
    var rows = readingRows();
    var cell;
    for (var index = 0; index < rows.length; index += 1) {
      cell = rows[index].querySelector("span");
      if (cell) { cell.textContent = "—"; }
    }
  }

  var slider = document.getElementById("sweep");
  var sweepLabel = document.getElementById("sweep-value");
  var notice = document.getElementById("sweep-notice");

  function currentFrame() {
    var frames = data.frames || [];
    if (!frames.length) { return null; }
    var index = slider ? Number(slider.value) : 0;
    if (!(index >= 0 && index < frames.length)) { return frames[0]; }
    return frames[index];
  }

  function render() {
    var frame = currentFrame();
    if (!frame) { return; }
    if (sweepLabel) { sweepLabel.textContent = frame.label; }
    if (frame.status === "valid" && frame.readings) {
      applyReadings(frame.readings);
      if (notice) { notice.textContent = ""; }
    } else {
      clearReadings();
      if (notice) {
        notice.textContent = frame.reasonCode
          ? "该阻值下电路状态为 " + frame.reasonCode + "，本页不给出任何读数。"
          : "该阻值下电路没有唯一解，本页不给出任何读数。";
      }
    }
    reportHeight();
  }

  if (slider) { slider.addEventListener("input", render); }
  render();
})();
"""

CIRCUIT_SCRIPT_SHA256 = hashlib.sha256(CIRCUIT_SCRIPT.encode("utf-8")).hexdigest()
