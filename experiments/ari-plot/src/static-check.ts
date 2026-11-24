/**
 * Static pre-evaluation validation of an expression and every user-function
 * body reachable from it.
 *
 * The walk is iterative on purpose: its whole job is to reject inputs that are
 * too deep, so it must not recurse over the AST itself. Limits are checked
 * before the interpreter ever walks the tree, so a hostile or accidental
 * deeply nested statement fails with a catchable `ResourceLimitError` instead
 * of a raw stack overflow mid-evaluation.
 *
 * What this does and does not bound:
 *  - It bounds the shape of every AST the evaluator can reach (input depth,
 *    nodes per AST, total nodes across input and reachable bodies).
 *  - It does not bound the size of the tree that textual inlining would build:
 *    a small function called twice per level doubles on every expansion. That
 *    cost stays the dynamic per-evaluation node budget's job, and the runtime
 *    stack guard is still the last line.
 */

import type { Expr } from '../reference/language/types.ts';
import type { Scope } from '../reference/compile/types.ts';
import { ResourceLimitError } from './errors.ts';

export interface StaticLimits {
  /** Maximum nesting depth of any single AST. Leaves are depth 1. */
  maxAstDepth: number;
  /** Maximum node count of any single AST. */
  maxAstNodes: number;
  /** Maximum node count of the input plus every reachable function body. */
  maxTotalNodes: number;
}

export const DEFAULT_STATIC_LIMITS: StaticLimits = {
  // Realistic statements in the upstream examples measure depth 5, nodes 11;
  // the generated differential corpus reaches depth 6. The upstream parser
  // itself survives ~2,000 nested calls and dies near 4,000, so 256 keeps a
  // wide margin over real input and a wide margin below both parser and
  // evaluator stack limits.
  maxAstDepth: 256,
  maxAstNodes: 10_000,
  maxTotalNodes: 50_000,
};

export interface StaticReport {
  /** Number of ASTs validated: the input plus reachable function bodies. */
  asts: number;
  totalNodes: number;
  deepest: number;
  /** Function names reached from the input, in discovery order. */
  functions: string[];
}

function childrenOf(expr: Expr): Expr[] {
  switch (expr.kind) {
    case 'unary':
    case 'abs': return [expr.arg];
    case 'binary': return [expr.left, expr.right];
    case 'call': return expr.args;
    default: return [];
  }
}

/**
 * Measure one AST iteratively. Returns the metrics without applying limits, so
 * tests and tooling can calibrate a limit against a known expression.
 */
export function measureAst(expr: Expr): { nodes: number; depth: number } {
  let nodes = 0;
  let depth = 0;
  const stack: Array<{ expr: Expr; depth: number }> = [{ expr, depth: 1 }];
  while (stack.length > 0) {
    const current = stack.pop() as { expr: Expr; depth: number };
    nodes += 1;
    if (current.depth > depth) depth = current.depth;
    for (const child of childrenOf(current.expr)) stack.push({ expr: child, depth: current.depth + 1 });
  }
  return { nodes, depth };
}

/**
 * Validate the input expression plus every transitively reachable user-function
 * body. `functions` is the scope's function table; calls to names that are not
 * in it are not followed (they evaluate to NaN, as in both reference targets).
 */
export function validateStatic(expr: Expr, functions: Scope['functions'], limits: StaticLimits = DEFAULT_STATIC_LIMITS): StaticReport {
  const pending: Array<{ where: string; expr: Expr }> = [{ where: 'input', expr }];
  const seen = new Set<string>();
  const reached: string[] = [];
  let asts = 0;
  let totalNodes = 0;
  let deepest = 0;

  while (pending.length > 0) {
    const current = pending.pop() as { where: string; expr: Expr };
    asts += 1;
    let nodes = 0;
    const calls: string[] = [];
    const stack: Array<{ expr: Expr; depth: number }> = [{ expr: current.expr, depth: 1 }];
    while (stack.length > 0) {
      const { expr: node, depth } = stack.pop() as { expr: Expr; depth: number };
      nodes += 1;
      totalNodes += 1;
      if (depth > limits.maxAstDepth) throw new ResourceLimitError('static-depth', depth, limits.maxAstDepth, current.where);
      if (nodes > limits.maxAstNodes) throw new ResourceLimitError('static-nodes', nodes, limits.maxAstNodes, current.where);
      if (totalNodes > limits.maxTotalNodes) throw new ResourceLimitError('static-total', totalNodes, limits.maxTotalNodes, current.where);
      if (depth > deepest) deepest = depth;
      if (node.kind === 'call' && Object.hasOwn(functions, node.name)) calls.push(node.name);
      for (const child of childrenOf(node)) stack.push({ expr: child, depth: depth + 1 });
    }
    for (const name of calls) {
      if (seen.has(name)) continue;
      seen.add(name);
      reached.push(name);
      pending.push({ where: `function ${name}`, expr: functions[name].body });
    }
  }

  return { asts, totalNodes, deepest, functions: reached };
}
