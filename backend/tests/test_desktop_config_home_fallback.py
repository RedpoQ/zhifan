"""The desktop configuration lives in exactly one directory, even without home.

``app.main`` imports ``desktop_config_service`` at import time, so anything that
raises while this module is imported kills the IPC worker before it can answer
``/health``. ``Path.home()`` raises ``RuntimeError`` when the environment carries
neither ``USERPROFILE`` nor ``HOMEDRIVE``/``HOMEPATH`` — which is what a
launch with a reduced environment passes down, and it used to be an import-time
constant.

A missing variable does not mean the user has no profile: the OS still names the
current user's profile folder, so the fallback asks the OS. That keeps the
directory the same as a normal launch, which matters for a user whose
``~/.zhifan`` already holds ``config.json`` and ``agent-providers/`` — an
app-data or temporary fallback would read and write a second configuration.

These tests pin the one-candidate rule, the OS query, the environment's
precedence (which keeps ``USERPROFILE=<tmp>`` usable as isolation), and the named
failure when neither source answers.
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


def _no_env_home(monkeypatch) -> None:
    monkeypatch.setattr(Path, "home", classmethod(_raise_missing_home))


def _os_profile_is(monkeypatch, path) -> None:
    monkeypatch.setattr(config_dir, "os_profile_dir", lambda: path)


@pytest.fixture(autouse=True)
def _clear_app_data_env(monkeypatch):
    """No test may inherit this machine's app data or temporary roots."""
    for name in ("LOCALAPPDATA", "XDG_CONFIG_HOME", "TMPDIR", "TEMP", "TMP"):
        monkeypatch.delenv(name, raising=False)


def test_config_dir_follows_the_home_directory(monkeypatch, tmp_path):
    home = tmp_path / "home"
    _home_is(monkeypatch, home)

    assert config_dir.resolve_config_dir() == home / ".zhifan"


def test_the_environment_home_wins_over_the_os_profile(monkeypatch, tmp_path):
    """Setting ``USERPROFILE``/``HOME`` still isolates a run.

    The temporary-directory isolation in the docs and in the smoke script works
    by setting the variable, not by deleting it. The OS profile answers only
    when the environment does not.
    """
    home = tmp_path / "home"
    _home_is(monkeypatch, home)
    _os_profile_is(monkeypatch, tmp_path / "real-profile")

    assert config_dir.resolve_config_dir() == home / ".zhifan"


def test_missing_environment_home_uses_the_os_profile(monkeypatch, tmp_path):
    """The stripped-launch case: the OS still names the user's own directory."""
    profile = tmp_path / "profile"
    _no_env_home(monkeypatch)
    _os_profile_is(monkeypatch, profile)

    assert config_dir.resolve_config_dir() == profile / ".zhifan"


def test_a_stripped_launch_and_a_normal_launch_read_one_configuration(
    monkeypatch, tmp_path
):
    """A user with an existing configuration must not lose it on a stripped run.

    Launch 1 has no home directory in its environment and resolves through the
    OS. It saves a setting. Launch 2 has the variable back. Both must use
    ``<profile>/.zhifan``, so launch 2 reads what launch 1 wrote.
    """
    profile = tmp_path / "profile"
    existing = profile / ".zhifan"
    existing.mkdir(parents=True)
    (existing / "config.json").write_text('{"backendPort": 8010}', encoding="utf-8")

    _no_env_home(monkeypatch)
    _os_profile_is(monkeypatch, profile)
    stripped = config_dir.resolve_config_dir()

    _home_is(monkeypatch, profile)
    normal = config_dir.resolve_config_dir()

    assert stripped == normal == existing
    assert (normal / "config.json").read_text(encoding="utf-8") == (
        '{"backendPort": 8010}'
    )


def test_app_data_and_temporary_directories_are_not_candidates(monkeypatch, tmp_path):
    """No second root exists: a stripped launch never invents one elsewhere."""
    _no_env_home(monkeypatch)
    _os_profile_is(monkeypatch, None)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("TEMP", str(tmp_path / "temp"))

    with pytest.raises(config_dir.ConfigDirUnavailable):
        config_dir.resolve_config_dir()

    assert not (tmp_path / "local" / "zhifan").exists()
    assert not (tmp_path / "xdg" / "zhifan").exists()
    assert not (tmp_path / "temp" / "zhifan").exists()


def test_app_data_root_does_not_override_a_resolved_os_profile(monkeypatch, tmp_path):
    """An existing ``%LOCALAPPDATA%\\zhifan`` from an older build is ignored."""
    profile = tmp_path / "profile"
    stale = tmp_path / "local" / "zhifan"
    stale.mkdir(parents=True)
    _no_env_home(monkeypatch)
    _os_profile_is(monkeypatch, profile)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))

    assert config_dir.resolve_config_dir() == profile / ".zhifan"


def test_import_time_resolution_does_not_raise_without_any_root(monkeypatch):
    """Import must survive; the process says so and stores nothing elsewhere."""
    _no_env_home(monkeypatch)
    _os_profile_is(monkeypatch, None)

    resolved = config_dir._import_time_config_dir()

    assert resolved == config_dir.UNAVAILABLE_CONFIG_DIR
    assert not resolved.exists()


def test_a_missing_root_fails_the_config_write_by_name(monkeypatch, tmp_path):
    """With no root, saving fails as ``ConfigDirUnavailable`` and writes nothing.

    The failure has to be recognizable: an ``OSError`` from a made-up path would
    read like a permissions problem, and any silent fallback would be a second
    configuration.
    """
    _no_env_home(monkeypatch)
    _os_profile_is(monkeypatch, None)
    monkeypatch.setattr(config_dir, "CONFIG_DIR", config_dir.UNAVAILABLE_CONFIG_DIR)
    monkeypatch.setattr(config_dir, "CONFIG_FILE", config_dir.UNAVAILABLE_CONFIG_DIR / "config.json")
    monkeypatch.setattr(desktop_config_service, "CONFIG_DIR", config_dir.UNAVAILABLE_CONFIG_DIR)
    monkeypatch.setattr(
        desktop_config_service, "CONFIG_FILE", config_dir.UNAVAILABLE_CONFIG_DIR / "config.json"
    )

    # Reading a configuration that cannot exist yields defaults.
    assert desktop_config_service.load_config() == DesktopConfig()
    with pytest.raises(config_dir.ConfigDirUnavailable):
        desktop_config_service.save_config(DesktopConfig(backend_port=8011))

    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(os.name != "posix", reason="HOME is the POSIX home variable")
def test_an_empty_home_is_treated_as_missing(monkeypatch, tmp_path):
    """``HOME=""`` makes ``Path.home()`` relative; that is not a home."""
    profile = tmp_path / "profile"
    monkeypatch.setenv("HOME", "")
    _os_profile_is(monkeypatch, profile)

    assert config_dir.resolve_config_dir() == profile / ".zhifan"


@pytest.mark.skipif(os.name == "posix", reason="USERPROFILE is the Windows variable")
def test_an_empty_userprofile_is_treated_as_missing(monkeypatch, tmp_path):
    profile = tmp_path / "profile"
    monkeypatch.setenv("USERPROFILE", "")
    _os_profile_is(monkeypatch, profile)

    assert config_dir.resolve_config_dir() == profile / ".zhifan"


def test_a_relative_os_profile_is_not_a_home(monkeypatch):
    """A path the OS cannot make absolute is not usable as a root."""
    platform_query = "_posix_profile_dir" if os.name != "nt" else "_windows_profile_dir"
    monkeypatch.setattr(config_dir, platform_query, lambda: Path("relative"))

    assert config_dir.os_profile_dir() is None


def test_the_windows_profile_folder_id_is_the_profile_known_folder():
    """Pin the GUID bytes: a typo here would resolve a different folder."""
    assert config_dir._guid_bytes(config_dir.FOLDERID_PROFILE) == bytes.fromhex(
        "8f856c5e220e6047" "9afeea3317b67173"
    )
    assert config_dir.CSIDL_PROFILE == 0x0028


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
    settings in one root and fail on the first credential write.
    """
    from app.services.agent import provider_service

    profile = tmp_path / "profile"
    _no_env_home(monkeypatch)
    _os_profile_is(monkeypatch, profile)
    config_root = profile / ".zhifan"
    config_root.mkdir(parents=True)
    monkeypatch.setattr(config_dir, "CONFIG_DIR", config_root)

    service = provider_service.ProviderConfigService(db_path=tmp_path / "db.sqlite3")

    assert service._secret_path("p1") == config_root / "agent-providers" / "p1.json"
