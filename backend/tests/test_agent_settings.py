"""m0016 ``agent_settings``: the one persisted "which provider is active" fact.

What only a real database can prove:

* the step registers, is repeatable and creates exactly one table;
* the table is single-row by schema (``CHECK(id = 'agent')``), so "global
  selection" cannot quietly become a per-provider flag;
* ``active_provider_id`` is a real foreign key with ``ON DELETE SET NULL``, so
  deleting the active provider clears the selection instead of leaving a
  dangling id (nothing on the delete path writes it by hand);
* the first provider becomes active inside the same transaction that inserts
  it, and a second provider never steals the selection;
* the selection rules themselves are pure: active wins, a single candidate is a
  fallback, two candidates without an active selection are *not* guessed.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app.services.agent.provider_service import (
    ProviderConfigService,
    ProviderDraft,
    ProviderModel,
    ProviderNotFound,
)
from app.services.agent.settings_service import (
    AGENT_SETTINGS_ID,
    AgentSettingsService,
    resolve_selection,
)
from app.services.agent.usage_service import ProviderProfileRegistry
from app.storage import database, migrations
from app.storage.migrations import m0016_agent_settings as m0016


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


@pytest.fixture()
def provider_service(db_path: Path, tmp_path: Path) -> ProviderConfigService:
    return ProviderConfigService(
        db_path=db_path,
        registry=ProviderProfileRegistry(),
        secret_dir=tmp_path / "agent-secrets",
    )


def draft(provider_id: str, **overrides: object) -> ProviderDraft:
    values: dict[str, object] = {
        "id": provider_id,
        "name": provider_id,
        "kind": "api_key",
        "protocol": "openai-compatible",
        "base_url": f"https://{provider_id}.example.invalid/v1",
        "models": (ProviderModel("model-a", "Model A"),),
    }
    values.update(overrides)
    return ProviderDraft(**values)  # type: ignore[arg-type]


def rows(db_path: Path, sql: str, params: tuple = ()) -> list[dict]:
    with closing(sqlite3.connect(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute(sql, params)]


# ---------------------------------------------------------------------------
# Migration
# ---------------------------------------------------------------------------


def test_the_migration_registers_and_creates_only_its_table(db_path: Path) -> None:
    assert m0016.MIGRATION.version in migrations.baseline_and_steps()
    assert m0016.TABLES == ("agent_settings",)
    assert set(m0016.TABLES) <= migrations.created_tables()
    assert rows(db_path, "SELECT name FROM sqlite_master WHERE type='table' AND name='agent_settings';")


def test_the_table_is_single_row_with_a_nullable_foreign_key(db_path: Path) -> None:
    schema = " ".join(m0016.STATEMENTS)

    assert "active_provider_id" in schema
    assert "legacy_desktop_llm_migrated_at" in schema
    assert "ON DELETE SET NULL" in schema
    for column in ("id", "active_provider_id", "legacy_desktop_llm_migrated_at", "updated_at"):
        assert column in {row["name"] for row in rows(db_path, "PRAGMA table_info(agent_settings);")}
    # Single-row is a schema constraint, not a convention.
    with closing(sqlite3.connect(db_path)) as conn:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO agent_settings (id, updated_at) VALUES ('not-agent', '2026-11-13T00:00:00+00:00');"
            )


def test_nothing_is_written_before_the_first_write(db_path: Path) -> None:
    settings = AgentSettingsService(db_path=db_path)

    assert settings.state().active_provider_id is None
    assert settings.state().legacy_migrated_at is None
    assert rows(db_path, "SELECT * FROM agent_settings;") == []


def test_reads_tolerate_a_database_without_the_table(tmp_path: Path) -> None:
    """A capability read must not fail on an old or missing database (invariant 4)."""

    missing = AgentSettingsService(db_path=tmp_path / "absent.sqlite3")
    assert missing.state().active_provider_id is None

    bare = tmp_path / "bare.sqlite3"
    with closing(sqlite3.connect(bare)) as conn:
        conn.execute("CREATE TABLE unrelated (id TEXT PRIMARY KEY);")
    assert AgentSettingsService(db_path=bare).state().active_provider_id is None


# ---------------------------------------------------------------------------
# The active provider is written where it is decided
# ---------------------------------------------------------------------------


def test_the_first_provider_becomes_active_and_the_second_does_not(
    db_path: Path, provider_service: ProviderConfigService
) -> None:
    settings = AgentSettingsService(db_path=db_path)

    provider_service.create(draft("alpha"))
    assert settings.state().active_provider_id == "alpha"

    provider_service.create(draft("beta"))
    assert settings.state().active_provider_id == "alpha"
    assert rows(db_path, "SELECT COUNT(*) AS n FROM agent_settings;")[0]["n"] == 1


def test_the_selection_survives_a_new_service_instance(
    db_path: Path, provider_service: ProviderConfigService
) -> None:
    provider_service.create(draft("alpha"))

    assert AgentSettingsService(db_path=db_path).state().active_provider_id == "alpha"


def test_set_active_is_one_transaction_and_validates_the_provider(
    db_path: Path, provider_service: ProviderConfigService
) -> None:
    provider_service.create(draft("alpha"))
    provider_service.create(draft("beta"))
    settings = AgentSettingsService(db_path=db_path)

    assert settings.set_active("beta") == "beta"
    assert settings.state().active_provider_id == "beta"

    with pytest.raises(ProviderNotFound):
        settings.set_active("missing")
    # A rejected write left the selection and the row count alone.
    assert settings.state().active_provider_id == "beta"
    assert rows(db_path, "SELECT COUNT(*) AS n FROM agent_settings;")[0]["n"] == 1


def test_deleting_the_active_provider_clears_the_selection(
    db_path: Path, provider_service: ProviderConfigService
) -> None:
    provider_service.create(draft("alpha"))
    provider_service.create(draft("beta"))
    settings = AgentSettingsService(db_path=db_path)
    settings.set_active("beta")

    provider_service.delete("beta")

    # The foreign key does the clearing; no request path writes it by hand.
    assert settings.state().active_provider_id is None
    assert settings.state().legacy_migrated_at is None


def test_only_the_single_row_is_addressable(db_path: Path) -> None:
    settings = AgentSettingsService(db_path=db_path)

    settings.set_active(None)

    assert AGENT_SETTINGS_ID == "agent"
    stored = rows(db_path, "SELECT * FROM agent_settings;")
    assert [row["id"] for row in stored] == ["agent"]


# ---------------------------------------------------------------------------
# Selection rules (pure)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("candidates", "active", "selected", "reason"),
    [
        ((), None, None, "no_profile"),
        ((), "alpha", None, "no_profile"),
        (("alpha",), None, "alpha", None),
        (("alpha",), "alpha", "alpha", None),
        (("alpha",), "beta", "alpha", None),
        (("alpha", "beta"), "beta", "beta", None),
        (("alpha", "beta"), None, None, "no_active_provider"),
        (("alpha", "beta", "gamma"), "gamma", "gamma", None),
        (("alpha", "beta"), "delta", None, "no_active_provider"),
    ],
)
def test_resolve_selection_never_guesses_between_candidates(
    candidates: tuple[str, ...], active: str | None, selected: str | None, reason: str | None
) -> None:
    selection = resolve_selection(candidates, active)

    assert selection.selected_provider_id == selected
    assert selection.reason == reason
    assert selection.ready is (selected is not None)
    assert selection.active_provider_id == active
