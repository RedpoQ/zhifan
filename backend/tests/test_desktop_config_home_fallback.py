"""The desktop config directory must not take the worker down with it.

``app.main`` imports ``desktop_config_service`` at import time, so anything that
raises while this module is imported kills the IPC worker before it can answer
``/health``. ``Path.home()`` raises ``RuntimeError`` when the environment carries
neither ``USERPROFILE`` nor ``HOMEDRIVE``/``HOMEPATH`` — which is what a
service-like launcher or an automation driver passes down, and it used to be an
import-time constant.

The fallback also has to be **sticky**: a launch without a home directory and a
later launch with one must read the same settings, otherwise the user sees their
configuration disappear. These tests pin both the candidate order and that
property, and pin that a temporary directory is never a candidate.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.models.desktop_config import DesktopConfig
from app.services import config_dir, desktop_config_service


def _raise_missing_home(cls):
    raise RuntimeError("Could not determine home directory.")


def _home_is(monkeypatch, path) -> None:
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: path))


def _no_home(monkeypatch) -> None:
    monkeypatch.setattr(Path, "home", classmethod(_raise_missing_home))


@pytest.fixture(autouse=True)
def _clear_app_data_env(monkeypatch):
    """Every test states its own app data roots; never inherit the machine's."""
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)


def test_config_dir_follows_the_home_directory(monkeypatch, tmp_path):
    home = tmp_path / "home"
    _home_is(monkeypatch, home)

    assert config_dir.resolve_config_dir() == home / ".zhifan"


def test_an_existing_home_directory_keeps_the_home(monkeypatch, tmp_path):
    home = tmp_path / "home"
    (home / ".zhifan").mkdir(parents=True)
    _home_is(monkeypatch, home)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))

    assert config_dir.resolve_config_dir() == home / ".zhifan"


def test_existing_app_data_directory_wins_over_a_fresh_home(monkeypatch, tmp_path):
    """The sticky case: a stripped launch left its settings in app data.

    A later launch *can* resolve the home directory, but creating a second
    ``~/.zhifan`` there would show the user an empty configuration. The existing
    directory wins.
    """
    home = tmp_path / "home"
    home.mkdir()
    app_data = tmp_path / "local" / "zhifan"
    app_data.mkdir(parents=True)
    _home_is(monkeypatch, home)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))

    assert config_dir.resolve_config_dir() == app_data


def test_the_home_directory_wins_when_both_candidates_exist(monkeypatch, tmp_path):
    home = tmp_path / "home"
    (home / ".zhifan").mkdir(parents=True)
    app_data = tmp_path / "local" / "zhifan"
    app_data.mkdir(parents=True)
    _home_is(monkeypatch, home)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))

    assert config_dir.resolve_config_dir() == home / ".zhifan"


def test_missing_home_falls_back_to_local_app_data(monkeypatch, tmp_path):
    _no_home(monkeypatch)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))

    assert config_dir.resolve_config_dir() == tmp_path / "zhifan"


def test_missing_local_app_data_uses_xdg_config_home(monkeypatch, tmp_path):
    _no_home(monkeypatch)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))

    assert config_dir.resolve_config_dir() == tmp_path / "xdg" / "zhifan"


def test_local_app_data_is_preferred_over_xdg_config_home(monkeypatch, tmp_path):
    _no_home(monkeypatch)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))

    assert config_dir.resolve_config_dir() == tmp_path / "local" / "zhifan"


def test_an_empty_app_data_variable_is_not_a_root(monkeypatch, tmp_path):
    _no_home(monkeypatch)
    monkeypatch.setenv("LOCALAPPDATA", "")

    with pytest.raises(config_dir.ConfigDirUnavailable):
        config_dir.resolve_config_dir()


def test_a_temporary_directory_is_never_a_candidate(monkeypatch, tmp_path):
    """Config and credentials must not live in ``%TEMP%`` / ``$TMPDIR``."""
    _no_home(monkeypatch)
    monkeypatch.setenv("TMPDIR", str(tmp_path / "temp"))
    monkeypatch.setenv("TEMP", str(tmp_path / "temp"))
    monkeypatch.setenv("TMP", str(tmp_path / "temp"))

    with pytest.raises(config_dir.ConfigDirUnavailable):
        config_dir.resolve_config_dir()

    assert not any(
        candidate == tmp_path / "temp" / "zhifan"
        for candidate in config_dir.candidate_config_dirs()
    )


def test_the_fallback_directory_survives_until_the_home_directory_returns(
    monkeypatch, tmp_path
):
    """Two launches on one machine must resolve the same directory.

    Launch 1 has no home directory, saves a setting, and so creates the app data
    directory. Launch 2 has its home directory back. It must read launch 1's
    settings, not a fresh ``~/.zhifan``.
    """
    app_data_root = tmp_path / "local"
    _no_home(monkeypatch)
    monkeypatch.setenv("LOCALAPPDATA", str(app_data_root))
    first = config_dir.resolve_config_dir()
    first.mkdir(parents=True)
    (first / "config.json").write_text('{"backendPort": 8010}', encoding="utf-8")

    home = tmp_path / "home"
    home.mkdir()
    _home_is(monkeypatch, home)
    second = config_dir.resolve_config_dir()

    assert second == first
    assert (second / "config.json").read_text(encoding="utf-8") == (
        '{"backendPort": 8010}'
    )


def test_import_time_resolution_does_not_raise_without_any_root(monkeypatch):
    """Import must survive; the process says so and stores nothing in temp."""
    _no_home(monkeypatch)

    resolved = config_dir._import_time_config_dir()

    assert resolved == config_dir.UNAVAILABLE_CONFIG_DIR
    assert not resolved.exists()


@pytest.mark.skipif(os.name != "posix", reason="HOME is the POSIX home variable")
def test_an_empty_home_is_treated_as_missing(monkeypatch, tmp_path):
    """``HOME=""`` makes ``Path.home()`` relative; that is not a home."""
    monkeypatch.setenv("HOME", "")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))

    assert config_dir.resolve_config_dir() == tmp_path / "local" / "zhifan"


def test_an_unwritable_config_dir_fails_the_save_instead_of_moving(
    monkeypatch, tmp_path
):
    """An existing directory is used as-is, even when nobody can write it.

    Resolution answers "where do settings live", not "can I write there". The
    save then fails with the filesystem error instead of silently choosing
    another directory, which is what would split a user's configuration.
    """
    blocker = tmp_path / "blocked"
    blocker.write_text("a file, so mkdir below it cannot succeed", encoding="utf-8")
    unwritable = blocker / "zhifan"
    monkeypatch.setattr("pathlib.Path.home", classmethod(lambda cls: tmp_path / "home"))
    monkeypatch.setattr(config_dir, "CONFIG_DIR", unwritable)
    monkeypatch.setattr(config_dir, "CONFIG_FILE", unwritable / "config.json")
    monkeypatch.setattr(desktop_config_service, "CONFIG_DIR", unwritable)
    monkeypatch.setattr(desktop_config_service, "CONFIG_FILE", unwritable / "config.json")

    # Reading a config that cannot exist yields defaults, not an exception.
    assert desktop_config_service.load_config() == DesktopConfig()
    with pytest.raises(OSError):
        desktop_config_service.save_config(DesktopConfig(backend_port=8011))


def test_provider_credentials_live_under_the_config_dir(monkeypatch, tmp_path):
    """One owner decides where settings and credentials live.

    The credential directory used to be built from ``Path.home()`` in
    ``provider_service``, so a launch without a home directory could save its
    settings in the fallback and still fail on the first credential write.
    """
    from app.services.agent import provider_service

    _no_home(monkeypatch)
    config_root = tmp_path / "local" / "zhifan"
    config_root.mkdir(parents=True)
    monkeypatch.setattr(config_dir, "CONFIG_DIR", config_root)

    service = provider_service.ProviderConfigService(db_path=tmp_path / "db.sqlite3")

    assert service._secret_path("p1") == config_root / "agent-providers" / "p1.json"
