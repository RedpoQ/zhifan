#!/usr/bin/env bash
# Measure the consolidation-test journey from generating a pack to the first
# formal answer and its read-back (#1244).
#
# Each scenario runs on isolated uvicorn, isolated Chromium (reduced motion) and
# a synthetic fixture written by this script. Controlled scenarios replace only
# the model owner seam with a deterministic in-process reply: no provider
# setting, credential, paid call or real user data is touched. The no_model
# scenario runs the plain backend with an empty provider set.
#
#   flock /home/redpoq/code/zhifan-learning/.git/lc-verify.lock \
#     bash .logs/taskpack/isolated.sh \
#     bash scripts/perf/learning-continuity/practice-bench.sh \
#       --out .logs/lc-1244/run-1
#
# Optional: --runs <n> (default 1), --scenarios <comma list>, --dist <dir>,
# --timeout-ms <n>, --preview-hold-seconds <n>.
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd -P)"
ORIGINAL_ARGS=("$@")
BACKEND_PORT=3187
UI_PORT=4173
RUNS=1
TIMEOUT_MS=30000
PREVIEW_HOLD_SECONDS=2.2
OUT=""
DIST=""
SCENARIOS="success,rule_retry,preview_withdraw,failure,cancel_old_pack,old_pack_failure,no_model"

usage() {
  echo "USAGE: $0 [--runs <n>] [--out <dir>] [--dist <dir>] [--timeout-ms <n>] [--preview-hold-seconds <n>] [--scenarios <list>]" >&2
  exit 2
}

while [ $# -gt 0 ]; do
  case "$1" in
    --runs) RUNS="${2:-}"; shift 2 ;;
    --out) OUT="${2:-}"; shift 2 ;;
    --dist) DIST="${2:-}"; shift 2 ;;
    --timeout-ms) TIMEOUT_MS="${2:-}"; shift 2 ;;
    --preview-hold-seconds) PREVIEW_HOLD_SECONDS="${2:-}"; shift 2 ;;
    --scenarios) SCENARIOS="${2:-}"; shift 2 ;;
    -h|--help) usage ;;
    *) echo "UNKNOWN: $1" >&2; usage ;;
  esac
done
case "$RUNS" in ''|*[!0-9]*) echo "BLOCKED: --runs must be a whole number" >&2; exit 2 ;; esac
[ "$RUNS" -ge 1 ] || { echo "BLOCKED: --runs must be >= 1" >&2; exit 2; }
case "$TIMEOUT_MS" in ''|*[!0-9]*) echo "BLOCKED: --timeout-ms must be a whole number" >&2; exit 2 ;; esac

# 4173/3187 is the repository acceptance pair; hold its shared lock.
if [ "${ZF_PRACTICE_JOURNEY_HELD:-}" != "1" ]; then
  exec env ZF_PRACTICE_JOURNEY_HELD=1 ZF_ACCEPT_PORTS="$UI_PORT $BACKEND_PORT" \
    bash "$ROOT/scripts/with-accept-port.sh" env ZF_PRACTICE_JOURNEY_HELD=1 \
    bash "${BASH_SOURCE[0]}" --runs "$RUNS" --timeout-ms "$TIMEOUT_MS" \
      --preview-hold-seconds "$PREVIEW_HOLD_SECONDS" --scenarios "$SCENARIOS" \
      ${OUT:+--out "$OUT"} ${DIST:+--dist "$DIST"}
fi

if [ -z "$OUT" ]; then
  OUT="$ROOT/.logs/perf/learning-continuity-practice/$(date -u +%Y%m%dT%H%M%SZ)"
fi
mkdir -p "$OUT"
SCRATCH="$OUT/fixture"
mkdir -p "$SCRATCH/data" "$SCRATCH/home"

HEAD_SHA="$(git -C "$ROOT" rev-parse HEAD)"
HEAD_TREE="$(git -C "$ROOT" rev-parse 'HEAD^{tree}')"
export HEAD_SHA HEAD_TREE
{
  echo "command=bash scripts/perf/learning-continuity/practice-bench.sh ${ORIGINAL_ARGS[*]:-} (effective: --runs $RUNS --out $OUT --scenarios $SCENARIOS)"
  echo "head=$HEAD_SHA"
  echo "head_tree=$HEAD_TREE"
  echo "dirty=$(git -C "$ROOT" status --porcelain | wc -l)"
  echo "node=$(node --version)"
  echo "uname=$(uname -srm)"
  echo "cpus=$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo unknown)"
  echo "memAvailableKiB=$(awk '/MemAvailable/ {print $2}' /proc/meminfo 2>/dev/null || echo unknown)"
  echo "backendPort=$BACKEND_PORT"
  echo "uiPort=$UI_PORT"
  echo "runs=$RUNS"
  echo "timeoutMs=$TIMEOUT_MS"
  echo "previewHoldSeconds=$PREVIEW_HOLD_SECONDS"
  echo "scenarios=$SCENARIOS"
} | tee "$OUT/run.txt"

BASE_URL="http://127.0.0.1:$BACKEND_PORT"
UI_URL="http://127.0.0.1:$UI_PORT"
BACKEND_PID=""
SERVE_PID=""
PIDS=()

cleanup() {
  local status=$?
  if [ -n "$BACKEND_PID" ]; then
    kill -TERM -- "-$BACKEND_PID" 2>/dev/null || kill -TERM "$BACKEND_PID" 2>/dev/null || true
  fi
  for pid in "${PIDS[@]:-}"; do
    [ -n "$pid" ] || continue
    kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null || true
  done
  wait 2>/dev/null || true
  exit "$status"
}
trap cleanup EXIT INT TERM

blocked() {
  echo "BLOCKED: $*" >&2
  exit 1
}

wait_for_url() {
  local url="$1" pid="$2" label="$3"
  for _ in $(seq 1 160); do
    curl -fsS --max-time 2 "$url" >/dev/null 2>&1 && return 0
    kill -0 "$pid" 2>/dev/null || blocked "$label exited during launch"
    sleep 0.25
  done
  blocked "$label did not answer within 40s"
}

stop_pid() {
  local pid="$1"
  [ -n "$pid" ] || return 0
  kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null || true
  for _ in $(seq 1 40); do
    kill -0 "$pid" 2>/dev/null || break
    sleep 0.1
  done
  kill -KILL -- "-$pid" 2>/dev/null || kill -KILL "$pid" 2>/dev/null || true
  wait "$pid" 2>/dev/null || true
}

# --- Build ------------------------------------------------------------------
if [ -z "$DIST" ]; then
  DIST="$ROOT/frontend/dist"
  rm -rf "$DIST"
  echo "head_tree=$HEAD_TREE" >"$OUT/build.log"
  ( cd "$ROOT/frontend" && env VITE_API_BASE_URL="$UI_URL" VITE_DEV_BACKEND_URL= \
      node node_modules/vite/bin/vite.js build >>"$OUT/build.log" 2>&1 ) \
    || blocked "frontend build failed, see $OUT/build.log"
fi
[ -f "$DIST/index.html" ] || blocked "dist has no index.html: $DIST"

# --- Fixture markdown -------------------------------------------------------
cat >"$OUT/fixture.md" <<'MD'
取当前区间的中点，把目标值与中点比较，按结果舍弃一半区间，直到区间为空。

循环条件决定区间是否收敛；左闭右开与左闭右闭的写法不能混用。

每次比较把候选区间减半，所以比较次数随数据量对数增长；前提是数据已经有序。
MD
awk 'NF && $0 !~ /^#/' "$OUT/fixture.md" >"$OUT/expected.txt"
mapfile -t EXPECTED < "$OUT/expected.txt"
[ "${#EXPECTED[@]}" -ge 1 ] || blocked "fixture has no body paragraph to expect"

# --- Serve the build on the acceptance origin -------------------------------
setsid "$ROOT/scripts/frontend-node.sh" node \
  "$ROOT/scripts/perf/study-thread-bootstrap/serve.mjs" \
  --dist "$DIST" --port "$UI_PORT" --api-port "$BACKEND_PORT" >>"$OUT/serve.log" 2>&1 &
SERVE_PID="$!"
PIDS+=("$SERVE_PID")
wait_for_url "$UI_URL/" "$SERVE_PID" "static server"

start_backend() {
  local scenario="$1" scenario_dir="$2"
  local data_root="$scenario_dir/data"
  local home="$scenario_dir/home"
  mkdir -p "$data_root" "$home"
  local env_args=(
    env -u ZHIFAN_DESKTOP_MODE -u ZHIFAN_DSH_BIN -u ZHIFAN_MCP_CONFIG
    -u DEEPSEEK_API_KEY -u DEEPSEEK_BASE_URL -u DEEPSEEK_MODEL
    -u ZHIFAN_LLM_API_KEY -u ZHIFAN_LLM_BASE_URL -u ZHIFAN_LLM_MODEL -u OPENAI_API_KEY
    HOME="$home" ZHIFAN_IPC_DATA_DIR="$data_root"
  )
  if [ "$scenario" = "no_model" ]; then
    setsid "${env_args[@]}" bash "$ROOT/scripts/backend-python.sh" -m uvicorn app.main:app \
      --host 127.0.0.1 --port "$BACKEND_PORT" --log-level warning \
      >>"$scenario_dir/backend.log" 2>&1 &
  else
    setsid "${env_args[@]}" bash "$ROOT/scripts/backend-python.sh" \
      "$ROOT/scripts/perf/learning-continuity/controlled_backend.py" \
      --host 127.0.0.1 --port "$BACKEND_PORT" --mode "$scenario" \
      --preview-hold-seconds "$PREVIEW_HOLD_SECONDS" \
      --calls-log "$scenario_dir/calls.jsonl" \
      --plan-out "$scenario_dir/plan.json" \
      >>"$scenario_dir/backend.log" 2>&1 &
  fi
  BACKEND_PID="$!"
  wait_for_url "$BASE_URL/health" "$BACKEND_PID" "backend ($scenario)"
}

seed_fixture() {
  local scenario_dir="$1"
  local document_id unit_id thread_id
  document_id="$(curl -fsS -X POST "$BASE_URL/api/documents/upload" \
    -F "file=@$OUT/fixture.md;filename=fixture.md;type=text/markdown" | jq -r '.documentId')"
  [ -n "$document_id" ] && [ "$document_id" != "null" ] || blocked "upload did not return a documentId"
  curl -fsS -X POST "$BASE_URL/api/documents/$document_id/generate-learning-units" \
    -H 'content-type: application/json' -d '{}' >"$scenario_dir/units.json" \
    || blocked "organizing learning units failed"
  unit_id="$(curl -fsS "$BASE_URL/api/documents/$document_id/learning-units" | jq -r '.units[0].id')"
  [ -n "$unit_id" ] && [ "$unit_id" != "null" ] || blocked "unit list is empty"
  curl -fsS "$BASE_URL/api/documents/$document_id/learning-units/$unit_id/reading" \
    -o "$scenario_dir/reading.json" || blocked "unit reading did not answer"
  while IFS= read -r paragraph; do
    jq -e --arg p "$paragraph" '[.blocks[].text | gsub("[[:space:]]+"; " ")] | map(select(. == $p)) | length > 0' \
      "$scenario_dir/reading.json" >/dev/null \
      || blocked "the seeded unit reading does not contain the fixture sentence: $paragraph"
  done <"$OUT/expected.txt"
  local open_body
  open_body="$(jq -nc --arg unit "$unit_id" --arg doc "$document_id" \
    '{idempotencyKey: ("lc04-open-" + $unit), title: "二分查找边界", problemStatement: "理解二分查找区间的保留规则", sourceRef: {documentId: $doc, learningUnitId: $unit}}')"
  thread_id="$(curl -fsS -X POST "$BASE_URL/api/study-threads/open-unit" \
    -H 'content-type: application/json' -d "$open_body" | jq -r '.bundle.thread.id')"
  [ -n "$thread_id" ] && [ "$thread_id" != "null" ] || blocked "open-unit did not return a thread id"
  jq -nc --arg thread "$thread_id" --arg unit "$unit_id" --arg doc "$document_id" \
    '{threadId: $thread, learningUnitId: $unit, documentId: $doc}' >"$scenario_dir/identity.json"
  THREAD_ID="$thread_id"
}

FAILED_SCENARIOS=()
SUMMARY_FILES=()
for scenario in ${SCENARIOS//,/ }; do
  scenario_dir="$OUT/$scenario"
  mkdir -p "$scenario_dir"
  started_ms="$(date +%s%3N)"
  echo "scenario=$scenario dir=$scenario_dir"
  THREAD_ID=""
  start_backend "$scenario" "$scenario_dir"
  seed_fixture "$scenario_dir"
  [ -n "$THREAD_ID" ] || blocked "no thread id for $scenario"
  plan_file=""
  [ -f "$scenario_dir/plan.json" ] && plan_file="$scenario_dir/plan.json"
  calls_log=""
  [ -f "$scenario_dir/calls.jsonl" ] && calls_log="$scenario_dir/calls.jsonl"
  old_pack_id=""
  seed_calls=0
  select_keys="A,B"
  if [ -n "$plan_file" ]; then
    select_keys="$(jq -r '.selectKeys | join(",")' "$plan_file")"
  fi
  extra_flags=()
  case "$scenario" in
    cancel_old_pack|old_pack_failure)
      curl -fsS -X POST "$BASE_URL/api/study-threads/$THREAD_ID/practice-pack" \
        -H 'content-type: application/json' -d '{}' >"$scenario_dir/old_pack.json" \
        || blocked "old pack seed failed for $scenario"
      old_pack_id="$(jq -r '.pack.packId // empty' "$scenario_dir/old_pack.json")"
      [ -n "$old_pack_id" ] || blocked "old pack seed returned no packId"
      seed_calls=1
      extra_flags+=(--pre-existing-pack --old-pack-id "$old_pack_id")
      if [ "$scenario" = "cancel_old_pack" ]; then
        extra_flags+=(--cancel-after-preview --skip-submit)
      fi
      ;;
    preview_withdraw|failure|no_model)
      extra_flags+=(--skip-submit)
      ;;
  esac

  for index in $(seq 1 "$RUNS"); do
    run_dir="$scenario_dir/run-$index"
    mkdir -p "$run_dir"
    args=(
      "$ROOT/scripts/perf/learning-continuity/practice-journey.mjs"
      --url "$UI_URL" --thread-id "$THREAD_ID" --out "$run_dir"
      --label "$scenario-$index" --scenario "$scenario"
      --timeout-ms "$TIMEOUT_MS" --select-keys "$select_keys"
      "${extra_flags[@]}"
    )
    [ -n "$plan_file" ] && args+=(--plan-file "$plan_file")
    status=0
    env ZHIFAN_PLAYWRIGHT_ENTRY="$ROOT/frontend/node_modules/playwright/index.js" \
      HEAD_SHA="$HEAD_SHA" HEAD_TREE="$HEAD_TREE" \
      "$ROOT/scripts/frontend-node.sh" node "${args[@]}" \
      >"$run_dir/stdout.json" 2>"$run_dir/stderr.log" || status=$?
    echo "$status" >"$run_dir/exit-code.txt"
  done

  stop_pid "$BACKEND_PID"
  BACKEND_PID=""

  total_calls=0
  if [ -n "$calls_log" ] && [ -f "$calls_log" ]; then
    total_calls="$(wc -l <"$calls_log" | tr -d ' ')"
  fi
  journey_calls=$(( total_calls - seed_calls ))
  [ "$journey_calls" -ge 0 ] || journey_calls=0
  ended_ms="$(date +%s%3N)"
  duration_ms=$(( ended_ms - started_ms ))
  jq -nc \
    --arg scenario "$scenario" \
    --argjson runs "$RUNS" \
    --argjson durationMs "$duration_ms" \
    --argjson cpus "$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 0)" \
    --argjson memAvailableKiB "$(awk '/MemAvailable/ {print $2}' /proc/meminfo 2>/dev/null || echo 0)" \
    --argjson seedCalls "$seed_calls" \
    --argjson journeyCalls "$journey_calls" \
    --argjson totalCalls "$total_calls" \
    '{scenario: $scenario, runs: $runs, durationMs: $durationMs, cpus: $cpus, memAvailableKiB: $memAvailableKiB, calls: {seed: $seedCalls, journey: $journeyCalls, total: $totalCalls}}' \
    >"$scenario_dir/resources.json"

  summary_args=(
    --out "$scenario_dir" --scenario "$scenario" --runs "$RUNS"
    --seed-calls "$seed_calls"
  )
  [ -n "$plan_file" ] && summary_args+=(--plan "$plan_file")
  [ -n "$calls_log" ] && summary_args+=(--calls-log "$calls_log")
  [ -n "$old_pack_id" ] && summary_args+=(--old-pack-id "$old_pack_id")
  summary_status=0
  env HEAD_SHA="$HEAD_SHA" HEAD_TREE="$HEAD_TREE" \
    "$ROOT/scripts/frontend-node.sh" node \
    "$ROOT/scripts/perf/learning-continuity/practice-summarise.mjs" "${summary_args[@]}" \
    >"$scenario_dir/summary.stdout.json" 2>"$scenario_dir/summary.stderr.log" || summary_status=$?
  echo "$summary_status" >"$scenario_dir/summary-exit-code.txt"
  SUMMARY_FILES+=("$scenario_dir/summary.json")
  if [ "$summary_status" -ne 0 ]; then
    FAILED_SCENARIOS+=("$scenario")
    echo "scenario $scenario: UNEXPECTED (see $scenario_dir/summary.json)" >&2
  else
    echo "scenario $scenario: AS_EXPECTED"
  fi
done

# --- Overall summary --------------------------------------------------------
jq -s \
  --arg head "$HEAD_SHA" \
  --arg head_tree "$HEAD_TREE" \
  --arg scenarios "$SCENARIOS" \
  --argjson failed "$(printf '%s\n' "${FAILED_SCENARIOS[@]:-}" | jq -R . | jq -s 'map(select(length > 0))')" \
  '{
    schemaVersion: 1,
    issue: 1244,
    head: $head,
    head_tree: $head_tree,
    scenariosRequested: ($scenarios | split(",")),
    scenarioResults: map({
      scenario: .scenario,
      verdict: .verdict,
      runs: .runs,
      byOutcome: .byOutcome,
      marks: .marks,
      missingStages: .missingStages,
      taskBlockedMs: .taskBlockedMs,
      workbenchBlockedMs: .workbenchBlockedMs,
      calls: .calls,
      failures: .failures,
      resources: .resources,
      errors: .errors,
      environment: .environment,
      performanceClaim: .performanceClaim
    }),
    failedScenarios: $failed,
    verdict: (if ($failed | length) == 0 then "AS_EXPECTED" else "UNEXPECTED" end),
    measurementBoundary: {
      model: "controlled in-process deterministic fake at the model owner seam; no_model uses an empty provider set; no real provider or paid call",
      data: "synthetic fixture in a fresh isolated data root per scenario under the run directory",
      browser: "Linux Chromium with reduced motion via Playwright; no desktop IPC or WebView2",
      clock: "page performance.now() for all stage and blocking durations; driver wall clock is correlation only",
      realProvider: "NOT RUN: a real provider is forbidden by the task and no credential is configured"
    }
  }' "${SUMMARY_FILES[@]}" >"$OUT/summary.json"

cat "$OUT/summary.json"
if [ "${#FAILED_SCENARIOS[@]}" -gt 0 ]; then
  echo "BLOCKED: scenarios not as expected: ${FAILED_SCENARIOS[*]}" >&2
  exit 1
fi
echo "evidence: $OUT/summary.json" >&2
