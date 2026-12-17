"""Frozen-runtime formula, intersection and vector readout blocks (#132, #886)."""

from __future__ import annotations

GENERIC_SCRIPT_FORMULA = """  // --- generic formula ---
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

  function genericVectorReadings(x, y, angleUnit) {
    var magnitude = Math.sqrt(x * x + y * y);
    var angle = Math.atan2(y, x);
    if (angleUnit === "deg") { angle = angle * 180 / Math.PI; }
    return [magnitude, angle];
  }

  function genericRelationIntersections(
    expressionA, expressionB, xVariable, values, domain
  ) {
    var samples = 96;
    var epsilon = 1e-9;
    var xMin = domain.xMin;
    var xMax = domain.xMax;
    var yMin = domain.yMin;
    var yMax = domain.yMax;
    function scopeAt(x) {
      var scope = {};
      for (var key in values) {
        if (Object.prototype.hasOwnProperty.call(values, key)) {
          scope[key] = values[key];
        }
      }
      scope[xVariable] = x;
      return scope;
    }
    function diffAt(x) {
      var scope = scopeAt(x);
      var a = genericFormulaEvaluate(expressionA, scope);
      var b = genericFormulaEvaluate(expressionB, scope);
      if (a === null || b === null) { return null; }
      return a - b;
    }
    function valueAt(x) {
      return genericFormulaEvaluate(expressionA, scopeAt(x));
    }
    var found = [];
    function addPoint(x) {
      var y = valueAt(x);
      if (y === null || !isFinite(y) || y < yMin || y > yMax) { return; }
      for (var index = 0; index < found.length; index += 1) {
        if (
          Math.abs(found[index][0] - x) < 1e-6 &&
          Math.abs(found[index][1] - y) < 1e-6
        ) { return; }
      }
      if (found.length < 4) { found.push([x, y]); }
    }
    var prevX = null;
    var prevDiff = null;
    for (var sample = 0; sample <= samples; sample += 1) {
      var x = xMin + (xMax - xMin) * sample / samples;
      var current = diffAt(x);
      if (current === null) {
        prevX = null;
        prevDiff = null;
        continue;
      }
      if (Math.abs(current) <= epsilon) {
        addPoint(x);
      } else if (
        prevDiff !== null && ((prevDiff < 0) !== (current < 0))
      ) {
        var low = prevX === null ? x : prevX;
        var high = x;
        var lowDiff = prevDiff;
        var valid = true;
        for (var step = 0; step < 48; step += 1) {
          var middle = (low + high) / 2;
          var middleDiff = diffAt(middle);
          if (middleDiff === null) { valid = false; break; }
          if (
            middleDiff === 0 ||
            ((middleDiff < 0) === (lowDiff < 0))
          ) {
            low = middle;
            lowDiff = middleDiff;
          } else {
            high = middle;
          }
        }
        if (valid) { addPoint((low + high) / 2); }
      }
      prevX = x;
      prevDiff = current;
    }
    return found;
  }
  // --- end generic formula ---
"""

