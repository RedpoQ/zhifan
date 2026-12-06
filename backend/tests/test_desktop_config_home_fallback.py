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
precedence (which keeps ``USERPROFILE=<tmp>`` usable as isolation), the named
failure when neither source answers, and the two writes that remove a credential
file (provider delete, explicit clear): with no root they refuse *before* the
row changes, instead of reporting a removal that never happened.

That refusal is about *this row's* credential, so the matrix below says which
row needs the directory at all:

=========================  =============  ==================  ==================
row                        resolved root  delete / clear       outcome
=========================  =============  ==================  ==================
credential_ref                     no     DELETE, PUT clear   503, row + ref + file kept
credential_ref                    yes     DELETE, PUT clear   204/200, row + file gone
keyless                            no     DELETE, PUT clear   204/200, nothing written
keyless                           yes     DELETE, PUT clear   204/200, leftover file removed
unknown id                         no     DELETE              404, nothing written
=========================  =============  ==================  ==================
"""

from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import agent as agent_api
from app.models.desktop_config import DesktopConfig
from app.services import config_dir, desktop_config_service, secret_store
from app.services.agent import wiring
from app.services.agent.wiring import build_services
from app.services.agent_store_sqlite import build_store
from app.storage import database

MODEL = "opencode-go/deepseek-v4.1-flash"
SECRET_VALUE = "sk-test-only-not-a-real-key"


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


def _provider_body(**overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "name": "magpie",
        "kind": "api_key",
        "protocol": "openai-compatible",
        "baseUrl": "http://127.0.0.1:3425/v1",
        "models": [{"id": MODEL, "name": "DeepSeek V4.1 Flash", "maxTokens": 384000}],
    }
    body.update(overrides)
    return body


def _files(root: Path) -> list[str]:
    return sorted(str(path.relative_to(root)) for path in root.rglob("*"))


def _row(db_path: Path, provider_id: str) -> dict[str, object] | None:
    with closing(sqlite3.connect(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        found = conn.execute(
            "SELECT * FROM agent_providers WHERE id = ?", (provider_id,)
        ).fetchone()
    return None if found is None else dict(found)


def _without_any_root(monkeypatch) -> None:
    """The state the blocker describes: neither the environment nor the OS answers."""
    _no_env_home(monkeypatch)
    _os_profile_is(monkeypatch, None)
    monkeypatch.setattr(config_dir, "CONFIG_DIR", config_dir.UNAVAILABLE_CONFIG_DIR)
    monkeypatch.setattr(
        config_dir, "CONFIG_FILE", config_dir.UNAVAILABLE_CONFIG_DIR / "config.json"
    )


@pytest.fixture()
def provider_api(monkeypatch, tmp_path):
    """The production composition and router with their one root under ``tmp_path``.

    ``_secret_dir`` stays unset on purpose: what is under test is the answer of
    the root resolver, not an injected directory. The root is asserted to be the
    fixture's own directory *before* anything is written through it.
    """
    config_root = tmp_path / ".zhifan"
    monkeypatch.setattr(config_dir, "CONFIG_DIR", config_root)
    monkeypatch.setattr(config_dir, "CONFIG_FILE", config_root / "config.json")
    db_path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(db_path)

    services = build_services(store=build_store(db_path), db_path=db_path)
    assert services.providers._secret_dir is None
    credential_path = services.providers._secret_path("magpie")
    assert credential_path.is_relative_to(tmp_path)
    assert credential_path == config_root / "agent-providers" / "magpie.json"

    wiring.configure(services)
    app = FastAPI()
    app.include_router(agent_api.router, prefix="/api")
    try:
        yield SimpleNamespace(
            client=TestClient(app),
            services=services,
            db_path=db_path,
            config_root=config_root,
            credential_file=credential_path,
            tmp_root=tmp_path,
        )
    finally:
        wiring.reset()


def test_a_deleted_credential_never_outlives_its_row(provider_api, monkeypatch, tmp_path):
    """With no root at all, DELETE refuses before it drops the row.

    The row committed and the file was then removed through a directory that
    does not exist, so the removal only logged a warning: the user read "deleted"
    while the credential file stayed in ``~/.zhifan/agent-providers``. The row and
    its reference survive the refusal, nothing is removed, and no directory is
    invented for the missing root.
    """
    created = provider_api.client.post(
        "/api/agent/providers", json=_provider_body(apiKey=SECRET_VALUE)
    )
    assert created.status_code == 201
    assert created.json()["credentialConfigured"] is True
    assert provider_api.credential_file.exists()
    row_before = _row(provider_api.db_path, "magpie")
    assert row_before is not None and row_before["credential_ref"]
    files_before = _files(tmp_path)

    _without_any_root(monkeypatch)
    with pytest.raises(config_dir.ConfigDirUnavailable):
        config_dir.require_agent_credentials_dir()

    deleted = provider_api.client.delete("/api/agent/providers/magpie")

    assert deleted.status_code == 503
    assert deleted.json()["detail"]["code"] == "SOURCE_UNAVAILABLE"
    assert _row(provider_api.db_path, "magpie") == row_before
    assert provider_api.credential_file.exists()
    assert _files(tmp_path) == files_before


def test_a_cleared_credential_never_outlives_its_reference(provider_api, monkeypatch, tmp_path):
    """The explicit clear has the same order, so it refuses the same way."""
    created = provider_api.client.post(
        "/api/agent/providers", json=_provider_body(apiKey=SECRET_VALUE)
    )
    assert created.status_code == 201
    row_before = _row(provider_api.db_path, "magpie")
    files_before = _files(tmp_path)

    _without_any_root(monkeypatch)

    cleared = provider_api.client.put(
        "/api/agent/providers/magpie",
        json=_provider_body(clearCredential=True),
    )

    assert cleared.status_code == 503
    assert cleared.json()["detail"]["code"] == "SOURCE_UNAVAILABLE"
    assert _row(provider_api.db_path, "magpie") == row_before
    assert provider_api.credential_file.exists()
    assert _files(tmp_path) == files_before

    # A read keeps answering: the refusal is a write rule, not a load failure.
    listed = provider_api.client.get("/api/agent/providers")
    assert listed.status_code == 200
    view = listed.json()["providers"][0]
    assert (view["providerId"], view["credentialConfigured"]) == ("magpie", True)


def _keyless(client) -> dict[str, object]:
    """A provider with no credential: a local gateway needs none."""

    created = client.post("/api/agent/providers", json=_provider_body())
    assert created.status_code == 201
    view = created.json()
    assert view["credentialConfigured"] is False
    return view


def _plant_leftover(api, provider_id: str = "magpie") -> Path:
    """A credential file an older version left behind for a now-keyless row.

    The path is asserted to be inside this test's own temporary root *before*
    anything is written through it; nothing here touches a real home directory.
    """

    path = api.config_root / "agent-providers" / f"{provider_id}.json"
    assert path == api.credential_file
    assert path.is_relative_to(api.tmp_root)
    secret_store.save_secret(
        path,
        SECRET_VALUE,
        {"provider": provider_id, "base_url": "http://127.0.0.1:3425/v1"},
    )
    assert path.exists()
    return path


def test_deleting_a_keyless_provider_needs_no_credential_dir(
    provider_api, monkeypatch, tmp_path
):
    """Keyless row, no root: DELETE succeeds and writes nothing anywhere.

    There is no file of this row's own to remove, so a missing root is not a
    reason to refuse. Nothing is guessed either: the credential directory stays
    absent instead of being created under a root this process cannot name.
    """
    _keyless(provider_api.client)
    row_before = _row(provider_api.db_path, "magpie")
    assert row_before is not None and row_before["credential_ref"] is None

    _without_any_root(monkeypatch)
    # The resolver answers with its sentinel, never with a path under this test.
    assert not provider_api.services.providers._secret_path("magpie").is_relative_to(
        tmp_path
    )

    deleted = provider_api.client.delete("/api/agent/providers/magpie")

    assert deleted.status_code == 204
    assert _row(provider_api.db_path, "magpie") is None
    assert not provider_api.config_root.exists()


def test_clearing_a_keyless_provider_needs_no_credential_dir(
    provider_api, monkeypatch, tmp_path
):
    """Keyless row, no root: the explicit clear succeeds and writes nothing."""
    _keyless(provider_api.client)

    _without_any_root(monkeypatch)
    assert not provider_api.services.providers._secret_path("magpie").is_relative_to(
        tmp_path
    )

    cleared = provider_api.client.put(
        "/api/agent/providers/magpie",
        json=_provider_body(clearCredential=True),
    )

    assert cleared.status_code == 200
    assert cleared.json()["credentialConfigured"] is False
    row_after = _row(provider_api.db_path, "magpie")
    assert row_after is not None and row_after["credential_ref"] is None
    assert not provider_api.config_root.exists()


def test_deleting_an_unknown_provider_answers_not_found_without_a_root(
    provider_api, monkeypatch
):
    """An id that does not exist is 404 even when no root resolves.

    The directory question is about a row, so it is asked after the row is found:
    "not configured" must not turn into "storage unavailable".
    """
    _without_any_root(monkeypatch)

    deleted = provider_api.client.delete("/api/agent/providers/absent")

    assert deleted.status_code == 404
    assert deleted.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"
    assert not provider_api.config_root.exists()


@pytest.mark.parametrize("operation", ["delete", "clear"])
def test_an_older_credential_file_is_still_cleaned_up_while_the_root_resolves(
    provider_api, operation
):
    """The control that keeps the cleanup a keyless row used to get.

    A row without a reference still has its name on disk when an older version
    wrote a file for it. While the root resolves, both removals keep deleting
    that leftover; only a missing root makes the file half conditional.
    """
    _keyless(provider_api.client)
    row_before = _row(provider_api.db_path, "magpie")
    assert row_before is not None and row_before["credential_ref"] is None
    leftover = _plant_leftover(provider_api)

    if operation == "delete":
        response = provider_api.client.delete("/api/agent/providers/magpie")
        assert response.status_code == 204
        assert _row(provider_api.db_path, "magpie") is None
    else:
        response = provider_api.client.put(
            "/api/agent/providers/magpie",
            json=_provider_body(clearCredential=True),
        )
        assert response.status_code == 200
        assert _row(provider_api.db_path, "magpie") is not None

    assert not leftover.exists()


def test_the_same_delete_removes_the_file_while_the_root_resolves(provider_api):
    """The control: with a root, DELETE still removes the row and the file."""
    created = provider_api.client.post(
        "/api/agent/providers", json=_provider_body(apiKey=SECRET_VALUE)
    )
    assert created.status_code == 201
    assert provider_api.credential_file.exists()

    deleted = provider_api.client.delete("/api/agent/providers/magpie")

    assert deleted.status_code == 204
    assert _row(provider_api.db_path, "magpie") is None
    assert not provider_api.credential_file.exists()
    assert list((provider_api.config_root / "agent-providers").iterdir()) == []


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
