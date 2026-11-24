/**
 * Measurements behind the numbers quoted in README.md.
 *
 * Run through experiments/ari-plot/run.sh so the output is teed into .logs/.
 * The reference compiler is the baseline; it needs a normal Node process (the
 * experiment's no-codegen proof runs separately).
 */

import { performance } from 'node:perf_hooks';
import { toGlsl } from '../reference/compile/glsl.ts';
import { toJs } from '../reference/compile/js.ts';
import { inlineFunctions } from '../reference/compile/inline.ts';
import { parsePlot } from '../reference/language/parse.ts';
import type { Scope } from '../reference/compile/types.ts';
import type { Expr } from '../reference/language/types.ts';
import { interpret, ResourceLimitError } from '../src/interpreter.ts';
import { interpreterScopeOf } from '../src/document.ts';
import { contour, differenceField, fieldOf, midpointDistance, rayMarchIso } from '../src/field.ts';
import { DEFAULT_STATIC_LIMITS, validateStatic } from '../src/static-check.ts';
import { parse, randomExpression, rng, samplePoints } from '../test/testutil.ts';

function countNodes(expr: Expr): number {
  switch (expr.kind) {
    case 'number':
    case 'name': return 1;
    case 'unary':
    case 'abs': return 1 + countNodes(expr.arg);
    case 'binary': return 1 + countNodes(expr.left) + countNodes(expr.right);
    case 'call': return 1 + expr.args.reduce((sum, arg) => sum + countNodes(arg), 0);
  }
}

function best(runs: number, run: () => void): number {
  let bestMs = Infinity;
  for (let index = 0; index < runs; index += 1) {
    const started = performance.now();
    run();
    bestMs = Math.min(bestMs, performance.now() - started);
  }
  return bestMs;
}

const report: Record<string, unknown> = { node: process.version };

// 1. Bit-identical differential over generated expressions.
{
  const scope: Scope = { parameters: { a: 2, b: -0.5, c: 3 }, functions: { f: { params: ['t'], body: parse('t^2 + a', ['t']) } } };
  const random = rng(0x5eed);
  let comparisons = 0;
  let mismatches = 0;
  for (let index = 0; index < 4000; index += 1) {
    const expr = randomExpression(random, 2 + Math.floor(random() * 4), ['x', 'y', 'a', 'b', 'c'], ['f']);
    const compiled = toJs(expr, ['x', 'y'], scope);
    const program = interpret(expr, ['x', 'y'], scope);
    for (const [x, y] of samplePoints) {
      comparisons += 1;
      if (!Object.is(program.evaluate(x, y), compiled.evaluate(x, y))) mismatches += 1;
    }
  }
  report.randomDifferential = { expressions: 4000, comparisons, mismatches };
}

// 2. Throughput of a typical curve expression.
{
  const source = 'sin(x) cos(x) + x^2 - a x + k';
  const scope: Scope = { parameters: { a: 2, k: 1.5 }, functions: {} };
  const expr = parse(source, ['x']);
  const compiled = toJs(expr, ['x'], scope);
  const program = interpret(expr, ['x'], scope);
  const points = Array.from({ length: 60_000 }, (_, index) => -10 + 20 * index / 60_000);
  let sink = 0;
  const compiledMs = best(5, () => { for (const x of points) sink += compiled.evaluate(x); });
  const interpretedMs = best(5, () => { for (const x of points) sink += program.evaluate(x); });
  report.throughput = {
    expression: source,
    nodes: countNodes(expr),
    probes: points.length,
    compiledMs: +compiledMs.toFixed(2),
    interpretedMs: +interpretedMs.toFixed(2),
    interpreterOverhead: +(interpretedMs / compiledMs).toFixed(2),
    nsPerNode: +(interpretedMs * 1e6 / (points.length * countNodes(expr))).toFixed(1),
    sink: Number.isFinite(sink),
  };
}

// 3. Sample workloads from the real package.
{
  const grid = 96;
  const document = parsePlot('a = 1.5\nz = x^2 - y^2 for x in [-2, 2], y in [-2, 2]\nx^2 + y^2 + z^2 = a^2\n(u, v, sin(u) cos(v)) for u in [-2, 2], v in [-2, 2]');
  const scope = interpreterScopeOf(document);
  const surface = document.statements.find(statement => statement.type === 'explicit');
  const parametric = document.statements.find(statement => statement.type === 'parametric');
  const implicit = document.statements.find(statement => statement.type === 'implicit');
  if (!surface || surface.type !== 'explicit' || !parametric || parametric.type !== 'parametric' || !implicit || implicit.type !== 'implicit') {
    throw new Error('unexpected document shape');
  }
  const surfaceCompiled = toJs(surface.body, ['x', 'y'], scope);
  const surfaceInterpreted = interpret(surface.body, ['x', 'y'], scope);
  let sink = 0;
  const surfaceMs = (evaluate: (x: number, y: number) => number): number => best(3, () => {
    for (let j = 0; j <= grid; j += 1) for (let i = 0; i <= grid; i += 1) sink += evaluate(-2 + 4 * i / grid, -2 + 4 * j / grid);
  });
  const parametricCompiled = parametric.components.map(component => toJs(component, ['u', 'v'], scope));
  const parametricInterpreted = parametric.components.map(component => interpret(component, ['u', 'v'], scope));
  const parametricMs = (evaluate: Array<{ evaluate: (...values: number[]) => number }>): number => best(3, () => {
    for (let j = 0; j <= grid; j += 1) for (let i = 0; i <= grid; i += 1) {
      const u = -2 + 4 * i / grid, v = -2 + 4 * j / grid;
      for (const component of evaluate) sink += component.evaluate(u, v);
    }
  });

  const fieldExpr = differenceField(implicit.left, implicit.right);
  const fieldJs = fieldOf(fieldExpr, ['x', 'y', 'z'], scope);
  const fieldGlsl = fieldOf(fieldExpr, ['x', 'y', 'z'], scope, { mode: 'glsl' });
  const rayMs = (field: (...values: number[]) => number): number => best(3, () => {
    for (let index = 0; index < 40; index += 1) {
      const angle = 2 * Math.PI * index / 40;
      rayMarchIso(field, [3, 2.5, 2], [-3 + Math.cos(angle) * 0.3, -2.5 + Math.sin(angle) * 0.2, -2 + (index % 5) * 0.1],
        { min: [-1.5, -1.5, -1.5], max: [1.5, 1.5, 1.5] });
    }
  });

  // Slider-style replot: two sampled curves (60k probe budget each) and one
  // implicit field (96x96), all re-evaluated when a parameter changes.
  const curves = ['sin(a x) cos(x / 3)', 'x^3 - a x + 1'].map(source => interpret(parse(source, ['x']), ['x'], scope));
  const replot = (run: (curve: number, x: number) => number): number => best(3, () => {
    for (let curve = 0; curve < curves.length; curve += 1) {
      for (let index = 0; index < 60_000; index += 1) sink += run(curve, -10 + 20 * index / 60_000);
    }
  });
  const replotMs = replot((curve, x) => curves[curve].evaluate(x));

  report.workloads = {
    sliderReplot: { evaluations: 2 * 60_000, interpretedMs: +replotMs.toFixed(1), nodesPerCurve: curves.map(curve => curve.stats.maxNodesPerEvaluation) },
    explicitSurface: { points: (grid + 1) ** 2, compiledMs: +surfaceMs(surfaceCompiled.evaluate).toFixed(2), interpretedMs: +surfaceMs(surfaceInterpreted.evaluate).toFixed(2) },
    parametricSurface: { points: (grid + 1) ** 2, compiledMs: +parametricMs(parametricCompiled).toFixed(2), interpretedMs: +parametricMs(parametricInterpreted).toFixed(2) },
    implicit2dFieldJs: { samples: (grid + 1) ** 2, ms: +best(3, () => {
      for (let j = 0; j <= grid; j += 1) for (let i = 0; i <= grid; i += 1) fieldJs(-1.5 + 3 * i / grid, -1.5 + 3 * j / grid, 0);
    }).toFixed(2) },
    implicit2dFieldGlsl: { samples: (grid + 1) ** 2, ms: +best(3, () => {
      for (let j = 0; j <= grid; j += 1) for (let i = 0; i <= grid; i += 1) fieldGlsl(-1.5 + 3 * i / grid, -1.5 + 3 * j / grid, 0);
    }).toFixed(2) },
    implicit3dRays: { rays: 40, jsMs: +rayMs(fieldJs).toFixed(2), glslMs: +rayMs(fieldGlsl).toFixed(2) },
    sinkFinite: Number.isFinite(sink),
  };
}

// 4. Geometric error of the CPU replay.
{
  const grid = 96;
  const radial = (x: number, y: number): number => Math.abs(Math.hypot(x, y) - 1);
  const circle = fieldOf(parse('x^2 + y^2 - 1', ['x', 'y']), ['x', 'y'], { parameters: {}, functions: {} });
  const circleGlsl = fieldOf(parse('x^2 + y^2 - 1', ['x', 'y']), ['x', 'y'], { parameters: {}, functions: {} }, { mode: 'glsl' });
  const rect = { minX: -1.5, minY: -1.5, maxX: 1.5, maxY: 1.5 };
  const js = contour(circle, rect, grid, grid);
  const glsl = contour(circleGlsl, rect, grid, grid);
  const stats = (segments: typeof js.segments): { max: number; mean: number } => {
    const errors = segments.map(segment => midpointDistance(segment, radial));
    return { max: +Math.max(...errors).toExponential(2), mean: +(errors.reduce((a, b) => a + b, 0) / errors.length).toExponential(2) };
  };
  const float32Delta = js.segments.map((segment, index) => {
    const other = glsl.segments[index];
    return other ? Math.hypot(segment.ax - other.ax, segment.ay - other.ay) : 0;
  });
  report.geometry = {
    cellSize: +(3 / grid).toFixed(5),
    circleSegments: js.segments.length,
    circleJs: stats(js.segments),
    circleGlsl: stats(glsl.segments),
    maxFloat32SegmentShift: +Math.max(...float32Delta).toExponential(2),
  };

  const sphere = fieldOf(parse('x^2 + y^2 + z^2 - 1', ['x', 'y', 'z']), ['x', 'y', 'z'], { parameters: {}, functions: {} });
  const sphereGlsl = fieldOf(parse('x^2 + y^2 + z^2 - 1', ['x', 'y', 'z']), ['x', 'y', 'z'], { parameters: {}, functions: {} }, { mode: 'glsl' });
  const origin: [number, number, number] = [3, 2.5, 2];
  let worstJs = 0, worstGlsl = 0, hits = 0;
  for (let index = 0; index < 40; index += 1) {
    const angle = 2 * Math.PI * index / 40;
    const direction: [number, number, number] = [-3 + Math.cos(angle) * 0.3, -2.5 + Math.sin(angle) * 0.2, -2 + (index % 5) * 0.1];
    const length = Math.hypot(...direction);
    const d: [number, number, number] = [direction[0] / length, direction[1] / length, direction[2] / length];
    const b = 2 * (origin[0] * d[0] + origin[1] * d[1] + origin[2] * d[2]);
    const c = origin[0] ** 2 + origin[1] ** 2 + origin[2] ** 2 - 1;
    const expected = (-b - Math.sqrt(b * b - 4 * c)) / 2;
    const hit = rayMarchIso(sphere, origin, direction, { min: [-1.2, -1.2, -1.2], max: [1.2, 1.2, 1.2] });
    const hitGlsl = rayMarchIso(sphereGlsl, origin, direction, { min: [-1.2, -1.2, -1.2], max: [1.2, 1.2, 1.2] });
    if (hit === null || hitGlsl === null) continue;
    hits += 1;
    worstJs = Math.max(worstJs, Math.abs(hit - expected));
    worstGlsl = Math.max(worstGlsl, Math.abs(hitGlsl - expected));
  }
  report.implicit3d = { hits, worstJs: +worstJs.toExponential(2), worstGlsl: +worstGlsl.toExponential(2) };
}

// 5. Static pre-evaluation validation.
{
  const typical = parse('sin(a x) cos(x / 3) + x^2 - f(x)', ['x'], [['f', 1]]);
  const scope: Scope = { parameters: { a: 2 }, functions: { f: { params: ['t'], body: parse('t^2 + 1', ['t']) } } };
  const typicalReport = validateStatic(typical, scope.functions);
  const typicalMs = best(50, () => { validateStatic(typical, scope.functions); });

  // Just under the per-AST node cap, shallow enough to be legal.
  let nearCap: Expr = { kind: 'name', name: 'x' };
  while (countNodes(nearCap) + 2 <= DEFAULT_STATIC_LIMITS.maxAstNodes) {
    nearCap = { kind: 'binary', op: '+', left: { kind: 'number', value: 1 }, right: nearCap };
  }
  const nearCapLimits = { ...DEFAULT_STATIC_LIMITS, maxAstDepth: Infinity };
  const nearCapMs = best(20, () => { validateStatic(nearCap, {}, nearCapLimits); });

  let overDeep: Expr = { kind: 'name', name: 'x' };
  for (let index = 0; index < 20_000; index += 1) overDeep = { kind: 'binary', op: '+', left: { kind: 'number', value: 1 }, right: overDeep };
  const started = performance.now();
  let rejection = 'none';
  try { validateStatic(overDeep, {}); } catch (error) { rejection = error instanceof ResourceLimitError ? error.kind : String(error); }
  const rejectMs = performance.now() - started;

  report.static = {
    defaults: DEFAULT_STATIC_LIMITS,
    typical: { asts: typicalReport.asts, totalNodes: typicalReport.totalNodes, deepest: typicalReport.deepest, us: +(typicalMs * 1000).toFixed(1) },
    nearCap: { nodes: countNodes(nearCap), us: +(nearCapMs * 1000).toFixed(1) },
    overDeep: { depth: 20_000, rejectedAs: rejection, ms: +rejectMs.toFixed(1) },
  };
}

// 6. Limits.
{
  const functions: Scope['functions'] = { f0: { params: ['x'], body: parse('x + 1', ['x']) } };
  const rows: Array<Record<string, unknown>> = [];
  for (let level = 1; level <= 12; level += 1) {
    const inner = `f${level - 1}`;
    functions[`f${level}`] = { params: ['x'], body: parse(`${inner}(${inner}(x))`, ['x'], [[inner, 1]]) };
  }
  for (const levels of [4, 6, 8, 10, 12]) {
    const names = Array.from({ length: levels + 1 }, (_, index) => [`f${index}`, 1] as [string, number]);
    const expr = parse(`f${levels}(1)`, [], names);
    const inlinedNodes = countNodes(inlineFunctions(expr, functions));
    let reference = 'ok';
    let referenceMs = 0;
    const started = performance.now();
    try { toJs(expr, [], { parameters: {}, functions }).evaluate(); } catch (error) { reference = error instanceof Error ? error.name : String(error); }
    referenceMs = performance.now() - started;
    let interpreted = 'ok';
    let interpretedMs = 0;
    let nodes = 0;
    const started2 = performance.now();
    try {
      const program = interpret(expr, [], { parameters: {}, functions }, { maxNodes: 4_000_000 });
      program.evaluate();
      nodes = program.stats.maxNodesPerEvaluation;
    } catch (error) {
      interpreted = error instanceof ResourceLimitError ? `ResourceLimit(${error.kind})` : error instanceof Error ? error.name : String(error);
    }
    interpretedMs = performance.now() - started2;
    rows.push({ levels, inlinedNodes, reference, referenceMs: +referenceMs.toFixed(1), interpreted, interpretedMs: +interpretedMs.toFixed(1), nodes });
  }
  report.composition = rows;

  const nested = (depth: number): Expr => {
    let expr: Expr = { kind: 'number', value: 1 };
    for (let index = 0; index < depth; index += 1) expr = { kind: 'binary', op: '+', left: expr, right: { kind: 'number', value: 1 } };
    return expr;
  };
  const nesting: Array<Record<string, unknown>> = [];
  for (const depth of [1_000, 2_000, 3_000, 5_000, 10_000, 20_000]) {
    const expr = nested(depth);
    let interpreted = 'ok';
    try { interpret(expr, [], { parameters: {}, functions: {} }, { maxNodes: 1_000_000 }).evaluate(); } catch (error) { interpreted = error instanceof ResourceLimitError ? `ResourceLimit(${error.kind})` : error instanceof Error ? error.name : String(error); }
    let reference = 'ok';
    try { toJs(expr, [], { parameters: {}, functions: {} }).evaluate(); } catch (error) { reference = error instanceof Error ? error.name : String(error); }
    nesting.push({ depth, interpreted, reference });
  }
  report.nesting = nesting;

  const balanced = (depth: number): Expr => depth === 0
    ? { kind: 'number', value: 1 }
    : { kind: 'binary', op: '+', left: balanced(depth - 1), right: balanced(depth - 1) };
  const wide = balanced(17);
  const generous = interpret(wide, [], { parameters: {}, functions: {} }, { maxNodes: 5_000_000, maxAstNodes: Infinity, maxTotalNodes: Infinity });
  const generousValue = generous.evaluate();
  const generatedReference = toJs(wide, [], { parameters: {}, functions: {} }).evaluate();

  // Static rejection of the same tree under the default caps, before evaluation.
  const staticStarted = performance.now();
  let staticKind = 'none';
  try { interpret(wide, [], { parameters: {}, functions: {} }); } catch (error) { staticKind = error instanceof ResourceLimitError ? error.kind : 'unexpected'; }
  const staticRejectMs = performance.now() - staticStarted;

  // Dynamic budget on a tree that passes the static caps.
  const withinCaps = balanced(12);
  const dyn = interpret(withinCaps, [], { parameters: {}, functions: {} }, { maxNodes: 1_000 });
  let dynKind = 'none';
  const dynStarted = performance.now();
  try { dyn.evaluate(); } catch (error) { dynKind = error instanceof ResourceLimitError ? error.kind : 'unexpected'; }
  const dynMs = performance.now() - dynStarted;

  report.wide = {
    nodes: generous.stats.maxNodesPerEvaluation,
    match: Object.is(generousValue, generatedReference),
    staticReject: { kind: staticKind, ms: +staticRejectMs.toFixed(2) },
    dynamicBudget: { nodes: countNodes(withinCaps), kind: dynKind, ms: +dynMs.toFixed(2), hits: dyn.stats.nodeBudgetHits },
  };
}

console.log(JSON.stringify(report, null, 2));
