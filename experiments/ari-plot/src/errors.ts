/** Resource-limit failures, kept in their own module so the static validator and
 * the interpreter can both use them without an import cycle. */

export type ResourceKind =
  | 'static-depth' // an AST is deeper than the static depth cap
  | 'static-nodes' // one AST has more nodes than the static per-AST cap
  | 'static-total' // input plus reachable bodies exceed the static total cap
  | 'nodes' // dynamic per-evaluation node budget
  | 'stack'; // JavaScript call stack exhausted during evaluation

export class ResourceLimitError extends Error {
  readonly kind: ResourceKind;
  readonly nodes: number;
  readonly budget: number;
  /** Which AST hit the limit: `input` or `function <name>`. */
  readonly where: string | undefined;

  constructor(kind: ResourceKind, nodes: number, budget: number, where?: string) {
    super(kind === 'stack'
      ? `Expression evaluation exceeded the JavaScript call stack (${nodes} nodes visited)`
      : kind === 'nodes'
        ? `Expression evaluation exceeded ${budget} nodes (${nodes} visited)`
        : `Expression ${where ?? 'input'} exceeds the limit ${budget} (measured ${nodes})`);
    this.name = 'ResourceLimitError';
    this.kind = kind;
    this.nodes = nodes;
    this.budget = budget;
    this.where = where;
  }
}
