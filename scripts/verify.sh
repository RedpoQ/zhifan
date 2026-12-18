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
#   scripts/verify.sh desktop [--dry-run]
#   scripts/verify.sh full [--dry-run]
#   scripts/verify.sh --list-arch-gates
#
# full is the complete Tier 2 gate: docs, backend, frontend unit + subprocess
# integration + lint/build, and the Go host's vet + tests + Windows cross-build.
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
  scripts/verify.sh desktop [--dry-run]
  scripts/verify.sh full [--dry-run]
  scripts/verify.sh --list-arch-gates
  scripts/verify.sh --slot-status
  scripts/verify.sh --reuse-local <mode> [mode options]
EOF
  exit 2
}

blocked() {
  echo "BLOCKED: $*" >&2
  exit 1
}

# --- Host-wide heavy verification slots -------------------------------------
# A local worktree and the four self-hosted CI runners share this machine, so
# the cap has to be host-wide and not per process. Acquisition order is always
# verification then desktop, which keeps the two pools deadlock free. A slot is
# released when this process exits, because flock releases on close and the
# descriptor dies with it.
#
# Local and CI get separate pools. Sharing one pool starved CI: a local full run
# held a slot while four runners queued behind it, and a queued job waits out
# SLOT_WAIT and then dies at GitHub's job timeout. #547's backend and #549's main
# desktop job both failed that way ("waited 2400s for a verify slot"), and neither
# was a code defect. Separate pools keep one machine's total heavy work bounded
# without letting either consumer starve the other: 1 local + 2 CI is 3 concurrent
# suites, which is the most this 16 GB host carries safely.
#
# The wait budget differs on purpose. A local run waits because a human is
# watching and will read the reason. A CI job fails fast instead, so the runner
# frees up and a rerun has a real chance rather than hanging until cancellation.
#
# The pool sizes live here and nowhere else: --slot-status and a real run read
# the same function, so the diagnostic can never describe a different pool than
# the one the run queues on.
SLOT_FD=""
SLOT_OWNER_FILES=()
SLOT_TAKEN=()
SLOT_ORDER=(verify desktop)

configure_slots() {
  if [ -n "${GITHUB_ACTIONS:-}" ]; then
    SLOT_CONSUMER="ci"
    VERIFY_SLOTS="${ZF_HEAVY_VERIFY_SLOTS:-2}"
    DESKTOP_SLOTS="${ZF_HEAVY_DESKTOP_SLOTS:-2}"
    SLOT_WAIT="${ZF_HEAVY_SLOT_WAIT:-900}"
  else
    SLOT_CONSUMER="local"
    VERIFY_SLOTS="${ZF_HEAVY_VERIFY_SLOTS:-1}"
    DESKTOP_SLOTS="${ZF_HEAVY_DESKTOP_SLOTS:-1}"
    SLOT_WAIT="${ZF_HEAVY_SLOT_WAIT:-2400}"
  fi
  SLOT_DIR="${ZF_HEAVY_SLOT_DIR:-$HOME/.cache/zf/heavy-slots/$SLOT_CONSUMER}"
  # How often a queued run says who it waits for. A silent queue and a hung test
  # look identical from outside, and the runs that were killed by an external
  # timeout during the #596 diagnosis were waiting on a slot, not testing.
  SLOT_PROGRESS="${ZF_HEAVY_SLOT_PROGRESS:-10}"
  case "$SLOT_PROGRESS" in ''|*[!0-9]*|0) SLOT_PROGRESS=10 ;; esac
}

slot_owner_file() { printf '%s/%s-%s.owner' "$SLOT_DIR" "$1" "$2"; }

# One field of an owner record. A missing file or field yields the empty string.
slot_owner_field() {
  [ -f "$1" ] || return 0
  sed -n "s/^$2=//p" "$1" 2>/dev/null | head -n 1
}

slot_held_seconds() {
  local started="$1" now
  case "$started" in ''|*[!0-9]*) return 0 ;; esac
  now=$(date +%s)
  [ "$now" -ge "$started" ] || return 0
  printf '%s' "$((now - started))"
}

# A lock file is free when this probe can take it. The probe opens its own
# descriptor inside a subshell, so it never disturbs the descriptor a live run
# holds, and flock drops the probe lock when the subshell exits. A lock that no
# run has ever taken is free too, and is not created by asking.
slot_lock_free() {
  [ -f "$1" ] || return 0
  ( exec 9>>"$1" && flock -n 9 ) 2>/dev/null
}

# Who holds <pool>-<index>, as one line. The owner record is a hint: flock stays
# authoritative, so a missing or stale record never reads as "free".
describe_slot_holder() {
  local pool="$1" index="$2" file owner_pid started mode kind root held
  file="$(slot_owner_file "$pool" "$index")"
  owner_pid="$(slot_owner_field "$file" pid)"
  if [ -z "$owner_pid" ]; then
    printf 'held by an unidentified process (no owner record at %s)' "$file"
    return 0
  fi
  started="$(slot_owner_field "$file" started)"
  mode="$(slot_owner_field "$file" mode)"
  kind="$(slot_owner_field "$file" kind)"
  root="$(slot_owner_field "$file" root)"
  held="$(slot_held_seconds "$started")"
  printf 'pid=%s' "$owner_pid"
  [ -z "$mode" ] || printf ' mode=%s' "$mode"
  [ -z "$kind" ] || printf ' (%s)' "$kind"
  [ -z "$held" ] || printf ' held=%ss' "$held"
  [ -z "$root" ] || printf ' root=%s' "$root"
  if ! kill -0 "$owner_pid" 2>/dev/null; then
    printf ' STALE (pid %s is gone, so the record outlived its process)' "$owner_pid"
  fi
}

# A record whose process is gone, printed as its pid. Stale records self-heal
# when that slot is reserved again; until then a status report shows them
# instead of trusting them.
slot_owner_stale_pid() {
  local file pid
  file="$(slot_owner_file "$1" "$2")"
  pid="$(slot_owner_field "$file" pid)"
  [ -n "$pid" ] || return 1
  kill -0 "$pid" 2>/dev/null && return 1
  printf '%s' "$pid"
}

# Every non-free slot of one pool, for the waiting line.
describe_pool_holders() {
  local pool="$1" count="$2" index
  local -a parts=()
  for ((index = 0; index < count; index++)); do
    if ! slot_lock_free "$SLOT_DIR/$pool-$index.lock"; then
      parts+=("$((index + 1)): $(describe_slot_holder "$pool" "$index")")
    fi
  done
  if [ ${#parts[@]} -eq 0 ]; then
    printf 'no slot looks held; the holder may be releasing one'
    return 0
  fi
  local IFS='; '
  printf '%s' "${parts[*]}"
}

write_slot_owner() {
  local pool="$1" index="$2" count="$3" kind="$4" file
  file="$(slot_owner_file "$pool" "$index")"
  {
    printf 'pid=%s\n' "$$"
    printf 'pool=%s\n' "$pool"
    printf 'index=%s\n' "$index"
    printf 'count=%s\n' "$count"
    printf 'kind=%s\n' "$kind"
    printf 'mode=%s\n' "${MODE:-slot-status}"
    printf 'root=%s\n' "$ROOT"
    printf 'consumer=%s\n' "$SLOT_CONSUMER"
    printf 'started=%s\n' "$(date +%s)"
  } > "$file" 2>/dev/null || return 0
  SLOT_OWNER_FILES+=("$file")
}

# Runs on exit, including an early `exit` from a failing stage. The pid check
# keeps a reused path from deleting a newer holder's record.
release_slot_owners() {
  local file
  for file in ${SLOT_OWNER_FILES[@]+"${SLOT_OWNER_FILES[@]}"}; do
    [ -f "$file" ] || continue
    [ "$(slot_owner_field "$file" pid)" = "$$" ] || continue
    rm -f -- "$file" 2>/dev/null || true
  done
}

slot_rank() {
  local pool="$1" i
  for i in "${!SLOT_ORDER[@]}"; do
    [ "${SLOT_ORDER[$i]}" = "$pool" ] && { printf '%s' "$i"; return 0; }
  done
  return 1
}

# Two reservations the deadlock analysis depends on, checked instead of
# remembered: one process never books the same pool twice, and pools are booked
# in SLOT_ORDER. Taking desktop first is what makes two concurrent runs able to
# each hold one pool and wait forever for the other.
assert_slot_order() {
  local pool="$1" rank last last_rank held
  rank="$(slot_rank "$pool")" || blocked "unknown heavy slot pool '$pool'"
  for held in ${SLOT_TAKEN[@]+"${SLOT_TAKEN[@]}"}; do
    [ "$held" = "$pool" ] \
      && blocked "this run already holds the '$pool' pool; a second reservation in one process is a booking bug, not extra parallelism"
  done
  [ ${#SLOT_TAKEN[@]} -gt 0 ] || return 0
  last="${SLOT_TAKEN[${#SLOT_TAKEN[@]}-1]}"
  last_rank="$(slot_rank "$last")"
  [ "$rank" -gt "$last_rank" ] \
    || blocked "requested the '$pool' pool after '$last'; heavy pools are acquired in the order ${SLOT_ORDER[*]} (docs/TEST_GATE.md §Host-wide heavy verification concurrency) because the reverse order deadlocks the two pools"
}

print_slot_status() {
  configure_slots
  local spec pool count index file state
  printf 'consumer=%s dir=%s wait=%ss progress=%ss order=%s\n' \
    "$SLOT_CONSUMER" "$SLOT_DIR" "$SLOT_WAIT" "$SLOT_PROGRESS" "${SLOT_ORDER[*]}"
  for spec in "verify:$VERIFY_SLOTS" "desktop:$DESKTOP_SLOTS"; do
    pool="${spec%%:*}"
    count="${spec##*:}"
    for ((index = 0; index < count; index++)); do
      file="$SLOT_DIR/$pool-$index.lock"
      if slot_lock_free "$file"; then
        state="free"
        [ -e "$file" ] || state="free (never used)"
        local stale_pid
        if stale_pid="$(slot_owner_stale_pid "$pool" "$index")"; then
          state="free, stale owner record pid=$stale_pid (that process is gone)"
        fi
        printf '%-6s %s/%s %s\n' "$pool" "$((index + 1))" "$count" "$state"
      else
        printf '%-6s %s/%s HELD   %s\n' "$pool" "$((index + 1))" "$count" "$(describe_slot_holder "$pool" "$index")"
      fi
    done
  done
}

# Read-only: takes no slot, writes no log, and needs no mode.
if [ "${1:-}" = --slot-status ]; then
  [ $# -eq 1 ] || usage "--slot-status takes no arguments"
  print_slot_status
  exit 0
fi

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
  docs|desktop|full)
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

ensure_desktop_toolchain() {
  command -v go >/dev/null 2>&1 || blocked "go is missing; the desktop host validation cannot run"
  [ -f "$ROOT/desktop/go.mod" ] \
    || blocked "desktop/go.mod is missing; the Go host module is the desktop stage's subject"
}

RUN_DOCS=0
RUN_BACKEND=0
BACKEND_SCOPE=none
RUN_FRONTEND=0
FRONTEND_SCOPE=none
RUN_DESKTOP=0
CHANGED_COUNT=0
CHANGED_PATHS=""
FALLBACK=false
REASON=""

# Parallelism for the heavy stages. Each value is a cap, not a target. This
# script shares one 32 GB machine with the local worktrees and the four
# self-hosted CI runners, so a per-process default of "one per core" is what
# oversubscribed the host: three concurrent paths reached ~70 processes on 16
# cores. Measured 2026-12-06 on that host (WSL capped at 16 GB):
#   one path, one worker per core (8 / 16 vitest):        209 s, 12.6 GB peak
#   one path, quarter workers (4 / 4 vitest):             481 s, 12.6 GB peak
#   two paths, one worker per core:                       334 s, 13.2 GB peak
# Cutting workers per run bought no memory back and cost 2.3x wall time; what
# the host was missing is a limit on how many paths run at once. That limit is
# the host-wide slot pool below (2 verification, 1 desktop), so the per-run caps
# stay at half the core count. BACKEND_JOBS=1 is the serial
# fallback.
BACKEND_JOBS="${BACKEND_JOBS:-8}"
VITEST_MAX_WORKERS="${VITEST_MAX_WORKERS:-8}"
# VITEST_MAX_WORKERS is read by frontend/vitest.config.ts. Export so the child
# tool chain inherits the cap rather than recomputing one from the core count.
export VITEST_MAX_WORKERS

set_explicit_plan() {
  RUN_DOCS=0
  RUN_BACKEND=0
  BACKEND_SCOPE=none
  RUN_FRONTEND=0
  FRONTEND_SCOPE=none
  RUN_DESKTOP=0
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
    desktop) RUN_DESKTOP=1 ;;
    full)
      RUN_DOCS=1
      RUN_BACKEND=1
      BACKEND_SCOPE=full
      RUN_FRONTEND=1
      FRONTEND_SCOPE=full
      RUN_DESKTOP=1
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
      run_desktop) RUN_DESKTOP="$([ "$value" = true ] && echo 1 || echo 0)" ;;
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
  printf 'run_desktop=%s\n' "$([ "$RUN_DESKTOP" -eq 1 ] && echo true || echo false)"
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
[ "$RUN_DESKTOP" -eq 0 ] || ensure_desktop_toolchain

LOG_DIR="$ROOT/.logs/verify"
mkdir -p "$LOG_DIR" || blocked "cannot create $LOG_DIR"
LOG="$(mktemp "$LOG_DIR/$MODE-$(date +%Y%m%d-%H%M%S)-XXXXXX.log")" \
  || blocked "cannot create a log file in $LOG_DIR"

EVIDENCE_TOOL="$ROOT/scripts/verification-evidence.py"
REUSED_SIGNATURE=""

# Pool sizing, the wait budget and the diagnostics all live in
# `configure_slots` near the top of this script, so `--slot-status` and a real
# run can never describe different pools.
configure_slots

try_pool() {
  local pool="$1" count="$2" base="$3" i fd
  for ((i = 0; i < count; i++)); do
    fd=$((base + i))
    eval "exec ${fd}>\"${SLOT_DIR}/${pool}-${i}.lock\"" 2>/dev/null || continue
    if flock -n "$fd"; then
      SLOT_FD="$fd"
      return 0
    fi
    eval "exec ${fd}>&-"
  done
  return 1
}

acquire_slot() {
  local pool="$1" count="$2" base="$3" label="$4"
  assert_slot_order "$pool"
  # A test that runs verify.sh from inside verify.sh (backend/tests/test_verify_script.py
  # does exactly that) would ask for a second slot and wait out SLOT_WAIT behind its own
  # parent. The parent records which pools it already holds, so a nested run reuses a pool
  # reservation it inherits -- the nested run already executes inside the parent's scope,
  # where a second reservation buys nothing and deadlocks -- and still acquires any pool
  # the parent did not take (a nested `desktop` run must still reserve `desktop`,
  # or that concurrency cap disappears). The slot lines these runs print are asserted
  # by test_verify_script.py, including that a run which never queues stays quiet.
  if [ -n "${ZF_HEAVY_SLOT_HELD:-}" ] \
     && [[ " ${ZF_HEAVY_SLOT_HELD} " == *" ${pool} "* ]]; then
    printf '   -> %s slot: pool=%s reused from the enclosing run\n' "$label" "$pool" | tee -a "$LOG"
    return 0
  fi
  mkdir -p "$SLOT_DIR" || blocked "cannot create $SLOT_DIR"
  local deadline=$((SECONDS + SLOT_WAIT)) index started next_report announced=0
  started=$SECONDS
  next_report=$((SECONDS + SLOT_PROGRESS))
  while :; do
    if try_pool "$pool" "$count" "$base"; then
      index=$((SLOT_FD - base + 1))
      printf '   -> %s slot: pool=%s %s/%s\n' "$label" "$pool" "$index" "$count" | tee -a "$LOG"
      write_slot_owner "$pool" "$((index - 1))" "$count" "$label"
      trap release_slot_owners EXIT
      SLOT_TAKEN+=("$pool")
      export ZF_HEAVY_SLOT_HELD="${ZF_HEAVY_SLOT_HELD:+$ZF_HEAVY_SLOT_HELD }$pool"
      return 0
    fi
    if [ "$SECONDS" -ge "$deadline" ]; then
      blocked "waited ${SLOT_WAIT}s for a $pool slot in the $SLOT_CONSUMER pool ($SLOT_DIR); another verification run holds it"
    fi
    if [ "$announced" -eq 0 ]; then
      announced=1
      # The moment a run starts queueing is the moment an outer `timeout` becomes
      # a trap: the run is waiting, not failing, and a budget shorter than the
      # slot wait turns a queue into a killed run with no result. Say so in the
      # output the caller is already reading.
      printf '   -> queued: no free %s slot in the %s pool; waiting up to %ss, held by %s.\n      An outer `timeout` shorter than that budget kills a run that is waiting, not failing; `bash %s/scripts/verify.sh --slot-status` names the holder.\n' \
        "$pool" "$SLOT_CONSUMER" "$SLOT_WAIT" "$(describe_pool_holders "$pool" "$count")" "$ROOT" | tee -a "$LOG"
    fi
    if [ "$SECONDS" -ge "$next_report" ]; then
      printf '   -> waiting %ss for a %s slot in the %s pool (%s slots); held by %s\n' \
        "$((SECONDS - started))" "$pool" "$SLOT_CONSUMER" "$count" \
        "$(describe_pool_holders "$pool" "$count")" | tee -a "$LOG"
      next_report=$((SECONDS + SLOT_PROGRESS))
    fi
    sleep 3
  done
}

# --- Contained execution ----------------------------------------------------
# Every agent and every test used to share one cgroup with memory.high=max and
# oom.group=0, so an oversized test could be charged against the agents and the
# kernel was free to pick any process as the OOM victim. Running the heavy
# stage in its own transient scope puts the limit on the test instead: the scope
# gets throttled at MemoryHigh and can only be killed inside itself.
HEAVY_SCOPE="${ZF_HEAVY_SCOPE:-1}"
HEAVY_SCOPE_HIGH="${ZF_HEAVY_SCOPE_HIGH:-8G}"
HEAVY_SCOPE_MAX="${ZF_HEAVY_SCOPE_MAX:-12G}"
HEAVY_SEQ=0

heavy() {
  if [ "$HEAVY_SCOPE" -eq 1 ] && command -v systemd-run >/dev/null 2>&1 \
     && [ -n "${XDG_RUNTIME_DIR:-}" ] && [ -S "${XDG_RUNTIME_DIR}/bus" ]; then
    local status
    if [ "$HEAVY_SEQ" -eq 0 ]; then
      printf '   -> contained in a systemd scope: MemoryHigh=%s MemoryMax=%s\n' \
        "$HEAVY_SCOPE_HIGH" "$HEAVY_SCOPE_MAX" >> "$LOG"
    fi
    # The unit name carries a random suffix on top of pid+stage: a run that was
    # killed leaves its transient unit loaded, and when the kernel hands the same
    # pid to a later run, systemd refuses the duplicate name with "Failed to start
    # transient scope unit ... was already loaded" -- the whole stage then fails
    # before running anything. A fresh name each time keeps reuse from colliding.
    systemd-run --user --scope --quiet \
      -p MemoryHigh="$HEAVY_SCOPE_HIGH" -p MemoryMax="$HEAVY_SCOPE_MAX" \
      --unit="zf-verify-$$-$HEAVY_SEQ-$RANDOM" -- "$@"
    status=$?
    HEAVY_SEQ=$((HEAVY_SEQ + 1))
    return "$status"
  fi
  HEAVY_SEQ=$((HEAVY_SEQ + 1))
  "$@"
}

# --- Cross-boundary reuse ---------------------------------------------------
# CI is the merge gate and always runs. A local run skips a full stage that the
# same tree already passed under CI, which is the duplication docs/GIT_WORKFLOW.md
# tells authors to avoid. The key is the tree object, the stage and the pinned
# toolchain that stage consumes -- never a worktree path, a worker count, or an
# install artifact -- so a different candidate never inherits a receipt and the
# same candidate always does. docs/TEST_GATE.md carries the rules; the two stage
# lists (this one and STAGE_TOOLCHAINS in verification-evidence.py) are checked
# for equality by backend/tests/test_verification_evidence.py.
SHARED_STAGES=" docs_checks backend_full frontend_full desktop_checks "

shared_stage() {
  case "$SHARED_STAGES" in *" $1 "*) return 0 ;; *) return 1 ;; esac
}

shared_ci_receipt() {
  shared_stage "$1" || return 0
  [ "${ZF_REUSE_CI:-1}" = 1 ] || return 0
  [ -f "$EVIDENCE_TOOL" ] || return 0
  python3 "$EVIDENCE_TOOL" shared-last-pass "$ROOT" "$1" "$BACKEND_JOBS" 2>/dev/null || true
}

record_ci_receipt() {
  shared_stage "$1" || return 0
  [ -f "$EVIDENCE_TOOL" ] || return 0
  python3 "$EVIDENCE_TOOL" shared-record "$ROOT" "$1" "$BACKEND_JOBS" 2>/dev/null || true
}

short_tree() {
  git -C "$ROOT" rev-parse HEAD 2>/dev/null | cut -c1-12
}

verification_signature() {
  [ -z "${CI:-}" ] && [ -f "$EVIDENCE_TOOL" ] || return 0
  python3 "$EVIDENCE_TOOL" fingerprint "$ROOT" "$BACKEND_JOBS" 2>/dev/null || true
}

declare -a STEP_TIMINGS=()

step() {
  local label="$1"
  shift
  local stage="$1" signature="" previous=""
  local started_at=$SECONDS
  case "$stage" in
    docs_checks|backend_full|frontend_full) signature="$(verification_signature)" ;;
  esac
  if [ "$REUSE_LOCAL" -eq 1 ] && [ -n "$signature" ]; then
    previous="$(python3 "$EVIDENCE_TOOL" last-pass "$LOG_DIR" "$signature" "$stage")"
    if [ -n "$previous" ]; then
      REUSED_SIGNATURE="$signature"
      printf '== %s\n   -> reused PASS: %s\n' "$label" "$previous" | tee -a "$LOG"
      STEP_TIMINGS+=("$(printf '%-42s   0s (reused)' "$label")")
      return 0
    fi
  fi
  # Local runs defer to a CI pass for the identical tree and toolchain. CI never
  # takes this branch: it is the merge gate, so it always executes the stage.
  if [ -z "${CI:-}" ]; then
    local ci_receipt
    ci_receipt="$(shared_ci_receipt "$stage")"
    if [ -n "$ci_receipt" ]; then
      printf '== %s\n   -> reused CI PASS for tree %s: %s\n' \
        "$label" "$(short_tree)" "$ci_receipt" | tee -a "$LOG"
      STEP_TIMINGS+=("$(printf '%-42s   0s (reused CI)' "$label")")
      return 0
    fi
  fi

  printf '== %s\n   $ %s\n' "$label" "$*" | tee -a "$LOG"
  "$@" 2>&1 | tee -a "$LOG"
  local status=${PIPESTATUS[0]}
  local elapsed=$((SECONDS - started_at))
  STEP_TIMINGS+=("$(printf '%-42s %4ds' "$label" "$elapsed")")
  printf '   -> exit %s (%ds)\n' "$status" "$elapsed" | tee -a "$LOG"
  if [ -n "$signature" ] && [ "$(verification_signature)" = "$signature" ]; then
    printf '%s %s\n' "$signature" "$status" > "$LOG.$stage.stamp" || true
  fi
  if [ "$status" -eq 0 ] && [ -n "${CI:-}" ]; then
    record_ci_receipt "$stage"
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
  python3 "$ROOT/scripts/check_doc_drift.py" --repo-root "$ROOT" || return $?
  python3 "$ROOT/scripts/check_verify_skill.py" --repo-root "$ROOT"
}

backend_lint() {
  bash "$ROOT/scripts/backend-python.sh" "$ROOT/scripts/check_ruff_baseline.py" || return $?
  bash "$ROOT/scripts/backend-python.sh" -m mypy \
    --follow-imports=silent \
    --show-error-codes \
    app/storage/database.py \
    app/storage/write_scope.py \
    app/storage/repositories.py \
    app/services/answer_service.py \
    app/services/document_ingestion.py \
    app/services/note_service.py \
    app/services/review_session_service.py \
    app/services/study_thread_service.py \
    app/services/review_session_errors.py \
    app/services/agent/run_errors.py
}

backend_targeted() {
  local -a selected=("${ARCH_GATES[@]}" "${BACKEND_SMOKES[@]}")
  local test_path
  for test_path in "${BACKEND_TESTS[@]}"; do
    append_unique selected "$test_path"
  done
  backend_lint || return $?
  # Targeted runs stay out of the memory scope: the wrapper costs ~4 s to set up
  # and tear down, which is most of a small run. The host-wide slot still bounds
  # how many of them exist at once.
  bash "$ROOT/scripts/backend-python.sh" -m pytest "${selected[@]}"
}

backend_full() {
  local -a parallel=()
  # loadfile keeps one test file on one worker, so module-scoped state and
  # per-file ordering stay coherent. BACKEND_JOBS=1 runs the command unchanged.
  [ "$BACKEND_JOBS" -le 1 ] || parallel=(-n "$BACKEND_JOBS" --dist loadfile)
  backend_lint || return $?
  heavy bash "$ROOT/scripts/backend-python.sh" -m pytest --durations=25 \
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
  heavy bash "$ROOT/scripts/frontend-node.sh" npm test || return $?
  heavy bash "$ROOT/scripts/frontend-node.sh" npm run test:integration || return $?
}

frontend_integration() {
  heavy bash "$ROOT/scripts/frontend-node.sh" npm run test:integration
}
desktop_checks() {
  # The version lives in four manifests (VERSION.json, frontend/package.json and
  # its lock, desktop/mygo.json). `check_version_consistency.py` was reachable
  # only from `package_windows_portable.ps1`, so a bump that missed one of them
  # passed every gate and failed ten minutes into a release build, after the
  # payload was staged. Run it here, where a bump is cheap to correct.
  heavy python3 "$ROOT/scripts/check_version_consistency.py" || return $?
  (cd "$ROOT/desktop" && heavy go vet ./...) || return $?
  (cd "$ROOT/desktop" && heavy go test ./...) || return $?
  # The Windows binary is what ships, so its cross-build is part of the gate and
  # not only of the packaging script. It compiles into a temporary directory: a
  # gate must not leave an artifact where a later `go build` would read it.
  local out
  out="$(mktemp -d)" || return 1
  if ! (cd "$ROOT/desktop" \
    && GOOS=windows GOARCH=amd64 CGO_ENABLED=0 heavy go build -trimpath -o "$out/zhifan-desktop.exe" .); then
    rm -rf "$out"
    return 1
  fi
  ls -l "$out/zhifan-desktop.exe"
  rm -rf "$out"
}

echo "mode=$MODE root=$ROOT log=$LOG" | tee -a "$LOG"
if git -C "$ROOT" rev-parse --verify HEAD^{tree} >/dev/null 2>&1; then
  printf 'head_tree=%s\n' "$(git -C "$ROOT" rev-parse HEAD^{tree})" | tee -a "$LOG"
fi
render_plan | tee -a "$LOG"

# Concurrency is bounded host-wide before any heavy stage starts. Every local
# worktree and every CI runner goes through this one acquisition point, so three
# agents can no longer start three full paths at once.
if [ "$RUN_BACKEND" -eq 1 ] || [ "$RUN_FRONTEND" -eq 1 ] || [ "$RUN_DESKTOP" -eq 1 ]; then
  acquire_slot verify "$VERIFY_SLOTS" 8 "heavy verification"
  step "new Python comments policy" python3 "$ROOT/scripts/check_new_python_comments.py" --base "${BASE:-origin/main}"
fi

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
if [ "$RUN_DESKTOP" -eq 1 ]; then
  # The Go stage has its own compiler and tests, so it gets its own pool on top of
  # the verification slot already held. Acquired second, never first.
  acquire_slot desktop "$DESKTOP_SLOTS" 20 "desktop build"
  step "Go host vet + tests + Windows cross-build" desktop_checks
fi

if [ -n "$REUSED_SIGNATURE" ] && [ "$(verification_signature)" != "$REUSED_SIGNATURE" ]; then
  blocked "worktree or toolchain changed after reusing evidence; verify the current candidate again (log: $LOG)"
fi

if [ ${#STEP_TIMINGS[@]} -gt 0 ]; then
  printf '== timing\n'
  if [ "$BACKEND_JOBS" -le 1 ]; then
    printf '   backend: serial (BACKEND_JOBS=1)\n'
  else
    printf '   backend: parallel -n %s --dist loadfile\n' "$BACKEND_JOBS"
  fi
  printf '   %s\n' "${STEP_TIMINGS[@]}"
fi
echo "PASS: mode=$MODE log=$LOG"
