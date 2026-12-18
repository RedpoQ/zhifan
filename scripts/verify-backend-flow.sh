#!/usr/bin/env bash
# Drive the real backend through its public HTTP API and keep the evidence.
#
# Launch  -> uvicorn on an isolated port and data directory
# Doctor  -> /health answers and reports ok
# Drive   -> upload a document, list its learning units, read the first unit
#            VERIFY_BROWSER=1 adds the real UI import -> thread -> draft -> reload path,
#            then restarts this backend on the same isolated data root and reopens
#            the thread in a new browser session (restart recovery). Each phase gets
#            its own dedicated browser profile; the run only counts as isolated
#            evidence when those two profiles really differ (#529).
# Evidence-> response bodies, row counts, browser artifacts, disk state, and
#            evidence-path.txt (backend PIDs, data root, per-phase profile ids)
# Cleanup -> stop only the processes this script started; evidence stays under .logs/
#
# ZHIFAN_IPC_DATA_DIR and HOME point beneath this run's evidence directory.
# The real data/ directory is only fingerprinted, never opened by the app.
# The no-key path only; no provider is configured or called.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [ "${1:-}" = "--doctor" ]; then
  [ $# -eq 2 ] || { echo "USAGE: $0 --doctor <evidence-directory>" >&2; exit 2; }
  DOCTOR_DIR="$2"
  [ -f "$DOCTOR_DIR/run.txt" ] || { echo "BLOCKED: missing $DOCTOR_DIR/run.txt" >&2; exit 1; }
  PORT=""; UI_PORT=""; VERSION=""; SERVER_PID=""; UI_PID=""; BROWSER_MODE="0"
  while IFS='=' read -r key value; do
    case "$key" in
      port) PORT="$value" ;;
      ui_port) UI_PORT="$value" ;;
      version) VERSION="$value" ;;
      'server pid') SERVER_PID="$value" ;;
      'ui pid') UI_PID="$value" ;;
      browser_mode) BROWSER_MODE="$value" ;;
    esac
  done <"$DOCTOR_DIR/run.txt"
  [ -n "$PORT" ] && [ -n "$VERSION" ] && [ -n "$SERVER_PID" ] || { echo "BLOCKED: incomplete run identity" >&2; exit 1; }
  kill -0 "$SERVER_PID" 2>/dev/null || { echo "BLOCKED: backend PID $SERVER_PID is not running" >&2; exit 1; }
  ss -ltnp | rg -q "127\.0\.0\.1:$PORT .*pid=$SERVER_PID," || { echo "BLOCKED: backend PID does not own port $PORT" >&2; exit 1; }
  curl -fsS "http://127.0.0.1:$PORT/health" | jq -e --arg version "$VERSION" '.status == "ok" and .service == "zhifan-backend" and .version == $version' >/dev/null || { echo "BLOCKED: health/version mismatch" >&2; exit 1; }
  if [ "$BROWSER_MODE" = "1" ]; then
    [ -n "$UI_PORT" ] && [ -n "$UI_PID" ] || { echo "BLOCKED: incomplete UI identity" >&2; exit 1; }
    kill -0 "$UI_PID" 2>/dev/null || { echo "BLOCKED: UI PID $UI_PID is not running" >&2; exit 1; }
    ss -ltnp | rg -q "127\.0\.0\.1:$UI_PORT .*pid=$UI_PID," || { echo "BLOCKED: UI PID does not own port $UI_PORT" >&2; exit 1; }
    curl -fsS "http://127.0.0.1:$UI_PORT/" >/dev/null || { echo "BLOCKED: UI is not serving" >&2; exit 1; }
  fi
  echo "PASS: doctor backend=$SERVER_PID port=$PORT version=$VERSION browser_mode=$BROWSER_MODE"
  exit 0
fi

PYTHON="${VERIFY_PYTHON:-$ROOT/backend/.venv/bin/python}"
PORT="${VERIFY_PORT:-3187}"
UI_PORT="${VERIFY_UI_PORT:-4173}"
BROWSER_MODE="${VERIFY_BROWSER:-0}"
PROFILE_MODE="${VERIFY_PROFILE:-clean}"
DRIVER_MODE="${VERIFY_DRIVER:-auto}"
RUN_ID="$(date +%Y%m%d-%H%M%S)-$$"
EVIDENCE="$ROOT/.logs/verify-backend-flow/$RUN_ID"
SCRATCH="$EVIDENCE/repo"
BASE="http://127.0.0.1:$PORT"
UI_BASE="http://127.0.0.1:$UI_PORT"
SERVER_PID=""
UI_PID=""

fail() {
  echo "BLOCKED: $*" >&2
  exit 1
}

# --- 结果判定：INCOMPLETE 不是成功（#529）----------------------------------
# `browser-result*.json` 的 `result` 只有三种含义：
#   PASS        断言全过，且每一步的截图与 ARIA 快照都拿到了
#   INCOMPLETE  断言全过，但有证据缺口（截图/快照没拿到）——不是断言失败
#   FAIL        断言有一条没过
# 以前只要求 `PASS` 或 `INCOMPLETE`，于是「截图全失败、断言全过」的 run 也打印
# PASS 并 exit 0：证据没了却绿了。现在两步分开：先判断言有没有过（INCOMPLETE 在
# 这一步是合法值），再要求结果确实是 PASS。判据只写一份，主流程与
# `--check-result`（机检测试走它）都走这里，避免两份判据漂移。
browser_result_flags() {
  case "${1:-}" in
    primary) printf '%s' '.draftRestored == true and .explicitStart == true and .readingCreatesNoThread == true and .startIdempotent == true and .coachNowPlanRead == true and .coachNowStartReturnsThread == true' ;;
    restart) printf '%s' '.draftRestored == true and .threadListUnchanged == true and .startStillIdempotent == true and (.repeatAttemptId | type == "string" and length > 0) and .repeatAttemptId != .recall.attemptId' ;;
    *) return 2 ;;
  esac
}

# 打印一份结果的断言与证据缺口。PASS 返回 0，其余返回 1。
check_browser_result() {
  local phase="${1:-}" file="${2:-}" flags result log found gapfile
  flags="$(browser_result_flags "$phase")" || {
    printf 'USAGE: %s --check-result <primary|restart> <browser-result.json>\n' "$0" >&2
    return 2
  }
  [ -n "$file" ] || {
    printf 'USAGE: %s --check-result <primary|restart> <browser-result.json>\n' "$0" >&2
    return 2
  }
  [ -f "$file" ] || {
    printf 'BLOCKED: missing browser result: %s\n' "$file" >&2
    return 1
  }
  if ! jq -e . "$file" >/dev/null 2>&1; then
    printf 'BLOCKED: %s is not valid JSON\n' "$file" >&2
    return 1
  fi
  log="$(dirname "$file")/browser-result-check-$phase.txt"

  # 第一步：断言。INCOMPLETE 在这里是合法值，因为它说的是「证据不完整」，不是
  # 「断言失败」；两者在报告里必须分开，否则一次截图超时看起来像应用坏了。
  if ! jq -e --arg phase "$phase" '
    def valid_chapter:
      ([.unitId, .threadId, .noteId] | all(type == "string" and length > 0))
      and (.noteRevision | type == "number" and . > 0);
    .phase == $phase and (.result == "PASS" or .result == "INCOMPLETE")
    and (.assertions.passed | type == "number" and . > 0)
    and .assertions.failed == 0 and .assertions.skipped == 0
    and ([.recall.attemptId, .recall.snapshotId, .recall.rawAnswer] | all(type == "string" and length > 0))
    and valid_chapter and (.second | valid_chapter)
    and .unitId != .second.unitId and .threadId != .second.threadId and .noteId != .second.noteId
    and ('"$flags"')
  ' "$file" >/dev/null 2>&1; then
    {
      printf 'BLOCKED: browser assertions did not complete (%s): %s\n' "$phase" "$file"
      printf '  required: result in {PASS, INCOMPLETE} and %s\n' "$flags"
      jq -r '"  actual: result=\(.result // "<missing>") draftRestored=\(.draftRestored // "null") threadListUnchanged=\(.threadListUnchanged // "null") startStillIdempotent=\(.startStillIdempotent // "null") phase=\(.phase) chapters=\([., .second] | map({unitId,threadId,noteId,noteRevision}) | tojson) assertions=\((.assertions // {}) | tojson)"' "$file" 2>/dev/null ||
        printf '  actual: <unreadable>\n'
    } >"$log"
    cat "$log" >&2
    return 1
  fi

  # 第二步：PASS 之外都不算成功。断言可能一条没挂，但这一轮没有证据，所以既不
  # 打印 PASS 也不 exit 0，并且明确写出这是证据不完整、不是断言失败。
  result="$(jq -r '.result' "$file")"
  if [ "$result" != "PASS" ] || ! jq -e '.evidenceGaps == []' "$file" >/dev/null; then
    {
      printf 'BLOCKED: browser evidence is INCOMPLETE (%s), not an assertion failure: %s\n' "$phase" "$file"
      jq -r '"  assertions that ran: \((.assertions // {}) | tojson)"' "$file"
      jq -r '"  evidence gaps: \((.evidenceGaps // []) | length)"' "$file"
      jq -r '(.evidenceGaps // [])[] | "    - \(.artifact // "?") \(.stage // "?") \(.status // "?") \(.message // "")"' "$file"
      printf '  gap files:'
      found=0
      for gapfile in "$(dirname "$file")"/*.capture-failure.json; do
        [ -f "$gapfile" ] || continue
        found=1
        printf ' %s' "$(basename "$gapfile")"
      done
      [ "$found" = 1 ] || printf ' <none beside %s>' "$(basename "$file")"
      printf '\n'
      printf '  the assertions above passed; this run has no screenshot/ARIA evidence for the steps listed above.\n'
      printf '  not a pass; the full report is %s\n' "$log"
    } >"$log"
    cat "$log" >&2
    return 1
  fi

  printf 'PASS: browser result (%s) result=PASS assertions=%s\n' "$phase" "$(jq -c '.assertions // {}' "$file")"
  return 0
}

# 机检测试用这个入口跑同一份判据（`journey.test.mjs`），不复制表达式。
if [ "${1:-}" = "--check-result" ]; then
  [ $# -eq 3 ] || {
    printf 'USAGE: %s --check-result <primary|restart> <browser-result.json>\n' "$0" >&2
    exit 2
  }
  CHECK_STATUS=0
  check_browser_result "$2" "$3" || CHECK_STATUS=$?
  exit "$CHECK_STATUS"
fi

cleanup() {
  status=$?
  for pid in "$UI_PID" "$SERVER_PID"; do
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
      kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null || true
      wait "$pid" 2>/dev/null || true
    fi
  done
  # The scratch tree is kept on purpose: it holds the database and document
  # directory this run produced. Delete the run directory by hand when the
  # evidence is no longer needed.
  echo "evidence: $EVIDENCE"
  exit "$status"
}
trap cleanup EXIT INT TERM

[ -x "$PYTHON" ] || fail "backend/.venv/bin/python missing; see docs/TEST_GATE.md"
[ -f "$ROOT/VERSION.json" ] || fail "VERSION.json missing at the repository root"
case "${VERIFY_LINUX_DESKTOP:-0}" in
  0) ;;
  1)
    [ "$BROWSER_MODE" = 1 ] || fail "VERIFY_LINUX_DESKTOP=1 requires VERIFY_BROWSER=1"
    [ "$(uname -s)" = Linux ] && [ -n "${WAYLAND_DISPLAY:-}${DISPLAY:-}" ] ||
      fail "Linux desktop needs a graphical session"
    ;;
  *) fail "VERIFY_LINUX_DESKTOP must be 0 or 1" ;;
esac
case "$BROWSER_MODE" in 0|1) ;; *) fail "VERIFY_BROWSER must be 0 or 1" ;; esac
case "$PROFILE_MODE" in clean|real) ;; *) fail "VERIFY_PROFILE must be clean or real" ;; esac
case "$DRIVER_MODE" in auto|ego|playwright) ;; *) fail "VERIFY_DRIVER must be ego or playwright" ;; esac
case "$PORT" in
  8010|5173|3199|4173) fail "port $PORT is reserved for acceptance/UI runs; pick another" ;;
esac
PORTS=("$PORT")
if [ "$BROWSER_MODE" = "1" ]; then
  case "$UI_PORT" in
    8010|5173|3199) fail "port $UI_PORT is reserved for acceptance runs; pick another" ;;
  esac
  PORTS+=("$UI_PORT")
fi
for port in "${PORTS[@]}"; do
  if (exec 3<>"/dev/tcp/127.0.0.1/$port") 2>/dev/null; then
    fail "port $port is already in use"
  fi
done

mkdir -p "$EVIDENCE/home" "$SCRATCH" "$ROOT/.logs"
exec 9>"$ROOT/.logs/verify-backend-flow.lock"
flock -n 9 || fail "another verification run owns $ROOT/.logs/verify-backend-flow.lock"
fingerprint_user_data() {
  {
    find "$ROOT/data" -type d -printf 'd\t%P\n'
    find "$ROOT/data" -type l -printf 'l\t%P\t%l\n'
    find "$ROOT/data" -type f -print0 | sort -z | xargs -0 -r sha256sum
  } | sort
}
fingerprint_user_data >"$EVIDENCE/user-data.before.sha256"
EXPECTED_VERSION="$(jq -r '.displayVersion' "$ROOT/VERSION.json")"
EXPECTED_SHA="$(git -C "$ROOT" rev-parse HEAD)"
WORKTREE_DIFF_SHA="$(git -C "$ROOT" diff --binary | sha256sum | cut -d' ' -f1)"
UNTRACKED_SHA="$(git -C "$ROOT" ls-files --others --exclude-standard -z | sort -z | xargs -0 -r sha256sum | sha256sum | cut -d' ' -f1)"
{
  echo "run=$RUN_ID"
  echo "port=$PORT"
  echo "ui_port=$UI_PORT"
  echo "root=$ROOT"
  echo "scratch=$SCRATCH"
  echo "browser_mode=$BROWSER_MODE"
  echo "browser_profile=$PROFILE_MODE"
  echo "browser_driver=$DRIVER_MODE"
  echo "version=$EXPECTED_VERSION"
  echo "sha=$EXPECTED_SHA"
  echo "worktree_diff_sha256=$WORKTREE_DIFF_SHA"
  echo "untracked_files_sha256=$UNTRACKED_SHA"
} >"$EVIDENCE/run.txt"

# --- Launch ---------------------------------------------------------------
# 无 Key 是这个脚本唯一的预期运行模式（#684）。后端与浏览器驱动必须拿同一个值：
# 驱动只凭它判断「`MODEL_NOT_CONFIGURED` 的 503 是不是设计内的拒绝」，所以两处
# 都从这一个变量来，不各写一个字面量。
LLM_ENABLED=0
# One launch path for the first start and for the restart: the restart must reuse
# the same interpreter, isolated data root and environment, or it would prove a
# different backend than the one that wrote the data.
start_backend() {
  local log="$1"
  setsid env -u ZHIFAN_DESKTOP_MODE -u ZHIFAN_DSH_BIN -u ZHIFAN_MCP_CONFIG \
    -u DEEPSEEK_API_KEY -u DEEPSEEK_BASE_URL -u DEEPSEEK_MODEL \
    -u ZHIFAN_LLM_API_KEY -u ZHIFAN_LLM_BASE_URL -u ZHIFAN_LLM_MODEL -u OPENAI_API_KEY \
    HOME="$EVIDENCE/home" ZHIFAN_IPC_DATA_DIR="$SCRATCH/data" ZHIFAN_LLM_ENABLED="$LLM_ENABLED" \
    bash "$ROOT/scripts/backend-python.sh" -m uvicorn app.main:app \
      --host 127.0.0.1 --port "$PORT" --log-level info >"$log" 2>&1 &
  SERVER_PID=$!
  echo "server pid=$SERVER_PID" >>"$EVIDENCE/run.txt"
}

wait_for_backend() {
  local log="$1"
  local ready=0
  for _ in $(seq 1 60); do
    if curl -fsS --max-time 2 "$BASE/health" >/dev/null 2>&1; then
      ready=1
      break
    fi
    kill -0 "$SERVER_PID" 2>/dev/null || fail "server exited during launch; see $log"
    sleep 0.5
  done
  [ "$ready" = "1" ] || fail "server did not become healthy within 30s; see $log"
}

stop_backend() {
  local pid="$SERVER_PID"
  kill -0 "$pid" 2>/dev/null || return 0
  kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null || true
  wait "$pid" 2>/dev/null || true
  kill -0 "$pid" 2>/dev/null && fail "backend $pid did not stop after SIGTERM"
  return 0
}

restart_backend() {
  local previous="$SERVER_PID"
  stop_backend
  # Bind again only after the port is actually free, so a slow shutdown cannot
  # turn into "address already in use" that looks like a product failure.
  for _ in $(seq 1 100); do
    (exec 3<>"/dev/tcp/127.0.0.1/$PORT") 2>/dev/null || break
    sleep 0.1
  done
  start_backend "$EVIDENCE/server-after-restart.log"
  wait_for_backend "$EVIDENCE/server-after-restart.log"
  {
    echo "previous_server_pid=$previous"
    echo "server_pid=$SERVER_PID"
    echo "port=$PORT"
    echo "data=$SCRATCH/data"
    echo "home=$EVIDENCE/home"
  } >"$EVIDENCE/restart.txt"
}

start_backend "$EVIDENCE/server.log"
wait_for_backend "$EVIDENCE/server.log"

# --- Doctor ---------------------------------------------------------------
curl -fsS "$BASE/health" -o "$EVIDENCE/health.json"
jq -e --arg version "$EXPECTED_VERSION" '.status == "ok" and .service == "zhifan-backend" and .version == $version' "$EVIDENCE/health.json" >/dev/null ||
  fail "doctor: /health did not report the expected service/version"

# --- Contract-refusal criteria must prove themselves first (#684, #689) ---
# 判据只在这个阶段生效：驱动按 `lib/journey.mjs` 的五条把一条 503 记成「产品按
# 契约拒绝」或故障。放松任一条都不会让别的检查变红，所以这里先用 `node --test`
# 跑判据自己的机检测试，非零就不启动浏览器阶段。同一份测试还守着 #529 的
# 「INCOMPLETE 不是成功」与「失败保留缺口」两条。工具链走 `frontend-node.sh`，
# 不假设 PATH 里的 node 是 `.node-version` 那一版；测试路径必须传绝对路径，
# 那个包装脚本会先 cd 到 `frontend/`。
if [ "$BROWSER_MODE" = "1" ]; then
  [ -f "$ROOT/.claude/skills/verify/scripts/lib/journey.test.mjs" ] || fail "journey criteria tests missing"
  [ -f "$ROOT/.claude/skills/verify/scripts/lib/ego-window.test.mjs" ] || fail "ego window precondition tests missing"
  [ -f "$ROOT/.claude/skills/verify/scripts/lib/ego-locator.test.mjs" ] || fail "ego role locator tests missing"
  bash "$ROOT/scripts/frontend-node.sh" node --test \
    "$ROOT"/.claude/skills/verify/scripts/lib/*.test.mjs 2>&1 | tee "$EVIDENCE/journey-tests.log" ||
    fail "journey criteria rejected their own tests; see $EVIDENCE/journey-tests.log"
fi

# --- Optional UI launch ---------------------------------------------------
if [ "$BROWSER_MODE" = "1" ]; then
  [ -f "$ROOT/.claude/skills/verify/scripts/drive-browser.mjs" ] || fail "browser driver missing"
  setsid env "VITE_API_BASE_URL=$BASE" "VITE_DEV_BACKEND_URL=$BASE" bash "$ROOT/scripts/frontend-node.sh" \
    node node_modules/vite/bin/vite.js --host 127.0.0.1 --port "$UI_PORT" --strictPort \
    >"$EVIDENCE/ui.log" 2>&1 &
  UI_PID=$!
  echo "ui pid=$UI_PID" >>"$EVIDENCE/run.txt"
  ready=0
  for _ in $(seq 1 60); do
    if curl -fsS --max-time 2 "$UI_BASE/" >"$EVIDENCE/ui-index.html" 2>/dev/null; then
      ready=1
      break
    fi
    kill -0 "$UI_PID" 2>/dev/null || fail "UI exited during launch; see $EVIDENCE/ui.log"
    sleep 0.5
  done
  [ "$ready" = "1" ] || fail "UI did not become ready within 30s; see $EVIDENCE/ui.log"
fi

# The same read-only doctor is available during a run:
#   bash scripts/verify-backend-flow.sh --doctor <evidence-directory>
bash "$0" --doctor "$EVIDENCE" | tee "$EVIDENCE/doctor.txt"

# --- Drive ----------------------------------------------------------------
cat >"$EVIDENCE/sample.md" <<'MD'
# Active recall

Spacing and retrieval practice are the two levers this workspace exercises.

## Why it works

Retrieving an answer strengthens the path used to retrieve it next time.

# Spaced review

Review the same concept on different days. Allow time between attempts so that
you have to retrieve the idea again rather than repeat it from working memory.
MD

if [ "$BROWSER_MODE" = "1" ]; then
  # `primary` walks the material journey and records the identity the restart has
  # to find again; `restart` runs in a new browser process after the backend was
  # stopped and started on the same isolated data root.
  run_drive() {
    local phase="$1"
    local log="$2"
    (
      cd "$ROOT/frontend"
      exec env VERIFY_EVIDENCE="$EVIDENCE" VERIFY_UI_URL="$UI_BASE" VERIFY_API_URL="$BASE" \
        VERIFY_SAMPLE="$EVIDENCE/sample.md" VERIFY_VERSION="$EXPECTED_VERSION" \
        VERIFY_DRIVE_PHASE="$phase" ZHIFAN_LLM_ENABLED="$LLM_ENABLED" \
        bash "$ROOT/scripts/frontend-node.sh" node "$ROOT/.claude/skills/verify/scripts/drive-browser.mjs"
    ) >"$log" 2>&1 || {
      tail -80 "$log" >&2
      fail "browser drive ($phase) failed; see $log"
    }
  }

  run_drive primary "$EVIDENCE/browser.log"
  DOC_ID="$(jq -r '.documentId // empty' "$EVIDENCE/browser-result.json")"
  UNIT_ID="$(jq -r '.unitId // empty' "$EVIDENCE/browser-result.json")"
  # INCOMPLETE 不算成功：断言可能全过，但截图/快照有缺口，这一轮没有证据（#529）。
  check_browser_result primary "$EVIDENCE/browser-result.json" || exit 1

  # --- Restart: same data root, new backend process, new browser session ----
  restart_backend
  curl -fsS "$BASE/health" -o "$EVIDENCE/health-after-restart.json"
  jq -e --arg version "$EXPECTED_VERSION" \
    '.status == "ok" and .service == "zhifan-backend" and .version == $version' \
    "$EVIDENCE/health-after-restart.json" >/dev/null ||
    fail "the restarted backend does not report the expected service/version"
  bash "$0" --doctor "$EVIDENCE" | tee "$EVIDENCE/doctor-after-restart.txt"
  run_drive restart "$EVIDENCE/browser-restart.log"
  check_browser_result restart "$EVIDENCE/browser-result-restart.json" || exit 1
  jq -e -s '
    def identity: {documentId, unitId, threadId, noteId, noteRevision, second, recall};
    (.[0] | identity) == (.[1] | identity)
  ' "$EVIDENCE/browser-result.json" "$EVIDENCE/browser-result-restart.json" >/dev/null ||
    fail "a chapter, thread or draft changed across restart"

  if [ "${VERIFY_LINUX_DESKTOP:-0}" = 1 ]; then
    "$PYTHON" "$ROOT/desktop/scripts/verify-linux.py" "$EVIDENCE" "$UI_BASE"
  fi

  # --- Evidence path: the two phases must be provable independently (#529) ---
  # The restart only proves server-side recovery if the backend process really
  # changed, the data root did not, and the second browser session did not inherit
  # the first one's profile. A shared clean profile hides a backend that lost the
  # draft, because localStorage would restore it and look like a pass.
  PATH_PROOF="$EVIDENCE/evidence-path.txt"
  : >"$PATH_PROOF"
  note() { echo "$*" | tee -a "$PATH_PROOF"; }
  PID_BEFORE="$(sed -n 's/^previous_server_pid=//p' "$EVIDENCE/restart.txt")"
  PID_AFTER="$(sed -n 's/^server_pid=//p' "$EVIDENCE/restart.txt")"
  [ -n "$PID_BEFORE" ] && [ -n "$PID_AFTER" ] && [ "$PID_BEFORE" != "$PID_AFTER" ] ||
    fail "restart evidence does not show a replaced backend process: previous=${PID_BEFORE:-<missing>} current=${PID_AFTER:-<missing>}; see $EVIDENCE/restart.txt"
  [ "$(sed -n 's/^data=//p' "$EVIDENCE/restart.txt")" = "$SCRATCH/data" ] ||
    fail "the restarted backend did not reuse this run's isolated data root; see $EVIDENCE/restart.txt"
  [ "$(sed -n 's/^home=//p' "$EVIDENCE/restart.txt")" = "$EVIDENCE/home" ] ||
    fail "the restarted backend did not reuse this run's isolated HOME; see $EVIDENCE/restart.txt"
  note "backend_pid_before=$PID_BEFORE"
  note "backend_pid_after=$PID_AFTER"
  note "data_root=$SCRATCH/data"
  DRIVER_USED="$(jq -r '.driver // empty' "$EVIDENCE/browser-result-restart.json")"
  note "browser_driver=$DRIVER_USED"
  if [ "$PROFILE_MODE" = "real" ]; then
    note "browser_profile_mode=real"
    note "browser_profile_isolated=NO"
    echo "NOTE: real profile run — browser state is not isolated, so this run is dogfood evidence, not isolated acceptance evidence." >&2
  elif [ "$DRIVER_USED" != "ego" ]; then
    note "browser_profile_mode=$PROFILE_MODE"
    note "browser_profile_isolated=NO"
    echo "NOTE: driver is ${DRIVER_USED:-<unknown>}, so no per-phase profile evidence exists; this run cannot be counted as isolated ego evidence." >&2
  else
    PRIMARY_PROFILE="$EVIDENCE/ego-profile-primary.json"
    RESTART_PROFILE="$EVIDENCE/ego-profile-restart.json"
    [ -f "$PRIMARY_PROFILE" ] || fail "ego primary phase wrote no $PRIMARY_PROFILE"
    [ -f "$RESTART_PROFILE" ] || fail "ego restart phase wrote no $RESTART_PROFILE"
    for profile_file in "$PRIMARY_PROFILE" "$RESTART_PROFILE"; do
      jq -e '.mode == "clean" and ((.id // "") | length > 0) and ((.name // "") | length > 0)' "$profile_file" >/dev/null ||
        fail "profile evidence is not a named clean profile: $profile_file"
      jq -e '.cleanup.deleted == true' "$profile_file" >/dev/null ||
        fail "the dedicated profile this phase created was not released: $profile_file"
    done
    ID_PRIMARY="$(jq -r '.id' "$PRIMARY_PROFILE")"
    ID_RESTART="$(jq -r '.id' "$RESTART_PROFILE")"
    [ "$ID_PRIMARY" != "$ID_RESTART" ] ||
      fail "both phases ran in browser profile $ID_PRIMARY; the restart recovery would not prove server-side state"
    note "browser_profile_mode=clean"
    note "browser_profile_primary=$(jq -r '.name' "$PRIMARY_PROFILE") ($ID_PRIMARY)"
    note "browser_profile_restart=$(jq -r '.name' "$RESTART_PROFILE") ($ID_RESTART)"
    note "browser_profiles_distinct=true"
    note "browser_profile_isolated=YES"
  fi
else
curl -fsS -F "file=@$EVIDENCE/sample.md;type=text/markdown" \
  "$BASE/api/documents/upload" -o "$EVIDENCE/upload.json"
DOC_ID="$(jq -r '.documentId // empty' "$EVIDENCE/upload.json")"
[ -n "$DOC_ID" ] || fail "upload returned no documentId; see $EVIDENCE/upload.json"
jq -e '.status == "ready"' "$EVIDENCE/upload.json" >/dev/null ||
  fail "upload did not reach ready; see $EVIDENCE/upload.json"

curl -fsS -X POST "$BASE/api/documents/$DOC_ID/generate-learning-units" \
  -o "$EVIDENCE/generate.json"
jq -e '(.generated) > 0' "$EVIDENCE/generate.json" >/dev/null ||
  fail "learning-unit generation produced nothing; see $EVIDENCE/generate.json"

curl -fsS "$BASE/api/documents/$DOC_ID/learning-units" -o "$EVIDENCE/units.json"
jq -e --arg doc "$DOC_ID" '.documentId == $doc' "$EVIDENCE/units.json" >/dev/null ||
  fail "units response belongs to another document; see $EVIDENCE/units.json"
jq -e '(.units | length) > 0' "$EVIDENCE/units.json" >/dev/null ||
  fail "no learning units were produced; see $EVIDENCE/units.json"
UNIT_ID="$(jq -r '.units[0].id' "$EVIDENCE/units.json")"

curl -fsS "$BASE/api/documents/$DOC_ID/learning-units/$UNIT_ID/reading" \
  -o "$EVIDENCE/reading.json"
# The response must be the requested unit's resolved content: a block count alone
# would also pass if the backend returned another unit or document, or an
# unresolved status that happened to carry matching text.
jq -e --arg doc "$DOC_ID" --arg unit "$UNIT_ID" \
  '.documentId == $doc and .learningUnitId == $unit and .status == "RESOLVED"' \
  "$EVIDENCE/reading.json" >/dev/null ||
  fail "reading is not the requested unit's resolved content; see $EVIDENCE/reading.json"
jq -e '(.blocks | length) > 0' "$EVIDENCE/reading.json" >/dev/null ||
  fail "reading returned no blocks; see $EVIDENCE/reading.json"
jq -r '.blocks[].text' "$EVIDENCE/reading.json" | grep -qi "active recall" ||
  fail "reading text does not contain the uploaded content; see $EVIDENCE/reading.json"
fi

# --- Evidence: side effects ----------------------------------------------
"$PYTHON" - "$SCRATCH/data/index/zhifan.sqlite3" "$EVIDENCE/counts.json" "$BROWSER_MODE" "$EVIDENCE/browser-result.json" <<'PY'
import json
import sqlite3
import sys

db_path, out, browser_mode, result_path = sys.argv[1:5]
conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
counts = {
    table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    for table in ("documents", "pages", "chunks", "learning_units", "study_threads", "notes", "note_revisions",
                  "answer_attempts", "attempt_self_assessments", "review_tasks", "provider_calls")
}
if browser_mode == "1":
    with open(result_path, encoding="utf-8") as handle:
        result = json.load(handle)
    from pathlib import Path

    restart = json.loads(Path(result_path).with_name("browser-result-restart.json").read_text())
    recall = result["recall"]
    rows = conn.execute(
        "SELECT t.document_id, t.learning_unit_id, a.id, a.user_answer, a.result, s.self_assessment, "
        "v.id, v.user_answer, v.result, t.validation_result FROM review_tasks t "
        "JOIN answer_attempts a ON t.source_attempt_id = a.id "
        "JOIN attempt_self_assessments s ON s.attempt_id = a.id "
        "JOIN answer_attempts v ON t.validation_attempt_id = v.id"
    ).fetchall()
    expected = (result["documentId"], result["unitId"], recall["attemptId"], recall["rawAnswer"],
                "unknown", "PARTIALLY_MATCHES", restart["repeatAttemptId"], "", "unknown", "unknown")
    if rows != [expected] or counts["answer_attempts"] != 2 or counts["provider_calls"] != 0:
        raise SystemExit("unexpected recall, self-check, review linkage or provider activity")
    for chapter in (result, result["second"]):
        row = conn.execute(
            "SELECT note_id, revision, body_markdown FROM note_revisions "
            "WHERE note_id = (SELECT note_id FROM study_threads WHERE id = ?) "
            "ORDER BY revision DESC LIMIT 1",
            (chapter["threadId"],),
        ).fetchone()
        if row != (chapter["noteId"], chapter["noteRevision"], chapter["draftBody"]):
            raise SystemExit(f"persisted draft mismatch for thread {chapter['threadId']}")
conn.close()
with open(out, "w", encoding="utf-8") as handle:
    json.dump(counts, handle, indent=2)
PY

[ -d "$SCRATCH/data/documents/$DOC_ID" ] || fail "document directory was not created on disk"

jq -e '.documents == 1 and .learning_units > 0 and .chunks > 0' "$EVIDENCE/counts.json" >/dev/null ||
  fail "database side effects do not match the driven flow; see $EVIDENCE/counts.json"
if [ "$BROWSER_MODE" = "1" ]; then
  jq -e '.study_threads == 2 and .notes == 2 and .note_revisions >= 2' "$EVIDENCE/counts.json" >/dev/null ||
    fail "thread/draft side effects are missing; see $EVIDENCE/counts.json"
fi
fingerprint_user_data >"$EVIDENCE/user-data.after.sha256"
cmp "$EVIDENCE/user-data.before.sha256" "$EVIDENCE/user-data.after.sha256" ||
  fail "repository data/ content changed during verification"

if [ "$BROWSER_MODE" = "1" ]; then
  jq -e -s 'all(.[]; .result == "PASS")' \
    "$EVIDENCE/browser-result.json" "$EVIDENCE/browser-result-restart.json" >/dev/null ||
    fail "browser assertions completed with incomplete evidence; see evidenceGaps in $EVIDENCE/browser-result*.json"
fi

{
  echo "result=PASS"
  echo "document_id=$DOC_ID"
  echo "learning_unit_id=$UNIT_ID"
  if [ "$BROWSER_MODE" = "1" ]; then
    echo "thread_id=$(jq -r '.threadId' "$EVIDENCE/browser-result.json")"
    echo "note_id=$(jq -r '.noteId' "$EVIDENCE/browser-result-restart.json")"
    echo "note_revision=$(jq -r '.noteRevision' "$EVIDENCE/browser-result-restart.json")"
    echo "browser=PASS"
    echo "restart_recovery=PASS"
    if [ "${VERIFY_LINUX_DESKTOP:-0}" = 1 ]; then echo "linux_history=PASS"; fi
    cat "$EVIDENCE/evidence-path.txt"
  else
    echo "blocks=$(jq '.blocks | length' "$EVIDENCE/reading.json")"
    echo "units=$(jq '.units | length' "$EVIDENCE/units.json")"
  fi
} | tee "$EVIDENCE/summary.txt"

echo "PASS"
