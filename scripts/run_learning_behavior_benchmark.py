#!/usr/bin/env python3
"""Run the offline learning-behaviour benchmark.

From the repository root:

    backend/.venv/bin/python scripts/run_learning_behavior_benchmark.py

The report is written to
``backend/evals/out/learning-behavior/report.json`` by default; pass ``--out``
to choose another path. The command exits non-zero when any scenario fails.
No model, network, port or user database is used.
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND = REPO_ROOT / "backend"


def _ensure_worktree_import() -> None:
    backend = str(BACKEND)
    if sys.path[:1] != [backend]:
        if backend in sys.path:
            sys.path.remove(backend)
        sys.path.insert(0, backend)
    import app

    app_file = Path(app.__file__).resolve()
    if BACKEND not in app_file.parents:
        raise SystemExit(
            "refusing to run: app imported from "
            f"{app_file}, not from this worktree ({BACKEND})."
        )


def main() -> int:
    _ensure_worktree_import()
    from evals import learning_behavior

    return learning_behavior.main()


if __name__ == "__main__":
    raise SystemExit(main())
