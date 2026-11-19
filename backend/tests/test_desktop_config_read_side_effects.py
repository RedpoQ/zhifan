"""R1-010: reading the desktop config must not write anything.

The legacy-credential migration used to run inside ``load_config()``, so
``GET /api/desktop/config`` wrote the secret store and rewrote config.json.
It now runs through the explicit ``migrate_legacy_credentials()`` entry (wired
into the startup hook in desktop mode). These tests pin both halves: reads have
no side effects, the explicit entry still migrates, and startup survives a
failing migration.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app.main as main
from app.main import app
from app.services import desktop_config_service, review_task_service
from app.services.review_task_service import ReconcileResult

client = TestClient(app)
SECRET = "sk-r1010-secret-should-not-leak"
ENV_NAMES = (
    "DEEPSEEK_API_KEY",
    "DEEPSEEK_BASE_URL",
    "DEEPSEEK_MODEL",
    "ZHIFAN_LLM_API_KEY",
    "ZHIFAN_LLM_BASE_URL",
    "ZHIFAN_LLM_MODEL",
    "ZHIFAN_LLM_ENABLED",
)


@pytest.fixture(autouse=True)
def isolated_desktop_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Point the service at a throwaway config directory; never the real one."""
    config_dir = tmp_path / ".zhifan"
    config_file = config_dir / "config.json"
    monkeypatch.setattr(desktop_config_service, "CONFIG_DIR", config_dir)
    monkeypatch.setattr(desktop_config_service, "CONFIG_FILE", config_file)
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    return config_file


def _write_legacy_config() -> None:
    """A pre-upgrade config.json that still holds the credential in plaintext."""
    desktop_config_service.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    desktop_config_service.CONFIG_FILE.write_text(
        json.dumps(
            {
                "llm": {
                    "api_key": SECRET,
                    "base_url": "https://a.example/v1",
                    "model": "deepseek-chat",
                }
            }
        ),
        encoding="utf-8", newline="\n",
    )


def _snapshot(paths: list[Path]) -> dict[Path, tuple[bool, bytes, int]]:
    """(exists, bytes, mtime_ns) per path: catches writes and rewrites alike."""
    snapshot = {}
    for path in paths:
        if path.exists():
            snapshot[path] = (True, path.read_bytes(), path.stat().st_mtime_ns)
        else:
            snapshot[path] = (False, b"", 0)
    return snapshot


def _tracked_paths() -> list[Path]:
    return [desktop_config_service.CONFIG_FILE, desktop_config_service._secret_file_path()]


# ---------------------------------------------------------------------------
# 1. The read path has no side effects
# ---------------------------------------------------------------------------


def test_get_config_and_status_do_not_write_anything(isolated_desktop_config: Path) -> None:
    _write_legacy_config()
    secret_path = desktop_config_service._secret_file_path()
    before = _snapshot(_tracked_paths())

    response = client.get("/api/desktop/config")
    status = client.get("/api/desktop/config/status")
    providers = client.get("/api/desktop/providers")

    assert response.status_code == 200, response.text
    # Intentional semantic change (provider-config unification): the read answers
    # ``llm`` from the unified provider configuration, so a key that only exists in
    # the legacy file no longer makes it say "configured". The migration entry
    # below still sees the plaintext key, which is what keeps the upgrade usable.
    assert response.json()["llm"]["has_api_key"] is False
    assert response.json()["llm"]["masked_api_key"] is None
    assert SECRET not in response.text
    assert status.json()["has_api_key"] is False
    assert providers.status_code == 200

    # Bytes and mtimes unchanged; the secret store was never created.
    assert _snapshot(_tracked_paths()) == before
    assert not secret_path.exists()
    assert SECRET in desktop_config_service.CONFIG_FILE.read_text(encoding="utf-8")
    assert desktop_config_service.load_config().llm.api_key == SECRET


def test_get_config_does_not_rewrite_a_migrated_configuration(
    isolated_desktop_config: Path,
) -> None:
    """A config that no longer holds the key is not rewritten by reads either."""
    desktop_config_service.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    desktop_config_service.secret_store.save_secret(
        desktop_config_service._secret_file_path(),
        SECRET,
        {"provider": "deepseek", "base_url": "https://a.example/v1"},
    )
    desktop_config_service.CONFIG_FILE.write_text(
        json.dumps({"llm": {"api_key": "", "base_url": "https://a.example/v1"}}),
        encoding="utf-8", newline="\n",
    )
    before = _snapshot(_tracked_paths())

    response = client.get("/api/desktop/config")

    # Projected from the provider configuration (none here), not from the file:
    # the read must not resurrect the retired store as a second fact source.
    assert response.json()["llm"]["has_api_key"] is False
    assert _snapshot(_tracked_paths()) == before


# ---------------------------------------------------------------------------
# 2. The explicit entry still migrates
# ---------------------------------------------------------------------------


def test_explicit_migration_writes_secret_and_blanks_the_config(
    isolated_desktop_config: Path,
) -> None:
    _write_legacy_config()

    migrated = desktop_config_service.migrate_legacy_credentials()

    assert migrated is True
    record = desktop_config_service.secret_store.load_record(
        desktop_config_service._secret_file_path()
    )
    assert record is not None
    assert record.secret == SECRET
    assert record.target == {"provider": "deepseek", "base_url": "https://a.example/v1"}
    text = desktop_config_service.CONFIG_FILE.read_text(encoding="utf-8")
    assert SECRET not in text
    assert json.loads(text)["llm"]["api_key"] == ""
    # The observable state matches the old read-time migration.
    assert desktop_config_service.load_config().llm.api_key == SECRET
    # The legacy store still answers ``load_config``; the read endpoint does not.
    assert client.get("/api/desktop/config").json()["llm"]["has_api_key"] is False


# ---------------------------------------------------------------------------
# 3. Idempotent
# ---------------------------------------------------------------------------


def test_second_migration_is_a_no_op(isolated_desktop_config: Path) -> None:
    _write_legacy_config()
    assert desktop_config_service.migrate_legacy_credentials() is True
    after_first = _snapshot(_tracked_paths())
    secret_text = desktop_config_service._secret_file_path().read_bytes()

    assert desktop_config_service.migrate_legacy_credentials() is False

    assert _snapshot(_tracked_paths()) == after_first
    assert desktop_config_service._secret_file_path().read_bytes() == secret_text


# ---------------------------------------------------------------------------
# 4. Failure paths never block startup and never break reads
# ---------------------------------------------------------------------------


def test_migration_failure_is_logged_and_reads_keep_working(
    isolated_desktop_config: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _write_legacy_config()
    legacy_text = desktop_config_service.CONFIG_FILE.read_text(encoding="utf-8")

    def fail(*args: object, **kwargs: object) -> None:
        raise desktop_config_service.secret_store.SecretStoreError("store unavailable")

    monkeypatch.setattr(desktop_config_service.secret_store, "save_secret", fail)

    with caplog.at_level("WARNING"):
        migrated = desktop_config_service.migrate_legacy_credentials()

    assert migrated is True  # a plaintext key was found and migration was tried
    assert "migration failed" in caplog.text
    assert SECRET not in caplog.text
    # Nothing was written and the read still returns the legacy value.
    assert desktop_config_service.CONFIG_FILE.read_text(encoding="utf-8") == legacy_text
    assert not desktop_config_service._secret_file_path().exists()
    assert desktop_config_service.load_config().llm.api_key == SECRET
    # The legacy store still answers ``load_config``; the read endpoint does not.
    assert client.get("/api/desktop/config").json()["llm"]["has_api_key"] is False


def test_migration_swallows_an_unexpected_failure(
    isolated_desktop_config: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _write_legacy_config()

    def explode(*args: object, **kwargs: object) -> str:
        raise RuntimeError("unexpected migration bug")

    monkeypatch.setattr(desktop_config_service, "_migrate_legacy_credential", explode)

    with caplog.at_level("WARNING"):
        assert desktop_config_service.migrate_legacy_credentials() is False

    assert "migration failed" in caplog.text
    assert desktop_config_service.load_config().llm.api_key == SECRET


# ---------------------------------------------------------------------------
# 5. Startup hook wiring
# ---------------------------------------------------------------------------


@pytest.fixture()
def startup_environment(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Isolate the startup hook: no real database, no env application."""
    calls: list[str] = []
    monkeypatch.setattr(main, "get_default_database_path", lambda: Path("/nonexistent/zhifan.sqlite3"))
    monkeypatch.setattr(main, "init_database", lambda path: Path(path))
    monkeypatch.setattr(
        review_task_service,
        "reconcile_all_review_tasks",
        lambda **kwargs: ReconcileResult(),
    )
    monkeypatch.setattr(
        desktop_config_service, "apply_saved_config_to_env", lambda: calls.append("apply-env")
    )
    return calls


def test_startup_runs_the_migration_in_desktop_mode(
    startup_environment: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    monkeypatch.setenv("ZHIFAN_DESKTOP_MODE", "1")
    monkeypatch.setattr(
        desktop_config_service,
        "migrate_legacy_credentials",
        lambda: calls.append("migrate") or False,
    )

    main._startup_init_database()

    assert calls == ["migrate"]
    # Migration runs before the saved configuration is applied to the process.
    assert startup_environment == ["apply-env"]


def test_startup_does_not_migrate_outside_desktop_mode(
    startup_environment: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    monkeypatch.delenv("ZHIFAN_DESKTOP_MODE", raising=False)
    monkeypatch.setattr(
        desktop_config_service,
        "migrate_legacy_credentials",
        lambda: calls.append("migrate") or False,
    )

    main._startup_init_database()

    # A plain server run must not rewrite the user's ~/.zhifan files.
    assert calls == []
    assert startup_environment == []


def test_startup_survives_a_failing_migration(
    startup_environment: list[str],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("ZHIFAN_DESKTOP_MODE", "1")

    def explode() -> bool:
        raise RuntimeError("migration blew up")

    monkeypatch.setattr(desktop_config_service, "migrate_legacy_credentials", explode)

    with caplog.at_level("WARNING"):
        main._startup_init_database()  # must not raise

    assert "Desktop credential migration failed at startup" in caplog.text
    assert "migration blew up" in caplog.text
    # Startup still applied the saved configuration afterwards.
    assert startup_environment == ["apply-env"]


def test_startup_hook_with_a_real_migration_writes_once(
    startup_environment: list[str],
    isolated_desktop_config: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """End to end: the hook itself performs the migration on a legacy config."""
    _write_legacy_config()
    monkeypatch.setenv("ZHIFAN_DESKTOP_MODE", "1")
    monkeypatch.setattr(desktop_config_service, "apply_saved_config_to_env", lambda: None)

    main._startup_init_database()

    assert json.loads(desktop_config_service.CONFIG_FILE.read_text(encoding="utf-8"))["llm"][
        "api_key"
    ] == ""
    record = desktop_config_service.secret_store.load_record(
        desktop_config_service._secret_file_path()
    )
    assert record is not None and record.secret == SECRET
    assert os.environ.get("ZHIFAN_LLM_API_KEY") in (None, "")
