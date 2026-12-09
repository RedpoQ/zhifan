#!/usr/bin/env bash
# Record wall time, peak memory, CPU and swap for one CI job shape.
#
# The commands are the same ones the workflow runs; this wrapper only measures
# them. It never edits tests, filters assertions, or skips a job.
#
#   bash scripts/ci/bench-job.sh --job backend-full --label cold
#   bash scripts/ci/bench-job.sh --job frontend --label warm
#   bash scripts/ci/bench-job.sh --list
#
# Results land in .logs/bench/ (git-ignored): one .log, one .time, one .vmstat,
# one .meta per run, plus a shared results.csv row for comparison across hosts.
#
# Peak RSS needs /usr/bin/time from the `time` package. Without it the run still
# executes and records elapsed time, but memory columns stay empty.
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
cd "$ROOT"

JOB=""
LABEL="unlabeled"
ROOT_OVERRIDE=""
OUT_DIR=""
EXTRA=()

usage() {
  cat >&2 <<'EOF'
USAGE: bench-job.sh --job <name> [--label cold|warm] [--out <dir>] [-- extra args]

  --job <name>    job shape to measure (see --list)
  --label <text>  free-form cache state marker, default: unlabeled
  --root <dir>    repository to benchmark, default: the checkout holding this script
  --out <dir>     result directory, default: <root>/.logs/bench
  --list          print the job names and their commands
EOF
}

jobs() {
  cat <<'EOF'
python-deps          python -m venv backend/.venv && pip install -e './backend[dev]'
backend-targeted     bash scripts/verify.sh backend --test tests/test_health.py
backend-full         bash scripts/verify.sh backend --full
docs                 bash scripts/verify.sh docs
frontend-deps        npm ci
frontend             bash scripts/verify.sh frontend --full
frontend-integration bash scripts/verify.sh frontend --integration
desktop              bash scripts/verify.sh desktop
EOF
}

die() { printf '[bench] ERROR: %s\n' "$*" >&2; exit 1; }
log() { printf '[bench] %s\n' "$*"; }

while [ $# -gt 0 ]; do
  case "$1" in
    --job) [ $# -ge 2 ] || die "--job needs a value"; JOB="$2"; shift 2 ;;
    --label) [ $# -ge 2 ] || die "--label needs a value"; LABEL="$2"; shift 2 ;;
    --root) [ $# -ge 2 ] || die "--root needs a value"; ROOT_OVERRIDE="$2"; shift 2 ;;
    --out) [ $# -ge 2 ] || die "--out needs a value"; OUT_DIR="$2"; shift 2 ;;
    --list) jobs; exit 0 ;;
    --) shift; EXTRA=("$@"); break ;;
    -h|--help) usage; exit 0 ;;
    *) usage; die "unknown argument: $1" ;;
  esac
done

[ -n "$JOB" ] || { usage; die "--job is required"; }
if [ -n "$ROOT_OVERRIDE" ]; then
  [ -d "$ROOT_OVERRIDE/.git" ] || die "--root is not a git checkout: $ROOT_OVERRIDE"
  ROOT="$(cd -- "$ROOT_OVERRIDE" && pwd -P)"
  cd "$ROOT"
fi
[ -n "$OUT_DIR" ] || OUT_DIR="$ROOT/.logs/bench"

case "$JOB" in
  python-deps)
    cmd=(bash -c 'python3 -m venv backend/.venv && backend/.venv/bin/python -m pip install -e "./backend[dev]"')
    ;;
  backend-targeted)
    cmd=(bash scripts/verify.sh backend --test tests/test_health.py)
    ;;
  backend-full)
    cmd=(bash scripts/verify.sh backend --full)
    ;;
  docs)
    cmd=(bash scripts/verify.sh docs)
    ;;
  frontend-deps)
    cmd=(bash -c 'cd frontend && npm ci')
    ;;
  frontend)
    cmd=(bash scripts/verify.sh frontend --full)
    ;;
  frontend-integration)
    cmd=(bash scripts/verify.sh frontend --integration)
    ;;
  desktop)
    cmd=(bash scripts/verify.sh desktop)
    ;;
  *)
    jobs >&2
    die "unknown job: $JOB"
    ;;
esac

command -v git >/dev/null 2>&1 || die "git is required"
commit=$(git rev-parse HEAD)
branch=$(git rev-parse --abbrev-ref HEAD)
dirty=no
[ -z "$(git status --porcelain)" ] || dirty=yes

mkdir -p "$OUT_DIR"
stamp=$(date -u +%Y%m%dT%H%M%SZ)
base="$OUT_DIR/${JOB}-${LABEL}-${stamp}"
log_file="$base.log"
time_file="$base.time"
vmstat_file="$base.vmstat"
meta_file="$base.meta"

mem_total_kb=$(awk '/^MemTotal:/ {print $2}' /proc/meminfo)
swap_total_kb=$(awk '/^SwapTotal:/ {print $2}' /proc/meminfo)
cpus=$(nproc)

time_bin=""
if [ -x /usr/bin/time ]; then
  time_bin=/usr/bin/time
fi
[ -n "$time_bin" ] || log "WARNING: /usr/bin/time is missing; peak RSS will not be recorded"

{
  printf 'job=%s\n' "$JOB"
  printf 'label=%s\n' "$LABEL"
  printf 'command=%s\n' "${cmd[*]}"
  printf 'commit=%s\n' "$commit"
  printf 'branch=%s\n' "$branch"
  printf 'dirty_tree=%s\n' "$dirty"
  printf 'host=%s\n' "$(hostname -s)"
  printf 'kernel=%s\n' "$(uname -r)"
  printf 'cpus=%s\n' "$cpus"
  printf 'mem_total_kb=%s\n' "$mem_total_kb"
  printf 'swap_total_kb=%s\n' "$swap_total_kb"
  printf 'disk_avail_kb=%s\n' "$(df -Pk . | awk 'NR==2 {print $4}')"
  printf 'started_utc=%s\n' "$stamp"
} > "$meta_file"

# One sample per second: swap in/out and free memory show pressure that the
# exit code alone hides.
vmstat 1 > "$vmstat_file" &
vmstat_pid=$!
cleanup() {
  kill "$vmstat_pid" 2>/dev/null || true
  wait "$vmstat_pid" 2>/dev/null || true
}
trap cleanup EXIT

log "running: ${cmd[*]} ${EXTRA[*]:-}"
log "log: $log_file"
start_epoch=$(date +%s)
# A failed job must still produce a record. `set -e` would abort before the meta
# file and the CSV row are written, so the job runs with it disabled.
set +e
if [ -n "$time_bin" ]; then
  "$time_bin" -v -o "$time_file" "${cmd[@]}" ${EXTRA[@]+"${EXTRA[@]}"} > "$log_file" 2>&1
else
  : > "$time_file"
  "${cmd[@]}" ${EXTRA[@]+"${EXTRA[@]}"} > "$log_file" 2>&1
fi
status=$?
set -e
end_epoch=$(date +%s)
cleanup
trap - EXIT

elapsed=$((end_epoch - start_epoch))
max_rss_kb=""
if [ -s "$time_file" ]; then
  max_rss_kb=$(awk -F': ' '/Maximum resident set size/ {print $2}' "$time_file")
fi
swap_used_peak_kb=$(awk 'NR>2 && $3+0 > m {m=$3+0} END {print m+0}' "$vmstat_file")
swap_out_total_kb=$(awk 'NR>2 {m+=$8+0} END {print m+0}' "$vmstat_file")

{
  printf 'finished_utc=%s\n' "$(date -u +%Y%m%dT%H%M%SZ)"
  printf 'elapsed_s=%s\n' "$elapsed"
  printf 'exit_code=%s\n' "$status"
  printf 'max_rss_kb=%s\n' "$max_rss_kb"
  printf 'swap_used_peak_kb=%s\n' "$swap_used_peak_kb"
  printf 'swap_out_kb=%s\n' "$swap_out_total_kb"
  printf 'disk_avail_after_kb=%s\n' "$(df -Pk . | awk 'NR==2 {print $4}')"
} >> "$meta_file"

csv="$OUT_DIR/results.csv"
if [ ! -f "$csv" ]; then
  echo "starter,host,job,label,commit,elapsed_s,max_rss_kb,swap_used_peak_kb,swap_out_kb,exit_code" > "$csv"
fi
printf '%s,%s,%s,%s,%s,%s,%s,%s,%s,%s\n' \
  "$stamp" "$(hostname -s)" "$JOB" "$LABEL" "${commit:0:12}" \
  "$elapsed" "${max_rss_kb:-}" "$swap_used_peak_kb" "$swap_out_total_kb" "$status" >> "$csv"

log "elapsed=${elapsed}s exit=${status} max_rss_kb=${max_rss_kb:-n/a} swap_used_peak_kb=${swap_used_peak_kb} swap_out_kb=${swap_out_total_kb}"
log "results: $csv"
[ "$status" -eq 0 ] || die "${JOB} failed with exit $status; see $log_file"
