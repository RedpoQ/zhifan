#!/usr/bin/env bash
# One entry point for the Tier 1 validation rows in docs/TEST_GATE.md, plus a
# local full run. docs/TEST_GATE.md stays the canonical contract; this script
# only carries the exact commands so they are not retyped by hand.
#
#   scripts/verify.sh docs
#       git diff --check, git diff --cached --check, and
#       `python3 scripts/check_docs_links.py` (links, cited paths, section refs).
#
#   scripts/verify.sh backend --test tests/test_foo.py [--test ...]
#   scripts/verify.sh frontend --test src/pages/Foo.test.tsx [--test ...]
#       The Tier 1 row for that side: targeted tests plus the unconditional
#       debug gates (backend: the 4 architecture gate modules; frontend: lint and
#       build). At least one --test path is required: passing only the mode would
#       run nothing targeted and report a green result for no evidence, so an
#       empty target list is a usage error, never a PASS.
#
#   scripts/verify.sh cross --backend-test tests/test_foo.py \
#                           --frontend-test src/pages/Foo.test.tsx
#       Both sides, each with its own explicit list. The two lists never share a
#       parser, so there is no "which side is this path for" guesswork.
#
#   scripts/verify.sh full
#       Backend suite (`pytest`, all of it) + Web unit suite (`npm test`, which
#       excludes the subprocess *.integration.test.tsx files) + the subprocess
#       integration suite (`npm run test:integration`, real uvicorn + PDF
#       worker). It binds an ephemeral loopback port, picked by the test file
#       itself, so it never takes 8010/5173/3199. Tauri/Rust stays a separate
#       Tier 2 row and is not run here.
#
# The frontend commands go through scripts/frontend-node.sh, so the pinned
# .node-version is enforced before anything runs. The local Vitest binary is used
# directly and must already exist: nothing is installed or downloaded here, and
# a missing toolchain reports BLOCKED instead of fetching it.
#
# Every step is logged to a fresh .logs/verify/<mode>-<timestamp>-XXXXXX.log
# (mktemp, so two runs in the same second cannot share a file). The first failing
# command stops the run and its exit code is this script's exit code, so a
# failure can never be reported as a pass. Usage errors exit 2; BLOCKED (missing
# interpreter or toolchain) exits 1.

set -uo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
MODE=""
ARCH_GATES=(
  tests/test_architecture_gate_imports.py
  tests/test_architecture_gate_sqlite.py
  tests/test_architecture_gate_review_sql.py
  tests/test_architecture_gate_frontend.py
)

usage() {
  echo "USAGE: $*" >&2
  cat >&2 <<'EOF'
  scripts/verify.sh docs
  scripts/verify.sh backend --test <backend test path> [--test ...]
  scripts/verify.sh frontend --test <frontend test path> [--test ...]
  scripts/verify.sh cross --backend-test <path> --frontend-test <path>
  scripts/verify.sh full
EOF
  exit 2
}

blocked() {
  echo "BLOCKED: $*" >&2
  exit 1
}

[ $# -ge 1 ] || usage "missing mode"
MODE="$1"
shift

BACKEND_TESTS=()
FRONTEND_TESTS=()

case "$MODE" in
  docs|full)
    [ $# -eq 0 ] || usage "mode '$MODE' takes no options (got '$*')"
    ;;
  backend)
    while [ $# -gt 0 ]; do
      case "$1" in
        --test)
          [ $# -ge 2 ] || usage "--test needs a path"
          BACKEND_TESTS+=("${2#backend/}")
          shift 2
          ;;
        *) usage "mode 'backend' does not accept '$1'; use --test <path>" ;;
      esac
    done
    [ ${#BACKEND_TESTS[@]} -gt 0 ] \
      || usage "mode 'backend' needs at least one --test <path> (architecture gates alone are not a targeted run)"
    ;;
  frontend)
    while [ $# -gt 0 ]; do
      case "$1" in
        --test)
          [ $# -ge 2 ] || usage "--test needs a path"
          FRONTEND_TESTS+=("${2#frontend/}")
          shift 2
          ;;
        *) usage "mode 'frontend' does not accept '$1'; use --test <path>" ;;
      esac
    done
    [ ${#FRONTEND_TESTS[@]} -gt 0 ] \
      || usage "mode 'frontend' needs at least one --test <path> (lint/build alone are not a targeted run)"
    ;;
  cross)
    while [ $# -gt 0 ]; do
      case "$1" in
        --backend-test)
          [ $# -ge 2 ] || usage "--backend-test needs a path"
          BACKEND_TESTS+=("${2#backend/}")
          shift 2
          ;;
        --frontend-test)
          [ $# -ge 2 ] || usage "--frontend-test needs a path"
          FRONTEND_TESTS+=("${2#frontend/}")
          shift 2
          ;;
        *) usage "mode 'cross' does not accept '$1'; use --backend-test/--frontend-test" ;;
      esac
    done
    [ ${#BACKEND_TESTS[@]} -gt 0 ] || usage "mode 'cross' needs at least one --backend-test <path>"
    [ ${#FRONTEND_TESTS[@]} -gt 0 ] || usage "mode 'cross' needs at least one --frontend-test <path>"
    ;;
  *) usage "unknown mode '$MODE'" ;;
esac

for test_path in "${BACKEND_TESTS[@]+"${BACKEND_TESTS[@]}"}"; do
  [ -f "$ROOT/backend/$test_path" ] || usage "backend test not found: backend/$test_path"
done
for test_path in "${FRONTEND_TESTS[@]+"${FRONTEND_TESTS[@]}"}"; do
  [ -f "$ROOT/frontend/$test_path" ] || usage "frontend test not found: frontend/$test_path"
done

LOG_DIR="$ROOT/.logs/verify"
mkdir -p "$LOG_DIR" || blocked "cannot create $LOG_DIR"
LOG="$(mktemp "$LOG_DIR/$MODE-$(date +%Y%m%d-%H%M%S)-XXXXXX.log")" \
  || blocked "cannot create a log file in $LOG_DIR"

step() {
  local label="$1"
  shift
  printf '== %s\n   $ %s\n' "$label" "$*" | tee -a "$LOG"
  "$@" 2>&1 | tee -a "$LOG"
  local status=${PIPESTATUS[0]}
  printf '   -> exit %s\n' "$status" | tee -a "$LOG"
  if [ "$status" -ne 0 ]; then
    echo "FAIL: $label (exit $status); log: $LOG" >&2
    exit "$status"
  fi
}

backend_targeted() {
  local gates=("${ARCH_GATES[@]}")
  for gate in "${ARCH_GATES[@]}"; do
    [ -f "$ROOT/backend/$gate" ] || blocked "architecture gate missing: backend/$gate"
  done
  bash "$ROOT/scripts/backend-python.sh" -m pytest "${gates[@]}" "${BACKEND_TESTS[@]}"
}

frontend_targeted() {
  [ -x "$ROOT/frontend/node_modules/.bin/vitest" ] \
    || blocked "frontend/node_modules/.bin/vitest is missing; run the documented install, nothing is downloaded here"
  bash "$ROOT/scripts/frontend-node.sh" ./node_modules/.bin/vitest run "${FRONTEND_TESTS[@]}" || return $?
  bash "$ROOT/scripts/frontend-node.sh" npm run lint || return $?
  bash "$ROOT/scripts/frontend-node.sh" npm run build || return $?
}

echo "mode=$MODE root=$ROOT log=$LOG" | tee -a "$LOG"

case "$MODE" in
  docs)
    step "git diff --check" git -C "$ROOT" diff --check
    step "git diff --cached --check" git -C "$ROOT" diff --cached --check
    step "check_docs_links.py" python3 "$ROOT/scripts/check_docs_links.py" --repo-root "$ROOT"
    ;;
  backend)
    step "backend targeted + architecture gates" backend_targeted
    ;;
  frontend)
    step "frontend targeted + lint + build" frontend_targeted
    ;;
  cross)
    step "cross: backend targeted + architecture gates" backend_targeted
    step "cross: frontend targeted + lint + build" frontend_targeted
    ;;
  full)
    step "backend full suite" bash "$ROOT/scripts/backend-python.sh" -m pytest
    [ -x "$ROOT/frontend/node_modules/.bin/vitest" ] \
      || blocked "frontend/node_modules/.bin/vitest is missing; run the documented install, nothing is downloaded here"
    step "web unit suite (npm test)" bash "$ROOT/scripts/frontend-node.sh" npm test
    step "web integration suite (npm run test:integration)" bash "$ROOT/scripts/frontend-node.sh" npm run test:integration
    ;;
esac

echo "PASS: mode=$MODE log=$LOG"
