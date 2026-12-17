#!/usr/bin/env python3
"""Tighten architecture_baseline_g11.json to the current G11 line counts.

The gate in ``backend/tests/test_architecture_gate_file_size.py`` owns the rule
and the counting; this entry point only calls its tightening function, so the
ratchet has one owner and one command.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from tests.architecture_gate_support import backend_root  # noqa: E402
from tests.test_architecture_gate_file_size import (  # noqa: E402
    BASELINE_FILE,
    load_size_baseline,
    tighten_size_baseline,
)


def main() -> int:
    before = load_size_baseline(BASELINE_FILE)
    try:
        after = tighten_size_baseline(backend_root(), BASELINE_FILE)
    except ValueError as exc:
        print(f"G11 baseline: FAIL — {exc}", file=sys.stderr)
        return 1
    if after == before:
        print("G11 baseline: PASS — already tight")
        return 0
    print("G11 baseline: tightened")
    for path in sorted(set(before) - set(after)):
        print(f"  removed {path}")
    for path in sorted(after):
        if after[path] < before.get(path, after[path]):
            print(f"  {path}: {before[path]} -> {after[path]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
