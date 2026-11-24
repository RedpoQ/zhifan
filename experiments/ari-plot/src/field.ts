/**
 * CPU emulation of the numerics around the GLSL field shaders.
 *
 * ari-plot has no JavaScript path for implicit curves or surfaces: they are
 * evaluated on the GPU (reference/scene/implicit2d.ts, implicit3d.ts). To check
 * an interpreter could stand in for that path, the field is sampled on the CPU
 * and the same geometric algorithms are replayed: marching squares for 2D
 * contours and fixed-step ray marching for 3D iso-surfaces.
 */

import type { Expr } from '../reference/language/types.ts';
import type { Scope } from '../reference/compile/types.ts';
import { evenPowerRoot } from '../reference/compile/derivative.ts';
import { interpret, type InterpreterOptions } from './interpreter.ts';

export interface Rect {
  minX: number;
  minY: number;
  maxX: number;
  maxY: number;
}

export interface Segment {
  ax: number;
  ay: number;
  bx: number;
  by: number;
}

export interface Contour {
  segments: Segment[];
  /** Cells skipped because at least one corner was not finite. */
  nonFiniteCells: number;
  /** Cells where all four edges changed sign (ambiguous marching-squares case). */
  ambiguousCells: number;
}

/**
 * `Bindings.difference` from reference/scene/bindings.ts: build `left - right`
 * (or the even-power root of a single side) so a shaded region reuses the
 * curve's field.
 */
export function differenceField(left: Expr, right: Expr): Expr {
  const isZero = (expr: Expr): boolean => expr.kind === 'number' && expr.value === 0;
  if (isZero(right)) return evenPowerRoot(left);
  if (isZero(left)) return evenPowerRoot(right);
  return { kind: 'binary', op: '-', left, right };
}

export function fieldOf(expr: Expr, variables: string[], scope: Scope, options: InterpreterOptions = {}): (...values: number[]) => number {
  const program = interpret(expr, variables, scope, options);
  return (...values: number[]) => program.evaluate(...values);
}

function sign(value: number): number {
  return value > 0 ? 1 : value < 0 ? -1 : 0;
}

function crossing(a: number, b: number): boolean {
  return Number.isFinite(a) && Number.isFinite(b) && a * b < 0;
}

function interpolate(a: number, b: number): number {
  return a / (a - b);
}

/**
 * Marching squares over a regular grid. Ambiguous cells are resolved with the
 * cell-centre value, which is the standard asymptotic decider.
 */
export function contour(field: (x: number, y: number) => number, rect: Rect, columns: number, rows: number): Contour {
  const segments: Segment[] = [];
  let nonFiniteCells = 0;
  let ambiguousCells = 0;
  const dx = (rect.maxX - rect.minX) / columns;
  const dy = (rect.maxY - rect.minY) / rows;
  const values: number[] = [];
  for (let j = 0; j <= rows; j += 1) {
    for (let i = 0; i <= columns; i += 1) values[j * (columns + 1) + i] = field(rect.minX + i * dx, rect.minY + j * dy);
  }
  const at = (i: number, j: number): number => values[j * (columns + 1) + i];

  for (let j = 0; j < rows; j += 1) {
    for (let i = 0; i < columns; i += 1) {
      const a = at(i, j), b = at(i + 1, j), c = at(i + 1, j + 1), d = at(i, j + 1);
      if (![a, b, c, d].every(Number.isFinite)) { nonFiniteCells += 1; continue; }
      const bottom = crossing(a, b), right = crossing(b, c), top = crossing(c, d), left = crossing(d, a);
      const bottomPoint = (): [number, number] => [rect.minX + (i + interpolate(a, b)) * dx, rect.minY + j * dy];
      const rightPoint = (): [number, number] => [rect.minX + (i + 1) * dx, rect.minY + (j + interpolate(b, c)) * dy];
      const topPoint = (): [number, number] => [rect.minX + (i + interpolate(d, c)) * dx, rect.minY + (j + 1) * dy];
      const leftPoint = (): [number, number] => [rect.minX + i * dx, rect.minY + (j + interpolate(a, d)) * dy];
      const edges: Array<[number, number]> = [];
      if (bottom) edges.push(bottomPoint());
      if (right) edges.push(rightPoint());
      if (top) edges.push(topPoint());
      if (left) edges.push(leftPoint());
      if (edges.length === 2) {
        segments.push({ ax: edges[0][0], ay: edges[0][1], bx: edges[1][0], by: edges[1][1] });
      } else if (edges.length === 4) {
        // Saddle: pair crossings by the sign at the centre.
        ambiguousCells += 1;
        const centre = field(rect.minX + (i + 0.5) * dx, rect.minY + (j + 0.5) * dy);
        const sameAsA = sign(centre) === sign(a);
        const pairs: Array<[number, number]> = sameAsA
          ? [[0, 1], [2, 3]] // bottom-right, top-left
          : [[3, 0], [1, 2]];
        for (const [first, second] of pairs) {
          segments.push({ ax: edges[first][0], ay: edges[first][1], bx: edges[second][0], by: edges[second][1] });
        }
      }
    }
  }
  return { segments, nonFiniteCells, ambiguousCells };
}

export function midpointDistance(segment: Segment, distance: (x: number, y: number) => number): number {
  return distance((segment.ax + segment.bx) / 2, (segment.ay + segment.by) / 2);
}

export function centralDifference(field: (x: number, y: number) => number, x: number, y: number, h = 1e-5): [number, number] {
  return [
    (field(x + h, y) - field(x - h, y)) / (2 * h),
    (field(x, y + h) - field(x, y - h)) / (2 * h),
  ];
}

export interface Box {
  min: [number, number, number];
  max: [number, number, number];
}

/**
 * Replay of implicit3d.ts ray marching: slab entry/exit, 128 fixed steps to
 * bracket a sign change, then 8 refinement iterations (2 secant, 6 bisection)
 * and a final linear interpolation.
 */
export function rayMarchIso(field: (x: number, y: number, z: number) => number, origin: [number, number, number],
  direction: [number, number, number], box: Box, steps = 128, refine = 8): number | null {
  const length = Math.hypot(...direction);
  const dir: [number, number, number] = [direction[0] / length, direction[1] / length, direction[2] / length];
  let near = 0;
  let far = Infinity;
  for (let axis = 0; axis < 3; axis += 1) {
    if (dir[axis] === 0) {
      if (origin[axis] < box.min[axis] || origin[axis] > box.max[axis]) return null;
      continue;
    }
    const first = (box.min[axis] - origin[axis]) / dir[axis];
    const second = (box.max[axis] - origin[axis]) / dir[axis];
    near = Math.max(near, Math.min(first, second));
    far = Math.min(far, Math.max(first, second));
  }
  if (far <= near) return null;
  const at = (t: number): number => field(origin[0] + dir[0] * t, origin[1] + dir[1] * t, origin[2] + dir[2] * t);
  const step = (far - near) / steps;
  let ta = near;
  let fa = at(ta);
  let tb = ta;
  let fb = fa;
  let hit = false;
  for (let i = 1; i <= steps; i += 1) {
    tb = Math.min(near + step * (i + 0.5), far);
    fb = at(tb);
    if (fa * fb < 0) { hit = true; break; }
    ta = tb;
    fa = fb;
  }
  if (!hit) return null;
  for (let i = 0; i < refine; i += 1) {
    const tm = i < 2 ? ta + (tb - ta) * fa / (fa - fb) : 0.5 * (ta + tb);
    const fm = at(tm);
    if (fa * fm < 0) { tb = tm; fb = fm; } else { ta = tm; fa = fm; }
  }
  return ta + (tb - ta) * Math.min(Math.max(fa / (fa - fb), 0), 1);
}
