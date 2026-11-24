import assert from 'node:assert/strict';
import { test } from 'node:test';
import type { Expr } from '../reference/language/types.ts';
import type { Scope } from '../reference/compile/types.ts';
import { interpret, ResourceLimitError } from '../src/interpreter.ts';
import { DEFAULT_STATIC_LIMITS, measureAst, validateStatic } from '../src/static-check.ts';
import { emptyScope, parse } from './testutil.ts';

/** Right-deep `x + (1 + (1 + ...))`: depth = depth, nodes = 2 * depth - 1. */
function chain(depth: number): Expr {
  let expr: Expr = { kind: 'name', name: 'x' };
  for (let index = 1; index < depth; index += 1) expr = { kind: 'binary', op: '+', left: { kind: 'number', value: 1 }, right: expr };
  return expr;
}

/** Fully balanced tree: depth = depth + 1, nodes = 2^(depth+1) - 1. */
function balanced(depth: number): Expr {
  if (depth === 0) return { kind: 'number', value: 1 };
  return { kind: 'binary', op: '+', left: balanced(depth - 1), right: balanced(depth - 1) };
}

function expectLimit(run: () => unknown, kind: string, where?: string): ResourceLimitError {
  try {
    run();
  } catch (error) {
    assert.ok(error instanceof ResourceLimitError, `expected ResourceLimitError, got ${String(error)}`);
    assert.equal(error.kind, kind);
    if (where !== undefined) assert.equal(error.where, where);
    return error;
  }
  assert.fail(`expected ResourceLimitError(${kind})`);
}

test('defaults are documented and leave realistic statements far below the caps', () => {
  assert.deepEqual(DEFAULT_STATIC_LIMITS, { maxAstDepth: 256, maxAstNodes: 10_000, maxTotalNodes: 50_000 });

  // The busiest statement in the upstream examples: `m = 3h^2 - 3 + f(h)`.
  const document = parse(
    '3h^2 - 3 + f(h)', ['h'], [['f', 1]],
  );
  const scope: Scope = { parameters: { h: 1 }, functions: { f: { params: ['t'], body: parse('t + 1', ['t']) } } };
  const report = validateStatic(document, scope.functions);
  assert.deepEqual(report.functions, ['f']);
  assert.equal(report.asts, 2);
  assert.equal(report.deepest, 5);
  assert.equal(report.totalNodes, measureAst(document).nodes + measureAst(parse('t + 1', ['t'])).nodes);
  assert.ok(report.deepest * 50 < DEFAULT_STATIC_LIMITS.maxAstDepth, 'two orders of magnitude of headroom');
  assert.ok(report.totalNodes * 1000 < DEFAULT_STATIC_LIMITS.maxTotalNodes);

  const program = interpret(document, ['h'], scope);
  assert.equal(program.evaluate(1), 3 - 3 + 2);
  assert.equal(program.stats.evaluations, 1, 'construction must not evaluate');
});

test('depth boundary: exactly at the cap passes, one level more is rejected before evaluation', () => {
  for (const depth of [8, 64, 255, 256]) {
    const expr = chain(depth);
    const measured = measureAst(expr);
    assert.equal(measured.depth, depth);

    const passing = interpret(expr, ['x'], emptyScope, { maxAstDepth: measured.depth, maxAstNodes: Infinity });
    assert.equal(passing.static.deepest, measured.depth);
    assert.equal(passing.stats.evaluations, 0);
    assert.equal(passing.evaluate(1), depth - 1 + 1);

    const error = expectLimit(() => interpret(expr, ['x'], emptyScope, { maxAstDepth: measured.depth - 1, maxAstNodes: Infinity }),
      'static-depth', 'input');
    assert.equal(error.nodes, measured.depth);
    assert.equal(error.budget, measured.depth - 1);
  }

  // The default rejects a 300-deep statement at construction.
  expectLimit(() => interpret(chain(300), ['x'], emptyScope), 'static-depth', 'input');
});

test('node boundary: exactly at the cap passes, one node more is rejected', () => {
  for (const depth of [4, 32, 100]) {
    const expr = chain(depth);
    const measured = measureAst(expr);
    assert.equal(measured.nodes, 2 * depth - 1);

    const passing = interpret(expr, ['x'], emptyScope, { maxAstNodes: measured.nodes, maxAstDepth: Infinity });
    assert.equal(passing.static.totalNodes, measured.nodes);

    expectLimit(() => interpret(expr, ['x'], emptyScope, { maxAstNodes: measured.nodes - 1, maxAstDepth: Infinity }),
      'static-nodes', 'input');
  }

  // One statement cannot exceed the per-AST default while staying under the total cap.
  expectLimit(() => interpret(chain(DEFAULT_STATIC_LIMITS.maxAstNodes), ['x'], emptyScope, { maxAstDepth: Infinity }),
    'static-nodes', 'input');
});

test('static validation is iterative: a 20,000-deep AST is rejected, not a stack overflow', () => {
  const expr = chain(20_000);
  const started = performance.now();
  const error = expectLimit(() => interpret(expr, ['x'], emptyScope), 'static-depth', 'input');
  const elapsed = performance.now() - started;
  assert.equal(error.nodes, DEFAULT_STATIC_LIMITS.maxAstDepth + 1, 'stops at the first offending node');
  assert.ok(elapsed < 100, `rejection took ${elapsed.toFixed(1)} ms`);

  // measureAst itself is the same iterative walk; it must survive the same depth.
  const measured = measureAst(expr);
  assert.equal(measured.depth, 20_000);
  assert.equal(measured.nodes, 39_999);
});

test('a very wide AST is rejected statically without evaluating', () => {
  const wide = balanced(17);
  const measured = measureAst(wide);
  assert.equal(measured.nodes, 2 ** 18 - 1);
  assert.equal(measured.depth, 18);

  const started = performance.now();
  expectLimit(() => interpret(wide, [], emptyScope), 'static-nodes', 'input');
  assert.ok(performance.now() - started < 100);

  // Same tree, caps lifted: it evaluates and matches the expected value.
  const program = interpret(wide, [], emptyScope, { maxAstNodes: Infinity, maxTotalNodes: Infinity, maxNodes: 5_000_000 });
  assert.equal(program.evaluate(), 2 ** 17);
});

test('reachable function bodies are validated; calls are followed transitively', () => {
  const deepBody = chain(300);
  const scope: Scope = {
    parameters: {},
    functions: {
      f: { params: ['x'], body: parse('g(x) + 1', ['x'], [['g', 1]]) },
      g: { params: ['x'], body: deepBody },
      unused: { params: ['x'], body: chain(10_000) },
    },
  };

  // f is validated, g is reached through f, and `unused` is never validated.
  const shallowInput = parse('f(x)', ['x'], [['f', 1]]);
  expectLimit(() => interpret(shallowInput, ['x'], scope), 'static-depth', 'function g');

  const okScope: Scope = { ...scope, functions: { ...scope.functions, g: { params: ['x'], body: parse('x + 1', ['x']) } } };
  const report = validateStatic(shallowInput, okScope.functions);
  assert.deepEqual(report.functions, ['f', 'g']);
  assert.equal(report.asts, 3);

  // A function that is defined but never called cannot make an input fail.
  const isolated: Scope = { parameters: {}, functions: { unused: { params: ['x'], body: chain(10_000) } } };
  const program = interpret(parse('x + 1', ['x']), ['x'], isolated);
  assert.deepEqual(program.static.functions, []);
  assert.equal(program.evaluate(1), 2);
  expectLimit(() => interpret(parse('unused(x)', ['x'], [['unused', 1]]), ['x'], isolated), 'static-depth', 'function unused');
});

test('total-nodes boundary covers input plus every reachable body', () => {
  const scope: Scope = {
    parameters: {},
    functions: {
      f: { params: ['x'], body: chain(20) },
      g: { params: ['x'], body: chain(30) },
    },
  };
  const input = parse('f(x) + g(x)', ['x'], [['f', 1], ['g', 1]]);
  const report = validateStatic(input, scope.functions, { ...DEFAULT_STATIC_LIMITS, maxTotalNodes: Infinity });
  assert.equal(report.totalNodes, measureAst(input).nodes + measureAst(chain(20)).nodes + measureAst(chain(30)).nodes);

  const passing = interpret(input, ['x'], scope, { maxTotalNodes: report.totalNodes });
  assert.equal(passing.static.totalNodes, report.totalNodes);
  expectLimit(() => interpret(input, ['x'], scope, { maxTotalNodes: report.totalNodes - 1 }), 'static-total');
});

test('static rejection has one fixed error type; dynamic checks still run afterwards', () => {
  // Recursive definitions are still legal and still produce NaN after 64 expansions.
  const recursive: Scope = { parameters: {}, functions: { f: { params: ['t'], body: parse('f(t)', ['t'], [['f', 1]]) } } };
  const loop = interpret(parse('f(x)', ['x'], [['f', 1]]), ['x'], recursive);
  assert.deepEqual(loop.static.functions, ['f']);
  assert.ok(Number.isNaN(loop.evaluate(1)));
  assert.equal(loop.stats.maxCallDepth, 64);

  // A small AST whose expansion doubles is inside every static cap; the dynamic
  // budget or the stack guard is what stops it. Static validation cannot see it.
  const functions: Scope['functions'] = { f0: { params: ['x'], body: parse('x + 1', ['x']) } };
  for (let level = 1; level <= 10; level += 1) {
    const inner = `f${level - 1}`;
    functions[`f${level}`] = { params: ['x'], body: parse(`${inner}(${inner}(x))`, ['x'], [[inner, 1]]) };
  }
  const names = Array.from({ length: 11 }, (_, index) => [`f${index}`, 1] as [string, number]);
  const blowup = interpret(parse('f10(1)', [], names), [], { parameters: {}, functions });
  assert.equal(blowup.static.asts, 12, 'input plus f0..f10 bodies');
  assert.ok(blowup.static.totalNodes < DEFAULT_STATIC_LIMITS.maxAstNodes);
  try {
    blowup.evaluate();
    assert.fail('the doubling expansion must be stopped by a dynamic limit');
  } catch (error) {
    assert.ok(error instanceof ResourceLimitError);
    assert.ok(error.kind === 'stack' || error.kind === 'nodes', `kind ${error.kind}`);
  }
});
