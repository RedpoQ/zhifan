(function () {
  "use strict";
  var node = document.getElementById("explainer-data");
  if (!node) { return; }
  var data = JSON.parse(node.textContent);
  var slider = document.getElementById("step");
  var stepLabel = document.getElementById("step-label");
  var panelTitle = document.getElementById("panel-title");
  var panelText = document.getElementById("panel-text");
  var panelPage = document.getElementById("panel-page");

  function render() {
    var index = Number(slider.value) - 1;
    var step = data.steps[index];
    stepLabel.textContent = (index + 1) + " / " + data.steps.length;
    panelTitle.textContent = step.label;
    panelText.textContent = step.text;
    panelPage.textContent = step.page === null ? "" : "原文 p." + step.page;
  }

  slider.addEventListener("input", render);

  document.getElementById("title").textContent = data.title;
  document.getElementById("summary").textContent = data.summary;

  function fill(template, values) {
    return template.replace(/\{(\w+)\}/g, function (match, key) {
      return Object.prototype.hasOwnProperty.call(values, key) ? String(values[key]) : "";
    });
  }

  function reportHeight() {
    window.parent.postMessage(
      { type: "zhifan:explainer-height", height: document.body.scrollHeight },
      "*"
    );
  }

  document.getElementById("snapshot").addEventListener("click", function () {
    var index = Number(slider.value) - 1;
    var step = data.steps[index];
    var markdown = fill(data.snapshotTemplate, {
      title: data.title,
      step: index + 1,
      total: data.steps.length,
      label: step.label,
      text: step.text
    });
    var snapshot = {
      step: index + 1,
      total: data.steps.length,
      label: step.label,
      text: step.text,
      page: step.page,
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
  });

  window.addEventListener("load", reportHeight);
  window.addEventListener("resize", reportHeight);
  render();
  reportHeight();
})();
