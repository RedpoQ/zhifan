"""Regression: the legacy LLM env must not leak from one test to the next.

The leak was real and order-dependent: ``desktop_config_service.save_config``
writes ``DEEPSEEK_*`` / ``ZHIFAN_LLM_*`` straight into ``os.environ``, and
``tests/test_desktop_config_api.py`` only cleared those names on setup. Placed
before ``tests/test_agent_dsh_runtime.py`` (which asserts ``DEEPSEEK_API_KEY`` is
absent) the run failed; the alphabetically ordered full suite happened to put the
desktop tests last and hid it.

``tests/conftest.py::restore_llm_environment`` now snapshots the names before each
test and restores them afterwards. These tests pin both halves: the product really
does write them, and the guard returns the environment to exactly what it was.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.services import desktop_config_service
from tests.env_isolation import (
    environment_matches,
    llm_env_names,
    restore_llm_environment,
    snapshot_llm_environment,
)

SECRET = "sk-env-isolation-not-a-real-key"


def test_the_guard_restores_added_changed_and_removed_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pure guard behaviour: exact restore of presence and value."""

    for index, name in enumerate(llm_env_names()):
        if index % 2:
            monkeypatch.setenv(name, f"before-{index}")
        else:
            monkeypatch.delenv(name, raising=False)

    before = snapshot_llm_environment()

    # Simulate what any test (or the product) may leave behind.
    for index, name in enumerate(llm_env_names()):
        if index % 3:
            os.environ[name] = f"leaked-{index}"
        else:
            os.environ.pop(name, None)

    assert not environment_matches(before)

    restore_llm_environment(before)

    assert environment_matches(before)


def test_the_product_config_save_writes_the_environment_and_the_guard_undoes_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The leak source is real, and the guard returns the exact prior state."""

    config_dir = tmp_path / ".zhifan"
    monkeypatch.setattr(desktop_config_service, "CONFIG_DIR", config_dir)
    monkeypatch.setattr(
        desktop_config_service, "CONFIG_FILE", config_dir / "config.json"
    )
    for name in llm_env_names():
        monkeypatch.delenv(name, raising=False)
    before = snapshot_llm_environment()

    desktop_config_service.save_config(
        desktop_config_service.DesktopConfigRequest(
            llm=desktop_config_service.LLMProviderConfigRequest(
                provider="deepseek",
                api_key=SECRET,
                base_url="https://a.example/v1",
                model="deepseek-chat",
                enabled=True,
            )
        )
    )

    # What the product leaves behind - the reason the shared guard exists.
    assert os.environ["DEEPSEEK_API_KEY"] == SECRET
    assert os.environ["ZHIFAN_LLM_MODEL"] == "deepseek-chat"
    assert not environment_matches(before)

    restore_llm_environment(before)

    assert environment_matches(before)
    # The credential itself is never part of the environment bookkeeping.
    assert SECRET not in repr(before)


def test_the_shared_guard_runs_for_every_test(request: pytest.FixtureRequest) -> None:
    """A structural check: the autouse fixture is part of every test's setup."""

    assert "restore_llm_environment" in request.fixturenames
