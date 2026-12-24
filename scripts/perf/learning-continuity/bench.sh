#!/usr/bin/env bash
# Measure what a learner actually waits for when they start learning (#1241).
#
# One real journey per run, on a real Chromium against an isolated backend and a
# synthetic fixture:
#
#   资料页 → 按「开始学习」 → 工作台 → 按「原文对照」 → 读到真实正文
#
# Two presses, two waits, both timed on the page's own performance.now() clock:
#
#   activationToSatisfiedMs   the press to the moment the source body is readable
#   taskBlockedMs             the interval union of "this task's target is not met"
#   workbenchBlockedMs        the interval union of "no learning action is usable"
#
# The positive evidence for "the body is readable" is the fixture text this
# script itself uploaded, found inside the 原文对照 panel in a block that is fully
# visible on both axes and not covered. A title, a container, a skeleton, an
# empty state, a clickable tab strip, a summary and a finished transfer are not
# body text.
#
# This entry does not replace #1226's yardstick. `study-thread-bootstrap` still
# reports request counts and the `clickToUsableMs` title-DOM proxy, and both stay
# comparable with the earlier rounds; that number is not a time-to-usable body.
#
# Nothing here reads or writes `data/`, configures a provider, or calls a model:
# the backend runs with an empty provider set and an isolated data root, so this
# measures the no-model path only.
#
#   bash scripts/perf/learning-continuity/bench.sh --runs 3
#
# Optional: --out <dir> (default .logs/perf/learning-continuity/<run-id>),
# --dist <dir> (reuse a production build), --timeout-ms <n>.
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd -P)"
BACKEND_PORT=3187
UI_PORT=4173
RUNS=3
TIMEOUT_MS=20000
OUT=""
DIST=""

usage() {
  echo "USAGE: $0 [--runs <n>] [--out <dir>] [--dist <dir>] [--timeout-ms <n>]" >&2
  exit 2
}

while [ $# -gt 0 ]; do
  case "$1" in
    --runs) RUNS="${2:-}"; shift 2 ;;
    --out) OUT="${2:-}"; shift 2 ;;
    --dist) DIST="${2:-}"; shift 2 ;;
    --timeout-ms) TIMEOUT_MS="${2:-}"; shift 2 ;;
    -h|--help) usage ;;
    *) echo "UNKNOWN: $1" >&2; usage ;;
  esac
done
case "$RUNS" in ''|*[!0-9]*) echo "BLOCKED: --runs must be a whole number" >&2; exit 2 ;; esac
[ "$RUNS" -ge 1 ] || { echo "BLOCKED: --runs must be >= 1" >&2; exit 2; }
case "$TIMEOUT_MS" in ''|*[!0-9]*) echo "BLOCKED: --timeout-ms must be a whole number" >&2; exit 2 ;; esac

# The pair 4173/3187 is the acceptance pair: only 4173 is in the backend CORS
# allowlist, so the run shares the repository-wide lock instead of moving ports.
if [ "${ZF_LEARNING_CONTINUITY_HELD:-}" != "1" ]; then
  exec env ZF_LEARNING_CONTINUITY_HELD=1 ZF_ACCEPT_PORTS="$UI_PORT $BACKEND_PORT" \
    bash "$ROOT/scripts/with-accept-port.sh" env ZF_LEARNING_CONTINUITY_HELD=1 \
    bash "${BASH_SOURCE[0]}" --runs "$RUNS" --timeout-ms "$TIMEOUT_MS" \
      ${OUT:+--out "$OUT"} ${DIST:+--dist "$DIST"}
fi

if [ -z "$OUT" ]; then
  OUT="$ROOT/.logs/perf/learning-continuity/$(date -u +%Y%m%dT%H%M%SZ)"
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
  echo "runs=$RUNS"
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

# --- Backend ----------------------------------------------------------------
echo "head_tree=$HEAD_TREE" >"$OUT/backend.log"
setsid env -u ZHIFAN_DESKTOP_MODE -u ZHIFAN_DSH_BIN -u ZHIFAN_MCP_CONFIG \
  -u DEEPSEEK_API_KEY -u DEEPSEEK_BASE_URL -u DEEPSEEK_MODEL \
  -u ZHIFAN_LLM_API_KEY -u ZHIFAN_LLM_BASE_URL -u ZHIFAN_LLM_MODEL -u OPENAI_API_KEY \
  HOME="$SCRATCH/home" ZHIFAN_IPC_DATA_DIR="$SCRATCH/data" \
  bash "$ROOT/scripts/backend-python.sh" -m uvicorn app.main:app \
    --host 127.0.0.1 --port "$BACKEND_PORT" --log-level warning \
  >>"$OUT/backend.log" 2>&1 &
PIDS+=("$!")
wait_for_url "$BASE_URL/health" "${PIDS[0]}" "backend"

# --- Fixture through the public API ----------------------------------------
# A heading-free synthetic document: the first reading step is a real body
# paragraph, so the 原文对照 panel can be judged on prose rather than on a
# section title. The fixture is synthetic; no user data is involved.
cat >"$SCRATCH/fixture.md" <<'MD'
取当前区间的中点，把目标值与中点比较，按结果舍弃一半区间，直到区间为空。

循环条件决定区间是否收敛；左闭右开与左闭右闭的写法不能混用。

每次比较把候选区间减半，所以比较次数随数据量对数增长；前提是数据已经有序。
MD

document_id="$(curl -fsS -X POST "$BASE_URL/api/documents/upload" \
  -F "file=@$SCRATCH/fixture.md;filename=fixture.md;type=text/markdown" | jq -r '.documentId')"
[ -n "$document_id" ] && [ "$document_id" != "null" ] || blocked "upload did not return a documentId"
curl -fsS -X POST "$BASE_URL/api/documents/$document_id/generate-learning-units" \
  -H 'content-type: application/json' -d '{}' >"$OUT/units.json" \
  || blocked "organizing learning units failed"

unit_id="$(curl -fsS "$BASE_URL/api/documents/$document_id/learning-units" | jq -r '.units[0].id')"
[ -n "$unit_id" ] && [ "$unit_id" != "null" ] || blocked "unit list is empty"
curl -fsS "$BASE_URL/api/documents/$document_id/learning-units/$unit_id/reading" \
  -o "$OUT/reading.json" || blocked "unit reading did not answer"

# The positive evidence is the fixture sentences this script itself wrote, not
# anything read back from the product. Headings and blank lines are not body
# text: only the prose lines of the uploaded markdown count.
awk 'NF && $0 !~ /^#/' "$SCRATCH/fixture.md" >"$OUT/expected.txt"
mapfile -t EXPECTED < "$OUT/expected.txt"
[ "${#EXPECTED[@]}" -ge 1 ] || blocked "fixture has no body paragraph to expect"
echo "expectedParagraphs=${#EXPECTED[@]} unit=$unit_id"

# The seed must contain those exact sentences as blocks, or the run would be
# waiting for text the fixture never produced.
while IFS= read -r paragraph; do
  jq -e --arg p "$paragraph" '[.blocks[].text | gsub("[[:space:]]+"; " ")] | map(select(. == $p)) | length > 0' \
    "$OUT/reading.json" >/dev/null \
    || blocked "the seeded unit reading does not contain the fixture sentence: $paragraph"
done <"$OUT/expected.txt"

# --- Serve the build on the acceptance origin -------------------------------
setsid "$ROOT/scripts/frontend-node.sh" node \
  "$ROOT/scripts/perf/study-thread-bootstrap/serve.mjs" \
  --dist "$DIST" --port "$UI_PORT" --api-port "$BACKEND_PORT" >>"$OUT/serve.log" 2>&1 &
SERVE_PID="$!"
PIDS+=("$SERVE_PID")
wait_for_url "$UI_URL/" "$SERVE_PID" "static server"

# --- Measured runs ----------------------------------------------------------
for index in $(seq 1 "$RUNS"); do
  out="$OUT/run-$index"
  mkdir -p "$out"
  env ZHIFAN_PLAYWRIGHT_ENTRY="$ROOT/frontend/node_modules/playwright/index.js" \
    HEAD_SHA="$HEAD_SHA" HEAD_TREE="$HEAD_TREE" \
    "$ROOT/scripts/frontend-node.sh" node \
      "$ROOT/scripts/perf/learning-continuity/journey.mjs" \
      --url "$UI_URL" --document-id "$document_id" \
      --expected "$(printf '%s\n' "${EXPECTED[@]}")" \
      --out "$out" --label "journey-$index" --timeout-ms "$TIMEOUT_MS" \
      >"$out/stdout.json" 2>"$out/stderr.log" \
    || blocked "journey run $index failed: $(tail -3 "$out/stderr.log")"
done

# --- Identity: the journey really opened this unit --------------------------
thread_id="$(jq -r '.url // ""' "$OUT/run-1/meta.json" | sed -n 's#.*/threads/\([^/?#]*\).*#\1#p')"
[ -n "$thread_id" ] || blocked "journey did not land on a thread URL"
curl -fsS "$BASE_URL/api/study-threads/$thread_id" -o "$OUT/thread.json" \
  || blocked "cannot read back the thread the journey opened"
jq -e --arg unit "$unit_id" --arg doc "$document_id" \
  '.thread.sourceRef.learningUnitId == $unit and .thread.sourceRef.documentId == $doc' \
  "$OUT/thread.json" >/dev/null \
  || blocked "the opened thread is not bound to the expected unit"
jq -nc --arg thread "$thread_id" --arg unit "$unit_id" --arg doc "$document_id" \
  --arg noteId "$(jq -r '.thread.noteId // ""' "$OUT/thread.json")" \
  '{threadId: $thread, learningUnitId: $unit, documentId: $doc, noteId: ($noteId | if . == "" then null else . end), unitBound: true}' \
  >"$OUT/identity.json"
echo "identity: unit $unit_id -> thread $thread_id"

# --- Summary ---------------------------------------------------------------
env HEAD_SHA="$HEAD_SHA" HEAD_TREE="$HEAD_TREE" \
  "$ROOT/scripts/frontend-node.sh" node \
    "$ROOT/scripts/perf/learning-continuity/summarise.mjs" \
    --out "$OUT" --runs "$RUNS" --expected "$OUT/expected.txt" \
    | tee "$OUT/summary.json"

echo "evidence: $OUT/summary.json" >&2
