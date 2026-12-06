#!/usr/bin/env bash
# One execution entry point for the validation contract in docs/TEST_GATE.md.
#
# Selection policy lives in docs/TEST_GATE.md. changed-mode path selection lives
# in scripts/plan-verification.py, a pure standard-library planner. This script
# executes the selected commands and preserves their real exit codes.
#
#   scripts/verify.sh changed --base <git-revision> [--dry-run]
#   scripts/verify.sh changed --integrate --base <git-revision> [--dry-run]
#   scripts/verify.sh docs [--dry-run]
#   scripts/verify.sh backend --test <backend test path> [--test ...] [--dry-run]
#   scripts/verify.sh backend --full [--dry-run]
#   scripts/verify.sh frontend --test <frontend test path> [--test ...] [--dry-run]
#   scripts/verify.sh frontend --full|--integration [--dry-run]
#   scripts/verify.sh cross --backend-test <path> --frontend-test <path> [--dry-run]
#   scripts/verify.sh tauri [--dry-run]
#   scripts/verify.sh full [--dry-run]
#   scripts/verify.sh --list-arch-gates
#
# full is the complete Tier 2 gate: docs, backend, frontend unit + subprocess
# integration + lint/build, and Rust/Tauri tests + no-bundle desktop build.
# Missing local toolchains report BLOCKED; this script never installs anything.
# Prefix a local command with --reuse-local to reuse compatible stage receipts.

set -uo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
# Architecture gate modules are collected by path convention, never from a
# hand-maintained list: a hand-written list drifts every time a gate is added,
# and an uncollected gate is a rule that silently does not run on the `changed`
# targeted path. Coverage is itself checked: the gate contract in
# docs/ARCHITECTURE_GATE.md makes every rule a `detect_<rule>(root)` module, and
# backend/tests/test_architecture_gate_collection.py fails, naming the file, when
# such a module is not collected here.
ARCH_GATE_PATTERNS=(
  "tests/test_architecture_gate_*.py"
  "tests/test_model_budget_gate.py"
)
ARCH_GATES=()
BACKEND_SMOKES=(tests/test_agent_dsh_loader.py)

collect_arch_gates() {
  local pattern gate
  local -a matches=()
  for pattern in "${ARCH_GATE_PATTERNS[@]}"; do
    for gate in "$ROOT"/backend/$pattern; do
      [ -f "$gate" ] || continue
      matches+=("${gate#"$ROOT"/backend/}")
    done
  done
  ARCH_GATES=()
  [ ${#matches[@]} -gt 0 ] || return 0
  # LC_ALL=C keeps the order stable across locales and filesystems; -u drops a
  # gate that two patterns match.
  while IFS= read -r gate; do
    ARCH_GATES+=("$gate")
  done < <(printf '%s\n' "${matches[@]}" | LC_ALL=C sort -u)
}

collect_arch_gates

usage() {
  echo "USAGE: $*" >&2
  cat >&2 <<'EOF'
  scripts/verify.sh changed --base <git-revision> [--dry-run]
  scripts/verify.sh changed --integrate --base <git-revision> [--dry-run]
  scripts/verify.sh docs [--dry-run]
  scripts/verify.sh backend --test <backend test path> [--test ...] [--dry-run]
  scripts/verify.sh backend --full [--dry-run]
  scripts/verify.sh frontend --test <frontend test path> [--test ...] [--dry-run]
  scripts/verify.sh frontend --full|--integration [--dry-run]
  scripts/verify.sh cross --backend-test <path> --frontend-test <path> [--dry-run]
  scripts/verify.sh tauri [--dry-run]
  scripts/verify.sh full [--dry-run]
  scripts/verify.sh --list-arch-gates
  scripts/verify.sh --reuse-local <mode> [mode options]
EOF
  exit 2
}

blocked() {
  echo "BLOCKED: $*" >&2
  exit 1
}

# The collected architecture gate modules, one path relative to backend/ per
# line. The coverage self-check reads this, so the set it verifies is the set
# this script would really run.
if [ "${1:-}" = --list-arch-gates ]; then
  [ ${#ARCH_GATES[@]} -eq 0 ] || printf '%s\n' "${ARCH_GATES[@]}"
  exit 0
fi

REUSE_LOCAL=0
if [ "${1:-}" = --reuse-local ]; then
  [ -z "${CI:-}" ] || usage "--reuse-local is available only outside CI"
  REUSE_LOCAL=1
  shift
fi

[ $# -ge 1 ] || usage "missing mode"
MODE="$1"
shift

DRY_RUN=0
INTEGRATE=0
BASE=""
BACKEND_FULL=0
FRONTEND_FULL=0
FRONTEND_INTEGRATION=0
BACKEND_TESTS=()
FRONTEND_TESTS=()

case "$MODE" in
  changed)
    while [ $# -gt 0 ]; do
      case "$1" in
        --base)
          [ $# -ge 2 ] || usage "--base needs a revision"
          BASE="$2"
          shift 2
          ;;
        --dry-run) DRY_RUN=1; shift ;;
        --integrate) INTEGRATE=1; shift ;;
        *) usage "mode 'changed' does not accept '$1'" ;;
      esac
    done
    [ -n "$BASE" ] || usage "mode 'changed' needs --base <git-revision>"
    ;;
  docs|tauri|full)
    while [ $# -gt 0 ]; do
      case "$1" in
        --dry-run) DRY_RUN=1; shift ;;
        *) usage "mode '$MODE' does not accept '$1'" ;;
      esac
    done
    ;;
  backend)
    while [ $# -gt 0 ]; do
      case "$1" in
        --test)
          [ $# -ge 2 ] || usage "--test needs a path"
          BACKEND_TESTS+=("${2#backend/}")
          shift 2
          ;;
        --full) BACKEND_FULL=1; shift ;;
        --dry-run) DRY_RUN=1; shift ;;
        *) usage "mode 'backend' does not accept '$1'" ;;
      esac
    done
    if [ "$BACKEND_FULL" -eq 1 ]; then
      [ ${#BACKEND_TESTS[@]} -eq 0 ] || usage "--full cannot be combined with --test"
    else
      [ ${#BACKEND_TESTS[@]} -gt 0 ] \
        || usage "mode 'backend' needs at least one --test <path> or --full"
    fi
    ;;
  frontend)
    while [ $# -gt 0 ]; do
      case "$1" in
        --test)
          [ $# -ge 2 ] || usage "--test needs a path"
          FRONTEND_TESTS+=("${2#frontend/}")
          shift 2
          ;;
        --full) FRONTEND_FULL=1; shift ;;
        --integration) FRONTEND_INTEGRATION=1; shift ;;
        --dry-run) DRY_RUN=1; shift ;;
        *) usage "mode 'frontend' does not accept '$1'" ;;
      esac
    done
    if [ $((FRONTEND_FULL + FRONTEND_INTEGRATION)) -gt 1 ]; then
      usage "--full and --integration are mutually exclusive"
    fi
    if [ $((FRONTEND_FULL + FRONTEND_INTEGRATION)) -eq 1 ]; then
      [ ${#FRONTEND_TESTS[@]} -eq 0 ] || usage "--full/--integration cannot be combined with --test"
    else
      [ ${#FRONTEND_TESTS[@]} -gt 0 ] \
        || usage "mode 'frontend' needs at least one --test <path>, --full, or --integration"
    fi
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
        --dry-run) DRY_RUN=1; shift ;;
        *) usage "mode 'cross' does not accept '$1'" ;;
      esac
    done
    [ ${#BACKEND_TESTS[@]} -gt 0 ] || usage "mode 'cross' needs at least one --backend-test <path>"
    [ ${#FRONTEND_TESTS[@]} -gt 0 ] || usage "mode 'cross' needs at least one --frontend-test <path>"
    ;;
  *) usage "unknown mode '$MODE'" ;;
esac

append_unique() {
  local -n output="$1"
  local value="$2"
  local existing
  for existing in "${output[@]}"; do
    [ "$existing" = "$value" ] && return 0
  done
  output+=("$value")
}

validate_test_paths() {
  local side="$1"
  shift
  local test_path
  for test_path in "$@"; do
    case "$test_path" in
      ""|*,*|*"
"*) usage "invalid $side test path" ;;
    esac
    [ -f "$ROOT/$side/$test_path" ] || usage "$side test not found: $side/$test_path"
  done
}

ensure_arch_gates() {
  local gate
  [ ${#ARCH_GATES[@]} -gt 0 ] \
    || blocked "no architecture gate module collected under backend/tests; check ARCH_GATE_PATTERNS"
  for gate in "${ARCH_GATES[@]}" "${BACKEND_SMOKES[@]}"; do
    [ -f "$ROOT/backend/$gate" ] || blocked "required backend check missing: backend/$gate"
  done
}

ensure_frontend_toolchain() {
  [ -x "$ROOT/frontend/node_modules/.bin/vitest" ] \
    || blocked "frontend/node_modules/.bin/vitest is missing; run the documented install, nothing is downloaded here"
}

ensure_tauri_toolchain() {
  command -v cargo >/dev/null 2>&1 || blocked "cargo is missing; Tauri validation cannot run"
  [ -x "$ROOT/frontend/node_modules/.bin/tauri" ] \
    || blocked "frontend/node_modules/.bin/tauri is missing; run the documented install, nothing is downloaded here"
}

RUN_DOCS=0
RUN_BACKEND=0
BACKEND_SCOPE=none
RUN_FRONTEND=0
FRONTEND_SCOPE=none
RUN_TAURI=0
CHANGED_COUNT=0
CHANGED_PATHS=""
FALLBACK=false
REASON=""

# Backend full-suite parallelism (pytest-xdist). CI pins BACKEND_JOBS=4 because
# it runs three jobs on one host; a 16-core dev box measured the full suite at
# ~96 s with 4 workers and ~56 s with 8 (same tree, same command, 2 rounds), so
# the local default is 8. BACKEND_JOBS=1 is the serial fallback.
BACKEND_JOBS="${BACKEND_JOBS:-8}"

set_explicit_plan() {
  RUN_DOCS=0
  RUN_BACKEND=0
  BACKEND_SCOPE=none
  RUN_FRONTEND=0
  FRONTEND_SCOPE=none
  RUN_TAURI=0
  CHANGED_COUNT=0
  CHANGED_PATHS=""
  FALLBACK=false
  REASON="explicit verification mode"
  case "$MODE" in
    docs) RUN_DOCS=1 ;;
    backend)
      RUN_BACKEND=1
      if [ "$BACKEND_FULL" -eq 1 ]; then BACKEND_SCOPE=full; else BACKEND_SCOPE=targeted; fi
      ;;
    frontend)
      RUN_FRONTEND=1
      if [ "$FRONTEND_FULL" -eq 1 ]; then
        FRONTEND_SCOPE=full
      elif [ "$FRONTEND_INTEGRATION" -eq 1 ]; then
        FRONTEND_SCOPE=integration
      else
        FRONTEND_SCOPE=targeted
      fi
      ;;
    cross)
      RUN_BACKEND=1
      BACKEND_SCOPE=targeted
      RUN_FRONTEND=1
      FRONTEND_SCOPE=targeted
      ;;
    tauri) RUN_TAURI=1 ;;
    full)
      RUN_DOCS=1
      RUN_BACKEND=1
      BACKEND_SCOPE=full
      RUN_FRONTEND=1
      FRONTEND_SCOPE=full
      RUN_TAURI=1
      REASON="complete Tier 2 gate"
      ;;
  esac
}

load_changed_plan() {
  command -v python3 >/dev/null 2>&1 || blocked "python3 is required to plan changed-surface validation"
  local output status key value
  local -a planner_args=(--root "$ROOT" --base "$BASE")
  [ "$INTEGRATE" -eq 1 ] && planner_args+=(--integrate)
  output="$(python3 "$ROOT/scripts/plan-verification.py" "${planner_args[@]}")"
  status=$?
  [ "$status" -eq 0 ] || exit "$status"
  while IFS='=' read -r key value; do
    case "$key" in
      changed_count) CHANGED_COUNT="$value" ;;
      changed_paths) CHANGED_PATHS="$value" ;;
      run_docs) RUN_DOCS="$([ "$value" = true ] && echo 1 || echo 0)" ;;
      run_backend) RUN_BACKEND="$([ "$value" = true ] && echo 1 || echo 0)" ;;
      backend_scope) BACKEND_SCOPE="$value" ;;
      backend_tests)
        BACKEND_TESTS=()
        IFS=',' read -r -a BACKEND_TESTS <<< "$value"
        ;;
      run_frontend) RUN_FRONTEND="$([ "$value" = true ] && echo 1 || echo 0)" ;;
      frontend_scope) FRONTEND_SCOPE="$value" ;;
      frontend_tests)
        FRONTEND_TESTS=()
        IFS=',' read -r -a FRONTEND_TESTS <<< "$value"
        ;;
      run_tauri) RUN_TAURI="$([ "$value" = true ] && echo 1 || echo 0)" ;;
      fallback) FALLBACK="$value" ;;
      reason) REASON="$value" ;;
    esac
  done <<< "$output"
  case "$BACKEND_SCOPE" in none|targeted|full) ;; *) blocked "planner returned invalid backend scope: $BACKEND_SCOPE" ;; esac
  case "$FRONTEND_SCOPE" in none|targeted|full|integration) ;; *) blocked "planner returned invalid frontend scope: $FRONTEND_SCOPE" ;; esac
  [ "$RUN_BACKEND" -eq "$([ "$BACKEND_SCOPE" = none ] && echo 0 || echo 1)" ] \
    || blocked "planner returned inconsistent backend flags"
  [ "$RUN_FRONTEND" -eq "$([ "$FRONTEND_SCOPE" = none ] && echo 0 || echo 1)" ] \
    || blocked "planner returned inconsistent frontend flags"
}

render_plan() {
  local backend_csv frontend_csv
  local IFS=','
  backend_csv="${BACKEND_TESTS[*]}"
  frontend_csv="${FRONTEND_TESTS[*]}"
  printf 'changed_count=%s\n' "$CHANGED_COUNT"
  printf 'changed_paths=%s\n' "$CHANGED_PATHS"
  printf 'run_docs=%s\n' "$([ "$RUN_DOCS" -eq 1 ] && echo true || echo false)"
  printf 'run_backend=%s\n' "$([ "$RUN_BACKEND" -eq 1 ] && echo true || echo false)"
  printf 'backend_scope=%s\n' "$BACKEND_SCOPE"
  printf 'backend_tests=%s\n' "$backend_csv"
  printf 'backend_architecture_gates=%s\n' "$([ "$RUN_BACKEND" -eq 1 ] && echo once || echo none)"
  printf 'backend_jobs=%s\n' "$BACKEND_JOBS"
  printf 'run_frontend=%s\n' "$([ "$RUN_FRONTEND" -eq 1 ] && echo true || echo false)"
  printf 'frontend_scope=%s\n' "$FRONTEND_SCOPE"
  printf 'frontend_tests=%s\n' "$frontend_csv"
  printf 'run_tauri=%s\n' "$([ "$RUN_TAURI" -eq 1 ] && echo true || echo false)"
  printf 'fallback=%s\n' "$FALLBACK"
  printf 'reason=%s\n' "$REASON"
}

if [ "$MODE" = changed ]; then
  load_changed_plan
else
  set_explicit_plan
fi

case "$BACKEND_JOBS" in
  ''|*[!0-9]*) usage "BACKEND_JOBS must be a positive integer, got '$BACKEND_JOBS'" ;;
esac
[ "$BACKEND_JOBS" -ge 1 ] || usage "BACKEND_JOBS must be >= 1, got '$BACKEND_JOBS'"

if [ "$DRY_RUN" -eq 1 ]; then
  render_plan
  exit 0
fi

validate_test_paths backend "${BACKEND_TESTS[@]+"${BACKEND_TESTS[@]}"}"
validate_test_paths frontend "${FRONTEND_TESTS[@]+"${FRONTEND_TESTS[@]}"}"

# Preflight every selected toolchain before a long run can fail halfway through.
[ "$RUN_BACKEND" -eq 0 ] || ensure_arch_gates
[ "$RUN_FRONTEND" -eq 0 ] || ensure_frontend_toolchain
[ "$RUN_TAURI" -eq 0 ] || ensure_tauri_toolchain

LOG_DIR="$ROOT/.logs/verify"
mkdir -p "$LOG_DIR" || blocked "cannot create $LOG_DIR"
LOG="$(mktemp "$LOG_DIR/$MODE-$(date +%Y%m%d-%H%M%S)-XXXXXX.log")" \
  || blocked "cannot create a log file in $LOG_DIR"

EVIDENCE_TOOL="$ROOT/scripts/verification-evidence.py"
REUSED_SIGNATURE=""

verification_signature() {
  [ -z "${CI:-}" ] && [ -f "$EVIDENCE_TOOL" ] || return 0
  python3 "$EVIDENCE_TOOL" fingerprint "$ROOT" "$BACKEND_JOBS" 2>/dev/null || true
}

step() {
  local label="$1"
  shift
  local stage="$1" signature="" previous=""
  case "$stage" in
    docs_checks|backend_full|frontend_full) signature="$(verification_signature)" ;;
  esac
  if [ "$REUSE_LOCAL" -eq 1 ] && [ -n "$signature" ]; then
    previous="$(python3 "$EVIDENCE_TOOL" last-pass "$LOG_DIR" "$signature" "$stage")"
    if [ -n "$previous" ]; then
      REUSED_SIGNATURE="$signature"
      printf '== %s\n   -> reused PASS: %s\n' "$label" "$previous" | tee -a "$LOG"
      return 0
    fi
  fi

  printf '== %s\n   $ %s\n' "$label" "$*" | tee -a "$LOG"
  "$@" 2>&1 | tee -a "$LOG"
  local status=${PIPESTATUS[0]}
  printf '   -> exit %s\n' "$status" | tee -a "$LOG"
  if [ -n "$signature" ] && [ "$(verification_signature)" = "$signature" ]; then
    printf '%s %s\n' "$signature" "$status" > "$LOG.$stage.stamp" || true
  fi
  if [ "$status" -ne 0 ]; then
    echo "FAIL: $label (exit $status); log: $LOG" >&2
    exit "$status"
  fi
}

docs_checks() {
  git -C "$ROOT" diff --check || return $?
  git -C "$ROOT" diff --cached --check || return $?
  python3 "$ROOT/scripts/check_docs_links.py" --repo-root "$ROOT" || return $?
  python3 "$ROOT/scripts/check_verify_skill.py" --repo-root "$ROOT"
}

backend_lint() {
  bash "$ROOT/scripts/backend-python.sh" -m ruff check app
}

backend_targeted() {
  local -a selected=("${ARCH_GATES[@]}" "${BACKEND_SMOKES[@]}")
  local test_path
  for test_path in "${BACKEND_TESTS[@]}"; do
    append_unique selected "$test_path"
  done
  backend_lint || return $?
  bash "$ROOT/scripts/backend-python.sh" -m pytest "${selected[@]}"
}

backend_full() {
  local -a parallel=()
  # loadfile keeps one test file on one worker, so module-scoped state and
  # per-file ordering stay coherent. BACKEND_JOBS=1 runs the command unchanged.
  [ "$BACKEND_JOBS" -le 1 ] || parallel=(-n "$BACKEND_JOBS" --dist loadfile)
  backend_lint || return $?
  bash "$ROOT/scripts/backend-python.sh" -m pytest --durations=25 \
    ${parallel[@]+"${parallel[@]}"}
}

frontend_targeted() {
  bash "$ROOT/scripts/frontend-node.sh" ./node_modules/.bin/vitest run "${FRONTEND_TESTS[@]}" || return $?
  bash "$ROOT/scripts/frontend-node.sh" npm run lint || return $?
  bash "$ROOT/scripts/frontend-node.sh" npm run build || return $?
}

frontend_full() {
  bash "$ROOT/scripts/frontend-node.sh" npm run lint || return $?
  bash "$ROOT/scripts/frontend-node.sh" npm run build || return $?
  bash "$ROOT/scripts/frontend-node.sh" npm test || return $?
  bash "$ROOT/scripts/frontend-node.sh" npm run test:integration || return $?
}

frontend_integration() {
  bash "$ROOT/scripts/frontend-node.sh" npm run test:integration
}

tauri_checks() {
  (cd "$ROOT/frontend/src-tauri" && cargo test) || return $?
  bash "$ROOT/scripts/frontend-node.sh" npm run tauri build -- --no-bundle
}

echo "mode=$MODE root=$ROOT log=$LOG" | tee -a "$LOG"
if git -C "$ROOT" rev-parse --verify HEAD^{tree} >/dev/null 2>&1; then
  printf 'head_tree=%s\n' "$(git -C "$ROOT" rev-parse HEAD^{tree})" | tee -a "$LOG"
fi
render_plan | tee -a "$LOG"

[ "$RUN_DOCS" -eq 0 ] || step "docs whitespace + links" docs_checks
if [ "$RUN_BACKEND" -eq 1 ]; then
  if [ "$BACKEND_SCOPE" = full ]; then
    step "backend full suite (architecture gates included once)" backend_full
  else
    step "backend targeted + architecture gates" backend_targeted
  fi
fi
if [ "$RUN_FRONTEND" -eq 1 ]; then
  case "$FRONTEND_SCOPE" in
    targeted) step "frontend targeted + lint + build" frontend_targeted ;;
    full) step "frontend full unit + integration + lint + build" frontend_full ;;
    integration) step "frontend subprocess integration" frontend_integration ;;
  esac
fi
[ "$RUN_TAURI" -eq 0 ] || step "Rust/Tauri tests + no-bundle build" tauri_checks

if [ -n "$REUSED_SIGNATURE" ] && [ "$(verification_signature)" != "$REUSED_SIGNATURE" ]; then
  blocked "worktree or toolchain changed after reusing evidence; verify the current candidate again (log: $LOG)"
fi

echo "PASS: mode=$MODE log=$LOG"
