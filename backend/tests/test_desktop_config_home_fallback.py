"""The desktop config directory must not take the worker down with it.

``app.main`` imports ``desktop_config_service`` at import time, so anything that
raises while this module is imported kills the IPC worker before it can answer
``/health``. ``Path.home()`` raises ``RuntimeError`` when the environment carries
neither ``USERPROFILE`` nor ``HOMEDRIVE``/``HOMEPATH`` — which is what a
service-like launcher or an automation driver passes down, and it used to be an
import-time constant.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app.services import config_dir


def _missing_home() -> Path:
    raise RuntimeError("Could not determine home directory.")


def test_config_dir_follows_the_home_directory(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))

    assert config_dir.resolve_config_dir() == tmp_path / ".zhifan"


def test_missing_home_falls_back_to_local_app_data(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: _missing_home()))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)

    assert config_dir.resolve_config_dir() == tmp_path / "zhifan"


def test_missing_home_without_app_data_uses_the_temp_root(monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: _missing_home()))
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)

    assert (
        config_dir.resolve_config_dir()
        == Path(tempfile.gettempdir()) / "zhifan"
    )
