"""Saving the retired migration config must leave the process environment alone."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.services import desktop_config_service
from app.services import config_dir as config_dir_module
from tests.env_isolation import LEGACY_MODEL_ENV_NAMES


def test_saving_legacy_config_leaves_existing_environment_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_dir = tmp_path / ".zhifan"
    monkeypatch.setattr(config_dir_module, "CONFIG_DIR", config_dir)
    for index, name in enumerate(LEGACY_MODEL_ENV_NAMES):
        if index % 2:
            monkeypatch.setenv(name, f"placeholder-{index}")
        else:
            monkeypatch.delenv(name, raising=False)
    before = {name: os.environ.get(name) for name in LEGACY_MODEL_ENV_NAMES}

    desktop_config_service.save_config(
        desktop_config_service.DesktopConfigRequest(
            llm=desktop_config_service.LLMProviderConfigRequest(
                provider="deepseek",
                api_key="sk-test-not-a-real-key",
                base_url="https://a.example/v1",
                model="deepseek-chat",
                enabled=True,
            )
        )
    )

    assert {name: os.environ.get(name) for name in LEGACY_MODEL_ENV_NAMES} == before
