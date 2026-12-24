#!/usr/bin/env bash
# Baseline the workbench state-switching and restore behaviour (#1245).
#
# One run per learner round trip on a real Chromium against an isolated uvicorn
# with no provider configured and a synthetic fixture this script uploads:
#
#   thread A: 原文对照 paragraph + scroll, 坑点笔记 draft and selection, 练习 view
#   leave A → thread B draft → return to A: what came back, what did not
#   cycle 0 also: one held background read (entry-extras) and an external note
#                 revision change made while the learner is on thread B
#
# The run deliberately records what did NOT restore as baseline data; it exits
# non-zero only when the driver breaks a measured rule (page error, unexpected
# app write, model call, off-origin request). No provider is configured, no
# provider credential is read, and no model-calling control is pressed.
#
#   bash scripts/perf/learning-continuity/switch-bench.sh --runs 2 --out .logs/lc-1245/switch-1
#
# Optional: --dist <dir> (reuse a production build), --cycles <n> (default 2),
# --timeout-ms <n>.
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd -P)"
BACKEND_PORT=3187
UI_PORT=4173
RUNS=2
CYCLES=2
TIMEOUT_MS=30000
OUT=""
DIST=""

usage() {
  echo "USAGE: $0 [--runs <n>] [--cycles <n>] [--out <dir>] [--dist <dir>] [--timeout-ms <n>]" >&2
  exit 2
}

while [ $# -gt 0 ]; do
  case "$1" in
    --runs) RUNS="${2:-}"; shift 2 ;;
    --cycles) CYCLES="${2:-}"; shift 2 ;;
    --out) OUT="${2:-}"; shift 2 ;;
    --dist) DIST="${2:-}"; shift 2 ;;
    --timeout-ms) TIMEOUT_MS="${2:-}"; shift 2 ;;
    -h|--help) usage ;;
    *) echo "UNKNOWN: $1" >&2; usage ;;
  esac
done
case "$RUNS" in ''|*[!0-9]*) echo "BLOCKED: --runs must be a whole number" >&2; exit 2 ;; esac
[ "$RUNS" -ge 1 ] || { echo "BLOCKED: --runs must be >= 1" >&2; exit 2; }
case "$CYCLES" in ''|*[!0-9]*) echo "BLOCKED: --cycles must be a whole number" >&2; exit 2 ;; esac
[ "$CYCLES" -ge 1 ] || { echo "BLOCKED: --cycles must be >= 1" >&2; exit 2; }
case "$TIMEOUT_MS" in ''|*[!0-9]*) echo "BLOCKED: --timeout-ms must be a whole number" >&2; exit 2 ;; esac

# The pair 4173/3187 is the acceptance pair: only 4173 is in the backend CORS
# allowlist, so the run shares the repository-wide lock instead of moving ports.
if [ "${ZF_LEARNING_CONTINUITY_HELD:-}" != "1" ]; then
  exec env ZF_LEARNING_CONTINUITY_HELD=1 ZF_ACCEPT_PORTS="$UI_PORT $BACKEND_PORT" \
    bash "$ROOT/scripts/with-accept-port.sh" env ZF_LEARNING_CONTINUITY_HELD=1 \
    bash "${BASH_SOURCE[0]}" --runs "$RUNS" --cycles "$CYCLES" --timeout-ms "$TIMEOUT_MS" \
      ${OUT:+--out "$OUT"} ${DIST:+--dist "$DIST"}
fi

if [ -z "$OUT" ]; then
  OUT="$ROOT/.logs/perf/learning-continuity-switch/$(date -u +%Y%m%dT%H%M%SZ)"
fi
mkdir -p "$OUT"
OUT="$(cd -- "$OUT" && pwd -P)"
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
  echo "cycles=$CYCLES"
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

# --- Serve the build on the acceptance origin -------------------------------
setsid "$ROOT/scripts/frontend-node.sh" node \
  "$ROOT/scripts/perf/study-thread-bootstrap/serve.mjs" \
  --dist "$DIST" --port "$UI_PORT" --api-port "$BACKEND_PORT" >>"$OUT/serve.log" 2>&1 &
SERVE_PID="$!"
PIDS+=("$SERVE_PID")
wait_for_url "$UI_URL/" "$SERVE_PID" "static server"

# --- Fixture documents ------------------------------------------------------
# Two chapters, each long enough to scroll the 原文对照 panel, synthetic and
# uploaded through the public API on every run so runs never share a draft.
write_fixture() {
  local target="$1" tag="$2"
  cat >"$target" <<MD
# 二分查找的边界判断

第一段（$tag）：取当前区间的中点，把目标值与中点比较，按结果舍弃一半区间，直到区间为空。

第二段（$tag）：循环条件决定区间是否收敛，左闭右开与左闭右闭的写法不能混用。

第三段（$tag）：中点计算写成加法再除以二时，大整数相加可能先溢出，换成减法形式更稳妥。

第四段（$tag）：每轮都要保证候选区间严格变小，否则空区间条件无法在有限步内终止。

第五段（$tag）：边界通常落在区间的开闭关系上，先写清不变量再动循环条件更可靠。

第六段（$tag）：返回位置时要区分「找到」与「没找到」，不能用数组中的第一个元素充当兜底。

第七段（$tag）：重复元素存在时，只要一个命中位置仍要核对循环是否提前停在中点。

第八段（$tag）：把区间长度写成右减左，可以快速核对每轮的收敛速度是否达到一半。

# 循环区间的收敛条件

第一段（$tag）：每次比较把候选区间减半，所以比较次数随数据量对数增长，前提是数据已经有序。

第二段（$tag）：循环不变量的表述决定了边界移动的方向，也决定了退出时停在哪个位置。

第三段（$tag）：左闭右开写法让右端成为开界，因此更新右端时直接赋值为中点而不是中点减一。

第四段（$tag）：左闭右闭写法把两端都算进区间，更新右端需要越过已经被比较过的中点。

第五段（$tag）：若循环条件写成严格小于，退出时区间恰好为空，两个端点的相等情形被跳过。

第六段（$tag）：把两种写法混用会让区间长度停在负数，循环无法满足终止条件而继续运行。

第七段（$tag）：先推导出区间长度的变化，再代入循环条件，就能确认不变量是否每轮都成立。

第八段（$tag）：记下退出瞬间左右端点的关系，是检查边界是否收敛的最直接办法。
MD
}

for index in $(seq 1 "$RUNS"); do
  run_out="$OUT/run-$index"
  run_scratch="$SCRATCH/run-$index"
  mkdir -p "$run_out" "$run_scratch"
  fixture_md="$run_scratch/fixture.md"
  write_fixture "$fixture_md" "run-$index"

  document_id="$(curl -fsS -X POST "$BASE_URL/api/documents/upload" \
    -F "file=@$fixture_md;filename=fixture.md;type=text/markdown" | jq -r '.documentId')"
  [ -n "$document_id" ] && [ "$document_id" != "null" ] || blocked "run $index: upload did not return a documentId"
  curl -fsS -X POST "$BASE_URL/api/documents/$document_id/generate-learning-units" \
    -H 'content-type: application/json' -d '{}' >"$run_out/units.json" \
    || blocked "run $index: organizing learning units failed"
  curl -fsS "$BASE_URL/api/documents/$document_id/learning-units" >"$run_out/unit-list.json" \
    || blocked "run $index: learning-unit read failed"
  unit_count="$(jq '.units | length' "$run_out/unit-list.json")"
  [ "$unit_count" -ge 2 ] || blocked "run $index: fixture produced $unit_count learning unit(s), need 2"
  unit_a="$(jq -r '.units[0].id' "$run_out/unit-list.json")"
  unit_b="$(jq -r '.units[1].id' "$run_out/unit-list.json")"
  title_a="$(jq -r '.units[0].title' "$run_out/unit-list.json")"
  title_b="$(jq -r '.units[1].title' "$run_out/unit-list.json")"

  curl -fsS "$BASE_URL/api/documents/$document_id/learning-units/$unit_a/reading" \
    -o "$run_out/reading-a.json" || blocked "run $index: unit A reading did not answer"
  block_count_a="$(jq '.blocks | length' "$run_out/reading-a.json")"
  [ "$block_count_a" -ge 5 ] || blocked "run $index: unit A reading has $block_count_a block(s), need at least 5 to scroll"

  thread_a="$(curl -fsS -X POST "$BASE_URL/api/study-threads/open-unit" \
    -H 'content-type: application/json' \
    -d "$(jq -nc --arg key "lc05-$index-a" --arg title "$title_a" \
          --arg doc "$document_id" --arg unit "$unit_a" \
          '{idempotencyKey:$key, title:$title, problemStatement:$title,
            sourceRef:{documentId:$doc, learningUnitId:$unit}}')" | jq -r '.bundle.thread.id')"
  [ -n "$thread_a" ] && [ "$thread_a" != "null" ] || blocked "run $index: thread A open-unit did not return an id"
  thread_b="$(curl -fsS -X POST "$BASE_URL/api/study-threads/open-unit" \
    -H 'content-type: application/json' \
    -d "$(jq -nc --arg key "lc05-$index-b" --arg title "$title_b" \
          --arg doc "$document_id" --arg unit "$unit_b" \
          '{idempotencyKey:$key, title:$title, problemStatement:$title,
            sourceRef:{documentId:$doc, learningUnitId:$unit}}')" | jq -r '.bundle.thread.id')"
  [ -n "$thread_b" ] && [ "$thread_b" != "null" ] || blocked "run $index: thread B open-unit did not return an id"

  curl -fsS "$BASE_URL/api/study-threads/$thread_a" -o "$run_out/thread-a.json"
  curl -fsS "$BASE_URL/api/study-threads/$thread_b" -o "$run_out/thread-b.json"
  note_a="$(jq -r '.thread.noteId // ""' "$run_out/thread-a.json")"
  note_b="$(jq -r '.thread.noteId // ""' "$run_out/thread-b.json")"
  [ -n "$note_a" ] && [ "$note_a" != "null" ] || blocked "run $index: thread A has no bound note"
  [ -n "$note_b" ] && [ "$note_b" != "null" ] || blocked "run $index: thread B has no bound note"

  jq -e --arg unit "$unit_a" --arg doc "$document_id" \
    '.thread.sourceRef.learningUnitId == $unit and .thread.sourceRef.documentId == $doc' \
    "$run_out/thread-a.json" >/dev/null \
    || blocked "run $index: thread A is not bound to the first fixture unit"
  jq -e --arg unit "$unit_b" --arg doc "$document_id" \
    '.thread.sourceRef.learningUnitId == $unit and .thread.sourceRef.documentId == $doc' \
    "$run_out/thread-b.json" >/dev/null \
    || blocked "run $index: thread B is not bound to the second fixture unit"

  jq -nc \
    --arg doc "$document_id" --arg unitA "$unit_a" --arg unitB "$unit_b" \
    --arg threadA "$thread_a" --arg threadB "$thread_b" \
    --arg noteA "$note_a" --arg noteB "$note_b" \
    '{documentId:$doc, unitA:$unitA, unitB:$unitB, threadA:$threadA, threadB:$threadB, noteA:$noteA, noteB:$noteB, unitBound:true}' \
    >"$run_out/identity.json"

  echo "run $index: threadA=$thread_a threadB=$thread_b noteA=$note_a unitA=$unit_a unitB=$unit_b blocks=$block_count_a"

  env ZHIFAN_PLAYWRIGHT_ENTRY="$ROOT/frontend/node_modules/playwright/index.js" \
    HEAD_SHA="$HEAD_SHA" HEAD_TREE="$HEAD_TREE" \
    "$ROOT/scripts/frontend-node.sh" node \
      "$ROOT/scripts/perf/learning-continuity/switch-journey.mjs" \
      --url "$UI_URL" --thread-a "$thread_a" --thread-b "$thread_b" \
      --note-a "$note_a" --out "$run_out" --label "switch-$index" \
      --cycles "$CYCLES" --timeout-ms "$TIMEOUT_MS" \
      >"$run_out/stdout.json" 2>"$run_out/stderr.log" \
    || blocked "run $index failed: $(cat "$run_out/stderr.log" | tail -5) $(head -c 800 "$run_out/stdout.json")"
done

# --- Server-side facts: no model call and no answer submission --------------
DB_PATH="$SCRATCH/data/index/zhifan.sqlite3"
python3 - "$DB_PATH" "$OUT/db-check.json" <<'PY'
import json
import sqlite3
import sys
from pathlib import Path

db_path = sys.argv[1]
out_path = Path(sys.argv[2])
con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
tables = {row[0] for row in con.execute("select name from sqlite_master where type='table'")}

def count(name):
    if name not in tables:
        return None
    return con.execute(f"select count(*) from {name}").fetchone()[0]

data = {
    "database": db_path,
    "readOnly": True,
    "providerCalls": count("provider_calls"),
    "answerAttempts": count("answer_attempts"),
    "agentRuns": count("agent_runs"),
    "notes": count("notes"),
    "noteRevisions": count("note_revisions"),
}
out_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(json.dumps(data, ensure_ascii=False))
if data["providerCalls"] != 0 or data["answerAttempts"] != 0:
    sys.exit(1)
PY

# --- Summary ----------------------------------------------------------------
env HEAD_SHA="$HEAD_SHA" HEAD_TREE="$HEAD_TREE" \
  "$ROOT/scripts/frontend-node.sh" node \
    "$ROOT/scripts/perf/learning-continuity/restore-summarise.mjs" \
    --out "$OUT" --runs "$RUNS" \
    | tee "$OUT/summary.stdout.json"

echo "evidence: $OUT/summary.json" >&2
