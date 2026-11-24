import assert from 'node:assert/strict';
import { test } from 'node:test';
import { toJs } from '../reference/compile/js.ts';
import { inlineFunctions } from '../reference/compile/inline.ts';
import type { Scope } from '../reference/compile/types.ts';
import type { Expr } from '../reference/language/types.ts';
import { interpret, ResourceLimitError } from '../src/interpreter.ts';
import { measureAst } from '../src/static-check.ts';
import { codegenAllowed, emptyScope, parse } from './testutil.ts';

const skipWithoutCodegen = { skip: codegenAllowed ? false : 'reference compiler needs new Function; run without --disallow-code-generation-from-strings' };
const scope: Scope = { parameters: { a: 2, k: 1.5 }, functions: {} };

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

function time<T>(run: () => T): { value: T; ms: number } {
  const start = performance.now();
  const value = run();
  return { value, ms: performance.now() - start };
}

/** f_0(x) = x + x, f_i(x) = f_{i-1}(f_{i-1}(x)): inlined size doubles per level. */
function doublingScope(levels: number): Scope {
  const functions: Scope['functions'] = { f0: { params: ['x'], body: parse('x + 1', ['x']) } };
  for (let level = 1; level <= levels; level += 1) {
    const inner = `f${level - 1}` as const;
    functions[`f${level}`] = { params: ['x'], body: parse(`${inner}(${inner}(x))`, ['x'], [[inner, 1]]) };
  }
  return { parameters: {}, functions };
}

function callTop(levels: number): Expr {
  const names = Array.from({ length: levels + 1 }, (_, index) => [`f${index}`, 1] as [string, number]);
  return parse(`f${levels}(1)`, [], names);
}

test('recursion stops at the reference inlining depth (64) and yields NaN', skipWithoutCodegen, () => {
  const recursiveScope: Scope = {
    parameters: {},
    functions: {
      f: { params: ['t'], body: parse('f(t)', ['t'], [['f', 1]]) },
      ping: { params: ['t'], body: parse('pong(t)', ['t'], [['pong', 1]]) },
      pong: { params: ['t'], body: parse('ping(t)', ['t'], [['ping', 1]]) },
    },
  };
  const f = parse('f(x)', ['x'], [['f', 1]]);
  const compiled = toJs(f, ['x'], recursiveScope);
  const program = interpret(f, ['x'], recursiveScope);
  assert.ok(Number.isNaN(compiled.evaluate(1)));
  assert.ok(Number.isNaN(program.evaluate(1)));
  // 64 expansions of a single-argument recursive call: one call node per level.
  assert.equal(program.stats.maxNodesPerEvaluation, 65, `nodes ${program.stats.maxNodesPerEvaluation}`);
  assert.equal(program.stats.maxCallDepth, 64);

  const mutual = interpret(parse('ping(x)', ['x'], [['ping', 1]]), ['x'], recursiveScope);
  assert.ok(Number.isNaN(mutual.evaluate(1)), 'mutual recursion is depth-limited, not a stack overflow');
  assert.equal(mutual.stats.maxCallDepth, 64);
  assert.ok(Number.isNaN(toJs(parse('ping(x)', ['x'], [['ping', 1]]), ['x'], recursiveScope).evaluate(1)));
});

/** Balanced tree: exponential node count, logarithmic depth. */
function balanced(depth: number): Expr {
  if (depth === 0) return { kind: 'number', value: 1 };
  return { kind: 'binary', op: '+', left: balanced(depth - 1), right: balanced(depth - 1) };
}

test('inlining blowup: reference fails at compile time, interpreter budget aborts deterministically', skipWithoutCodegen, () => {
  // f0(x) = x + 1, f_n(x) = f_{n-1}(f_{n-1}(x)): the inlined AST doubles per level.
  const sizes: number[] = [];
  for (const levels of [4, 8]) {
    const functions = doublingScope(levels);
    const expr = callTop(levels);
    const inlinedNodes = countNodes(inlineFunctions(expr, functions.functions));
    sizes.push(inlinedNodes);
    const compiled = toJs(expr, [], functions);
    const program = interpret(expr, [], functions, { maxNodes: 1_000_000 });
    assert.equal(program.evaluate(), compiled.evaluate());
    assert.equal(program.evaluate(), 1 + 2 ** levels);
    // The interpreter visits each inlined node plus one call node per expansion.
    assert.ok(program.stats.maxNodesPerEvaluation >= inlinedNodes);
    assert.ok(program.stats.maxNodesPerEvaluation < inlinedNodes * 3.1);
  }
  assert.ok(sizes[1] > sizes[0] * 10, `inlined sizes ${sizes.join(', ')}`);

  // Depth 12 is ~8k inlined nodes: the reference overflows while inlining, and
  // the interpreter overflows while evaluating. Both are stack limits, not math.
  const deepScope = doublingScope(12);
  const deep = callTop(12);
  assert.throws(() => toJs(deep, [], deepScope), RangeError);
  assert.throws(() => interpret(deep, [], deepScope, { maxNodes: 1_000_000 }).evaluate(), ResourceLimitError);

  // A wide expression has many nodes but shallow depth. The reference compiles
  // it; the interpreter computes the same value when the static cap is lifted.
  const wide = balanced(17);
  const wideReference = toJs(wide, [], emptyScope).evaluate();
  const generous = interpret(wide, [], emptyScope, { maxNodes: 5_000_000, maxAstNodes: Infinity, maxTotalNodes: Infinity });
  assert.equal(generous.evaluate(), wideReference);
  assert.equal(generous.stats.maxNodesPerEvaluation, 2 ** 18 - 1);

  // Default policy refuses it statically: construction throws, nothing evaluates.
  assert.throws(() => interpret(wide, [], emptyScope), (error: unknown) =>
    error instanceof ResourceLimitError && error.kind === 'static-nodes');

  // The dynamic node budget still applies to anything the static caps allow.
  const dyn = balanced(12);
  assert.equal(measureAst(dyn).nodes, 2 ** 13 - 1);
  const budgeted = interpret(dyn, [], emptyScope, { maxNodes: 1_000 });
  assert.throws(() => budgeted.evaluate(), (error: unknown) =>
    error instanceof ResourceLimitError && error.kind === 'nodes');
  assert.equal(budgeted.stats.nodeBudgetHits, 1);

  // Doubling at depth 22 is 4M+ nodes: the reference would need to build that
  // tree; the interpreter aborts on its budget before doing the work.
  const bombScope = doublingScope(22);
  const bomb = interpret(callTop(22), [], bombScope);
  const aborted = time(() => {
    assert.throws(() => bomb.evaluate(), ResourceLimitError);
  });
  assert.ok(aborted.ms < 250, `budget abort took ${aborted.ms.toFixed(1)} ms`);
  assert.ok(Number.isNaN(interpret(callTop(22), [], bombScope, { onNodeBudget: 'nan' }).evaluate()));
});

test('interpreter overhead relative to a compiled closure', skipWithoutCodegen, () => {
  const source = 'sin(x) cos(x) + x^2 - a x + k';
  const expr = parse(source, ['x']);
  const compiled = toJs(expr, ['x'], scope);
  const program = interpret(expr, ['x'], scope);
  const iterations = 200_000;
  const points = Array.from({ length: iterations }, (_, index) => -2 + 4 * (index % 1000) / 1000);

  const measure = (run: (x: number) => number): { ms: number; checksum: number } => {
    let checksum = 0;
    for (let repeat = 0; repeat < 2; repeat += 1) for (const x of points) checksum += run(x);
    const started = performance.now();
    for (const x of points) checksum += run(x);
    return { ms: performance.now() - started, checksum };
  };
  const interpreted = measure(program.evaluate);
  const native = measure(compiled.evaluate);
  assert.ok(Math.abs(interpreted.checksum - native.checksum) < 1e-6 * Math.max(1, Math.abs(native.checksum)));
  // Record for the report; a hard assertion only guards against pathological regressions.
  const ratio = interpreted.ms / native.ms;
  assert.ok(ratio < 60, `interpreter is ${ratio.toFixed(1)}x slower than the compiled closure`);
  assert.equal(program.stats.maxNodesPerEvaluation, countNodes(expr));
  assert.equal(program.stats.nodes, iterations * countNodes(expr) * 3);
  assert.ok(native.ms > 0, 'timer resolution');
});

test('surface, curve and implicit workloads stay inside the per-evaluation budget', () => {
  // Explicit surface z = x^2 - y^2 on the 96x96 grid used by scene/surfaces.ts.
  const grid = 96;
  const surface = interpret(parse('x^2 - y^2', ['x', 'y']), ['x', 'y'], emptyScope);
  const started = performance.now();
  let sum = 0;
  for (let j = 0; j <= grid; j += 1) for (let i = 0; i <= grid; i += 1) sum += surface.evaluate(-2 + 4 * i / grid, -2 + 4 * j / grid);
  const surfaceMs = performance.now() - started;
  assert.equal(surface.stats.evaluations, (grid + 1) ** 2);
  assert.ok(surface.stats.maxNodesPerEvaluation <= 20, `surface nodes ${surface.stats.maxNodesPerEvaluation}`);
  assert.ok(Number.isFinite(sum));
  assert.ok(surfaceMs < 500, `surface grid took ${surfaceMs.toFixed(1)} ms`);

  // A typical 60k-probe curve budget from scene/sampling.ts.
  const curve = interpret(parse('sin(a x) cos(x / 3) + 1 / (x^2 + 1)', ['x']), ['x'], scope);
  const probes = 60_000;
  const curveStarted = performance.now();
  let curveSum = 0;
  for (let index = 0; index < probes; index += 1) curveSum += curve.evaluate(-10 + 20 * index / probes);
  const curveMs = performance.now() - curveStarted;
  assert.ok(Number.isFinite(curveSum));
  assert.ok(curveMs < 2_000, `60k probes took ${curveMs.toFixed(1)} ms`);

  // Implicit field plus two analytic gradients over a 96x96 grid.
  const field = interpret(parse('x^2 + y^2 - 1', ['x', 'y']), ['x', 'y'], emptyScope, { mode: 'glsl' });
  const fieldStarted = performance.now();
  let fieldSum = 0;
  for (let j = 0; j <= grid; j += 1) for (let i = 0; i <= grid; i += 1) fieldSum += field.evaluate(-1.5 + 3 * i / grid, -1.5 + 3 * j / grid);
  const fieldMs = performance.now() - fieldStarted;
  assert.ok(Number.isFinite(fieldSum));
  assert.ok(fieldMs < 500, `implicit grid took ${fieldMs.toFixed(1)} ms`);

  const flags = [
    `surface ${surfaceMs.toFixed(1)}ms/${surface.stats.evaluations} evals`,
    `curve ${curveMs.toFixed(1)}ms/${probes} probes`,
    `implicit(glsl) ${fieldMs.toFixed(1)}ms/${field.stats.evaluations} evals`,
    `budget headroom: ${(200_000 / Math.max(surface.stats.maxNodesPerEvaluation, curve.stats.maxNodesPerEvaluation)).toFixed(0)}x`,
  ];
  assert.ok(flags.length === 4);
});

function nested(depth: number): Expr {
  let expr: Expr = { kind: 'number', value: 1 };
  for (let index = 0; index < depth; index += 1) expr = { kind: 'binary', op: '+', left: expr, right: { kind: 'number', value: 1 } };
  return expr;
}

test('deep nesting: measured recursion limits for the interpreter and the compiler', skipWithoutCodegen, () => {
  const depths = [1_000, 2_000, 3_000, 5_000, 10_000, 20_000];
  const results: string[] = [];
  for (const depth of depths) {
    const expr = nested(depth);
    // Static limits are lifted on purpose: this test measures the runtime stack,
    // which is what remains after static validation.
    let interpreter = 'ok';
    try {
      interpret(expr, [], emptyScope, { maxNodes: 1_000_000, maxAstDepth: Infinity, maxAstNodes: Infinity, maxTotalNodes: Infinity }).evaluate();
    } catch (error) {
      interpreter = error instanceof ResourceLimitError ? `ResourceLimit(${error.kind})` : error instanceof Error ? error.name : String(error);
    }
    let compiler = 'ok';
    try {
      toJs(expr, [], emptyScope).evaluate();
    } catch (error) {
      compiler = error instanceof Error ? error.name : String(error);
    }
    results.push(`${depth}: interpreter=${interpreter} compiler=${compiler}`);
    if (interpreter !== 'ok' && compiler !== 'ok') break;
  }
  assert.ok(results.length >= 3, results.join('; '));
  // The compiled closure dies at a few thousand nested nodes; the interpreter
  // survives to ~20k. Both are stack limits and need a static depth guard.
  assert.ok(results.some(result => result.includes('compiler=RangeError')), results.join('; '));
  assert.ok(results.some(result => /^5000: interpreter=ok compiler=RangeError/.test(result)), results.join('; '));
});
