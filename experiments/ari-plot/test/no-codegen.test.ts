import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { toJs } from '../reference/compile/js.ts';
import { parsePlot } from '../reference/language/parse.ts';
import { interpreterScopeOf } from '../src/document.ts';
import { interpret, ResourceLimitError } from '../src/interpreter.ts';
import { contour, differenceField, fieldOf, rayMarchIso } from '../src/field.ts';
import { codegenAllowed, emptyScope, parse } from './testutil.ts';

const sourceDirectory = fileURLToPath(new URL('../src/', import.meta.url));

/** Patterns that would reintroduce a string-to-code path. */
const forbidden = [
  { pattern: /\bnew\s+Function\b/, label: 'new Function' },
  { pattern: /\bFunction\s*\(/, label: 'Function(' },
  { pattern: /\beval\s*\(/, label: 'eval(' },
  { pattern: /\bimport\s*\(/, label: 'dynamic import(' },
  { pattern: /\bWebAssembly\b/, label: 'WebAssembly' },
  { pattern: /['"]node:vm['"]/, label: 'node:vm' },
  { pattern: /\brequire\s*\(/, label: 'require(' },
];

test('no interpreter module contains a string-to-code path', () => {
  const files = readdirSync(sourceDirectory).filter(name => name.endsWith('.ts'));
  assert.ok(files.includes('interpreter.ts'));
  for (const file of files) {
    const source = readFileSync(`${sourceDirectory}${file}`, 'utf8');
    for (const { pattern, label } of forbidden) {
      const match = pattern.exec(source);
      assert.equal(match, null, `${file} contains ${label} at index ${match?.index ?? -1}`);
    }
  }
});

test('interpreter works with code generation disabled at the process level', {
  skip: codegenAllowed ? 'run under --disallow-code-generation-from-strings to execute this proof' : false,
}, () => {
  // The flag is real: both the reference compiler and a direct probe fail.
  assert.throws(() => new Function('return 1'), /code generation|EvalError/i);
  assert.throws(() => toJs(parse('x + 1', ['x']), ['x'], emptyScope), /code generation|EvalError/i);

  // Full pipeline: parse -> scope -> surface grid -> implicit contour -> ray march.
  const document = parsePlot('a = 1.5\nz = x^2 - y^2 for x in [-2, 2], y in [-2, 2]\nx^2 + y^2 + z^2 = a^2');
  assert.deepEqual(document.errors, []);
  const scope = interpreterScopeOf(document);
  assert.equal(scope.parameters.a, 1.5);

  const surface = document.statements.find(statement => statement.type === 'explicit');
  assert.ok(surface && surface.type === 'explicit');
  if (!surface || surface.type !== 'explicit') return;
  const evaluateSurface = interpret(surface.body, ['x', 'y'], scope);
  let sum = 0;
  for (let j = 0; j <= 96; j += 1) for (let i = 0; i <= 96; i += 1) sum += evaluateSurface.evaluate(-2 + 4 * i / 96, -2 + 4 * j / 96);
  assert.ok(Number.isFinite(sum));

  const implicit = document.statements.find(statement => statement.type === 'implicit');
  assert.ok(implicit && implicit.type === 'implicit');
  if (!implicit || implicit.type !== 'implicit') return;
  const field = fieldOf(differenceField(implicit.left, implicit.right), ['x', 'y', 'z'], scope);
  const circle = fieldOf(differenceField(parse('x^2 + y^2 - 1', ['x', 'y']), parse('0', [])), ['x', 'y'], scope);
  const result = contour(circle, { minX: -1.5, minY: -1.5, maxX: 1.5, maxY: 1.5 }, 96, 96);
  assert.ok(result.segments.length > 200);
  for (const segment of result.segments) {
    const x = (segment.ax + segment.bx) / 2, y = (segment.ay + segment.by) / 2;
    assert.ok(Math.abs(Math.hypot(x, y) - 1) < 1e-3);
  }
  // Static validation runs without any code generation as well.
  let tooDeep: import('../reference/language/types.ts').Expr = { kind: 'name', name: 'x' };
  for (let index = 0; index < 300; index += 1) tooDeep = { kind: 'binary', op: '+', left: { kind: 'number', value: 1 }, right: tooDeep };
  try {
    interpret(tooDeep, ['x'], emptyScope);
    assert.fail('a 300-deep expression must be rejected statically');
  } catch (error) {
    assert.ok(error instanceof ResourceLimitError);
    assert.equal(error.kind, 'static-depth');
    assert.equal(error.where, 'input');
  }

  const hit = rayMarchIso(field, [3, 2.5, 2], [-3, -2.5, -2], { min: [-1.5, -1.5, -1.5], max: [1.5, 1.5, 1.5] });
  assert.ok(hit !== null);
  const length = Math.hypot(3, 2.5, 2);
  const point = [3 - 3 / length * hit, 2.5 - 2.5 / length * hit, 2 - 2 / length * hit];
  assert.ok(Math.abs(Math.hypot(...point) - 1.5) < 1e-6, `sphere hit radius ${Math.hypot(...point)}`);
});
