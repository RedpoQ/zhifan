#!/usr/bin/env bash
set -euo pipefail

repository_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
backend_root="$repository_root/backend"
backend_python="$backend_root/.venv/bin/python"

if [[ ! -x "$backend_python" ]]; then
    echo "BLOCKED: backend/.venv is missing; follow the setup in backend/README.md." >&2
    exit 1
fi

"$backend_python" -c '
from pathlib import Path
import sys
expected = Path(sys.argv[1]).read_text().strip()
actual = sys.version.split()[0]
print(f"executable={sys.executable}", flush=True)
print(f"Python version={actual}", flush=True)
if actual != expected:
    raise SystemExit(f"BLOCKED: expected Python {expected}, found {actual}")
' "$backend_root/.python-version"

cd -- "$backend_root"
exec "$backend_python" "$@"
