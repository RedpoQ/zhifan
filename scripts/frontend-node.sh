#!/usr/bin/env bash
# Run a frontend command only on an acceptable Node toolchain.
#
# The baseline is `.node-version` at the repository root (Tier 1 docs: the file
# is the single source of the pinned version). The rule is intentionally narrow:
#   * Node must exist and report a parseable `major.minor.patch`.
#   * Major must equal the baseline major (a different major is a different
#     toolchain, even when it is numerically newer).
#   * The version must be at least the baseline, so 24.22.3 is accepted for a
#     24.21.0 baseline while 24.20.x is rejected.
#   * npm must exist, because every frontend command goes through it or through
#     a local binary that npm installed.
#
# Usage: scripts/frontend-node.sh <command> [args...]
#
# The command runs from `frontend/`, so relative paths and npm scripts resolve;
# its arguments are passed through untouched and its exit code is the script's
# own exit code. Missing or unrecognisable toolchain reports `BLOCKED` (exit 1);
# a usage error reports `USAGE` (exit 2).
#
set -uo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
BASELINE_FILE="$ROOT/.node-version"

blocked() {
  echo "BLOCKED: $*" >&2
  exit 1
}

usage() {
  echo "USAGE: scripts/frontend-node.sh <command> [args...]" >&2
  exit 2
}

[[ $# -ge 1 ]] || usage

[[ -f "$BASELINE_FILE" ]] || blocked "missing $BASELINE_FILE; cannot decide the Node baseline"
baseline_raw="$(tr -d '[:space:]' < "$BASELINE_FILE")"
[[ "$baseline_raw" =~ ^([0-9]+)\.([0-9]+)\.([0-9]+)$ ]] \
  || blocked "unreadable .node-version (expected major.minor.patch, got '$baseline_raw')"
baseline_major="${BASH_REMATCH[1]}"
baseline_minor="${BASH_REMATCH[2]}"
baseline_patch="${BASH_REMATCH[3]}"

command -v node >/dev/null 2>&1 || blocked "node not found on PATH"
command -v npm >/dev/null 2>&1 || blocked "npm not found on PATH"

node_raw="$(node --version 2>/dev/null)" || blocked "'node --version' failed"
node_raw="$(printf '%s' "$node_raw" | tr -d '[:space:]')"
[[ "$node_raw" =~ ^v?([0-9]+)\.([0-9]+)\.([0-9]+)$ ]] \
  || blocked "unrecognised node version '$node_raw' (expected vMAJOR.MINOR.PATCH from .node-version $baseline_raw)"
node_major="${BASH_REMATCH[1]}"
node_minor="${BASH_REMATCH[2]}"
node_patch="${BASH_REMATCH[3]}"

[[ "$node_major" -eq "$baseline_major" ]] \
  || blocked "node $node_major.x is not the pinned major $baseline_major.x (.node-version $baseline_raw)"

if (( node_minor < baseline_minor )) \
  || (( node_minor == baseline_minor && node_patch < baseline_patch )); then
  blocked "node ${node_major}.${node_minor}.${node_patch} is older than the .node-version baseline $baseline_raw"
fi

echo "node ${node_major}.${node_minor}.${node_patch} satisfies .node-version $baseline_raw; npm $(command -v npm)" >&2

cd -- "$ROOT/frontend" || blocked "cannot enter $ROOT/frontend"
exec "$@"
