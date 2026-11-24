/** Shared helpers for the ari-plot interpreter experiment. */

import assert from 'node:assert/strict';
import { createContext, parseExpression } from '../reference/language/expression.ts';
import { toJs } from '../reference/compile/js.ts';
import type { Expr } from '../reference/language/types.ts';
import type { Compiled, Scope } from '../reference/compile/types.ts';
import { interpret } from '../src/interpreter.ts';

/**
 * `new Function` is available unless the process runs with
 * `--disallow-code-generation-from-strings`. Tests that need the reference
 * compiler skip themselves in that mode, which is what proves the interpreter
 * works without any string-to-code path.
 */
export const codegenAllowed = ((): boolean => {
  try {
    // Test-only probe of the runtime flag. Nothing under src/ uses code generation.
    // eslint-disable-next-line no-new-func
    new Function('return 1');
    return true;
  } catch {
    return false;
  }
})();

export const emptyScope: Scope = { parameters: {}, functions: {} };

export function parse(source: string, parameters: string[] = [], functions: Array<[string, number]> = []): Expr {
  return parseExpression(source, createContext(parameters, functions));
}

export function compile(source: string, variables: string[], scope: Scope = emptyScope): Compiled {
  return toJs(parse(source, variables), variables, scope);
}

export function interpreted(source: string, variables: string[], scope: Scope = emptyScope) {
  return interpret(parse(source, variables), variables, scope);
}

export function format(value: unknown): string {
  if (typeof value !== 'number') return String(value);
  if (Number.isNaN(value)) return 'NaN';
  if (Object.is(value, -0)) return '-0';
  return String(value);
}

/** Bitwise comparison: distinguishes -0 from 0 and treats NaN as equal to NaN. */
export function assertSame(actual: unknown, expected: unknown, message: string): void {
  assert.ok(Object.is(actual, expected), `${message}: actual=${format(actual)} expected=${format(expected)}`);
}

export function same(actual: unknown, expected: unknown): boolean {
  return Object.is(actual, expected);
}

/** Relative difference, with NaN/infinity handled explicitly. */
export function relativeError(actual: number, expected: number): number {
  if (Object.is(actual, expected)) return 0;
  if (Number.isNaN(actual) || Number.isNaN(expected)) return Number.NaN;
  if (!Number.isFinite(expected)) return Number.isFinite(actual) ? Number.POSITIVE_INFINITY : 0;
  return Math.abs(actual - expected) / Math.max(1, Math.abs(expected));
}

/** Deterministic PRNG (mulberry32) so differential runs are reproducible. */
export function rng(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = state;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export function randomExpression(random: () => number, depth: number, names: string[], functions: string[] = []): Expr {
  const pick = <T>(items: readonly T[]): T => items[Math.min(items.length - 1, Math.floor(random() * items.length))];
  if (depth <= 0) {
    const leaf = random();
    if (leaf < 0.35) return { kind: 'number', value: pick([0, 1, -1, 2, 0.5, 3, 0.1, 1e6, 1e-6, 7]) };
    if (leaf < 0.85) return { kind: 'name', name: pick([...names, 'pi', 'tau', 'e']) };
    return { kind: 'name', name: pick(names) };
  }
  const roll = random();
  if (roll < 0.1) return { kind: 'unary', op: '-', arg: randomExpression(random, depth - 1, names, functions) };
  if (roll < 0.18) return { kind: 'abs', arg: randomExpression(random, depth - 1, names, functions) };
  if (roll < 0.75) {
    const op = pick(['+', '-', '*', '/', '^'] as const);
    return { kind: 'binary', op, left: randomExpression(random, depth - 1, names, functions), right: randomExpression(random, depth - 1, names, functions) };
  }
  if (roll < 0.85 && functions.length > 0) {
    return { kind: 'call', name: pick(functions), args: [randomExpression(random, depth - 1, names, functions)] };
  }
  const unary = ['sin', 'cos', 'tan', 'asin', 'acos', 'atan', 'sinh', 'cosh', 'tanh', 'exp', 'ln', 'log', 'log2', 'log10', 'sqrt',
    'abs', 'floor', 'ceil', 'round', 'sign'] as const;
  const binary = ['atan2', 'mod', 'min', 'max'] as const;
  if (random() < 0.5) return { kind: 'call', name: pick(unary), args: [randomExpression(random, depth - 1, names, functions)] };
  const name = pick(binary);
  const arity = name === 'min' || name === 'max' ? 2 + Math.floor(random() * 2) : 2;
  return { kind: 'call', name, args: Array.from({ length: arity }, () => randomExpression(random, depth - 1, names, functions)) };
}

/** Point grid used by nearly every differential test. */
export const samplePoints: Array<[number, number, number]> = [
  [0.3, 0.7, 0.1],
  [1.2, -0.4, -0.7],
  [-1.7, 2.1, 0.9],
  [2.5, 0.05, -1.3],
  [0, 0, 0],
  [-0.5, -2.25, 1.75],
  [1e-3, 7.5, -3.5],
  [-3.75, 0.125, 4.5],
];
