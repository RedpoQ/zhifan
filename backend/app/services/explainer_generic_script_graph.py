"""Frozen-runtime relation and vector rendering branches (#132, #886)."""

from __future__ import annotations

GENERIC_SCRIPT_GRAPH = """  } else if (kind === "relation") {
    var relationScene = scene;
    var relationVariables = relationScene.variables || [];
    var relationReadouts = relationScene.readouts || [];
    var relationSeries = relationScene.series || [];
    var relationKeypoints = relationScene.keypoints || [];
    var relationDomain = relationScene.domain;
    var relationPlot = relationScene.plot;
    var relationPrimaryId = relationPlot.id || "main";
    var relationPlotWidth = 720 - 48 * 2;
    var relationPlotHeight = 360 - 48 * 2;
    function relationPixelX(value) {
      return 48 + (value - relationDomain.xMin) /
        (relationDomain.xMax - relationDomain.xMin) * relationPlotWidth;
    }
    function relationPixelY(value) {
      return 48 + (relationDomain.yMax - value) /
        (relationDomain.yMax - relationDomain.yMin) * relationPlotHeight;
    }
    function relationCurveExpression(curveId) {
      if (curveId === relationPrimaryId) { return relationPlot.expression; }
      for (var curveIndex = 0; curveIndex < relationSeries.length; curveIndex += 1) {
        if (relationSeries[curveIndex].id === curveId) {
          return relationSeries[curveIndex].expression;
        }
      }
      return null;
    }
    function relationKeypointText(points) {
      if (!points || points.length === 0) { return "无交点"; }
      var pointParts = [];
      for (var pointIndex = 0; pointIndex < points.length; pointIndex += 1) {
        pointParts.push(
          "x = " + genericFormatNumber(points[pointIndex][0]) +
          ", y = " + genericFormatNumber(points[pointIndex][1])
        );
      }
      return pointParts.join("；");
    }
    function relationDiamond(pixelXValue, pixelYValue) {
      return (
        genericCoord(pixelXValue) + "," + genericCoord(pixelYValue - 5) + " " +
        genericCoord(pixelXValue + 5) + "," + genericCoord(pixelYValue) + " " +
        genericCoord(pixelXValue) + "," + genericCoord(pixelYValue + 5) + " " +
        genericCoord(pixelXValue - 5) + "," + genericCoord(pixelYValue)
      );
    }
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
      for (cursor = 0; cursor < relationSeries.length; cursor += 1) {
        var seriesCurve = document.getElementById(
          "relation-curve-" + relationSeries[cursor].id
        );
        if (seriesCurve) {
          seriesCurve.setAttribute(
            "d",
            genericRelationPath(
              relationSeries[cursor].expression,
              relationPlot.xVariable,
              values,
              relationDomain
            )
          );
        }
      }
      for (cursor = 0; cursor < relationReadouts.length; cursor += 1) {
        readout = relationReadouts[cursor];
        result = genericFormulaEvaluate(readout.expression, values);
        var readoutUnit = readout.unit ? " " + readout.unit : "";
        document.getElementById("readout-" + readout.id).textContent =
          result === null ? "—" : (genericFormatNumber(result) + readoutUnit);
      }
      for (cursor = 0; cursor < relationKeypoints.length; cursor += 1) {
        var keypoint = relationKeypoints[cursor];
        var expressionLeft = relationCurveExpression(keypoint.curves[0]);
        var expressionRight = relationCurveExpression(keypoint.curves[1]);
        var points = (
          expressionLeft === null || expressionRight === null
        ) ? [] : genericRelationIntersections(
          expressionLeft,
          expressionRight,
          relationPlot.xVariable,
          values,
          relationDomain
        );
        for (var markerIndex = 0; markerIndex < 4; markerIndex += 1) {
          var markerGroup = document.getElementById(
            "relation-keypoint-" + keypoint.id + "-" + markerIndex
          );
          var markerDot = document.getElementById(
            "relation-keypoint-dot-" + keypoint.id + "-" + markerIndex
          );
          var markerText = document.getElementById(
            "relation-keypoint-text-" + keypoint.id + "-" + markerIndex
          );
          if (markerIndex < points.length) {
            var pixelXValue = relationPixelX(points[markerIndex][0]);
            var pixelYValue = relationPixelY(points[markerIndex][1]);
            if (markerGroup) {
              markerGroup.setAttribute("visibility", "visible");
            }
            if (markerDot) {
              markerDot.setAttribute(
                "points", relationDiamond(pixelXValue, pixelYValue)
              );
            }
            if (markerText) {
              markerText.setAttribute("x", genericCoord(pixelXValue + 8));
              markerText.setAttribute("y", genericCoord(pixelYValue - 6));
            }
          } else if (markerGroup) {
            markerGroup.setAttribute("visibility", "hidden");
          }
        }
        var valueNode = document.getElementById(
          "relation-keypoint-value-" + keypoint.id
        );
        if (valueNode) {
          valueNode.textContent = relationKeypointText(points);
        }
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
      for (cursor = 0; cursor < relationKeypoints.length; cursor += 1) {
        var snapshotKeypoint = relationKeypoints[cursor];
        var snapshotLeft = relationCurveExpression(snapshotKeypoint.curves[0]);
        var snapshotRight = relationCurveExpression(snapshotKeypoint.curves[1]);
        var snapshotPoints = (
          snapshotLeft === null || snapshotRight === null
        ) ? [] : genericRelationIntersections(
          snapshotLeft,
          snapshotRight,
          relationPlot.xVariable,
          values,
          relationDomain
        );
        parts.push(
          snapshotKeypoint.label + " " + relationKeypointText(snapshotPoints)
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
  } else if (kind === "vector") {
    var vectorScene = scene;
    var vectorVariables = vectorScene.variables || [];
    var vectorSpec = vectorScene.vector;
    var vectorDomain = vectorScene.domain;
    var vectorPlotWidth = 720 - 48 * 2;
    var vectorPlotHeight = 360 - 48 * 2;
    function vectorPixelX(value) {
      return 48 + (value - vectorDomain.xMin) /
        (vectorDomain.xMax - vectorDomain.xMin) * vectorPlotWidth;
    }
    function vectorPixelY(value) {
      return 48 + (vectorDomain.yMax - value) /
        (vectorDomain.yMax - vectorDomain.yMin) * vectorPlotHeight;
    }
    function vectorArrowPoints(originX, originY, tipX, tipY) {
      var deltaX = tipX - originX;
      var deltaY = tipY - originY;
      var length = Math.sqrt(deltaX * deltaX + deltaY * deltaY);
      var unitX = 1;
      var unitY = 0;
      if (length > 1e-9) {
        unitX = deltaX / length;
        unitY = deltaY / length;
      }
      var perpX = -unitY;
      var perpY = unitX;
      var baseX = tipX - unitX * 10;
      var baseY = tipY - unitY * 10;
      var leftX = baseX + perpX * 5;
      var leftY = baseY + perpY * 5;
      var rightX = baseX - perpX * 5;
      var rightY = baseY - perpY * 5;
      return (
        genericCoord(tipX) + "," + genericCoord(tipY) + " " +
        genericCoord(leftX) + "," + genericCoord(leftY) + " " +
        genericCoord(rightX) + "," + genericCoord(rightY)
      );
    }
    function vectorValues() {
      var values = {};
      var cursor;
      var variable;
      for (cursor = 0; cursor < vectorVariables.length; cursor += 1) {
        variable = vectorVariables[cursor];
        values[variable.id] = Number(
          document.getElementById("var-" + variable.id).value
        );
      }
      return values;
    }
    var vectorRender = function () {
      var values = vectorValues();
      var cursor;
      var variable;
      for (cursor = 0; cursor < vectorVariables.length; cursor += 1) {
        variable = vectorVariables[cursor];
        var varUnit = variable.unit ? " " + variable.unit : "";
        document.getElementById("var-value-" + variable.id).textContent =
          genericFormatNumber(values[variable.id]) + varUnit;
      }
      var xValue = values[vectorSpec.xVariable];
      var yValue = values[vectorSpec.yVariable];
      var originX = vectorPixelX(0);
      var originY = vectorPixelY(0);
      var tipX = vectorPixelX(xValue);
      var tipY = vectorPixelY(yValue);
      var compX = document.getElementById("vector-comp-x");
      var compY = document.getElementById("vector-comp-y");
      var arrowLine = document.getElementById("vector-arrow-line");
      var arrowHead = document.getElementById("vector-arrow-head");
      if (compX) {
        compX.setAttribute("x1", genericCoord(originX));
        compX.setAttribute("y1", genericCoord(originY));
        compX.setAttribute("x2", genericCoord(tipX));
        compX.setAttribute("y2", genericCoord(originY));
      }
      if (compY) {
        compY.setAttribute("x1", genericCoord(tipX));
        compY.setAttribute("y1", genericCoord(originY));
        compY.setAttribute("x2", genericCoord(tipX));
        compY.setAttribute("y2", genericCoord(tipY));
      }
      if (arrowLine) {
        arrowLine.setAttribute("x1", genericCoord(originX));
        arrowLine.setAttribute("y1", genericCoord(originY));
        arrowLine.setAttribute("x2", genericCoord(tipX));
        arrowLine.setAttribute("y2", genericCoord(tipY));
      }
      if (arrowHead) {
        arrowHead.setAttribute(
          "points", vectorArrowPoints(originX, originY, tipX, tipY)
        );
      }
      var readings = genericVectorReadings(
        xValue, yValue, vectorSpec.angleUnit
      );
      var angleSuffix = vectorSpec.angleUnit === "deg" ? "°" : " rad";
      var magnitudeNode = document.getElementById("vector-magnitude");
      var angleNode = document.getElementById("vector-angle");
      if (magnitudeNode) {
        magnitudeNode.textContent = genericFormatNumber(readings[0]);
      }
      if (angleNode) {
        angleNode.textContent =
          genericFormatNumber(readings[1]) + angleSuffix;
      }
      reportHeight();
    };

    currentSnapshot = function () {
      var values = vectorValues();
      var pairs = [];
      var cursor;
      var variable;
      for (cursor = 0; cursor < vectorVariables.length; cursor += 1) {
        variable = vectorVariables[cursor];
        var varUnit = variable.unit ? " " + variable.unit : "";
        pairs.push(
          variable.label + "=" +
            genericFormatNumber(values[variable.id]) + varUnit
        );
      }
      var readings = genericVectorReadings(
        values[vectorSpec.xVariable],
        values[vectorSpec.yVariable],
        vectorSpec.angleUnit
      );
      var suffix = vectorSpec.angleUnit === "deg" ? "°" : " rad";
      var text = pairs.join(", ") +
        "｜模长 |v| " + genericFormatNumber(readings[0]) +
        "｜夹角 θ " + genericFormatNumber(readings[1]) + suffix;
      return {
        title: data.title,
        step: 1,
        total: 1,
        label: "当前向量",
        text: text,
        page: null
      };
    };

    for (var vectorCursor = 0; vectorCursor < vectorVariables.length;
      vectorCursor += 1) {
      document
        .getElementById("var-" + vectorVariables[vectorCursor].id)
        .addEventListener("input", vectorRender);
    }
    var resetVectorButton = document.getElementById("reset-vars");
    if (resetVectorButton) {
      resetVectorButton.addEventListener("click", function () {
        var resetIndex;
        for (resetIndex = 0; resetIndex < vectorVariables.length;
          resetIndex += 1) {
          document.getElementById(
            "var-" + vectorVariables[resetIndex].id
          ).value = String(vectorVariables[resetIndex].value);
        }
        vectorRender();
      });
    }
    vectorRender();
  }

"""

