#!/usr/bin/env bash
# Run the deterministic learning-continuity tests (#1241).
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd -P)"
exec bash "$ROOT/scripts/frontend-node.sh" node --test \
  "$ROOT/scripts/perf/learning-continuity/observe.test.mjs" \
  "$ROOT/scripts/perf/learning-continuity/timeline.test.mjs" \
  "$ROOT/scripts/perf/learning-continuity/replay.test.mjs" \
  "$ROOT/scripts/perf/learning-continuity/probe.test.mjs" \
  "$ROOT/scripts/perf/learning-continuity/continuity.test.mjs" \
  "$ROOT/scripts/perf/learning-continuity/explainer.test.mjs" \
  "$ROOT/scripts/perf/learning-continuity/practice-observe.test.mjs" \
  "$ROOT/scripts/perf/learning-continuity/practice-replay.test.mjs" \
  "$ROOT/scripts/perf/learning-continuity/restore.test.mjs" \
  "$ROOT/scripts/perf/learning-continuity/state-probe.test.mjs"
