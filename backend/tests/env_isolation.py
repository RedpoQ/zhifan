"""Restore the process-wide LLM environment around every test.

Why this exists: ``desktop_config_service._apply_runtime_env`` writes the legacy
``llm`` configuration straight into ``os.environ`` (``DEEPSEEK_*`` /
``ZHIFAN_LLM_*``) whenever a config is saved or applied. That is product
behaviour, not a test helper, so a test that saves a config leaves those names
set for whatever runs next. ``backend/tests/test_agent_dsh_runtime.py`` asserts
``DEEPSEEK_API_KEY`` is absent and failed whenever a hand-picked ordering put the
desktop-config tests first; the alphabetically ordered full suite hid the leak.

``monkeypatch`` cannot undo it on its own: it records through its own setters, and
the write happens inside the product code (``os.environ[...] = ...``), so nothing
records what the value was before. Snapshotting the seven names before each test
and restoring them afterwards is the smallest correct guard, and it works for any
ordering - including a test that never touches the environment itself.

One source of truth for the names: the product's own ``_ENV_VAR_NAMES``. If the
product starts writing another variable, this guard follows without a second list
to drift.
"""

from __future__ import annotations

import os
import signal
import threading
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

#: A ``None`` value means "the name was not set before the test".
EnvSnapshot = dict[str, "str | None"]


def _terminate_cleanly(_signum, _frame) -> None:
    raise SystemExit(0)


def llm_env_names() -> tuple[str, ...]:
    """The environment names the legacy desktop LLM configuration writes."""

    from app.services import desktop_config_service

    return tuple(desktop_config_service._ENV_VAR_NAMES)


def snapshot_llm_environment() -> EnvSnapshot:
    """The current value (or absence) of every name the product may write."""

    return {name: os.environ.get(name) for name in llm_env_names()}


def restore_llm_environment(snapshot: EnvSnapshot) -> None:
    """Put the environment back exactly as ``snapshot`` recorded it."""

    for name, value in snapshot.items():
        if value is None:
            if name in os.environ:
                del os.environ[name]
        else:
            os.environ[name] = value


def environment_matches(snapshot: EnvSnapshot) -> bool:
    """Whether the live environment still matches a snapshot exactly."""

    return {name: os.environ.get(name) for name in snapshot} == snapshot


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


__all__ = [
    "EnvSnapshot",
    "environment_matches",
    "isolated_test_data_directory",
    "llm_env_names",
    "restore_llm_environment",
    "snapshot_llm_environment",
]
