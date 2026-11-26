#!/usr/bin/env bash
set -euo pipefail

repository_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
backend_root="$repository_root/backend"
backend_python="$backend_root/.venv/bin/python"
tmp_parent="$repository_root/.logs/tmp"

if [[ ! -x "$backend_python" ]]; then
    echo "BLOCKED: backend/.venv is missing; follow the setup in backend/README.md." >&2
    exit 1
fi

mkdir -p "$tmp_parent" || { echo "BLOCKED: cannot create $tmp_parent" >&2; exit 1; }
tmp_root="$(mktemp -d "$tmp_parent/backend-XXXXXX")" \
    || { echo "BLOCKED: cannot create a backend temporary root under $tmp_parent" >&2; exit 1; }
export TMPDIR="$tmp_root"

cd -- "$backend_root"

"$backend_python" -c '
from pathlib import Path
import sys
expected = Path(sys.argv[1]).read_text().strip()
actual = sys.version.split()[0]
print(f"executable={sys.executable}", flush=True)
print(f"Python version={actual}", flush=True)
if actual != expected:
    raise SystemExit(f"BLOCKED: expected Python {expected}, found {actual}")
import app
imported = Path(app.__file__).resolve()
if not imported.is_relative_to(Path.cwd().resolve()):
    raise SystemExit(f"BLOCKED: imported app from {imported}, expected the active worktree {Path.cwd().resolve()}")
print(f"app={imported}", flush=True)
' "$backend_root/.python-version"

exec "$backend_python" "$@"
