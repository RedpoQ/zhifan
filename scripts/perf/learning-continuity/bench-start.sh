#!/usr/bin/env bash
# Measure what a learner actually waits for when starting learning, reopening a
# thread, resuming previous work and going straight to the source / note (#1242).
#
# One real journey per sample, on a real Chromium against an isolated backend
# and synthetic fixtures. The initial data of each scenario is set up before the
# measured run and recorded in `setup.json`:
#
#   first-create      a fresh document/unit with NO thread; the run must create
#                     it (201 applied) and the unit must own exactly one thread
#                     afterwards
#   reopen            a unit whose thread already exists; the run must reuse it
#                     (200 reused) and create no second thread
#   resume            a thread with a saved note body from an earlier session;
#                     the run opens it from /threads and the note must come back
#                     in the editor (a warm sample also restores the last view)
#   source-reading    a thread opened directly (--entry direct) or through the
#                     资料页 开始学习 press (--entry click), then the learner's own
#                     原文对照 press until the fixture body is readable
#   note-edit         a thread whose note is empty; the learner presses
#                     3. 坑点笔记, types real keyboard input, the app autosaves,
#                     and the note is read back from the API
#
# Cold = first entry in a fresh browser context. Warm = second entry in the same
# context after a warmup visit. The two are summarised apart.
#
# Nothing here reads or writes `data/`, configures a provider, or calls a model:
# the backend runs with an empty provider set and an isolated data root, so this
# measures the no-model path only.
#
#   flock /home/redpoq/code/zhifan-learning/.git/lc-verify.lock \
#     bash .logs/taskpack/isolated.sh bash scripts/perf/learning-continuity/bench-start.sh --out .logs/lc-1242/run-1
#
# Optional: --runs <n> (default 1), --dist <dir> (reuse a production build),
# --timeout-ms <n>, --press-delay-ms <n>, --scenarios a,b, --temperatures cold,warm.
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd -P)"
BACKEND_PORT=3187
UI_PORT=4173
RUNS=1
TIMEOUT_MS=20000
PRESS_DELAY_MS=300
SCENARIOS="first-create,reopen,resume,source-reading,note-edit"
TEMPERATURES="cold,warm"
OUT=""
DIST=""

usage() {
  echo "USAGE: $0 [--runs <n>] [--out <dir>] [--dist <dir>] [--timeout-ms <n>] [--press-delay-ms <n>] [--scenarios <list>] [--temperatures <list>]" >&2
  exit 2
}

while [ $# -gt 0 ]; do
  case "$1" in
    --runs) RUNS="${2:-}"; shift 2 ;;
    --out) OUT="${2:-}"; shift 2 ;;
    --dist) DIST="${2:-}"; shift 2 ;;
    --timeout-ms) TIMEOUT_MS="${2:-}"; shift 2 ;;
    --press-delay-ms) PRESS_DELAY_MS="${2:-}"; shift 2 ;;
    --scenarios) SCENARIOS="${2:-}"; shift 2 ;;
    --temperatures) TEMPERATURES="${2:-}"; shift 2 ;;
    -h|--help) usage ;;
    *) echo "UNKNOWN: $1" >&2; usage ;;
  esac
done
case "$RUNS" in ''|*[!0-9]*) echo "BLOCKED: --runs must be a whole number" >&2; exit 2 ;; esac
[ "$RUNS" -ge 1 ] || { echo "BLOCKED: --runs must be >= 1" >&2; exit 2; }
case "$TIMEOUT_MS" in ''|*[!0-9]*) echo "BLOCKED: --timeout-ms must be a whole number" >&2; exit 2 ;; esac
case "$PRESS_DELAY_MS" in ''|*[!0-9]*) echo "BLOCKED: --press-delay-ms must be a whole number" >&2; exit 2 ;; esac

# The pair 4173/3187 is the acceptance pair: only 4173 is in the backend CORS
# allowlist, so the run shares the repository-wide lock instead of moving ports.
if [ "${ZF_LEARNING_CONTINUITY_HELD:-}" != "1" ]; then
  exec env ZF_LEARNING_CONTINUITY_HELD=1 ZF_ACCEPT_PORTS="$UI_PORT $BACKEND_PORT" \
    bash "$ROOT/scripts/with-accept-port.sh" env ZF_LEARNING_CONTINUITY_HELD=1 \
    bash "${BASH_SOURCE[0]}" --runs "$RUNS" --timeout-ms "$TIMEOUT_MS" \
      --press-delay-ms "$PRESS_DELAY_MS" --scenarios "$SCENARIOS" --temperatures "$TEMPERATURES" \
      ${OUT:+--out "$OUT"} ${DIST:+--dist "$DIST"}
fi

if [ -z "$OUT" ]; then
  OUT="$ROOT/.logs/perf/learning-continuity-lc02/$(date -u +%Y%m%dT%H%M%SZ)"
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
  echo "scenarios=$SCENARIOS"
  echo "temperatures=$TEMPERATURES"
  echo "timeoutMs=$TIMEOUT_MS"
  echo "pressDelayMs=$PRESS_DELAY_MS"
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

# --- Fixture helpers through the public API ---------------------------------
# A heading-free synthetic document: every unit's first reading step is a real
# body paragraph, so 原文对照 can be judged on prose rather than on a section
# title. The fixture is synthetic; no user data is involved.
FIXTURE_SOURCE="$OUT/fixture.md"
cat >"$FIXTURE_SOURCE" <<'MD'
取当前区间的中点，把目标值与中点比较，按结果舍弃一半区间，直到区间为空。

循环条件决定区间是否收敛；左闭右开与左闭右闭的写法不能混用。

每次比较把候选区间减半，所以比较次数随数据量对数增长；前提是数据已经有序。
MD
awk 'NF && $0 !~ /^#/' "$FIXTURE_SOURCE" >"$OUT/expected.txt"
mapfile -t EXPECTED < "$OUT/expected.txt"
[ "${#EXPECTED[@]}" -ge 1 ] || blocked "fixture has no body paragraph to expect"

# One document + unit + reading through the public API. Echoes the three ids
# bench needs as a single line: documentId unitId contentRevisionId.
create_unit_fixture() {
  local name="$1"
  local work="$SCRATCH/$name"
  mkdir -p "$work"
  cp "$FIXTURE_SOURCE" "$work/fixture.md"
  local document_id unit_id revision
  document_id="$(curl -fsS -X POST "$BASE_URL/api/documents/upload" \
    -F "file=@$work/fixture.md;filename=fixture.md;type=text/markdown" | jq -r '.documentId')"
  [ -n "$document_id" ] && [ "$document_id" != "null" ] || blocked "$name: upload did not return a documentId"
  curl -fsS -X POST "$BASE_URL/api/documents/$document_id/generate-learning-units" \
    -H 'content-type: application/json' -d '{}' >"$work/units.json" \
    || blocked "$name: organizing learning units failed"
  unit_id="$(curl -fsS "$BASE_URL/api/documents/$document_id/learning-units" | jq -r '.units[0].id')"
  [ -n "$unit_id" ] && [ "$unit_id" != "null" ] || blocked "$name: unit list is empty"
  curl -fsS "$BASE_URL/api/documents/$document_id/learning-units/$unit_id/reading" \
    -o "$work/reading.json" || blocked "$name: unit reading did not answer"
  revision="$(jq -r '.contentRevisionId // ""' "$work/reading.json")"
  [ -n "$revision" ] || blocked "$name: reading has no contentRevisionId"
  # The seed must contain the fixture sentences as blocks or the run would wait
  # for text the fixture never produced.
  while IFS= read -r paragraph; do
    jq -e --arg p "$paragraph" \
      '[.blocks[].text | gsub("[[:space:]]+"; " ")] | map(select(. == $p)) | length > 0' \
      "$work/reading.json" >/dev/null \
      || blocked "$name: the seeded unit reading does not contain the fixture sentence: $paragraph"
  done <"$OUT/expected.txt"
  printf '%s %s %s\n' "$document_id" "$unit_id" "$revision"
}

# The unit's existing thread, created through the same public command the page
# uses. Echoes its id; the status must be an actual creation.
create_unit_thread() {
  local document_id="$1" unit_id="$2" key="$3"
  local title response status thread_id
  title="$(curl -fsS "$BASE_URL/api/documents/$document_id/learning-units" | jq -r '.units[] | select(.id == "'"$unit_id"'") | .title')"
  [ -n "$title" ] && [ "$title" != "null" ] || title="Unit $unit_id"
  response="$(curl -fsS -X POST "$BASE_URL/api/study-threads/open-unit" \
    -H 'content-type: application/json' \
    -d "$(jq -nc --arg key "$key" --arg title "$title" --arg doc "$document_id" --arg unit "$unit_id" \
          '{idempotencyKey:$key, title:$title, problemStatement:$title,
            sourceRef:{documentId:$doc, learningUnitId:$unit}}')")" \
    || blocked "setup open-unit failed for $unit_id"
  status="$(printf '%s' "$response" | jq -r '.status')"
  thread_id="$(printf '%s' "$response" | jq -r '.bundle.thread.id')"
  [ "$status" = "applied" ] || blocked "setup expected an applied open-unit, got $status"
  [ -n "$thread_id" ] && [ "$thread_id" != "null" ] || blocked "setup open-unit returned no thread id"
  printf '%s\n' "$thread_id"
}

# Seed the persisted note body an earlier session left behind, so resume has a
# real saved state to restore. Echoes the noteId.
seed_saved_note() {
  local thread_id="$1" marker="$2" key="$3"
  local thread_json note_id revision body response
  thread_json="$(curl -fsS "$BASE_URL/api/study-threads/$thread_id")"
  note_id="$(printf '%s' "$thread_json" | jq -r '.thread.noteId // ""')"
  [ -n "$note_id" ] || blocked "setup: thread $thread_id has no noteId"
  revision="$(printf '%s' "$thread_json" | jq -r '.artifactNoteState.note.revision // "null"')"
  [ "$revision" != "null" ] || blocked "setup: thread $thread_id has no note revision"
  body="$(printf '%s\n' "$marker" '恢复上次学习的已保存笔记')"
  response="$(curl -fsS -X PUT "$BASE_URL/api/notes/$note_id" \
    -H 'content-type: application/json' \
    -d "$(jq -nc --arg key "$key" --arg body "$body" --argjson rev "$revision" \
          '{expectedRevision:$rev, idempotencyKey:$key, bodyMarkdown:$body}')")" \
    || blocked "setup: seeding the saved note failed"
  printf '%s' "$response" | jq -e --arg needle "$marker" \
    '.note.bodyMarkdown | contains($needle)' >/dev/null \
    || blocked "setup: seeded note read-back does not contain the resume marker"
  printf '%s\n' "$note_id"
}

# --- Serve the build on the acceptance origin -------------------------------
setsid "$ROOT/scripts/frontend-node.sh" node \
  "$ROOT/scripts/perf/study-thread-bootstrap/serve.mjs" \
  --dist "$DIST" --port "$UI_PORT" --api-port "$BACKEND_PORT" >>"$OUT/serve.log" 2>&1 &
SERVE_PID="$!"
PIDS+=("$SERVE_PID")
wait_for_url "$UI_URL/" "$SERVE_PID" "static server"

# --- Scenario fixtures ------------------------------------------------------
has_scenario() {
  case ",$SCENARIOS," in *",$1,"*) return 0 ;; esac
  return 1
}
RESUME_MARKER="lc02-resume-$(date -u +%s)-$$"
SETUP_JSON="$OUT/setup.json"
echo '{"firstCreate":{}}' >"$SETUP_JSON"

setup_thread_scenario() {
  local scenario="$1"
  local ids document_id unit_id revision thread_id note_id=""
  ids="$(create_unit_fixture "setup-$scenario")"
  read -r document_id unit_id revision <<<"$ids"
  thread_id="$(create_unit_thread "$document_id" "$unit_id" "bench-setup-$scenario-$unit_id")"
  if [ "$scenario" = "resume" ]; then
    note_id="$(seed_saved_note "$thread_id" "$RESUME_MARKER" "bench-seed-resume-$thread_id")"
  fi
  jq --arg scenario "$scenario" --arg doc "$document_id" --arg unit "$unit_id" \
    --arg rev "$revision" --arg thread "$thread_id" --arg note "$note_id" \
    '.[$scenario] = {documentId:$doc, unitId:$unit, contentRevisionId:$rev, threadId:$thread,
      noteId:($note | if . == "" then null else . end)}' \
    "$SETUP_JSON" >"$SETUP_JSON.tmp" && mv "$SETUP_JSON.tmp" "$SETUP_JSON"
}

if has_scenario reopen; then setup_thread_scenario reopen; fi
if has_scenario resume; then setup_thread_scenario resume; fi
if has_scenario source-reading; then setup_thread_scenario source-reading; fi
if has_scenario note-edit; then setup_thread_scenario note-edit; fi

echo "setup: $(jq -c . "$SETUP_JSON")"

# --- Measured runs ----------------------------------------------------------
PLAN_ENTRIES="$OUT/.plan-entries.jsonl"
: >"$PLAN_ENTRIES"

run_journey() {
  local scenario="$1" temperature="$2" run="$3" entry="${4:-}"
  local label_scenario="$scenario"
  [ -n "$entry" ] && label_scenario="$scenario-$entry"
  local out="$OUT/scenarios/$label_scenario/$temperature/run-$run"
  mkdir -p "$out"
  local -a args=(
    --url "$UI_URL" --out "$out"
    --label "lc02-$label_scenario-$temperature-$run"
    --scenario "$scenario" --temperature "$temperature"
    --expected "$(printf '%s\n' "${EXPECTED[@]}")"
    --timeout-ms "$TIMEOUT_MS" --press-delay-ms "$PRESS_DELAY_MS"
  )
  [ -n "$entry" ] && args+=(--entry "$entry")
  case "$scenario" in
    first-create)
      # A fresh document/unit for every first-create sample: the target thread
      # must not exist before the measured press.
      local ids document_id unit_id revision
      ids="$(create_unit_fixture "first-create-$temperature-$run")"
      read -r document_id unit_id revision <<<"$ids"
      args+=(--document-id "$document_id" --unit-id "$unit_id" --expected-revision "$revision" --entry click)
      jq --arg key "first-create/$temperature/$run" --arg doc "$document_id" --arg unit "$unit_id" \
        --arg rev "$revision" \
        '.firstCreate[$key] = {documentId:$doc, unitId:$unit, contentRevisionId:$rev}' \
        "$SETUP_JSON" >"$SETUP_JSON.tmp" && mv "$SETUP_JSON.tmp" "$SETUP_JSON"
      ;;
    reopen)
      read -r document_id unit_id revision thread_id < <(
        jq -r '.reopen | "\(.documentId) \(.unitId) \(.contentRevisionId) \(.threadId)"' "$SETUP_JSON"
      )
      args+=(--document-id "$document_id" --unit-id "$unit_id" --thread-id "$thread_id"
        --expected-revision "$revision" --entry click)
      ;;
    resume)
      read -r document_id unit_id revision thread_id < <(
        jq -r '.resume | "\(.documentId) \(.unitId) \(.contentRevisionId) \(.threadId)"' "$SETUP_JSON"
      )
      args+=(--document-id "$document_id" --unit-id "$unit_id" --thread-id "$thread_id"
        --expected-revision "$revision" --marker "$RESUME_MARKER" --entry list)
      ;;
    source-reading)
      read -r document_id unit_id revision thread_id < <(
        jq -r '.["source-reading"] | "\(.documentId) \(.unitId) \(.contentRevisionId) \(.threadId)"' "$SETUP_JSON"
      )
      args+=(--document-id "$document_id" --unit-id "$unit_id" --thread-id "$thread_id"
        --expected-revision "$revision")
      ;;
    note-edit)
      read -r document_id unit_id revision thread_id < <(
        jq -r '.["note-edit"] | "\(.documentId) \(.unitId) \(.contentRevisionId) \(.threadId)"' "$SETUP_JSON"
      )
      local note_marker="lc02-note-$temperature-$run-$$-$RANDOM"
      args+=(--document-id "$document_id" --unit-id "$unit_id" --thread-id "$thread_id"
        --expected-revision "$revision" --marker "$note_marker" --entry direct)
      ;;
  esac

  local exit_code=0
  env ZHIFAN_PLAYWRIGHT_ENTRY="$ROOT/frontend/node_modules/playwright/index.js" \
    HEAD_SHA="$HEAD_SHA" HEAD_TREE="$HEAD_TREE" \
    "$ROOT/scripts/frontend-node.sh" node \
      "$ROOT/scripts/perf/learning-continuity/start-learning.mjs" \
      "${args[@]}" \
      >"$out/stdout.json" 2>"$out/stderr.log" || exit_code=$?
  echo "$exit_code" >"$out/exit.txt"
  printf '{"scenario":"%s","temperature":"%s","run":%d,"path":"scenarios/%s/%s/run-%d/report.json","exitCode":%d}\n' \
    "$label_scenario" "$temperature" "$run" "$label_scenario" "$temperature" "$run" "$exit_code" >>"$PLAN_ENTRIES"
  echo "run $label_scenario/$temperature/$run exit=$exit_code $(tail -1 "$out/stdout.json" 2>/dev/null | head -c 400)"
}

for scenario in $(printf '%s' "$SCENARIOS" | tr ',' ' '); do
  for temperature in $(printf '%s' "$TEMPERATURES" | tr ',' ' '); do
    for run in $(seq 1 "$RUNS"); do
      if [ "$scenario" = "source-reading" ]; then
        # Both entries are measured for the source-reading journey so the direct
        # and the full click numbers stay side by side.
        run_journey "$scenario" "$temperature" "$run" direct
        run_journey "$scenario" "$temperature" "$run" click
      else
        run_journey "$scenario" "$temperature" "$run"
      fi
    done
  done
done

# --- Plan + summary ---------------------------------------------------------
jq -s --arg head "$HEAD_SHA" --arg tree "$HEAD_TREE" \
  --slurpfile setup "$SETUP_JSON" \
  --argjson runs "$RUNS" --arg scenarios "$SCENARIOS" --arg temperatures "$TEMPERATURES" \
  --arg timeoutMs "$TIMEOUT_MS" --arg pressDelayMs "$PRESS_DELAY_MS" \
  '{head:$head, head_tree:$tree, runs:$runs, scenarios:$scenarios, temperatures:$temperatures,
    timeoutMs:($timeoutMs | tonumber), pressDelayMs:($pressDelayMs | tonumber),
    setup:($setup[0] // {}), entries:.}' \
  "$PLAN_ENTRIES" >"$OUT/plan.json"

summary_exit=0
env HEAD_SHA="$HEAD_SHA" HEAD_TREE="$HEAD_TREE" \
  "$ROOT/scripts/frontend-node.sh" node \
    "$ROOT/scripts/perf/learning-continuity/summarise-start.mjs" \
    --out "$OUT" | tee "$OUT/summary.stdout" || summary_exit=$?

echo "evidence: $OUT/summary.json" >&2
exit "$summary_exit"
