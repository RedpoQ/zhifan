/**
 * Interpreter-backed equivalent of `scopeOf` in reference/compile/scope.ts.
 *
 * Definition order, cycle rejection and override handling are delegated to the
 * upstream `definitionOrder`, so only the expression evaluator changes.
 */

import { definitionOrder } from '../reference/language/parse.ts';
import type { PlotDocument } from '../reference/language/types.ts';
import type { Scope } from '../reference/compile/types.ts';
import { interpret, type InterpreterOptions } from './interpreter.ts';

export function interpreterScopeOf(document: PlotDocument, overrides: Record<string, number> = {},
  options: InterpreterOptions = {}): Scope {
  const { ordered, cyclic } = definitionOrder(document.statements);
  if (cyclic.length > 0) throw new Error(`Circular definitions: ${cyclic.map(definition => definition.name).join(', ')}`);
  const scope: Scope = { parameters: {}, functions: {} };
  for (const definition of ordered) {
    if (definition.type === 'function') {
      scope.functions[definition.name] = { params: definition.params, body: definition.body };
    } else {
      scope.parameters[definition.name] = Object.hasOwn(overrides, definition.name)
        ? overrides[definition.name]
        : interpret(definition.value, [], scope, options).evaluate();
    }
  }
  return scope;
}
