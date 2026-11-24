// Resolve the upstream package's extensionless relative imports.
//
// The reference snapshot is copied byte-for-byte from ari-plot, whose ESM
// sources omit `.ts` extensions (they are compiled by tsc, not run directly).
// Node's ESM resolver needs the extension, so this synchronous resolve hook
// retries a failed relative resolution with `.ts` appended. Nothing else is
// touched: no source rewriting, no transform.
import { registerHooks } from 'node:module';

registerHooks({
  resolve(specifier, context, nextResolve) {
    try {
      return nextResolve(specifier, context);
    } catch (error) {
      if (specifier.startsWith('.') && !/\.[cm]?[jt]sx?$/.test(specifier)) {
        try {
          return nextResolve(`${specifier}.ts`, context);
        } catch {
          // fall through to the original failure
        }
      }
      throw error;
    }
  },
});
