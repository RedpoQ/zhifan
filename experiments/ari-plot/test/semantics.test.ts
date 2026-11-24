import assert from 'node:assert/strict';
import { test } from 'node:test';
import { toGlsl } from '../reference/compile/glsl.ts';
import { toJs } from '../reference/compile/js.ts';
import { scopeOf } from '../reference/compile/scope.ts';
import { derivative } from '../reference/compile/derivative.ts';
import { parsePlot } from '../reference/language/parse.ts';
import type { Scope } from '../reference/compile/types.ts';
import type { Expr } from '../reference/language/types.ts';
import { interpret } from '../src/interpreter.ts';
import { interpreterScopeOf } from '../src/document.ts';
import { assertSame, codegenAllowed, emptyScope, format, parse, randomExpression, relativeError, rng, samplePoints } from './testutil.ts';

const skipWithoutCodegen = { skip: codegenAllowed ? false : 'reference compiler needs new Function; run without --disallow-code-generation-from-strings' };

// Lifted from packages/plot/test/compile.test.ts so the interpreter is checked
// against the same behaviour the upstream package's own tests assert.
const battery = [
  'x^2 + y^2 - 1', 'sin x cos y', '-x^2', '2^3^2', 'e^-x^2', '|x| - |y|', 'sqrt(x^2 + 1) / (y + 3)',
  'atan2(y, x) + atan x', 'ln(x^2 + 1) + log(100) + log2 8 + log10 1000', 'mod(x, 1) + mod(-x, 1)',
  'floor x + ceil y + round x + sign y', 'min(x, y, 0) + max(x, y)', 'sinh x + cosh y + tanh x + exp y',
  'asin(x / 3) + acos(y / 3) + tan x', '2 pi x + tau - e', 'a x^3 + b y^-2 + x^c',
];

test('js mode is bit-identical to the new Function target on the upstream battery', skipWithoutCodegen, () => {
  const userScope: Scope = {
    parameters: { a: 2, b: -0.5, c: 3, k: 1.5 },
    functions: {
      f: { params: ['x'], body: parse('x^2 + a', ['x']) },
      g: { params: ['a', 'y'], body: parse('a y + f(y)', ['a', 'y'], [['f', 1]]) },
    },
  };
  for (const source of battery) {
    const expr = parse(source, ['x', 'y'], [['f', 1], ['g', 2]]);
    const compiled = toJs(expr, ['x', 'y'], userScope);
    const program = interpret(expr, ['x', 'y'], userScope);
    for (const [x, y] of samplePoints) {
      assertSame(program.evaluate(x, y), compiled.evaluate(x, y), `${source} at (${x}, ${y})`);
    }
  }
  // user functions, including a function calling another function
  const composed = 'f(x) + g(x, y) + f(f(y))';
  const expr = parse(composed, ['x', 'y'], [['f', 1], ['g', 2]]);
  const compiled = toJs(expr, ['x', 'y'], userScope);
  const program = interpret(expr, ['x', 'y'], userScope);
  for (const [x, y] of samplePoints) assertSame(program.evaluate(x, y), compiled.evaluate(x, y), `${composed} at (${x}, ${y})`);
});

test('js mode matches the target on signed zero, infinities, NaN and huge values', skipWithoutCodegen, () => {
  const cases: Array<[string, number[]]> = [
    ['1 / x', [0, -0, 1, -1]],
    ['0 / x', [0, -0, -1]],
    ['-x', [0, -0]],
    ['x * 0', [-0, 0, 1, -1]],
    ['sqrt x', [-1, -0, 0, 4]],
    ['ln x', [0, -1, 1]],
    ['log x', [0, 1, 10, 1000, -1, 1e-9]],
    ['x^0.5', [-1, 0, 4]],
    ['x^-1', [0, -0, 2]],
    ['(-x)^y', [0, 2]],
    ['x^y', [-2, 3, 0.5, 1e-9]],
    ['mod(x, y)', [0, 1, -1, 1e-9, -1e-9]],
    ['mod(x, 0)', [1, -1, 0]],
    ['round x', [-0.5, -1.5, 0.5, 1.5, -0]],
    ['sign x', [-0, 0, -2, 2]],
    ['min(x, y)', [NaN, 1, -0, 0]],
    ['max(x, y)', [NaN, 1, -0, 0]],
    ['1e308 * x', [1, 10, -10]],
    ['x / 1e-320', [1, -1]],
    ['x^1e6', [2, -2, 0.5]],
    ['abs x', [-0, 0, -2]],
    ['tan x', [Math.PI / 2, 0]],
    ['asin x', [1, -1, 2]],
    ['sqrt(x^2 + y^2) - 1', [1e8, 1e8]],
  ];
  for (const [source, values] of cases) {
    const expr = parse(source, ['x', 'y']);
    const compiled = toJs(expr, ['x', 'y'], emptyScope);
    const program = interpret(expr, ['x', 'y'], emptyScope);
    for (const x of values) {
      for (const y of values) {
        assertSame(program.evaluate(x, y), compiled.evaluate(x, y), `${source} at (${format(x)}, ${format(y)})`);
      }
    }
  }
});

test('js mode follows the target on missing and updated parameters', skipWithoutCodegen, () => {
  const cases = ['a', 'a + x', 'a x + f(x)', 'a^2', 'mod(a, x)'];
  for (const source of cases) {
    const expr = parse(source, ['x'], [['f', 1]]);
    const scope: Scope = { parameters: {}, functions: { f: { params: ['t'], body: parse('t + 1', ['t']) } } };
    const compiled = toJs(expr, ['x'], scope);
    const program = interpret(expr, ['x'], scope);
    for (const x of [0, 1, -2.5]) {
      assertSame(program.evaluate(x), compiled.evaluate(x), `${source} with missing parameter at ${x}`);
    }
    compiled.update({ a: 4 });
    program.update({ a: 4 });
    for (const x of [0, 1, -2.5]) assertSame(program.evaluate(x), compiled.evaluate(x), `${source} after update at ${x}`);
    compiled.update({ a: -0.25 });
    program.update({ a: -0.25 });
    for (const x of [0, 1, -2.5]) assertSame(program.evaluate(x), compiled.evaluate(x), `${source} after second update at ${x}`);
  }
});

test('user-function arity mismatch, unknown calls and recursion depth match the target', skipWithoutCodegen, () => {
  const scope: Scope = {
    parameters: {},
    functions: {
      one: { params: ['t'], body: parse('t * 2', ['t']) },
      two: { params: ['t', 'u'], body: parse('t + u', ['t', 'u']) },
      shadows: { params: ['x'], body: parse('x^2 + 1', ['x']) },
    },
  };
  const cases: Expr[] = [
    { kind: 'call', name: 'one', args: [] },
    { kind: 'call', name: 'two', args: [{ kind: 'name', name: 'x' }] },
    { kind: 'call', name: 'one', args: [{ kind: 'name', name: 'x' }, { kind: 'name', name: 'x' }] },
    { kind: 'call', name: 'notDefined', args: [{ kind: 'name', name: 'x' }] },
    { kind: 'binary', op: '+', left: { kind: 'number', value: 1 }, right: { kind: 'call', name: 'one', args: [{ kind: 'name', name: 'x' }] } },
    // A function parameter named like a positional variable shadows it.
    { kind: 'call', name: 'shadows', args: [{ kind: 'name', name: 'x' }] },
  ];
  for (const expr of cases) {
    const compiled = toJs(expr, ['x'], scope);
    const program = interpret(expr, ['x'], scope);
    assertSame(program.evaluate(3), compiled.evaluate(3), JSON.stringify(expr));
  }

  // Recursive body: reference inlining stops at 64 nested expansions and yields NaN.
  const recursive: Scope = { parameters: {}, functions: { f: { params: ['t'], body: parse('f(t)', ['t'], [['f', 1]]) } } };
  const recursiveExpr = parse('f(x)', ['x'], [['f', 1]]);
  const compiled = toJs(recursiveExpr, ['x'], recursive);
  const program = interpret(recursiveExpr, ['x'], recursive);
  for (const x of [0, 1, -3]) assertSame(program.evaluate(x), compiled.evaluate(x), `recursive f at ${x}`);
  assert.ok(Number.isNaN(program.evaluate(1)), 'depth-limited recursion is NaN, not a throw');
});

test('random differential: 4000 generated expressions stay bit-identical', skipWithoutCodegen, () => {
  const random = rng(0x5eed);
  const scope: Scope = {
    parameters: { a: 2, b: -0.5, c: 3 },
    functions: { f: { params: ['t'], body: parse('t^2 + a', ['t']) } },
  };
  let checked = 0;
  for (let index = 0; index < 4000; index += 1) {
    const expr = randomExpression(random, 2 + Math.floor(random() * 4), ['x', 'y', 'a', 'b', 'c'], ['f']);
    const compiled = toJs(expr, ['x', 'y'], scope);
    const program = interpret(expr, ['x', 'y'], scope);
    for (const [x, y] of samplePoints) {
      assertSame(program.evaluate(x, y), compiled.evaluate(x, y), `expression #${index}`);
      checked += 1;
    }
  }
  assert.ok(checked >= 32000, `compared ${checked} values`);
});

const documents = [
  'a = 2\nk = 1 in [0, 5]\ny = sin(a x)\nf2(x) = k x^2',
  'm = 3h^2 - 3 + f(h)\nf(x) = x + k\nk = 10\nh = 1 in [-2, 2]',
  'r = 1 + cos(theta)\n(cos t, sin t)\n(u, v, sin(u) cos(v))',
  'z = x^2 - y^2 for x in [-2, 2], y in [-2, 2]\nx^2 + y^2 + z^2 = 1\npoint (1, 2, 3)',
  'x^2 + y^2 = 1\ny < x^2\n|y| <= 1\nview x [-5, 5] y [-1, 3]',
  'g(t) = t^3 - t\n(cos(3t), sin(2t)) { label: "lissajous" }\nd = g(2) + g(0.5)',
];

test('document scope and every statement expression match the reference compiler', skipWithoutCodegen, () => {
  for (const source of documents) {
    const document = parsePlot(source);
    assert.deepEqual(document.errors, [], source);
    const reference = scopeOf(document, { h: 2 });
    const interpretedScope = interpreterScopeOf(document, { h: 2 });
    assert.deepEqual(Object.keys(interpretedScope.parameters), Object.keys(reference.parameters), source);
    for (const name of Object.keys(reference.parameters)) {
      assertSame(interpretedScope.parameters[name], reference.parameters[name], `${source} parameter ${name}`);
    }

    for (const statement of document.statements) {
      for (const [expr, variables] of expressionsOf(statement)) {
        const compiled = toJs(expr, variables, reference);
        const program = interpret(expr, variables, interpretedScope);
        for (const [x, y, z] of samplePoints) {
          const values = variables.map(variable => ({ x, y, z, t: x, u: x, v: y, theta: y } as Record<string, number>)[variable]);
          assertSame(program.evaluate(...values), compiled.evaluate(...values), `${source} / ${statement.type} ${variables.join(',')}`);
        }
      }
    }
  }
});

function expressionsOf(statement: ReturnType<typeof parsePlot>['statements'][number]): Array<[Expr, string[]]> {
  switch (statement.type) {
    case 'explicit': return [[statement.body, ['x', 'y', 'z'].filter(axis => axis !== statement.axis)]];
    case 'polar': return [[statement.body, ['theta']]];
    case 'parametric': return statement.components.map(component => [component, statement.variables] as [Expr, string[]]);
    case 'implicit': return [[statement.left, ['x', 'y', 'z']], [statement.right, ['x', 'y', 'z']]];
    case 'function': return [[statement.body, statement.params]];
    case 'parameter': return [[statement.value, []]];
    case 'point': return statement.point.coords.map(coordinate => [coordinate, []] as [Expr, string[]]);
    case 'segment':
    case 'vector': return [...statement.from.coords, ...statement.to.coords].map(coordinate => [coordinate, []] as [Expr, string[]]);
    case 'circle': return [[statement.radius, []]];
    case 'arc': return [[statement.radius, []], [statement.from, []], [statement.to, []]];
    case 'polygon': return statement.points.flatMap(point => point.coords.map(coordinate => [coordinate, []] as [Expr, string[]]));
    case 'label': return statement.at.coords.map(coordinate => [coordinate, []] as [Expr, string[]]);
    default: return [];
  }
}

// ---------------------------------------------------------------------------
// GLSL numeric mode (implicit fields). The reference target is generated text,
// so it is evaluated in float64 with the same helper library the upstream test
// uses; the interpreter's float32 mode should match it to float32 resolution.

function evaluateGlslCode(code: string, uniforms: Record<string, number>, values: Record<string, number>): number {
  const mod = (a: number, b: number): number => a - b * Math.floor(a / b);
  const library: Record<string, number | ((...args: number[]) => number)> = {
    ipow: (base: number, exponent: number) => base ** exponent,
    spow: (base: number, exponent: number) => base ** exponent,
    atan: (first: number, second?: number) => second === undefined ? Math.atan(first) : Math.atan2(first, second),
    log: Math.log, log2: Math.log2, sin: Math.sin, cos: Math.cos, tan: Math.tan, asin: Math.asin, acos: Math.acos,
    sinh: Math.sinh, cosh: Math.cosh, tanh: Math.tanh, exp: Math.exp, sqrt: Math.sqrt, abs: Math.abs, floor: Math.floor,
    ceil: Math.ceil, sign: Math.sign, min: Math.min, max: Math.max, mod,
  };
  const names = [...Object.keys(library), ...Object.keys(uniforms), ...Object.keys(values)];
  const args = [...Object.values(library), ...Object.values(uniforms), ...Object.keys(values).map(name => values[name])];
  // eslint-disable-next-line no-new-func
  const evaluate = new Function(...names, `return ${code};`) as (...args: unknown[]) => number;
  return evaluate(...args);
}

const glslBattery = [
  'x^2 + y^2 - 1', 'sin x cos y', 'x^3 - y^2', 'x^-3 + y^2', '(x^2 + y^2)^0.5 - 1', 'e^(-x^2 - y^2)',
  'ln(x^2 + 1) + log(y^2 + 2) + log2(x^2 + 3) + log10(4 + y)', 'sqrt(x^2 + y^2) - 1', '|x| - |y|',
  'atan2(y, x) - 0.5', 'mod(x, 0.7) + mod(3, y + 5)', 'floor x + ceil y + round x + sign y',
  'min(x, y, 0) + max(x^2, y, 0)', 'sinh x + cosh y + tanh(x y)', 'tan(x / 2) + atan(x y)', 'a x^3 + b y^-2 + k',
];

test('glsl mode reproduces the generated GLSL field semantics to float32 resolution', skipWithoutCodegen, () => {
  const scope: Scope = {
    parameters: { a: 2, b: -0.5, k: 1.5, n: 3 },
    functions: {
      f: { params: ['t'], body: parse('t^2 + a', ['t']) },
      g: { params: ['t', 'u'], body: parse('t u + f(u)', ['t', 'u'], [['f', 1]]) },
    },
  };
  let worst = 0;
  for (const source of [...glslBattery, 'f(x) + g(x, y) + f(f(y))']) {
    const expr = parse(source, ['x', 'y'], [['f', 1], ['g', 2]]);
    const glsl = toGlsl(expr, ['x', 'y'], scope);
    const program = interpret(expr, ['x', 'y'], scope, { mode: 'glsl' });
    for (const [x, y] of samplePoints) {
      const expected = evaluateGlslCode(glsl.code, glsl.uniforms, { x, y });
      const actual = program.evaluate(x, y);
      const error = relativeError(actual, expected);
      assert.ok(error <= 2e-5 || (Number.isNaN(actual) && Number.isNaN(expected)),
        `${source}: ${format(actual)} vs ${format(expected)} (rel ${error}), code ${glsl.code}`);
      if (Number.isFinite(error)) worst = Math.max(worst, error);
    }
  }
  assert.ok(worst < 2e-5, `worst relative error ${worst}`);
});

test('glsl mode picks ipow or spow exactly where inlining would', () => {
  const scopeWithParameter: Scope = {
    parameters: { n: -2, a: 0.1 },
    functions: {
      byLiteral: { params: ['t'], body: parse('t^-2', ['t']) },
      byArgument: { params: ['e'], body: parse('a^e', ['e']) },
    },
  };
  const literalCall = parse('byLiteral(a)', ['a'], [['byLiteral', 1]]);
  const argumentCall = parse('byArgument(-2)', [], [['byArgument', 1]]);
  const uniformExponent = parse('a^n', ['a']);
  const direct = parse('a^-2', ['a']);

  // ipow and spow differ in float32 for this probe; the base arrives as a uniform.
  const base = Math.fround(0.1);
  const square = Math.fround(base * base);
  const ipowExpected = Math.fround(1 / square);
  const spowExpected = Math.fround(Math.pow(base, -2));
  assert.notEqual(ipowExpected, spowExpected, 'the two GLSL power paths must differ for this probe');

  assert.equal(interpret(direct, ['a'], scopeWithParameter, { mode: 'glsl' }).evaluate(0.1), ipowExpected);
  assert.equal(interpret(literalCall, ['a'], scopeWithParameter, { mode: 'glsl' }).evaluate(0.1), ipowExpected,
    'literal exponent inside a function body stays an integer power');
  assert.equal(interpret(argumentCall, [], scopeWithParameter, { mode: 'glsl' }).evaluate(), ipowExpected,
    'a literal argument is substituted by inlining, so it stays an integer power');
  assert.equal(interpret(uniformExponent, ['a'], scopeWithParameter, { mode: 'glsl' }).evaluate(0.1), spowExpected,
    'a parameter reaches the shader as a uniform, so the exponent is not a literal');
});

test('js and glsl modes differ exactly where the two upstream targets differ', () => {
  const js = (source: string, values: number[], variables: string[] = ['x']) =>
    interpret(parse(source, variables), variables, emptyScope).evaluate(...values);
  const glsl = (source: string, values: number[], variables: string[] = ['x']) =>
    interpret(parse(source, variables), variables, emptyScope, { mode: 'glsl' }).evaluate(...values);

  // Math.round is half-up toward +Infinity; GLSL uses floor(x + 0.5), so -0.5
  // becomes -0 in JavaScript and +0 in the shader target.
  assert.ok(Object.is(js('round x', [-0.5]), -0), 'JavaScript round keeps -0');
  assert.ok(Object.is(glsl('round x', [-0.5]), 0), 'GLSL floor(x + 0.5) yields +0');

  // The JavaScript target maps log/log10 to Math.log10; GLSL has only natural
  // log, so the emitter divides by log(10.0) in float32. For 100 that happens to
  // round to exactly 2, so check the documented formula itself.
  assert.equal(js('log x', [100]), 2);
  for (const value of [7, 100, 0.3, 1234]) {
    const expected = Math.fround(Math.fround(Math.log(Math.fround(value))) / Math.fround(Math.log(10)));
    assert.equal(glsl('log x', [value]), expected, `log ${value}`);
    assert.ok(Math.abs(expected - Math.log10(value)) < 1e-6);
  }

  // ln must stay natural log in both targets.
  assert.equal(js('ln x', [Math.E]), 1);
  assert.ok(Math.abs(glsl('ln x', [Math.E]) - 1) < 1e-6);

  // Everything is float32 in the shader target, float64 in the JavaScript one.
  assert.notEqual(js('1 / 3', []), glsl('1 / 3', []));
  assert.equal(glsl('1 / 3', []), Math.fround(1 / 3));
  assert.notEqual(js('sqrt 2', []), glsl('sqrt 2', []));

  // mod is floor-based in both targets, so negative operands agree.
  assert.equal(js('mod(x, 3)', [-1]), 2);
  assert.equal(glsl('mod(x, 3)', [-1]), 2);
});

test('derivative ASTs evaluated by the interpreter match central differences', () => {
  const scope: Scope = {
    parameters: { a: 2, b: -0.5, k: 1.5 },
    functions: { f: { params: ['t'], body: parse('t^2 + a', ['t']) }, g: { params: ['t', 'u'], body: parse('t u + f(u)', ['t', 'u'], [['f', 1]]) } },
  };
  const smooth = [
    'x^2 + y^2 - 1', 'sin x cos y', 'x^3 y - 2x / (y + 3)', 'e^(-x^2) + exp(x y)', 'tan(x / 2) + atan(x y)',
    'asin(x / 3) + acos(y / 3)', 'sinh x + cosh y + tanh(x y)', 'ln(x^2 + 1) + log(y^2 + 2) + log2(x^2 + 3) + log10(4 + y)',
    'sqrt(x^2 + y^2 + 1)', '(x^2 + 1)^(y^2 + 1)', '2^x + x^-2', '|x| + |y - 3|', 'atan2(y, x)', 'min(x, y) + max(x^2, y, 0)',
    'a x^k + b y^2 + k', 'f(x) + g(x, y) + f(f(y))', '-x^2 + (x y)^3',
  ];
  let worst = 0;
  for (const source of smooth) {
    for (const variable of ['x', 'y']) {
      const expr = parse(source, ['x', 'y'], [['f', 1], ['g', 2]]);
      const slope = interpret(derivative(expr, variable, scope), ['x', 'y'], scope);
      const value = interpret(expr, ['x', 'y'], scope);
      for (const [x, y] of samplePoints) {
        // Central differences lose all digits when the variable is ~0 and the
        // derivative has a pole there; skip those points, as the upstream test does.
        if (Math.abs(variable === 'x' ? x : y) < 0.05) continue;
        const h = 1e-5;
        const finite = variable === 'x'
          ? (value.evaluate(x + h, y) - value.evaluate(x - h, y)) / (2 * h)
          : (value.evaluate(x, y + h) - value.evaluate(x, y - h)) / (2 * h);
        const slopeValue = slope.evaluate(x, y);
        // Poles and non-finite central differences are outside the comparison;
        // the reference test uses interior sample points for the same reason.
        if (!Number.isFinite(finite) || !Number.isFinite(slopeValue)) continue;
        const error = relativeError(slopeValue, finite);
        assert.ok(error <= 1e-5, `d/d${variable} ${source} at (${x}, ${y}): ${error}`);
        if (Number.isFinite(error)) worst = Math.max(worst, error);
      }
    }
  }
  assert.ok(worst < 1e-5, `worst derivative error ${worst}`);
  assert.equal(interpret(parse('x^2 + a', ['x']), ['x'], scope).evaluate(3), 11);
});
