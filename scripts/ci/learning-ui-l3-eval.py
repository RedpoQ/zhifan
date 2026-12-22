#!/usr/bin/env python3
"""Entry point for the controlled L3 Learning UI evaluation (#1178)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from evals.learning_ui_l3_eval import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
