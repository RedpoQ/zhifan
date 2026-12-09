"""An installed app must not keep learning data where an uninstall deletes it.

The NSIS uninstaller removes the install directory outright
(`RMDir /r "$INSTDIR"`), and the data root used to be `<install>/data`. A user
who uninstalled - or a future build that reinstalled into a clean directory -
lost notes, review history and documents without asking for it.

Acceptance, one test per fact:

1. installed layout (an `Uninstall.exe` beside the executable) -> the data root
   lives in the user profile, outside the install directory;
2. portable layout (no marker) -> unchanged, data beside the executable;
3. the previous location is still reported by the empty-database guard, so an
   existing install's data is named rather than silently ignored.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.storage import data_root, database
from app.storage.database import (
    EMPTY_DATABASE_OVERRIDE_ENV,
    EmptyDatabaseStartupError,
    guard_missing_database_startup,
    installed_data_dir,
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("ZHIFAN_IPC_DATA_DIR", raising=False)
    monkeypatch.delenv(EMPTY_DATABASE_OVERRIDE_ENV, raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))


def _installed_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A package root that looks installed, with `package_root` pointed at it."""
    root = tmp_path / "Programs" / "知返"
    root.mkdir(parents=True)
    (root / data_root.INSTALLED_MARKER).write_bytes(b"MZ")
    monkeypatch.setattr(database, "package_root", lambda: root)
    monkeypatch.setattr(data_root, "package_root", lambda: root)
    return root


def test_an_installed_app_keeps_data_in_the_user_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _installed_root(tmp_path, monkeypatch)

    resolved = database.resolve_data_root(root)

    assert resolved == tmp_path / "roaming" / data_root.APP_DATA_DIR_NAME / "data"
    assert root / "data" not in resolved.parents


def test_a_portable_package_keeps_data_beside_the_executable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "zhifan-v0.2-alpha.2-windows-x64-portable"
    root.mkdir(parents=True)
    monkeypatch.setattr(database, "package_root", lambda: root)
    monkeypatch.setattr(data_root, "package_root", lambda: root)

    assert installed_data_dir(root) is None
    assert database.resolve_data_root(root) == root / "data"


def test_the_guard_names_data_left_in_the_install_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A build from before this rule kept its database at `<install>/data`.

    The guard does not migrate (it never has), but it must name that directory
    instead of letting the app create an empty database beside the profile.
    """
    root = _installed_root(tmp_path, monkeypatch)
    old_data = root / "data"
    (old_data / "index").mkdir(parents=True)
    (old_data / "index" / "zhifan.sqlite3").write_bytes(b"SQLite format 3\x00")

    target = database.resolve_data_root(root) / "index" / "zhifan.sqlite3"
    assert target == tmp_path / "roaming" / data_root.APP_DATA_DIR_NAME / "data" / "index" / "zhifan.sqlite3"

    with pytest.raises(EmptyDatabaseStartupError) as caught:
        guard_missing_database_startup(target)

    assert str(old_data) in str(caught.value)
