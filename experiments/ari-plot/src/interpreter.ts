/**
 * Restricted AST interpreter for the ari-plot expression language.
 *
 * Replaces the string-compiled JavaScript target (`reference/compile/js.ts`)
 * with a direct tree walk over the same AST. There is no string-to-code path
 * anywhere in this module.
 *
 * Two numeric modes:
 *  - `js`   reproduces the JavaScript target (float64, `Math.*`, `Math.pow`).
 *  - `glsl` reproduces the numeric model of the GLSL field target used for
 *           implicit curves/surfaces (float32 rounding per operation, `ipow`
 *           for integer exponents, `spow` otherwise, `mod`, `round`).
 *
 * User-defined functions are bound as thunks instead of being textually
 * inlined. The observable semantics match inlining: arguments are evaluated
 * in the caller's environment, every use of a parameter re-evaluates its
 * argument, and the same depth limit (64 nested expansions) turns into NaN.
 */

import type { Expr } from '../reference/language/types.ts';
import type { Scope } from '../reference/compile/types.ts';
import { ResourceLimitError } from './errors.ts';
import { DEFAULT_STATIC_LIMITS, validateStatic, type StaticReport } from './static-check.ts';

export { ResourceLimitError } from './errors.ts';
export type { ResourceKind } from './errors.ts';

export type NumericMode = 'js' | 'glsl';

export type UserFunctions = Record<string, { params: string[]; body: Expr }>;

export interface InterpreterOptions {
  /** Numeric model; defaults to `js` (the float64 JavaScript target). */
  mode?: NumericMode;
  /** Nested user-function expansions before a call becomes NaN. Matches `maxInlineDepth` in reference/compile/inline.ts. */
  maxCallDepth?: number;
  /** Evaluated AST nodes allowed per top-level `evaluate()` call. Excess is a resource limit, not a math result. */
  maxNodes?: number;
  /** `throw` (default, fail fast on hostile input) or `nan` (never throw, return NaN). */
  onNodeBudget?: 'throw' | 'nan';
  /** Static cap on the nesting depth of the input and of each reachable function body. */
  maxAstDepth?: number;
  /** Static cap on the node count of each individual AST (input or one body). */
  maxAstNodes?: number;
  /** Static cap on the node count of the input plus every reachable function body. */
  maxTotalNodes?: number;
}

export interface InterpreterStats {
  /** Top-level `evaluate()` calls. */
  evaluations: number;
  /** AST nodes visited across all evaluations. */
  nodes: number;
  /** Deepest nesting of user-function expansions seen. */
  maxCallDepth: number;
  /** Largest per-evaluation node count seen. */
  maxNodesPerEvaluation: number;
  /** How often the per-evaluation node budget was exhausted. */
  nodeBudgetHits: number;
}

export interface Program {
  readonly variables: string[];
  evaluate: (...values: number[]) => number;
  update: (parameters: Record<string, number>) => void;
  readonly stats: InterpreterStats;
  /** Result of the pre-evaluation static validation. */
  readonly static: StaticReport;
}

const maxInlineDepth = 64;
const defaultMaxNodes = 200_000;

const f32 = Math.fround;

const builtinNames = new Set(['sin', 'cos', 'tan', 'asin', 'acos', 'atan', 'atan2', 'sinh', 'cosh', 'tanh', 'exp', 'ln', 'log',
  'log2', 'log10', 'sqrt', 'abs', 'floor', 'ceil', 'round', 'sign', 'min', 'max', 'mod']);

const constants: Record<string, number> = { pi: Math.PI, tau: 2 * Math.PI, e: Math.E };

// GLSL helper constants, transcribed from reference/compile/glsl.ts.
const maxIntegerPower = 64;

interface Binding {
  name: string;
  arg: Expr;
  env: Env;
  /** Expansion depth of the call that created the binding; arguments are inlined at the call's depth. */
  depth: number;
  next: Binding | null;
}

interface Env {
  /** Positional values passed to the compiled expression (x, y, z, t, ...). */
  values: readonly number[];
  indexes: ReadonlyMap<string, number>;
  /** Parameter values; a missing parameter reads as `undefined` in `js` mode and NaN in `glsl` mode. */
  parameters: Record<string, number>;
  functions: UserFunctions;
  binding: Binding | null;
  state: State;
}

interface State {
  nodes: number;
  budget: number;
  onBudget: 'throw' | 'nan';
  mode: NumericMode;
  maxCallDepth: number;
  depth: number;
  peakDepth: number;
}

function findBinding(name: string, env: Env): Binding | null {
  for (let binding = env.binding; binding; binding = binding.next) {
    if (binding.name === name) return binding;
  }
  return null;
}

/** Literal value of an expression after the substitutions that inlining would have performed. */
function literalOf(expr: Expr, env: Env): number | undefined {
  if (expr.kind === 'number') return expr.value;
  if (expr.kind === 'unary') {
    const inner = literalOf(expr.arg, env);
    return inner === undefined ? undefined : -inner;
  }
  if (expr.kind === 'name') {
    const binding = findBinding(expr.name, env);
    return binding ? literalOf(binding.arg, binding.env) : undefined;
  }
  return undefined;
}

function lookup(name: string, env: Env): number | undefined {
  const binding = findBinding(name, env);
  if (binding) {
    // Inlining expands an argument at the depth of the call, not inside the
    // callee's body. Restore that depth while the argument is evaluated so the
    // recursion limit counts nested expansions, not evaluation nesting.
    const { state } = binding.env;
    const saved = state.depth;
    state.depth = binding.depth;
    try {
      return evaluate(binding.arg, binding.env);
    } finally {
      state.depth = saved;
    }
  }
  const index = env.indexes.get(name);
  if (index !== undefined) {
    // In the shader `x`, `y`, ... are float varyings and parameters are float uniforms.
    return env.state.mode === 'glsl' ? f32(env.values[index]) : env.values[index];
  }
  if (Object.hasOwn(constants, name)) return constants[name];
  const parameter = env.parameters[name];
  if (env.state.mode === 'glsl') return parameter === undefined ? NaN : f32(parameter);
  return parameter;
}

function evaluate(expr: Expr, env: Env): number | undefined {
  const state = env.state;
  state.nodes += 1;
  if (state.nodes > state.budget) {
    if (state.onBudget === 'nan') return NaN;
    throw new ResourceLimitError('nodes', state.nodes, state.budget);
  }
  switch (expr.kind) {
    case 'number':
      // `js` mode emits `String(value)`; that loses the sign of -0 and is otherwise exact.
      return state.mode === 'glsl' ? f32(expr.value) : Object.is(expr.value, -0) ? 0 : expr.value;
    case 'name':
      return lookup(expr.name, env);
    case 'unary': {
      const value = evaluate(expr.arg, env) as number;
      return state.mode === 'glsl' ? f32(-value) : -value;
    }
    case 'abs': {
      const value = evaluate(expr.arg, env) as number;
      return state.mode === 'glsl' ? f32(Math.abs(value)) : Math.abs(value);
    }
    case 'binary': {
      const left = evaluate(expr.left, env) as number;
      const right = evaluate(expr.right, env) as number;
      if (state.mode === 'glsl') {
        switch (expr.op) {
          case '+': return f32(left + right);
          case '-': return f32(left - right);
          case '*': return f32(left * right);
          case '/': return f32(left / right);
          case '^': return glslPower(left, expr.right, env);
        }
      }
      switch (expr.op) {
        case '+': return (left + right) as number;
        case '-': return (left - right) as number;
        case '*': return (left * right) as number;
        case '/': return (left / right) as number;
        case '^': return Math.pow(left, right);
      }
    }
    case 'call':
      return call(expr, env);
  }
  // Unreachable: every Expr kind returns above. Keeps the return type honest.
  return undefined;
}

/** GLSL `pow` replacement: `ipow` for literal integer exponents, `spow` otherwise. */
function glslPower(base: number, exponent: Expr, env: Env): number {
  const literal = literalOf(exponent, env);
  if (literal !== undefined && Number.isInteger(literal) && Math.abs(literal) <= maxIntegerPower) return ipow(base, literal);
  return spow(base, evaluate(exponent, env) as number);
}

/** GLSL helper `ipow`: repeated float multiplication, |n| <= 64. */
function ipow(base: number, exponent: number): number {
  let result = 1;
  for (let i = 0; i < maxIntegerPower; i += 1) {
    if (i >= Math.abs(exponent)) break;
    result = f32(result * base);
  }
  return exponent < 0 ? f32(1 / result) : result;
}

/** GLSL helper `spow`: `pow`, with the sign restored for negative bases and integer exponents. */
function spow(base: number, exponent: number): number {
  if (base >= 0 || exponent !== Math.floor(exponent)) return f32(Math.pow(base, exponent));
  const result = f32(Math.pow(-base, exponent));
  return glslMod(exponent, 2) === 0 ? result : f32(-result);
}

/** GLSL `mod(x, y) = x - y * floor(x / y)`, in float32. */
function glslMod(dividend: number, divisor: number): number {
  return f32(dividend - f32(divisor * f32(Math.floor(f32(dividend / divisor)))));
}

/** JavaScript target's `mod` helper from reference/compile/js.ts. */
function floorMod(dividend: number, divisor: number): number {
  return dividend - divisor * Math.floor(dividend / divisor);
}

function call(expr: Extract<Expr, { kind: 'call' }>, env: Env): number | undefined {
  const state = env.state;
  if (builtinNames.has(expr.name)) {
    const args = expr.args.map(arg => evaluate(arg, env) as number);
    return state.mode === 'glsl' ? applyGlslBuiltin(expr.name, args) : applyJsBuiltin(expr.name, args);
  }
  const user = env.functions[expr.name];
  // A call that is neither builtin nor a known user function emits NaN in both targets,
  // and its arguments are never evaluated.
  if (!user) return NaN;
  // Reference inlining checks arity and depth before inlining arguments.
  if (user.params.length !== expr.args.length) return NaN;
  if (state.depth >= state.maxCallDepth) return NaN;
  // Function bodies are defined at the top level, so their free names resolve
  // in the global scope, not in the caller's bindings. Textual inlining has the
  // same property: only the callee's own parameters are substituted. Arguments
  // are evaluated in the caller's environment, which is why each binding keeps
  // a reference to it.
  const callDepth = state.depth;
  let binding: Binding | null = null;
  for (let index = user.params.length - 1; index >= 0; index -= 1) {
    binding = { name: user.params[index], arg: expr.args[index], env, depth: callDepth, next: binding };
  }
  state.depth += 1;
  if (state.depth > state.peakDepth) state.peakDepth = state.depth;
  try {
    return evaluate(user.body, { values: env.values, indexes: env.indexes, parameters: env.parameters, functions: env.functions, state, binding });
  } finally {
    state.depth -= 1;
  }
}

function applyJsBuiltin(name: string, args: number[]): number {
  switch (name) {
    case 'sin': return Math.sin(args[0]);
    case 'cos': return Math.cos(args[0]);
    case 'tan': return Math.tan(args[0]);
    case 'asin': return Math.asin(args[0]);
    case 'acos': return Math.acos(args[0]);
    case 'atan': return Math.atan(args[0]);
    case 'atan2': return Math.atan2(args[0], args[1]);
    case 'sinh': return Math.sinh(args[0]);
    case 'cosh': return Math.cosh(args[0]);
    case 'tanh': return Math.tanh(args[0]);
    case 'exp': return Math.exp(args[0]);
    case 'ln': return Math.log(args[0]);
    case 'log':
    case 'log10': return Math.log10(args[0]);
    case 'log2': return Math.log2(args[0]);
    case 'sqrt': return Math.sqrt(args[0]);
    case 'abs': return Math.abs(args[0]);
    case 'floor': return Math.floor(args[0]);
    case 'ceil': return Math.ceil(args[0]);
    case 'round': return Math.round(args[0]);
    case 'sign': return Math.sign(args[0]);
    case 'min': return Math.min(...args);
    case 'max': return Math.max(...args);
    case 'mod': return floorMod(args[0], args[1]);
    default: return NaN;
  }
}

function applyGlslBuiltin(name: string, args: number[]): number {
  switch (name) {
    case 'sin': return f32(Math.sin(args[0]));
    case 'cos': return f32(Math.cos(args[0]));
    case 'tan': return f32(Math.tan(args[0]));
    case 'asin': return f32(Math.asin(args[0]));
    case 'acos': return f32(Math.acos(args[0]));
    case 'atan': return f32(Math.atan(args[0]));
    case 'atan2': return f32(Math.atan2(args[0], args[1]));
    case 'sinh': return f32(Math.sinh(args[0]));
    case 'cosh': return f32(Math.cosh(args[0]));
    case 'tanh': return f32(Math.tanh(args[0]));
    case 'exp': return f32(Math.exp(args[0]));
    case 'ln': return f32(Math.log(args[0]));
    case 'log':
    case 'log10': return f32(f32(Math.log(args[0])) / f32(Math.log(10)));
    case 'log2': return f32(Math.log2(args[0]));
    case 'sqrt': return f32(Math.sqrt(args[0]));
    case 'abs': return f32(Math.abs(args[0]));
    case 'floor': return f32(Math.floor(args[0]));
    case 'ceil': return f32(Math.ceil(args[0]));
    case 'round': return f32(Math.floor(f32(args[0] + 0.5)));
    case 'sign': return f32(Math.sign(args[0]));
    case 'min': return args.reduce((left, right) => f32(Math.min(left, right)));
    case 'max': return args.reduce((left, right) => f32(Math.max(left, right)));
    case 'mod': return glslMod(args[0], args[1]);
    default: return NaN;
  }
}

export function interpret(expr: Expr, variables: string[], scope: Scope, options: InterpreterOptions = {}): Program {
  // Reject oversized input before any evaluation is attempted. This is also why
  // the walk in static-check.ts is iterative: it must survive the depth it reports.
  const report = validateStatic(expr, scope.functions, {
    maxAstDepth: options.maxAstDepth ?? DEFAULT_STATIC_LIMITS.maxAstDepth,
    maxAstNodes: options.maxAstNodes ?? DEFAULT_STATIC_LIMITS.maxAstNodes,
    maxTotalNodes: options.maxTotalNodes ?? DEFAULT_STATIC_LIMITS.maxTotalNodes,
  });
  const mode = options.mode ?? 'js';
  const parameters = Object.assign(Object.create(null) as Record<string, number>, scope.parameters);
  const functions: UserFunctions = Object.assign(Object.create(null) as UserFunctions, scope.functions);
  const indexes = new Map(variables.map((name, index) => [name, index]));
  const state: State = {
    nodes: 0,
    budget: options.maxNodes ?? defaultMaxNodes,
    onBudget: options.onNodeBudget ?? 'throw',
    mode,
    maxCallDepth: options.maxCallDepth ?? maxInlineDepth,
    depth: 0,
    peakDepth: 0,
  };
  const stats: InterpreterStats = { evaluations: 0, nodes: 0, maxCallDepth: 0, maxNodesPerEvaluation: 0, nodeBudgetHits: 0 };

  return {
    variables,
    evaluate: (...values: number[]): number => {
      const env: Env = { values, indexes, parameters, functions, binding: null, state };
      state.nodes = 0;
      state.peakDepth = 0;
      stats.evaluations += 1;
      try {
        return evaluate(expr, env) as number;
      } catch (error) {
        if (error instanceof ResourceLimitError) {
          stats.nodeBudgetHits += 1;
          throw error;
        }
        // A deeply nested AST (or a deeply nested chain of re-evaluated
        // arguments) can exhaust the JavaScript stack. Surface it as a resource
        // limit so callers never have to distinguish it from a math result.
        if (error instanceof RangeError) {
          if (state.onBudget === 'nan') {
            stats.nodeBudgetHits += 1;
            return NaN;
          }
          throw new ResourceLimitError('stack', state.nodes, state.budget);
        }
        throw error;
      } finally {
        stats.nodes += state.nodes;
        if (state.nodes > stats.maxNodesPerEvaluation) stats.maxNodesPerEvaluation = state.nodes;
        if (state.peakDepth > stats.maxCallDepth) stats.maxCallDepth = state.peakDepth;
      }
    },
    update: next => { Object.assign(parameters, next); },
    stats,
    static: report,
  };
}

/** Parse-free convenience: evaluate one expression with named values. */
export function evaluateWith(expr: Expr, values: Record<string, number>, scope: Scope, options: InterpreterOptions = {}): number {
  const names = Object.keys(values);
  const program = interpret(expr, names, scope, options);
  return program.evaluate(...names.map(name => values[name]));
}
