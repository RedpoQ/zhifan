"""Read the experimental evidence-recovery switch; it is off by default."""
from __future__ import annotations

import os

FLAG_NAME = "ZHIFAN_EVIDENCE_RECOVERY_V1"


def is_enabled() -> bool:
    return os.environ.get(FLAG_NAME, "").strip().lower() in {"1", "true", "on"}
