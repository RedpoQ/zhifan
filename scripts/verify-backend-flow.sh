#!/usr/bin/env bash
# Drive the real backend through its public HTTP API and keep the evidence.
#
# Launch  -> uvicorn on an isolated port, serving a scratch copy of the tree
# Doctor  -> /health answers and reports ok
# Drive   -> upload a document, list its learning units, read the first unit
# Evidence-> response bodies, row counts, and the on-disk document directory
# Cleanup -> stop the process this script started; the scratch tree stays
#            under .logs/ as part of the evidence for this run
#
# The backend resolves its data directory from the source path, so the run
# serves a copy under .logs/ instead of the checkout: the real data/ directory
# is never opened. The no-key path only — no provider is configured or called.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="${VERIFY_PYTHON:-$ROOT/backend/.venv/bin/python}"
PORT="${VERIFY_PORT:-3187}"
RUN_ID="$(date +%Y%m%d-%H%M%S)"
EVIDENCE="$ROOT/.logs/verify-backend-flow/$RUN_ID"
SCRATCH="$EVIDENCE/repo"
BASE="http://127.0.0.1:$PORT"
SERVER_PID=""

fail() {
  echo "BLOCKED: $*" >&2
  exit 1
}

cleanup() {
  status=$?
  if [ -n "$SERVER_PID" ] && kill -0 "$SERVER_PID" 2>/dev/null; then
    kill "$SERVER_PID" 2>/dev/null || true
    wait "$SERVER_PID" 2>/dev/null || true
  fi
  # The scratch tree is kept on purpose: it holds the database and document
  # directory this run produced. Delete the run directory by hand when the
  # evidence is no longer needed.
  echo "evidence: $EVIDENCE"
  exit "$status"
}
trap cleanup EXIT INT TERM

[ -x "$PYTHON" ] || fail "backend/.venv/bin/python missing; see docs/TEST_GATE.md"
[ -f "$ROOT/VERSION.json" ] || fail "VERSION.json missing at the repository root"
case "$PORT" in
  8010|5173|3199) fail "port $PORT is reserved for acceptance runs; pick another" ;;
esac
if (exec 3<>"/dev/tcp/127.0.0.1/$PORT") 2>/dev/null; then
  fail "port $PORT is already in use"
fi

mkdir -p "$EVIDENCE/home" "$SCRATCH"
rsync -a --exclude .venv --exclude __pycache__ "$ROOT/backend/" "$SCRATCH/backend/"
cp "$ROOT/VERSION.json" "$SCRATCH/VERSION.json"
echo "run=$RUN_ID port=$PORT root=$ROOT scratch=$SCRATCH" >"$EVIDENCE/run.txt"

# --- Launch ---------------------------------------------------------------
(
  cd "$SCRATCH/backend"
  exec env "PYTHONPATH=$SCRATCH/backend" "HOME=$EVIDENCE/home" \
    "$PYTHON" -m uvicorn app.main:app --host 127.0.0.1 --port "$PORT"
) >"$EVIDENCE/server.log" 2>&1 &
SERVER_PID=$!
echo "server pid=$SERVER_PID" >>"$EVIDENCE/run.txt"

ready=0
for _ in $(seq 1 60); do
  if curl -fsS --max-time 2 "$BASE/health" >/dev/null 2>&1; then
    ready=1
    break
  fi
  kill -0 "$SERVER_PID" 2>/dev/null || fail "server exited during launch; see $EVIDENCE/server.log"
  sleep 0.5
done
[ "$ready" = "1" ] || fail "server did not become healthy within 30s; see $EVIDENCE/server.log"

# --- Doctor ---------------------------------------------------------------
curl -fsS "$BASE/health" -o "$EVIDENCE/health.json"
jq -e '.status == "ok"' "$EVIDENCE/health.json" >/dev/null || fail "doctor: /health did not report ok"

# --- Drive ----------------------------------------------------------------
cat >"$EVIDENCE/sample.md" <<'MD'
# Active recall

Spacing and retrieval practice are the two levers this workspace exercises.

## Why it works

Retrieving an answer strengthens the path used to retrieve it next time.
MD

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

# --- Evidence: side effects ----------------------------------------------
"$PYTHON" - "$SCRATCH/data/index/zhifan.sqlite3" "$EVIDENCE/counts.json" <<'PY'
import json
import sqlite3
import sys

db_path, out = sys.argv[1], sys.argv[2]
conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
counts = {
    table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    for table in ("documents", "pages", "chunks", "learning_units")
}
conn.close()
with open(out, "w", encoding="utf-8") as handle:
    json.dump(counts, handle, indent=2)
PY

[ -d "$SCRATCH/data/documents/$DOC_ID" ] || fail "document directory was not created on disk"

jq -e '.documents == 1 and .learning_units > 0 and .chunks > 0' "$EVIDENCE/counts.json" >/dev/null ||
  fail "database side effects do not match the driven flow; see $EVIDENCE/counts.json"

{
  echo "result=PASS"
  echo "document_id=$DOC_ID"
  echo "learning_unit_id=$UNIT_ID"
  echo "blocks=$(jq '.blocks | length' "$EVIDENCE/reading.json")"
  echo "units=$(jq '.units | length' "$EVIDENCE/units.json")"
} | tee "$EVIDENCE/summary.txt"

echo "PASS"
