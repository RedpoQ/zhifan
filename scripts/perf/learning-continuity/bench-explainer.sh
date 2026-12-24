#!/usr/bin/env bash
# Controlled replay of the AI explainer journey (#1243).
#
# A real Chromium drives the real frontend and backend, but the model seam is
# `fake_model_backend.py`: no provider is configured, no credential is read, and
# no external network request is made. Every run is labelled controlled replay;
# token availability is explicitly unavailable.
#
#   bash scripts/perf/learning-continuity/bench-explainer.sh \
#     --scenarios first-generation,regenerate,cache-hit,retry,static,blank-preview,failure,cancel,no-model,parallel-reading,parallel-note
#
# Defaults to the full list. Evidence is written under --out (default
# .logs/perf/learning-continuity-explainer/<run-id>).
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd -P)"
BACKEND_PORT=3187
UI_PORT=4173
TIMEOUT_MS=20000
OUT=""
DIST=""
SCENARIOS="first-generation,regenerate,cache-hit,retry,static,blank-preview,failure,cancel,no-model,parallel-reading,parallel-note"
SCENARIO_DIR="$ROOT/scripts/perf/learning-continuity"

usage() {
  echo "USAGE: $0 [--scenarios <comma-list>] [--out <dir>] [--dist <dir>] [--timeout-ms <n>]" >&2
  exit 2
}

while [ $# -gt 0 ]; do
  case "$1" in
    --scenarios) SCENARIOS="${2:-}"; shift 2 ;;
    --out) OUT="${2:-}"; shift 2 ;;
    --dist) DIST="${2:-}"; shift 2 ;;
    --timeout-ms) TIMEOUT_MS="${2:-}"; shift 2 ;;
    -h|--help) usage ;;
    *) echo "UNKNOWN: $1" >&2; usage ;;
  esac
done
case "$TIMEOUT_MS" in ''|*[!0-9]*) echo "BLOCKED: --timeout-ms must be a whole number" >&2; exit 2 ;; esac
[ -n "$SCENARIOS" ] || { echo "BLOCKED: --scenarios is empty" >&2; exit 2; }

if [ "${ZF_LEARNING_CONTINUITY_HELD:-}" != "1" ]; then
  exec env ZF_LEARNING_CONTINUITY_HELD=1 ZF_ACCEPT_PORTS="$UI_PORT $BACKEND_PORT" \
    bash "$ROOT/scripts/with-accept-port.sh" env ZF_LEARNING_CONTINUITY_HELD=1 \
    bash "${BASH_SOURCE[0]}" --scenarios "$SCENARIOS" --timeout-ms "$TIMEOUT_MS" \
      ${OUT:+--out "$OUT"} ${DIST:+--dist "$DIST"}
fi

if [ -z "$OUT" ]; then
  OUT="$ROOT/.logs/perf/learning-continuity-explainer/$(date -u +%Y%m%dT%H%M%SZ)"
fi
mkdir -p "$OUT"
SCRATCH="$OUT/fixture"
mkdir -p "$SCRATCH/data" "$SCRATCH/home"

HEAD_SHA="$(git -C "$ROOT" rev-parse HEAD)"
HEAD_TREE="$(git -C "$ROOT" rev-parse 'HEAD^{tree}')"
export HEAD_SHA HEAD_TREE
{
  echo "head=$HEAD_SHA"
  echo "head_tree=$HEAD_TREE"
  echo "dirty=$(git -C "$ROOT" status --porcelain | wc -l)"
  echo "node=$(node --version)"
  echo "uname=$(uname -srm)"
  echo "cpus=$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo unknown)"
  echo "memAvailableKiB=$(awk '/MemAvailable/ {print $2}' /proc/meminfo 2>/dev/null || echo unknown)"
  echo "backendPort=$BACKEND_PORT"
  echo "uiPort=$UI_PORT"
  echo "scenarios=$SCENARIOS"
  echo "controlledReplay=true"
  echo "realProviderCalls=0"
} | tee "$OUT/run.txt"

BASE_URL="http://127.0.0.1:$BACKEND_PORT"
UI_URL="http://127.0.0.1:$UI_PORT"
PIDS=()
cleanup() {
  local status=$?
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

if [ -z "$DIST" ]; then
  DIST="$ROOT/frontend/dist"
  rm -rf "$DIST"
  echo "head_tree=$HEAD_TREE" >"$OUT/build.log"
  ( cd "$ROOT/frontend" && env VITE_API_BASE_URL="$UI_URL" VITE_DEV_BACKEND_URL= \
      node node_modules/vite/bin/vite.js build >>"$OUT/build.log" 2>&1 ) \
    || blocked "frontend build failed, see $OUT/build.log"
fi
[ -f "$DIST/index.html" ] || blocked "dist has no index.html: $DIST"

echo "head_tree=$HEAD_TREE" >"$OUT/backend.log"
setsid env -u ZHIFAN_DESKTOP_MODE -u ZHIFAN_DSH_BIN -u ZHIFAN_MCP_CONFIG \
  -u DEEPSEEK_API_KEY -u DEEPSEEK_BASE_URL -u DEEPSEEK_MODEL \
  -u ZHIFAN_LLM_API_KEY -u ZHIFAN_LLM_BASE_URL -u ZHIFAN_LLM_MODEL -u OPENAI_API_KEY \
  HOME="$SCRATCH/home" ZHIFAN_IPC_DATA_DIR="$SCRATCH/data" \
  bash "$ROOT/scripts/backend-python.sh" \
    "$SCENARIO_DIR/fake_model_backend.py" --host 127.0.0.1 --port "$BACKEND_PORT" \
  >>"$OUT/backend.log" 2>&1 &
PIDS+=("$!")
wait_for_url "$BASE_URL/health" "${PIDS[0]}" "fake-model backend"

setsid "$ROOT/scripts/frontend-node.sh" node \
  "$ROOT/scripts/perf/study-thread-bootstrap/serve.mjs" \
  --dist "$DIST" --port "$UI_PORT" --api-port "$BACKEND_PORT" >>"$OUT/serve.log" 2>&1 &
SERVE_PID="$!"
PIDS+=("$SERVE_PID")
wait_for_url "$UI_URL/" "$SERVE_PID" "static server"

cat >"$SCRATCH/fixture.md" <<'MD'
取当前区间的中点，把目标值与中点比较，按结果舍弃一半区间，直到区间为空。

循环条件决定区间是否收敛；左闭右开与左闭右闭的写法不能混用。

每次比较把候选区间减半，所以比较次数随数据量对数增长；前提是数据已经有序。
MD
mapfile -t EXPECTED < <(awk 'NF && $0 !~ /^#/' "$SCRATCH/fixture.md")
printf '%s\n' "${EXPECTED[@]}" >"$OUT/expected.txt"
READING="$(printf '%s\n' "${EXPECTED[@]}")"

IFS=',' read -r -a SCENARIO_LIST <<<"$SCENARIOS"
for raw in "${SCENARIO_LIST[@]}"; do
  scenario="$(echo "$raw" | tr -d '[:space:]')"
  [ -n "$scenario" ] || continue
  out="$OUT/$scenario"
  mkdir -p "$out"
  document_id="$(curl -fsS -X POST "$BASE_URL/api/documents/upload" \
    -F "file=@$SCRATCH/fixture.md;filename=fixture-${scenario}.md;type=text/markdown" | jq -r '.documentId')"
  [ -n "$document_id" ] && [ "$document_id" != "null" ] || blocked "upload failed for $scenario"
  curl -fsS -X POST "$BASE_URL/api/documents/$document_id/generate-learning-units" \
    -H 'content-type: application/json' -d '{}' >"$out/units.json" \
    || blocked "organizing learning units failed for $scenario"
  unit_id="$(curl -fsS "$BASE_URL/api/documents/$document_id/learning-units" | jq -r '.units[0].id')"
  [ -n "$unit_id" ] && [ "$unit_id" != "null" ] || blocked "unit list is empty for $scenario"
  echo "scenario=$scenario document=$document_id unit=$unit_id"

  env ZHIFAN_PLAYWRIGHT_ENTRY="$ROOT/frontend/node_modules/playwright/index.js" \
    HEAD_SHA="$HEAD_SHA" HEAD_TREE="$HEAD_TREE" \
    "$ROOT/scripts/frontend-node.sh" node \
      "$SCENARIO_DIR/explainer-journey.mjs" \
      --url "$UI_URL" --backend-url "$BASE_URL" \
      --document-id "$document_id" --unit-id "$unit_id" \
      --scenario "$scenario" --reading "$READING" \
      --out "$out" --label "$scenario" --timeout-ms "$TIMEOUT_MS" \
      >"$out/stdout.json" 2>"$out/stderr.log" \
    || blocked "explainer scenario $scenario failed: $(tail -5 "$out/stderr.log")"
  jq -c '{scenario: .scenario, outcome: .verification.source}' "$out/meta.json" >"$out/identity.json"
done

env HEAD_SHA="$HEAD_SHA" HEAD_TREE="$HEAD_TREE" \
  "$ROOT/scripts/frontend-node.sh" node \
    "$SCENARIO_DIR/explainer-summarise.mjs" \
    --out "$OUT" --scenarios "$SCENARIOS" \
  | tee "$OUT/summary.json"
echo "evidence: $OUT/summary.json" >&2
