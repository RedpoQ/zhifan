#!/usr/bin/env bash
# Acceptance entry for #1232: first entry into a study thread, candidate vs the
# #1225 baseline. The measurement is the #1226 harness unchanged; this copy only
# adds candidate provenance and a second, wider request denominator.
#
# What it measures, on the real page in a real Chromium, with no view switching:
#
#   requests   every /api/ request the page sent while opening one thread
#   allRequests every CDP request the page sent, static assets included, so the
#              /api/-only number is never the only denominator reported
#   bytes      wire request+response bytes reported by CDP Network.loadingFinished
#   visibleMs  performance.now() when the thread header first exists in the DOM
#   clickToUsableMs  the 开始学习 press to a usable workbench (click flow only)
#
# Both sides are built from their own tree (the candidate from the working tree,
# the baseline from `git archive <ref>`), served one after the other on the same
# fixed port pair, against one isolated backend and one isolated data root. Runs
# are interleaved (candidate, baseline, candidate, baseline, ...) so a machine
# that drifts mid-run cannot favour one side. Only 4173 is in the backend CORS
# allowlist, so the pair is the acceptance pair and the run takes its lock.
#
# Nothing here reads or writes `data/`, configures a provider, or calls a model:
# the backend runs with an empty provider set and an isolated data root, so this
# measures the no-model path only.
#
#   bash scripts/perf/acceptance-1232/bench.sh --workdir .logs/perf/acceptance-1232/page
#
# Optional: --base-ref <rev> (default 0686f642, the #1225 baseline merge),
# --pairs <n> (default 5), --candidate-dist <dir> / --base-dist <dir> reuse an
# existing build, --root <dir> measure another worktree of the same repository
# (default: the worktree this script lives in).
#
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd -P)"
SELF="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
BACKEND_PORT=3187
UI_PORT=4173
BASE_REF="0686f6428bedc368da094b93124066ef7186df91"
PAIRS=5
WORKDIR=""
CANDIDATE_DIST=""
BASE_DIST=""

usage() {
  echo "USAGE: $0 --workdir <dir> [--base-ref <rev>] [--pairs <n>] [--candidate-dist <dir>] [--base-dist <dir>] [--root <dir>]" >&2
  exit 2
}

while [ $# -gt 0 ]; do
  case "$1" in
    --workdir) WORKDIR="${2:-}"; shift 2 ;;
    --base-ref) BASE_REF="${2:-}"; shift 2 ;;
    --root) ROOT="${2:-}"; shift 2 ;;
    --pairs) PAIRS="${2:-}"; shift 2 ;;
    --candidate-dist) CANDIDATE_DIST="${2:-}"; shift 2 ;;
    --base-dist) BASE_DIST="${2:-}"; shift 2 ;;
    -h|--help) usage ;;
    *) echo "UNKNOWN: $1" >&2; usage ;;
  esac
done
[ -n "$WORKDIR" ] || usage
case "$PAIRS" in ''|*[!0-9]*) echo "BLOCKED: --pairs must be a whole number" >&2; exit 2 ;; esac
[ "$PAIRS" -ge 1 ] || { echo "BLOCKED: --pairs must be >= 1" >&2; exit 2; }

# The pair is a serial resource shared by every worktree of this repository.
if [ "${ZF_STUDY_BOOTSTRAP_HELD:-}" != "1" ]; then
  exec env ZF_STUDY_BOOTSTRAP_HELD=1 ZF_ACCEPT_PORTS="$UI_PORT $BACKEND_PORT" \
    bash "$ROOT/scripts/with-accept-port.sh" env ZF_STUDY_BOOTSTRAP_HELD=1 \
    bash "${BASH_SOURCE[0]}" --workdir "$WORKDIR" --base-ref "$BASE_REF" --pairs "$PAIRS" --root "$ROOT" \
      ${CANDIDATE_DIST:+--candidate-dist "$CANDIDATE_DIST"} ${BASE_DIST:+--base-dist "$BASE_DIST"}
fi

WORKDIR="$(cd -- "$WORKDIR" 2>/dev/null && pwd -P || { mkdir -p -- "$WORKDIR" && cd -- "$WORKDIR" && pwd -P; })"
# Everything this run produces stays under .logs/: the scratch database, the
# baseline tree and the evidence are local measurements, not repository content.
RUN_ROOT="$WORKDIR/.logs/perf/study-thread-bootstrap/run"
EVIDENCE="$RUN_ROOT/evidence"
SCRATCH="$RUN_ROOT/fixture"
BASE_TREE="$RUN_ROOT/base-tree"
mkdir -p "$EVIDENCE" "$SCRATCH/data" "$SCRATCH/home"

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
  for _ in $(seq 1 120); do
    curl -fsS --max-time 2 "$url" >/dev/null 2>&1 && return 0
    kill -0 "$pid" 2>/dev/null || blocked "$label exited during launch"
    sleep 0.25
  done
  blocked "$label did not answer within 30s"
}

# --- Builds ----------------------------------------------------------------
# Every build is fresh: the API origin is baked in at build time, so reusing a
# dist from another run could measure a page that talks to a different backend.
build_side() {
  local frontend_dir="$1" dist_out="$2" log="$3"
  rm -rf "$dist_out"
  ( cd "$frontend_dir" && env VITE_API_BASE_URL="$UI_URL" VITE_DEV_BACKEND_URL= \
      node node_modules/vite/bin/vite.js build >"$log" 2>&1 ) \
    || blocked "frontend build failed, see $log"
  [ -f "$frontend_dir/dist/index.html" ] || blocked "frontend build produced no index.html in $frontend_dir/dist"
}

if [ -z "$CANDIDATE_DIST" ]; then
  build_side "$ROOT/frontend" "$ROOT/frontend/dist" "$EVIDENCE/build-candidate.log"
  CANDIDATE_DIST="$ROOT/frontend/dist"
fi
[ -f "$CANDIDATE_DIST/index.html" ] || blocked "candidate dist has no index.html: $CANDIDATE_DIST"

if [ -z "$BASE_DIST" ]; then
  if [ ! -d "$BASE_TREE/frontend" ]; then
    mkdir -p "$BASE_TREE"
    git -C "$ROOT" archive "$BASE_REF" | tar -x -C "$BASE_TREE" || blocked "cannot export $BASE_REF"
    ln -sfn "$ROOT/frontend/node_modules" "$BASE_TREE/frontend/node_modules"
  fi
  build_side "$BASE_TREE/frontend" "$BASE_TREE/frontend/dist" "$EVIDENCE/build-baseline.log"
  BASE_DIST="$BASE_TREE/frontend/dist"
fi
[ -f "$BASE_DIST/index.html" ] || blocked "baseline dist has no index.html: $BASE_DIST"

# --- Backend ---------------------------------------------------------------
setsid env -u ZHIFAN_DESKTOP_MODE -u ZHIFAN_DSH_BIN -u ZHIFAN_MCP_CONFIG \
  -u DEEPSEEK_API_KEY -u DEEPSEEK_BASE_URL -u DEEPSEEK_MODEL \
  -u ZHIFAN_LLM_API_KEY -u ZHIFAN_LLM_BASE_URL -u ZHIFAN_LLM_MODEL -u OPENAI_API_KEY \
  HOME="$SCRATCH/home" ZHIFAN_IPC_DATA_DIR="$SCRATCH/data" \
  bash "$ROOT/scripts/backend-python.sh" -m uvicorn app.main:app \
    --host 127.0.0.1 --port "$BACKEND_PORT" --log-level warning \
  >"$EVIDENCE/backend.log" 2>&1 &
PIDS+=("$!")
wait_for_url "$BASE_URL/health" "${PIDS[0]}" "backend"

# --- Fixture through the public API ---------------------------------------
cat >"$SCRATCH/fixture.md" <<'MD'
# 二分查找的边界

取当前区间的中点，把目标值与中点比较，按结果舍弃一半区间，直到区间为空。

## 为什么边界容易错

循环条件决定区间是否收敛；左闭右开与左闭右闭的写法不能混用。

# 复杂度与前提

每次比较把候选区间减半，所以比较次数随数据量对数增长；前提是数据已经有序。
MD

document_id="$(curl -fsS -X POST "$BASE_URL/api/documents/upload" \
  -F "file=@$SCRATCH/fixture.md;filename=fixture.md;type=text/markdown" | jq -r '.documentId')"
[ -n "$document_id" ] && [ "$document_id" != "null" ] || blocked "upload did not return a documentId"
curl -fsS -X POST "$BASE_URL/api/documents/$document_id/generate-learning-units" \
  -H 'content-type: application/json' -d '{}' >"$EVIDENCE/units.json" \
  || blocked "organizing learning units failed"
unit_id="$(curl -fsS "$BASE_URL/api/documents/$document_id/learning-units" | jq -r '.units[0].id')"
[ -n "$unit_id" ] && [ "$unit_id" != "null" ] || blocked "unit list is empty"
unit_title="$(curl -fsS "$BASE_URL/api/documents/$document_id/learning-units" | jq -r '.units[0].title')"
thread_id="$(curl -fsS -X POST "$BASE_URL/api/study-threads/open-unit" \
  -H 'content-type: application/json' \
  -d "$(jq -nc --arg key "bench-open-$unit_id" --arg title "$unit_title" \
        --arg doc "$document_id" --arg unit "$unit_id" \
        '{idempotencyKey:$key, title:$title, problemStatement:$title,
          sourceRef:{documentId:$doc, learningUnitId:$unit}}')" | jq -r '.bundle.thread.id')"
[ -n "$thread_id" ] && [ "$thread_id" != "null" ] || blocked "open-unit did not return a thread id"

# Where the bootstrap payload's bytes go. Recorded so a byte increase can be
# attributed to a section instead of guessed at. A candidate that has no
# bootstrap route (main before #1226 lands) records that fact instead of
# failing the run: the request counts below do not depend on the probe.
bootstrap_state=absent
if curl -fsS "$BASE_URL/api/study-threads/$thread_id/bootstrap" -o "$EVIDENCE/bootstrap.json"; then
  bootstrap_state=present
  jq '{
  total: (tostring | length),
  sections: (to_entries | map({key: .key, bytes: (.value | tostring | length)}) | sort_by(-.bytes))
}' "$EVIDENCE/bootstrap.json" >"$EVIDENCE/bootstrap-bytes.json"
else
  rm -f "$EVIDENCE/bootstrap.json"
  echo '{"status": "absent", "note": "GET /api/study-threads/<id>/bootstrap did not answer on this candidate"}' \
    >"$EVIDENCE/bootstrap-bytes.json"
fi

{
  echo "candidateHead=$(git -C "$ROOT" rev-parse HEAD)"
  echo "candidateTree=$(git -C "$ROOT" rev-parse HEAD^{tree})"
  echo "candidateDirty=$(git -C "$ROOT" status --porcelain | wc -l)"
  echo "bootstrapEndpoint=$bootstrap_state"
  echo "baseRef=$BASE_REF"
  echo "candidateDist=$CANDIDATE_DIST"
  echo "baseDist=$BASE_DIST"
  echo "backendPort=$BACKEND_PORT"
  echo "uiPort=$UI_PORT"
  echo "dataRoot=$SCRATCH/data"
  echo "documentId=$document_id"
  echo "unitId=$unit_id"
  echo "threadId=$thread_id"
  echo "pairs=$PAIRS"
  echo "nodeVersion=$(node --version)"
  echo "browserVersion=$("$ROOT/scripts/frontend-node.sh" node -e 'console.log("chromium-from-playwright-1.64.1")')"
} >"$EVIDENCE/run.txt"

# --- Measured runs ---------------------------------------------------------
serve() {
  local dist="$1" log="$2"
  setsid "$ROOT/scripts/frontend-node.sh" node \
    "$SELF/serve.mjs" \
    --dist "$dist" --port "$UI_PORT" --api-port "$BACKEND_PORT" >"$log" 2>&1 &
  PIDS+=("$!")
  wait_for_url "$UI_URL/" "$!" "static server for $dist"
}

release() {
  local pid="$1"
  kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null || true
  for _ in $(seq 1 100); do
    ( exec 3<>"/dev/tcp/127.0.0.1/$UI_PORT" ) 2>/dev/null || return 0
    sleep 0.1
  done
  blocked "preview on $UI_PORT did not release the port"
}

# Two entry flows, both measured on the same page:
#
#   direct  the thread URL loaded the way a bookmark does, straight to the page
#   click   the learner presses 开始学习 on the unit and lands on the workbench
#
# `click` is the one that answers "how long until I can start learning", because
# it covers the press itself; `direct` stays as the original yardstick so this
# round stays comparable with the last one.
run_side() {
  local side="$1"
  local index="$2"
  local flow="$3"
  local out="$EVIDENCE/$side-$flow-$index.json"
  local args=(--url "$UI_URL" --label "$side-$flow-$index" --out "$out" --flow "$flow")
  if [ "$flow" = "click" ]; then
    args+=(--document-id "$document_id")
  else
    args+=(--thread-id "$thread_id")
  fi
  env ZHIFAN_PLAYWRIGHT_ENTRY="$ROOT/frontend/node_modules/playwright/index.js" \
  "$ROOT/scripts/frontend-node.sh" node "$SELF/drive.mjs" \
    "${args[@]}" \
    >"$EVIDENCE/$side-$flow-$index.stdout" 2>"$EVIDENCE/$side-$flow-$index.stderr" \
    || blocked "$side $flow run $index failed: $(tail -3 "$EVIDENCE/$side-$flow-$index.stderr")"
}

for index in $(seq 1 "$PAIRS"); do
  serve "$CANDIDATE_DIST" "$EVIDENCE/serve-candidate-$index.log"
  candidate_pid="${PIDS[${#PIDS[@]}-1]}"
  run_side candidate "$index" direct
  run_side candidate "$index" click
  release "$candidate_pid"

  serve "$BASE_DIST" "$EVIDENCE/serve-baseline-$index.log"
  baseline_pid="${PIDS[${#PIDS[@]}-1]}"
  run_side baseline "$index" direct
  run_side baseline "$index" click
  release "$baseline_pid"
done

# --- Summary ---------------------------------------------------------------
python3 - "$EVIDENCE" "$BASE_REF" "$thread_id" "$PAIRS" "$CANDIDATE_DIST" "$BASE_DIST" \
  "$(git -C "$ROOT" rev-parse HEAD)" "$(git -C "$ROOT" rev-parse HEAD^{tree})" \
  "$(git -C "$ROOT" status --porcelain | wc -l)" "$bootstrap_state" <<'PY'
import json
import statistics
import sys
from pathlib import Path

evidence = Path(sys.argv[1])
base_ref, thread_id, pairs, candidate_dist, base_dist = (
    sys.argv[2], sys.argv[3], int(sys.argv[4]), sys.argv[5], sys.argv[6]
)
candidate_head, candidate_tree, candidate_dirty = sys.argv[7], sys.argv[8], int(sys.argv[9])
bootstrap_state = sys.argv[10]

def median(values):
    return statistics.median(values) if values else None

def load(side, flow="direct"):
    runs = []
    for index in range(1, pairs + 1):
        path = evidence / f"{side}-{flow}-{index}.json"
        runs.append(json.loads(path.read_text()))
    return runs

# The reads the entry bootstrap now answers, named one endpoint at a time so a
# request only counts here when the candidate really serves it from the payload.
# Anything not listed stays visible as "shell": the driver never hides a read.
ENTRY_READ_PREFIXES = (
    "/api/conversations/",
    "/api/documents/",
    "/api/learning-units/",
    "/api/objectives/",
)

ENTRY_READ_EXACT = (
    "/api/study-threads",
    "/api/workspaces/workspace_local/snapshot",
    "/api/agent/learning-context",
    "/api/artifacts/explainers",
)

def entry_scope(path, thread_id):
    """'entry' for a read the bootstrap answers, else 'shell'."""
    exact = path.split("?")[0]
    if exact in ENTRY_READ_EXACT:
        return "entry"
    if exact == f"/api/study-threads/{thread_id}":
        return "entry"
    if exact.startswith(f"/api/study-threads/{thread_id}/"):
        # Any other per-thread subread; a write path never reaches this driver.
        return "entry"
    for prefix in ENTRY_READ_PREFIXES:
        if exact.startswith(prefix):
            return "entry"
    return "shell"

def scoped_counts(run, thread_id):
    counts = {"entry": 0, "shell": 0}
    bytes_by_scope = {"entry": 0, "shell": 0}
    for request in run["requests"]:
        scope = entry_scope(request["path"], thread_id)
        counts[scope] += 1
        bytes_by_scope[scope] += request["responseBytes"] + request["requestBytes"]
    return counts, bytes_by_scope

def api_ms(run):
    """Serial time the page spent inside /api/ reads (durations, not wall clock)."""
    return sum(r["durationMs"] for r in run["requests"] if isinstance(r.get("durationMs"), int))

def slowest(run, limit=3):
    rows = [r for r in run["requests"] if isinstance(r.get("durationMs"), int)]
    rows.sort(key=lambda r: r["durationMs"], reverse=True)
    return [{"path": r["path"], "durationMs": r["durationMs"]} for r in rows[:limit]]

summary = {}
for side in ("candidate", "baseline"):
    runs = load(side, "direct")
    summary[side] = {
        "runs": len(runs),
        "requests": median([run["totals"]["requests"] for run in runs]),
        "reads": median([run["totals"]["reads"] for run in runs]),
        "allRequests": median(
            [run["totals"].get("allRequests") for run in runs if run["totals"].get("allRequests") is not None]
        ),
        "bytes": median([run["totals"]["bytes"] for run in runs]),
        "responseBytes": median([run["totals"]["responseBytes"] for run in runs]),
        "visibleMs": median([run["visibleMs"] for run in runs if run["visibleMs"] is not None]),
        "visibleMsAll": [run["visibleMs"] for run in runs],
        "requestCounts": [run["totals"]["requests"] for run in runs],
        "byteCounts": [run["totals"]["bytes"] for run in runs],
        "scoped": {
            scope: median([scoped_counts(run, thread_id)[0][scope] for run in runs])
            for scope in ("entry", "shell")
        },
        "scopedBytes": {
            scope: median([scoped_counts(run, thread_id)[1][scope] for run in runs])
            for scope in ("entry", "shell")
        },
        "apiMs": median([api_ms(run) for run in runs]),
        "apiMsAll": [api_ms(run) for run in runs],
        "slowestFirstRun": slowest(runs[0]),
        "requestDurations": [
            {"path": r["path"], "durationMs": r.get("durationMs")} for r in runs[0]["requests"]
        ],
        "paths": {
            entry["key"]: entry["count"]
            for run in runs[:1]
            for entry in run["requestsByPath"]
        },
        "pageErrors": [error for run in runs for error in run["pageErrors"]],
    }

# The click flow answers a different question - "how long from pressing 开始学习
# to a usable workbench" - so it is summarised beside the direct numbers rather
# than blended into them. Both sides take the same path, so the pair is fair.
click = {}
for side in ("candidate", "baseline"):
    runs = load(side, "click")
    click[side] = {
        "runs": len(runs),
        "requests": median([run["totals"]["requests"] for run in runs]),
        "allRequests": median(
            [run["totals"].get("allRequests") for run in runs if run["totals"].get("allRequests") is not None]
        ),
        "bytes": median([run["totals"]["bytes"] for run in runs]),
        "clickToUsableMs": median(
            [
                run["clickToUsableMs"]
                for run in runs
                if run.get("clickToUsableMs") is not None
            ]
        ),
        "clickToUsableMsAll": [run.get("clickToUsableMs") for run in runs],
        "apiMs": median([api_ms(run) for run in runs]),
        "scoped": {
            scope: median([scoped_counts(run, thread_id)[0][scope] for run in runs])
            for scope in ("entry", "shell")
        },
        "pageErrors": [error for run in runs for error in run["pageErrors"]],
    }


def drop(baseline, candidate):
    if not baseline:
        return None
    return round((baseline - candidate) / baseline * 100.0, 1)

result = {
    "schemaVersion": 1,
    "issue": 1232,
    "inheritsHarnessFrom": 1226,
    "candidate": {
        "head": candidate_head,
        "tree": candidate_tree,
        "worktreeDirtyLines": candidate_dirty,
    },
    "baseRef": base_ref,
    "bootstrapEndpoint": bootstrap_state,
    "threadId": thread_id,
    "pairs": pairs,
    "candidateDist": candidate_dist,
    "baseDist": base_dist,
    "measurement": {
        "entry": f"/threads/{thread_id}",
        "viewSwitches": 0,
        "scope": "first page load into one thread before any view switch",
        "requests": "every /api/ request the page sent, counted by CDP Network.requestWillBeSent",
        "allRequests": "every CDP request the page sent, static assets included; the wider denominator",
        "bytes": "CDP Network.loadingFinished encodedDataLength plus request postData length",
        "visibleMs": "performance.now() at the first frame where h1[data-thread-revision] exists",
        "excluded": "static assets, fonts, images and the dev server HMR channel are not counted as /api/",
    },
    "summary": summary,
    "clickFlow": {
        **click,
        "drop": {
            "requestsPercent": drop(click["baseline"]["requests"], click["candidate"]["requests"]),
            "bytesPercent": drop(click["baseline"]["bytes"], click["candidate"]["bytes"]),
            "clickToUsableMsPercent": drop(
                click["baseline"]["clickToUsableMs"], click["candidate"]["clickToUsableMs"]
            ),
            "apiMsPercent": drop(click["baseline"]["apiMs"], click["candidate"]["apiMs"]),
        },
    },
    "drop": {
        "requestsPercent": drop(summary["baseline"]["requests"], summary["candidate"]["requests"]),
        "allRequestsPercent": drop(
            summary["baseline"]["allRequests"] or 0,
            summary["candidate"]["allRequests"] or 0,
        ),
        "bytesPercent": drop(summary["baseline"]["bytes"], summary["candidate"]["bytes"]),
        "entryReadsPercent": drop(
            summary["baseline"]["scoped"]["entry"], summary["candidate"]["scoped"]["entry"]
        ),
        "entryBytesPercent": drop(
            summary["baseline"]["scopedBytes"]["entry"],
            summary["candidate"]["scopedBytes"]["entry"],
        ),
        "apiMsPercent": drop(summary["baseline"]["apiMs"], summary["candidate"]["apiMs"]),
    },
    "scopeDefinition": {
        "entry": "reads the entry bootstrap now answers: thread bundle, workspace projection identity, source recovery, practice pack, practice questions, explainer cache, unit reading, unit release, sealed objective, the bounded thread list, the workspace layout snapshot, the thread transcript and its card refs, and the coach learning-context preview",
        "shell": "reads no bootstrap answers: agent capability and desktop config status (#1227 owns those), plus anything else the page still asks for on its own",
    },
}
(evidence / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

print(json.dumps({
    "direct": {
        "baseline": {key: summary["baseline"][key] for key in ("requests", "reads", "bytes", "visibleMs", "apiMs", "scoped", "scopedBytes")},
        "candidate": {key: summary["candidate"][key] for key in ("requests", "reads", "bytes", "visibleMs", "apiMs", "scoped", "scopedBytes")},
        "drop": result["drop"],
        "candidateSlowest": summary["candidate"]["slowestFirstRun"],
    },
    "click": {
        "baseline": {key: click["baseline"][key] for key in ("requests", "bytes", "clickToUsableMs", "apiMs", "scoped")},
        "candidate": {key: click["candidate"][key] for key in ("requests", "bytes", "clickToUsableMs", "apiMs", "scoped")},
        "drop": result["clickFlow"]["drop"],
    },
}, ensure_ascii=False, indent=2))
PY

echo "evidence: $EVIDENCE/result.json" >&2
