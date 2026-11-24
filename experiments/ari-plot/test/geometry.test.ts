import assert from 'node:assert/strict';
import { test } from 'node:test';
import { toJs } from '../reference/compile/js.ts';
import { derivative } from '../reference/compile/derivative.ts';
import { parsePlot } from '../reference/language/parse.ts';
import type { Scope } from '../reference/compile/types.ts';
import type { Expr, Statement } from '../reference/language/types.ts';
import { interpret } from '../src/interpreter.ts';
import { interpreterScopeOf } from '../src/document.ts';
import { centralDifference, contour, differenceField, fieldOf, midpointDistance, rayMarchIso, type Box } from '../src/field.ts';
import { codegenAllowed, emptyScope, parse, relativeError } from './testutil.ts';

const skipWithoutCodegen = { skip: codegenAllowed ? false : 'reference compiler needs new Function; run without --disallow-code-generation-from-strings' };

const resolution = 96;

function statementOf(source: string, index = 0): Statement {
  const document = parsePlot(source);
  assert.deepEqual(document.errors, [], source);
  assert.equal(document.dimension, 3, `${source} is three-dimensional`);
  return document.statements[index];
}

function bounds(statement: Extract<Statement, { type: 'explicit' | 'function' | 'parametric' }>, scope: Scope, variables: string[]):
Array<[number, number]> {
  return variables.map(variable => {
    const range = statement.domains[variable];
    // Both ari-plot and the parser default u and v to [-2, 2].
    if (!range) return [-2, 2];
    return [interpret(range.min, [], scope).evaluate(), interpret(range.max, [], scope).evaluate()];
  });
}

function grid<T>(bounds: Array<[number, number]>, evaluate: (...values: number[]) => T): T[] {
  const [first, second] = bounds;
  const values: T[] = [];
  for (let j = 0; j <= resolution; j += 1) {
    for (let i = 0; i <= resolution; i += 1) {
      const u = first[0] + (first[1] - first[0]) * i / resolution;
      const v = second[0] + (second[1] - second[0]) * j / resolution;
      values.push(evaluate(u, v));
    }
  }
  return values;
}

test('explicit and parametric surfaces match the compiled target on the full 96x96 grid', skipWithoutCodegen, () => {
  const open = statementOf('z = x^2 - y^2 for x in [-2, 2], y in [-2, 2]');
  assert.equal(open.type, 'explicit');
  if (open.type !== 'explicit') return;
  const document = parsePlot('z = x^2 - y^2 for x in [-2, 2], y in [-2, 2]');
  const reference = interpreterScopeOf(document);
  const compiled = toJs(open.body, ['x', 'y'], reference);
  const interpreted = interpret(open.body, ['x', 'y'], reference);
  const range = bounds(open, reference, ['x', 'y']);
  const expected = grid(range, compiled.evaluate);
  const actual = grid(range, interpreted.evaluate);
  for (let index = 0; index < expected.length; index += 1) assert.ok(Object.is(actual[index], expected[index]), `surface point ${index}`);
  assert.equal(actual.length, (resolution + 1) ** 2);

  const parametric = statementOf('(u, v, sin(u) cos(v)) for u in [-2, 2], v in [-2, 2]');
  assert.equal(parametric.type, 'parametric');
  if (parametric.type !== 'parametric') return;
  const parametricDocument = parsePlot('(u, v, sin(u) cos(v)) for u in [-2, 2], v in [-2, 2]');
  const scope = interpreterScopeOf(parametricDocument);
  assert.deepEqual(parametric.variables, ['u', 'v']);
  const parametricRange = bounds(parametric, scope, ['u', 'v']);
  for (const component of parametric.components) {
    const compiledComponent = toJs(component, ['u', 'v'], scope);
    const interpretedComponent = interpret(component, ['u', 'v'], scope);
    const reference = grid(parametricRange, compiledComponent.evaluate);
    const actualValues = grid(parametricRange, interpretedComponent.evaluate);
    assert.equal(actualValues.filter(Number.isFinite).length, reference.filter(Number.isFinite).length);
    for (let index = 0; index < reference.length; index += 1) assert.ok(Object.is(actualValues[index], reference[index]), `component point ${index}`);
  }
});

test('implicit 2D contour from the interpreter stays within linear-interpolation error', () => {
  const rect = { minX: -1.5, minY: -1.5, maxX: 1.5, maxY: 1.5 };
  const fieldJs = fieldOf(parse('x^2 + y^2 - 1', ['x', 'y']), ['x', 'y'], emptyScope);
  const radial = (x: number, y: number): number => Math.abs(Math.hypot(x, y) - 1);

  const jsContour = contour(fieldJs, rect, resolution, resolution);
  assert.ok(jsContour.segments.length > 200, `segments ${jsContour.segments.length}`);
  assert.equal(jsContour.nonFiniteCells, 0);
  const jsErrors = jsContour.segments.map(segment => midpointDistance(segment, radial));
  const jsMax = Math.max(...jsErrors);
  const jsMean = jsErrors.reduce((sum, value) => sum + value, 0) / jsErrors.length;
  // 96 columns over 3 units: h = 0.03125. The chord sagitta is h^2/8 = 1.2e-4 and
  // the linear interpolation error is of the same order, so the discrete contour
  // cannot be much closer to the true circle than that.
  assert.ok(jsMax < 1e-3, `js max radial error ${jsMax}`);
  assert.ok(jsMean < 3e-4, `js mean radial error ${jsMean}`);

  const fieldGlsl = fieldOf(parse('x^2 + y^2 - 1', ['x', 'y']), ['x', 'y'], emptyScope, { mode: 'glsl' });
  const glslContour = contour(fieldGlsl, rect, resolution, resolution);
  const glslMax = Math.max(...glslContour.segments.map(segment => midpointDistance(segment, radial)));
  // float32 resolution of the field (relative 1e-7 over a unit-scale value) still
  // dominates nothing at this grid spacing, but it must stay below the geometry scale.
  assert.ok(glslMax < 1e-3, `glsl max radial error ${glslMax}`);
  assert.ok(Math.abs(jsContour.segments.length - glslContour.segments.length) <= 2,
    `segment counts ${jsContour.segments.length} vs ${glslContour.segments.length}`);

  // Ellipse: residual |F| / |grad F| is the first-order geometric distance.
  const ellipse = fieldOf(parse('x^2 / 4 + y^2 - 1', ['x', 'y']), ['x', 'y'], emptyScope);
  const ellipseContour = contour(ellipse, { minX: -3, minY: -2, maxX: 3, maxY: 2 }, resolution, resolution);
  const residuals = ellipseContour.segments.map(segment => {
    const x = (segment.ax + segment.bx) / 2, y = (segment.ay + segment.by) / 2;
    const [dx, dy] = centralDifference(ellipse, x, y, 1e-6);
    return Math.abs(ellipse(x, y)) / Math.hypot(dx, dy);
  });
  const residualMax = Math.max(...residuals);
  assert.ok(residualMax < 1e-3, `ellipse residual ${residualMax}`);
});

test('implicit field gradient uses the reference derivative AST and matches finite differences', () => {
  const cases = ['x^2 + y^2 - 1', 'x^2 / 4 + y^2 - 1', 'sin x cos y - 0.2', 'ln(x^2 + y^2 + 1) - 0.5', 'x^3 - y^2 - 1'];
  let worst = 0;
  for (const source of cases) {
    const expr = parse(source, ['x', 'y']);
    const field = fieldOf(expr, ['x', 'y'], emptyScope);
    const [dxExpr, dyExpr] = ['x', 'y'].map(variable => derivative(expr, variable, emptyScope));
    const dx = fieldOf(dxExpr, ['x', 'y'], emptyScope);
    const dy = fieldOf(dyExpr, ['x', 'y'], emptyScope);
    for (const [x, y] of [[0.3, 0.7], [-1.2, 0.4], [1.7, -0.9], [-0.4, -1.3]]) {
      const [fx, fy] = centralDifference(field, x, y);
      for (const [analytic, finite, label] of [[dx(x, y), fx, 'dx'], [dy(x, y), fy, 'dy']] as const) {
        if (!Number.isFinite(finite)) continue;
        const error = relativeError(analytic, finite);
        assert.ok(error < 1e-5, `${source} ${label} at (${x}, ${y}): ${error}`);
        worst = Math.max(worst, error);
      }
    }
  }
  assert.ok(worst < 1e-5, `worst gradient error ${worst}`);
});

test('non-finite field values prune cells instead of producing bogus segments', () => {
  // sqrt(x) is NaN for x < 0; the GPU shader discards non-usable values.
  const field = fieldOf(parse('sqrt x - y', ['x', 'y']), ['x', 'y'], emptyScope);
  const rect = { minX: -1, minY: -0.5, maxX: 4, maxY: 3 };
  const result = contour(field, rect, resolution, resolution);
  assert.ok(result.nonFiniteCells > 0, 'cells with NaN corners were counted');
  assert.ok(result.segments.every(segment => segment.ax >= 0 && segment.bx >= 0), 'no segments in the NaN region');
  assert.ok(result.segments.length > 50);
  // A finite-only field on the same rectangle has no non-finite cells.
  const finite = contour(fieldOf(parse('x - y', ['x', 'y']), ['x', 'y'], emptyScope), rect, resolution, resolution);
  assert.equal(finite.nonFiniteCells, 0);
});

test('shaded-region field derivation matches the reference Bindings.difference', () => {
  // `(x^2 + y^2 - 1)^2 = 0` derives the same field as `x^2 + y^2 - 1 = 0`.
  const document = parsePlot('(x^2 + y^2 - 1)^2 = 0');
  assert.deepEqual(document.errors, []);
  const statement = document.statements[0];
  assert.equal(statement.type, 'implicit');
  if (statement.type !== 'implicit') return;
  const difference = differenceField(statement.left, statement.right);
  assert.equal(difference.kind, 'binary', 'derived field is the even-power root');
  const derived = fieldOf(difference, ['x', 'y'], emptyScope);
  const plain = fieldOf(parse('x^2 + y^2 - 1', ['x', 'y']), ['x', 'y'], emptyScope);
  for (let index = 0; index < 200; index += 1) {
    const x = -1.5 + 3 * (index % 20) / 19;
    const y = -1.5 + 3 * Math.floor(index / 20) / 9;
    assert.ok(Object.is(derived(x, y), plain(x, y)), `field at (${x}, ${y})`);
  }
  // Region test from implicit2d.ts: `y < x^2` is the sign of `y - x^2`.
  const region = fieldOf(differenceField(parse('y', ['x', 'y']), parse('x^2', ['x', 'y'])), ['x', 'y'], emptyScope);
  for (const [x, y] of [[0, -1], [0, 1], [2, 3], [2, 5]]) assert.equal(region(x, y) < 0, y < x * x);
});

test('implicit 3D ray marching reproduces the shader loop and converges to the analytic surface', () => {
  const box: Box = { min: [-1.2, -1.2, -1.2], max: [1.2, 1.2, 1.2] };
  const field = fieldOf(parse('x^2 + y^2 + z^2 - 1', ['x', 'y', 'z']), ['x', 'y', 'z'], emptyScope);
  const fieldGlsl = fieldOf(parse('x^2 + y^2 + z^2 - 1', ['x', 'y', 'z']), ['x', 'y', 'z'], emptyScope, { mode: 'glsl' });

  const origin: [number, number, number] = [3, 2.5, 2];
  const directions: Array<[number, number, number]> = [];
  for (let index = 0; index < 40; index += 1) {
    const angle = 2 * Math.PI * index / 40;
    directions.push([-3 + Math.cos(angle) * 0.3, -2.5 + Math.sin(angle) * 0.2, -2 + (index % 5) * 0.1]);
  }
  const analytic = (direction: [number, number, number]): number => {
    const length = Math.hypot(...direction);
    const d: [number, number, number] = [direction[0] / length, direction[1] / length, direction[2] / length];
    const b = 2 * (origin[0] * d[0] + origin[1] * d[1] + origin[2] * d[2]);
    const c = origin[0] ** 2 + origin[1] ** 2 + origin[2] ** 2 - 1;
    const discriminant = b * b - 4 * c;
    assert.ok(discriminant > 0);
    return (-b - Math.sqrt(discriminant)) / 2;
  };

  let worstJs = 0;
  let worstGlsl = 0;
  for (const direction of directions) {
    const expected = analytic(direction);
    const hit = rayMarchIso(field, origin, direction, box);
    const hitGlsl = rayMarchIso(fieldGlsl, origin, direction, box);
    assert.ok(hit !== null && hitGlsl !== null, 'ray hits the sphere');
    worstJs = Math.max(worstJs, Math.abs(hit - expected) / Math.hypot(...direction));
    worstGlsl = Math.max(worstGlsl, Math.abs(hitGlsl - expected) / Math.hypot(...direction));
  }
  // 128 steps over the box diagonal, then 8 refinement iterations, then a linear
  // interpolation: geometric error should be far below one pixel at normal zoom.
  assert.ok(worstJs < 1e-5, `js ray error ${worstJs}`);
  assert.ok(worstGlsl < 1e-3, `glsl ray error ${worstGlsl}`);
  assert.ok(worstGlsl > worstJs, 'float32 evaluation is the less accurate one');

  // Misses (ray parallel to and outside the box) return null, like the shader's discard.
  assert.equal(rayMarchIso(field, [5, 0, 0], [0, 1, 0], box), null);

  // Torus and gyroid: measure |F| / |grad F| at the hit point, no closed form used.
  for (const [source, scale] of [['(x^2 + y^2 + z^2 + 0.5)^2 - 4(x^2 + y^2)', 1], ['sin x cos y + sin y cos z + sin z cos x - 0.2', 1]] as const) {
    const expr = parse(source, ['x', 'y', 'z']);
    const value = fieldOf(expr, ['x', 'y', 'z'], emptyScope);
    const gradient = ['x', 'y', 'z'].map(variable => fieldOf(derivative(expr, variable, emptyScope), ['x', 'y', 'z'], emptyScope));
    let hits = 0;
    for (const direction of directions) {
      const hit = rayMarchIso(value, origin, direction, box);
      if (hit === null) continue;
      hits += 1;
      // rayMarchIso returns a distance along the normalized direction.
      const length = Math.hypot(...direction);
      const point = [origin[0] + direction[0] / length * hit, origin[1] + direction[1] / length * hit, origin[2] + direction[2] / length * hit];
      const gradientLength = Math.hypot(...gradient.map(component => component(...(point as [number, number, number]))));
      const residual = Math.abs(value(...(point as [number, number, number]))) / Math.max(gradientLength, 1e-12);
      assert.ok(residual < scale * 1e-4, `${source} residual ${residual}`);
    }
    assert.ok(hits > 5, `${source} hits ${hits}`);
  }
});

test('the LANGUAGE.md 3D example parses to surface plus implicit surface', () => {
  const document = parsePlot('z = x^2 - y^2 for x in [-2, 2], y in [-2, 2]\nx^2 + y^2 + z^2 = 1 { color: blue }');
  assert.deepEqual(document.errors, []);
  assert.equal(document.dimension, 3);
  assert.deepEqual(document.statements.map(statement => statement.type), ['explicit', 'implicit']);
  const implicit = document.statements[1];
  assert.equal(implicit.type, 'implicit');
  if (implicit.type !== 'implicit') return;
  assert.equal(implicit.dimension, 3);
  const scope = interpreterScopeOf(document);
  const value = fieldOf(differenceField(implicit.left, implicit.right), ['x', 'y', 'z'], scope);
  assert.ok(value(0, 0, 1) < 1e-12);
  assert.ok(value(1, 0, 0) < 1e-12);
  assert.ok(value(0, 0, 0) < 0);
  const expr: Expr = differenceField(implicit.left, implicit.right);
  assert.equal(interpret(expr, ['x', 'y', 'z'], scope).evaluate(0, 0, 2), 3);
});
