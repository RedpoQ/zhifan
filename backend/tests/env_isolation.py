"""Isolated test data and the names formerly used for model settings."""

from __future__ import annotations

import signal
import threading
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

LEGACY_MODEL_ENV_NAMES = (
    "DEEPSEEK_API_KEY",
    "DEEPSEEK_BASE_URL",
    "DEEPSEEK_MODEL",
    "ZHIFAN_LLM_API_KEY",
    "ZHIFAN_LLM_BASE_URL",
    "ZHIFAN_LLM_MODEL",
    "ZHIFAN_LLM_ENABLED",
)


def _terminate_cleanly(_signum, _frame) -> None:
    raise SystemExit(0)


@contextmanager
def isolated_test_data_directory(prefix: str):
    """Yield a unique data root under the active worktree's .logs directory."""

    repo_root = Path(__file__).resolve().parents[2]
    log_root = repo_root / ".logs" / "test-data"
    log_root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=prefix, dir=log_root) as directory:
        previous_handler = None
        if threading.current_thread() is threading.main_thread():
            previous_handler = signal.getsignal(signal.SIGTERM)
            signal.signal(signal.SIGTERM, _terminate_cleanly)
        try:
            yield Path(directory)
        finally:
            if previous_handler is not None:
                signal.signal(signal.SIGTERM, previous_handler)
