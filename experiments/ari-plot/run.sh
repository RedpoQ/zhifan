#!/usr/bin/env bash
# Reproduce the whole experiment. Output is teed into <repo>/.logs/.
set -euo pipefail

root="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
cd "$root"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
log=".logs/ari-plot-${stamp}.log"
mkdir -p .logs

# Node 24 runs the TypeScript sources directly. The reference snapshot keeps
# upstream's extensionless imports, resolved by the hook; parameter properties
# in the upstream code require --experimental-transform-types.
node_flags=(--experimental-transform-types --disable-warning=ExperimentalWarning
  --import ./experiments/ari-plot/scripts/ts-resolve.mjs)

{
  echo "# ari-plot restricted-interpreter experiment"
  echo "commit: $(git rev-parse HEAD)"
  echo "branch: $(git rev-parse --abbrev-ref HEAD)"
  echo "node: $(node --version)"
  echo "date: $stamp"
  echo
  echo "## reference snapshot"
  ./experiments/ari-plot/scripts/sync-reference.sh
  echo
  echo "## typecheck (frontend/node_modules/typescript, no new dependency)"
  frontend/node_modules/typescript/bin/tsc -p experiments/ari-plot/tsconfig.json
  echo "typecheck: PASS"
  echo
  echo "## tests, reference compiler available"
  node "${node_flags[@]}" --test experiments/ari-plot/test/*.test.ts
  echo
  echo "## tests, --disallow-code-generation-from-strings"
  node "${node_flags[@]}" --disallow-code-generation-from-strings --test experiments/ari-plot/test/*.test.ts
  echo
  echo "## bench"
  node "${node_flags[@]}" experiments/ari-plot/scripts/bench.ts
} 2>&1 | tee "$log"

echo
echo "log: $log"
