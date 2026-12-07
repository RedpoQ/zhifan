"""The one-time legacy ``llm`` → provider migration (ADR §5).

The migration is the only place where a request-independent write of the old
desktop configuration happens; everything else must read the provider table.

What these tests pin, in the order the ADR lists them:

* idempotence by the ``legacy_desktop_llm_migrated_at`` mark — not by "the table
  is empty", which would resurrect providers a user deleted on purpose;
* exactly one provider is created, with the mapping the product approved;
* the credential is **copied** (target rebound to the provider id) and the old
  ``config.json`` / ``secrets.json`` keep their bytes, so a rollback to the old
  binary still finds its configuration;
* a foreign file already sitting at the credential path is never overwritten —
  the provider is created without a credential and the log says it needs one;
* a failed commit leaves no row, no mark and no artifact this run wrote.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app.services import config_dir, desktop_config_service, model_access
from app.services.agent import wiring
from app.services.agent.runtime_registry import ConfigurableRuntimeProvider
from app.services.agent.legacy_provider_migration import (
    MIGRATION_FAILED,
    MIGRATION_SKIPPED_ALREADY_MIGRATED,
    MIGRATION_SKIPPED_DISABLED,
    MIGRATION_SKIPPED_NO_LEGACY_CONFIG,
    MIGRATION_SKIPPED_PROVIDERS_EXIST,
    migrate_legacy_desktop_llm,
)
from app.services.agent.memory_store import MemoryAgentStore
from app.services.agent.provider_service import (
    ProviderConfigService,
    ProviderDraft,
    ProviderModel,
)
from app.services.agent.settings_service import AgentSettingsService
from app.services.agent.usage_service import ProviderProfileRegistry
from app.services.agent.wiring import build_services
from app.storage import database
from tests.agent_support import MutableClock
from tests.env_isolation import LEGACY_MODEL_ENV_NAMES

SECRET = "sk-legacy-desktop-key-not-real"
LEGACY_PROVIDER = "deepseek"
LEGACY_BASE_URL = "https://api.example.invalid/v1"
LEGACY_MODEL = "legacy-model-1"


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


@pytest.fixture()
def agent_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolate both credential stores under one throwaway home.

    ``Path.home`` is redirected too, because the production provider service
    derives ``~/.zhifan/agent-providers`` from it; no test may write into the
    developer's real profile.
    """

    home = tmp_path / ".zhifan"
    monkeypatch.setattr(desktop_config_service, "CONFIG_DIR", home)
    monkeypatch.setattr(desktop_config_service, "CONFIG_FILE", home / "config.json")
    # ``_secret_path`` resolves through ``config_dir.CONFIG_DIR`` (bound at import),
    # not through the desktop-config module. Leaving it unpatched makes these tests
    # write credentials into the developer's real ~/.zhifan/agent-providers.
    monkeypatch.setattr(config_dir, "CONFIG_DIR", home)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    for name in LEGACY_MODEL_ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    return home


@pytest.fixture()
def providers(db_path: Path, agent_home: Path) -> ProviderConfigService:
    return ProviderConfigService(
        db_path=db_path,
        registry=ProviderProfileRegistry(),
        clock=MutableClock(),
        secret_dir=agent_home / "agent-providers",
    )


def write_legacy_config(home: Path, *, enabled: bool = True, api_key: str | None = SECRET) -> Path:
    home.mkdir(parents=True, exist_ok=True)
    llm: dict[str, object] = {
        "provider": LEGACY_PROVIDER,
        "base_url": LEGACY_BASE_URL,
        "model": LEGACY_MODEL,
        "enabled": enabled,
    }
    if api_key is not None:
        llm["api_key"] = api_key
    path = home / "config.json"
    path.write_text(
        json.dumps({"llm": llm, "backend_port": 8010}), encoding="utf-8", newline="\n"
    )
    return path


def sha256(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


def settings_rows(db_path: Path) -> list[dict]:
    with closing(sqlite3.connect(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute("SELECT * FROM agent_settings;")]


def provider_rows(db_path: Path) -> list[dict]:
    with closing(sqlite3.connect(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute("SELECT * FROM agent_providers;")]


def _directory_snapshot(directory: Path) -> dict[str, tuple[int, int, int]] | None:
    """Every entry with (inode, size, mtime_ns), so a write+delete is visible."""

    if not directory.exists():
        return None
    return {
        entry.name: (entry.stat().st_ino, entry.stat().st_size, entry.stat().st_mtime_ns)
        for entry in directory.iterdir()
    }


def run_migration(db_path: Path, providers: ProviderConfigService, home: Path):
    return migrate_legacy_desktop_llm(
        db_path=db_path,
        providers=providers,
        clock=MutableClock(),
    )


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


def test_a_configured_legacy_llm_becomes_exactly_one_provider(
    db_path: Path, providers: ProviderConfigService, agent_home: Path
) -> None:
    # The credential reaches the legacy store through its own explicit entry.
    write_legacy_config(agent_home)
    assert desktop_config_service.migrate_legacy_credentials() is True

    outcome = run_migration(db_path, providers, agent_home)

    assert outcome.status == "migrated"
    assert outcome.provider_id == LEGACY_PROVIDER
    rows = provider_rows(db_path)
    assert len(rows) == 1
    row = rows[0]
    assert row["id"] == LEGACY_PROVIDER
    assert row["name"] == "DeepSeek"
    assert row["kind"] == "api_key"
    assert row["protocol"] == "openai-compatible"
    assert row["base_url"] == LEGACY_BASE_URL
    assert json.loads(row["models_json"]) == [{"id": LEGACY_MODEL, "name": LEGACY_MODEL, "maxTokens": None}]
    assert row["current_model_id"] == LEGACY_MODEL
    assert row["credential_ref"] == f"secret:agent/{LEGACY_PROVIDER}"
    # The copy is readable at the provider's own target, with the id rebound.
    from app.services import secret_store

    record = secret_store.load_record(agent_home / "agent-providers" / f"{LEGACY_PROVIDER}.json")
    assert record is not None
    assert record.secret == SECRET
    assert record.target == {"provider": LEGACY_PROVIDER, "base_url": LEGACY_BASE_URL}
    # The first provider is the active one.
    state = AgentSettingsService(db_path=db_path).state()
    assert state.active_provider_id == LEGACY_PROVIDER
    assert state.legacy_migrated_at is not None


def test_the_migrated_row_is_a_profile_the_runtime_accepts(
    db_path: Path, providers: ProviderConfigService, agent_home: Path
) -> None:
    """L2: the migration inserts the row directly, so prove the result validates.

    It bypasses ``ProviderConfigService.create``'s validation on purpose (the row +
    mark must commit together). The inputs are pinned by the legacy enum and the
    normalisation, but a future legacy shape must fail here instead of producing an
    unrunnable provider.
    """

    write_legacy_config(agent_home)
    run_migration(db_path, providers, agent_home)

    # ``profile()`` builds the ProviderProfile the registry hands to a runtime and
    # ``validate()`` is the same check a run performs.
    migrated = providers.get(LEGACY_PROVIDER).profile()
    migrated.validate()
    assert migrated.profile_id == LEGACY_PROVIDER
    assert migrated.model_id == LEGACY_MODEL
    assert migrated.base_url == LEGACY_BASE_URL


def test_the_legacy_files_keep_their_bytes(
    db_path: Path, providers: ProviderConfigService, agent_home: Path
) -> None:
    config_path = write_legacy_config(agent_home)
    assert desktop_config_service.migrate_legacy_credentials() is True
    secrets_path = agent_home / "secrets.json"
    before = (sha256(config_path), sha256(secrets_path))

    run_migration(db_path, providers, agent_home)

    assert (sha256(config_path), sha256(secrets_path)) == before


def test_a_legacy_config_without_a_key_still_migrates(
    db_path: Path, providers: ProviderConfigService, agent_home: Path
) -> None:
    write_legacy_config(agent_home, api_key=None)

    outcome = run_migration(db_path, providers, agent_home)

    assert outcome.status == "migrated"
    rows = provider_rows(db_path)
    assert len(rows) == 1
    # "No credential" is a legal state (local gateway), not a broken migration.
    assert rows[0]["credential_ref"] is None
    assert not (agent_home / "agent-providers" / f"{LEGACY_PROVIDER}.json").exists()


def test_the_migrated_row_declares_its_auth_mode_and_its_origin(
    db_path: Path, providers: ProviderConfigService, agent_home: Path
) -> None:
    """The imported row must not arrive with ``auth_mode`` NULL (#413).

    A NULL means "let the inference decide", so the settings screen could not
    tell a declared key provider from a row written before migration 0023. The
    row and the ``legacy_desktop_llm_migrated_at`` mark are written by the same
    transaction with the same stamp, and that stamp is what the provider list
    reports as the row's ``source``.
    """

    write_legacy_config(agent_home)

    outcome = run_migration(db_path, providers, agent_home)

    assert outcome.status == "migrated"
    assert provider_rows(db_path)[0]["auth_mode"] == "api_key"
    assert provider_rows(db_path)[0]["source"] == "legacy_migration"

    (listed,) = providers.public_views()
    assert listed["source"] == "legacy_migration"


def test_a_later_user_created_provider_is_not_labelled_as_legacy(
    db_path: Path, providers: ProviderConfigService, agent_home: Path
) -> None:
    """Only the row the import wrote carries the import's origin."""

    write_legacy_config(agent_home)
    run_migration(db_path, providers, agent_home)
    providers.create(
        ProviderDraft(
            id="mine",
            name="Mine",
            kind="api_key",
            protocol="openai-compatible",
            base_url="https://api.example.invalid/v1",
            models=(ProviderModel("m1", "m1"),),
            current_model_id="m1",
        )
    )

    mark = AgentSettingsService(db_path=db_path).state().legacy_migrated_at
    assert mark is not None
    listed = {view["providerId"]: view for view in providers.public_views()}

    assert listed[LEGACY_PROVIDER]["source"] == "legacy_migration"
    assert listed["mine"]["source"] == "user"


def test_a_disabled_legacy_provider_is_not_migrated(
    db_path: Path, providers: ProviderConfigService, agent_home: Path
) -> None:
    write_legacy_config(agent_home, enabled=False)

    outcome = run_migration(db_path, providers, agent_home)

    assert outcome.status == MIGRATION_SKIPPED_DISABLED
    assert provider_rows(db_path) == []
    assert AgentSettingsService(db_path=db_path).state().legacy_migrated_at is not None


def test_an_untouched_default_config_is_not_migrated(
    db_path: Path, providers: ProviderConfigService, agent_home: Path
) -> None:
    agent_home.mkdir(parents=True, exist_ok=True)
    (agent_home / "config.json").write_text(
        json.dumps({"llm": {"provider": "deepseek", "enabled": True}}),
        encoding="utf-8",
        newline="\n",
    )

    outcome = run_migration(db_path, providers, agent_home)

    assert outcome.status == MIGRATION_SKIPPED_NO_LEGACY_CONFIG
    assert provider_rows(db_path) == []
    assert AgentSettingsService(db_path=db_path).state().legacy_migrated_at is not None


# ---------------------------------------------------------------------------
# Idempotence and "do not resurrect a deleted provider"
# ---------------------------------------------------------------------------


def test_an_unreadable_legacy_config_can_be_retried(
    db_path: Path, providers: ProviderConfigService, agent_home: Path
) -> None:
    legacy_path = write_legacy_config(agent_home)
    legacy_path.write_text("{", encoding="utf-8")

    assert run_migration(db_path, providers, agent_home).status == MIGRATION_FAILED
    assert provider_rows(db_path) == []
    assert settings_rows(db_path) == []

    write_legacy_config(agent_home)

    assert run_migration(db_path, providers, agent_home).migrated
    assert [row["id"] for row in provider_rows(db_path)] == [LEGACY_PROVIDER]


def test_a_second_start_does_not_create_a_second_provider(
    db_path: Path, providers: ProviderConfigService, agent_home: Path
) -> None:
    write_legacy_config(agent_home)
    run_migration(db_path, providers, agent_home)
    before = settings_rows(db_path)

    outcome = run_migration(db_path, providers, agent_home)

    assert outcome.status == MIGRATION_SKIPPED_ALREADY_MIGRATED
    assert len(provider_rows(db_path)) == 1
    assert settings_rows(db_path) == before


def test_deleted_providers_are_not_resurrected_on_the_next_start(
    db_path: Path, providers: ProviderConfigService, agent_home: Path
) -> None:
    write_legacy_config(agent_home)
    run_migration(db_path, providers, agent_home)
    providers.delete(LEGACY_PROVIDER)
    assert provider_rows(db_path) == []

    outcome = run_migration(db_path, providers, agent_home)

    # The old key is still in secrets.json; the mark is what keeps it dead.
    assert outcome.status == MIGRATION_SKIPPED_ALREADY_MIGRATED
    assert provider_rows(db_path) == []


def test_the_skip_path_never_touches_the_credential_directory(
    db_path: Path, providers: ProviderConfigService, agent_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An already-configured install must not pay a write-then-delete on every start.

    The old order copied the legacy secret and only then discovered that a
    provider existed, so each start wrote a credential file and removed it again;
    a crash in that window left an unreferenced secret copy on disk.
    """

    from app.services.agent.provider_service import ProviderDraft, ProviderModel

    write_legacy_config(agent_home)
    providers.create(
        ProviderDraft(
            id="mine",
            name="mine",
            kind="api_key",
            protocol="openai-compatible",
            base_url="http://127.0.0.1:3425/v1",
            models=(ProviderModel("model-a", "Model A"),),
        )
    )
    directory = agent_home / "agent-providers"
    before = _directory_snapshot(directory)

    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("the skip path must not write a credential file")

    monkeypatch.setattr(
        "app.services.agent.legacy_provider_migration.secret_store.save_secret", forbidden
    )

    outcome = run_migration(db_path, providers, agent_home)

    assert outcome.status == MIGRATION_SKIPPED_PROVIDERS_EXIST
    assert _directory_snapshot(directory) == before
    assert not (directory / f"{LEGACY_PROVIDER}.json").exists()


def test_a_concurrent_start_cannot_delete_the_credential_a_committed_row_references(
    db_path: Path, providers: ProviderConfigService, agent_home: Path
) -> None:
    """H1: the cleanup must not remove a file a committed provider row points at.

    Two processes can pass the "not migrated yet" checks at the same time and both
    write the *same* credential copy (same legacy secret). One commits the row and
    the mark; the other then sees the mark and must leave that file alone. Deleting
    it would leave ``credential_ref`` dangling with the mark set — never retried,
    permanently ``no_credential``.

    The interleaving is produced with the module's own copy/commit helpers (the
    same way the review reproduced it) because two real process starts cannot be
    ordered deterministically in a test.
    """

    from app.services.agent import legacy_provider_migration as migration

    write_legacy_config(agent_home)
    assert desktop_config_service.migrate_legacy_credentials() is True

    # Process B: mark is empty, the target file is absent -> writes the copy.
    target = providers.credential_target(LEGACY_PROVIDER, LEGACY_BASE_URL)
    ref, state, written = migration._copy_credential(
        providers,
        db_path=db_path,
        provider_id=LEGACY_PROVIDER,
        secret=SECRET,
        target=target,
    )
    assert state == migration.CREDENTIAL_COPIED
    assert written is not None

    # Process A: completes the migration (row + mark committed).
    assert run_migration(db_path, providers, agent_home).status == "migrated"
    credential_path = providers.credential_path(LEGACY_PROVIDER)
    digest = sha256(credential_path)

    # Process B: its commit sees the mark and skips -> its cleanup must be a no-op.
    outcome = migration._write_provider_row(
        db_path,
        provider_id=LEGACY_PROVIDER,
        name="DeepSeek",
        base_url=LEGACY_BASE_URL,
        model=LEGACY_MODEL,
        credential_ref=ref,
        stamp="2026-11-13T00:00:00+00:00",
        written=written,
    )
    assert outcome.status == migration.MIGRATION_SKIPPED_ALREADY_MIGRATED
    migration._rollback_credential(
        written, db_path=db_path, provider_id=LEGACY_PROVIDER
    )

    assert sha256(credential_path) == digest
    assert providers.authentication_ready(LEGACY_PROVIDER) is True
    assert providers.get(LEGACY_PROVIDER).credential_ref == f"secret:agent/{LEGACY_PROVIDER}"


def test_an_existing_provider_retires_the_legacy_config_before_deletion(
    db_path: Path,
    providers: ProviderConfigService,
    agent_home: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app import main
    from app.services.agent.provider_connectivity import ProviderConnectivityProbe

    write_legacy_config(agent_home)
    monkeypatch.setenv("ZHIFAN_DESKTOP_MODE", "1")
    monkeypatch.setattr(config_dir, "CONFIG_DIR", agent_home)
    monkeypatch.setattr(main, "get_default_database_path", lambda: db_path)
    monkeypatch.setattr(ProviderConnectivityProbe, "start", lambda self: None)
    providers.create(
        ProviderDraft(
            id="mine",
            name="mine",
            kind="api_key",
            protocol="openai-compatible",
            base_url="http://127.0.0.1:3425/v1",
            models=(ProviderModel("model-a", "Model A"),),
        )
    )
    settings = AgentSettingsService(db_path=db_path)
    assert settings.state().legacy_migrated_at is None

    main.init_app_state()

    assert [row["id"] for row in provider_rows(db_path)] == ["mine"]
    mark = settings.state().legacy_migrated_at
    assert mark is not None
    wiring.get_services().providers.delete("mine")
    assert provider_rows(db_path) == []

    main.init_app_state()

    assert provider_rows(db_path) == []
    assert settings.state().legacy_migrated_at == mark
    assert not providers.credential_path(LEGACY_PROVIDER).exists()


def test_a_provider_created_during_credential_copy_retires_the_legacy_config(
    db_path: Path,
    providers: ProviderConfigService,
    agent_home: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services.agent import legacy_provider_migration as migration

    write_legacy_config(agent_home)
    real_copy = migration._copy_credential

    def create_provider_after_copy(*args, **kwargs):
        copied = real_copy(*args, **kwargs)
        providers.create(
            ProviderDraft(
                id="mine",
                name="mine",
                kind="api_key",
                protocol="openai-compatible",
                base_url="http://127.0.0.1:3425/v1",
                models=(ProviderModel("model-a", "Model A"),),
            )
        )
        return copied

    with monkeypatch.context() as patch:
        patch.setattr(migration, "_copy_credential", create_provider_after_copy)
        outcome = run_migration(db_path, providers, agent_home)

    assert outcome.status == MIGRATION_SKIPPED_PROVIDERS_EXIST
    assert [row["id"] for row in provider_rows(db_path)] == ["mine"]
    assert not providers.credential_path(LEGACY_PROVIDER).exists()
    assert AgentSettingsService(db_path=db_path).state().legacy_migrated_at is not None
    providers.delete("mine")

    assert run_migration(db_path, providers, agent_home).status == MIGRATION_SKIPPED_ALREADY_MIGRATED
    assert provider_rows(db_path) == []


# ---------------------------------------------------------------------------
# Credential copy safety
# ---------------------------------------------------------------------------


def test_a_foreign_file_at_the_credential_path_is_never_overwritten(
    db_path: Path, providers: ProviderConfigService, agent_home: Path
) -> None:
    write_legacy_config(agent_home)
    target = agent_home / "agent-providers" / f"{LEGACY_PROVIDER}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    foreign = "someone-elses-key"
    target.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "backend": "file-0600",
                "target": {"provider": LEGACY_PROVIDER, "base_url": "https://other.example.invalid"},
                "secret": foreign,
            }
        ),
        encoding="utf-8",
        newline="\n",
    )
    before = sha256(target)

    outcome = run_migration(db_path, providers, agent_home)

    assert outcome.status == "migrated"
    assert sha256(target) == before
    rows = provider_rows(db_path)
    assert len(rows) == 1
    # Created, but honestly without a credential: the user must re-enter the key.
    assert rows[0]["credential_ref"] is None
    assert outcome.credential == "needs_reentry"


def test_a_credential_left_by_an_interrupted_attempt_is_reused(
    db_path: Path, providers: ProviderConfigService, agent_home: Path
) -> None:
    """The crash window writes the file before the row; a retry must converge."""

    write_legacy_config(agent_home)
    target = agent_home / "agent-providers" / f"{LEGACY_PROVIDER}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    from app.services import secret_store

    secret_store.save_secret(
        target, SECRET, {"provider": LEGACY_PROVIDER, "base_url": LEGACY_BASE_URL}
    )
    before = sha256(target)

    outcome = run_migration(db_path, providers, agent_home)

    assert outcome.status == "migrated"
    assert sha256(target) == before
    assert provider_rows(db_path)[0]["credential_ref"] == f"secret:agent/{LEGACY_PROVIDER}"


def test_a_failed_commit_leaves_no_row_no_mark_and_no_new_credential(
    db_path: Path, providers: ProviderConfigService, agent_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_legacy_config(agent_home)
    secrets_path = agent_home / "secrets.json"
    assert desktop_config_service.migrate_legacy_credentials() is True
    before = sha256(secrets_path)

    from app.storage import agent_repository as repo

    def explode(*args: object, **kwargs: object) -> None:
        raise sqlite3.OperationalError("disk full")

    monkeypatch.setattr(repo, "insert_agent_provider", explode)

    outcome = run_migration(db_path, providers, agent_home)

    assert outcome.status == "failed"
    assert provider_rows(db_path) == []
    assert settings_rows(db_path) == []
    # Only this run's artifact is rolled back; the legacy store is untouched.
    assert not (agent_home / "agent-providers" / f"{LEGACY_PROVIDER}.json").exists()
    assert sha256(secrets_path) == before


# ---------------------------------------------------------------------------
# Startup wiring
# ---------------------------------------------------------------------------


def test_desktop_startup_does_not_export_a_legacy_key(
    db_path: Path, agent_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app import main
    from app.services.agent.provider_connectivity import ProviderConnectivityProbe

    write_legacy_config(agent_home)
    monkeypatch.setenv("ZHIFAN_DESKTOP_MODE", "1")
    monkeypatch.setattr(main, "get_default_database_path", lambda: db_path)
    monkeypatch.setattr(ProviderConnectivityProbe, "start", lambda self: None)

    main.init_app_state()

    assert model_access.resolve().provenance == LEGACY_PROVIDER
    exported = [name for name in ("DEEPSEEK_API_KEY", "ZHIFAN_LLM_API_KEY") if name in os.environ]
    assert exported == []


def test_deleted_provider_key_is_not_restored_from_the_legacy_copy_on_restart(
    db_path: Path, agent_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app import main
    from app.services.agent.provider_connectivity import ProviderConnectivityProbe

    write_legacy_config(agent_home)
    monkeypatch.setenv("ZHIFAN_DESKTOP_MODE", "1")
    monkeypatch.setattr(main, "get_default_database_path", lambda: db_path)
    monkeypatch.setattr(ProviderConnectivityProbe, "start", lambda self: None)
    main.init_app_state()
    services = wiring.get_services()
    config = services.providers.get(LEGACY_PROVIDER)
    services.providers.update(
        config.id,
        ProviderDraft(
            id=config.id,
            name=config.name,
            kind=config.kind,
            protocol=config.protocol,
            base_url=config.base_url,
            models=config.models,
            current_model_id=config.current_model_id,
            clear_credential=True,
        ),
    )
    for name in ("DEEPSEEK_API_KEY", "ZHIFAN_LLM_API_KEY"):
        monkeypatch.delenv(name, raising=False)

    main.init_app_state()

    assert model_access.resolve().reason == "no_credential"
    exported = [name for name in ("DEEPSEEK_API_KEY", "ZHIFAN_LLM_API_KEY") if name in os.environ]
    assert exported == []


def test_disabled_legacy_file_cannot_disable_a_current_provider(
    db_path: Path, agent_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app import main
    from app.services.agent.provider_connectivity import ProviderConnectivityProbe

    write_legacy_config(agent_home, enabled=False)
    monkeypatch.setenv("ZHIFAN_DESKTOP_MODE", "1")
    monkeypatch.setattr(main, "get_default_database_path", lambda: db_path)
    monkeypatch.setattr(ProviderConnectivityProbe, "start", lambda self: None)
    main.init_app_state()
    wiring.get_services().providers.create(
        ProviderDraft(
            id="current",
            name="current",
            kind="api_key",
            protocol="openai-compatible",
            base_url="https://current.invalid/v1",
            models=(ProviderModel("current-model", "Current model"),),
            credential="sk-test-not-a-real-key",
        )
    )

    assert model_access.resolve().reason is None


def test_the_migration_is_not_run_outside_desktop_mode(
    db_path: Path, agent_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.main as main

    write_legacy_config(agent_home)
    monkeypatch.delenv("ZHIFAN_DESKTOP_MODE", raising=False)
    monkeypatch.setattr(main, "get_default_database_path", lambda: db_path)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)

    main.init_app_state()

    assert provider_rows(db_path) == []


def test_startup_runs_the_migration_after_the_credential_migration(
    db_path: Path, agent_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.main as main
    from app.services.agent.provider_connectivity import ProviderConnectivityProbe

    write_legacy_config(agent_home)
    monkeypatch.setenv("ZHIFAN_DESKTOP_MODE", "1")
    monkeypatch.setattr(main, "get_default_database_path", lambda: db_path)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    # Startup also schedules the connectivity probe, which is a real outbound
    # ``GET /models``. This test owns the migration, not the network.
    monkeypatch.setattr(ProviderConnectivityProbe, "start", lambda self: None)
    calls: list[str] = []
    real_migrate = desktop_config_service.migrate_legacy_credentials

    def record() -> bool:
        calls.append("credentials")
        return real_migrate()

    monkeypatch.setattr(desktop_config_service, "migrate_legacy_credentials", record)

    main.init_app_state()

    assert calls == ["credentials"]
    rows = provider_rows(db_path)
    assert len(rows) == 1
    assert rows[0]["credential_ref"] == f"secret:agent/{LEGACY_PROVIDER}"
    # The wired registry sees the new provider without a restart.
    services = wiring.peek_services()
    assert services is not None
    assert [profile.profile_id for profile in services.profiles.list()] == [LEGACY_PROVIDER]
