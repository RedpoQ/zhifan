"""Persisted Agent provider configuration, credentials and prices.

What only a real database and a real secret store can prove:

* migration 0015 registers, is repeatable, and the schema rejects a kind /
  protocol the service would never write;
* a provider survives a restart because the registry is a projection of the
  table, and a delete removes it from the registry in the same operation;
* a credential is written to ``secret_store`` once, never into the provider row,
  and a provider may legally have none (a local gateway needs no key);
* the stored per-million price becomes the accounting per-1k price in exactly
  one conversion, with the factor asserted (a 1000x slip would make every cost
  silently wrong).
"""

from __future__ import annotations

import json
import sqlite3
import stat
from contextlib import closing
from pathlib import Path

import pytest

from app.services import secret_store
from app.services.agent.provider_service import (
    CREDENTIAL_REQUIRES_REENTRY,
    PROVIDER_KINDS,
    ProviderConfigService,
    ProviderConflict,
    ProviderDraft,
    ProviderInvalid,
    ProviderModel,
    ProviderNotFound,
    price_entry_from_row,
)
from app.services.agent.usage_service import (
    SUPPORTED_PROTOCOLS,
    ProviderProfileRegistry,
    estimate_cost,
)
from app.storage import database, migrations
from app.storage.migrations import m0015_agent_providers as m0015

SECRET_VALUE = "sk-test-only-not-a-real-key"
MODEL = "opencode-go/deepseek-v4.1-flash"


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


@pytest.fixture()
def service(db_path: Path, tmp_path: Path) -> ProviderConfigService:
    return ProviderConfigService(
        db_path=db_path, registry=ProviderProfileRegistry(), secret_dir=tmp_path / "secrets"
    )


def draft(**overrides: object) -> ProviderDraft:
    values: dict[str, object] = {
        "id": "magpie",
        "name": "magpie",
        "kind": "subscription",
        "protocol": "openai-compatible",
        "base_url": "http://127.0.0.1:3425/v1",
        "models": (ProviderModel(MODEL, "DeepSeek V4.1 Flash", 384000),),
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


def test_the_migration_registers_and_creates_only_its_tables(db_path: Path) -> None:
    version = m0015.MIGRATION.version
    assert version in migrations.baseline_and_steps()
    assert m0015.TABLES == ("agent_providers", "agent_model_prices")
    assert set(m0015.TABLES) <= migrations.created_tables()
    ledger = [row["version"] for row in rows(db_path, "SELECT version FROM schema_migrations")]
    assert version in ledger


def test_the_migration_is_repeatable_and_idempotent(db_path: Path) -> None:
    before = rows(db_path, "SELECT version, checksum FROM schema_migrations ORDER BY version")

    database.init_database(db_path)
    database.init_database(db_path)

    after = rows(db_path, "SELECT version, checksum FROM schema_migrations ORDER BY version")
    assert after == before


def test_the_schema_pins_the_runtime_enums(db_path: Path) -> None:
    """The CHECK lists are written literally; they must match the runtime sets."""

    schema = " ".join(m0015.STATEMENTS)
    for kind in PROVIDER_KINDS:
        assert f"'{kind}'" in schema
    for protocol in SUPPORTED_PROTOCOLS:
        assert f"'{protocol}'" in schema

    # And the database really refuses a value outside them (a raw insert, i.e.
    # something the service would never write).
    with closing(sqlite3.connect(db_path)) as conn:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO agent_providers (id, name, kind, protocol, base_url, "
                "models_json, created_at, updated_at) VALUES "
                "('p', 'p', 'oauth', 'openai-compatible', 'http://x', '[]', 't', 't')"
            )


def test_prices_are_deleted_with_their_provider(service: ProviderConfigService, db_path: Path) -> None:
    service.create(draft())
    service.set_price(
        "magpie",
        model_id=MODEL,
        input_per_mtok=1.0,
        output_per_mtok=2.0,
        currency="USD",
        price_version="v1",
    )

    service.delete("magpie")

    assert rows(db_path, "SELECT * FROM agent_model_prices") == []


# ---------------------------------------------------------------------------
# CRUD + registry projection
# ---------------------------------------------------------------------------


def test_a_created_provider_is_persisted_and_mirrored_in_the_registry(
    service: ProviderConfigService,
) -> None:
    created = service.create(draft())

    assert created.id == "magpie"
    assert created.current_model_id == MODEL
    assert service.get("magpie").models[0].max_tokens == 384000
    # A new instance sees the same fact: persistence, not process memory.
    reopened = ProviderConfigService(db_path=service._db_path, registry=ProviderProfileRegistry())
    assert [config.id for config in reopened.list()] == ["magpie"]

    profile = service.registry.get("magpie")
    assert profile.model_id == MODEL
    # The current model's maxTokens becomes the run's max_output_tokens.
    assert profile.max_output_tokens == 384000


def test_a_duplicate_id_is_a_conflict_not_a_silent_overwrite(
    service: ProviderConfigService,
) -> None:
    service.create(draft(name="magpie"))

    with pytest.raises(ProviderConflict) as excinfo:
        service.create(draft(name="something else", base_url="http://other:1/v1"))

    assert excinfo.value.code == "REVISION_CONFLICT"
    # The original row is untouched.
    assert service.get("magpie").base_url == "http://127.0.0.1:3425/v1"


def test_update_replaces_configuration_and_the_registry_follows(
    service: ProviderConfigService,
) -> None:
    service.create(draft())

    updated = service.update(
        "magpie",
        draft(
            name="magpie-local",
            base_url="http://127.0.0.1:9999/v1",
            models=(ProviderModel(MODEL, "renamed", 1024),),
        ),
    )

    assert updated.base_url == "http://127.0.0.1:9999/v1"
    profile = service.registry.get("magpie")
    assert profile.base_url == "http://127.0.0.1:9999/v1"
    assert profile.max_output_tokens == 1024


def test_update_and_delete_report_a_missing_provider(
    service: ProviderConfigService,
) -> None:
    with pytest.raises(ProviderNotFound) as excinfo:
        service.update("nope", draft(id="nope"))
    assert excinfo.value.code == "RESOURCE_NOT_FOUND"

    with pytest.raises(ProviderNotFound):
        service.delete("nope")

    with pytest.raises(ProviderNotFound):
        service.get("nope")


def test_delete_removes_it_from_the_registry(service: ProviderConfigService) -> None:
    service.create(draft(model_id=None) if False else draft())
    assert service.registry.list()

    service.delete("magpie")

    assert service.registry.list() == ()
    assert service.list() == ()


@pytest.mark.parametrize(
    "overrides",
    [
        {"kind": "oauth"},
        {"protocol": "anthropic-messages"},
        {"name": "   "},
        {"models": ()},
        {"current_model_id": "not-in-the-catalog"},
        {"models": (ProviderModel(MODEL, "a"), ProviderModel(MODEL, "b"))},
        {"credential": "  "},
        {"credential": "value", "clear_credential": True},
    ],
)
def test_invalid_configuration_is_rejected(
    service: ProviderConfigService, overrides: dict
) -> None:
    with pytest.raises(ProviderInvalid):
        service.create(draft(**overrides))
    assert service.list() == ()


# ---------------------------------------------------------------------------
# Credentials
# ---------------------------------------------------------------------------


def test_a_credential_is_stored_once_outside_the_row(
    service: ProviderConfigService, db_path: Path, tmp_path: Path
) -> None:
    created = service.create(draft(credential=SECRET_VALUE))

    assert created.credential_ref == "secret:agent/magpie"
    view = created.public_view()
    assert view["credentialConfigured"] is True
    assert view["credentialMasked"] == "••••••••"
    assert SECRET_VALUE not in json.dumps(view, ensure_ascii=False)

    stored = tmp_path / "secrets" / "magpie.json"
    assert stored.is_file()
    assert stat.S_IMODE(stored.stat().st_mode) == 0o600
    assert secret_store.load_secret(stored) == SECRET_VALUE
    # The value is nowhere in the database.
    everything = json.dumps(
        rows(db_path, "SELECT * FROM agent_providers"), ensure_ascii=False, default=str
    )
    assert SECRET_VALUE not in everything
    assert "secret:agent/magpie" in everything


def test_a_provider_without_a_credential_is_legal(
    service: ProviderConfigService, tmp_path: Path
) -> None:
    created = service.create(draft())

    assert created.credential_ref is None
    assert created.public_view()["credentialConfigured"] is False
    assert created.profile().credential_ref == ""
    assert not (tmp_path / "secrets" / "magpie.json").exists()


def test_update_keeps_the_credential_unless_told_otherwise(
    service: ProviderConfigService, tmp_path: Path
) -> None:
    service.create(draft(credential=SECRET_VALUE))

    kept = service.update("magpie", draft(name="renamed"))
    assert kept.credential_ref == "secret:agent/magpie"
    assert secret_store.load_secret(tmp_path / "secrets" / "magpie.json") == SECRET_VALUE

    cleared = service.update("magpie", draft(name="renamed", clear_credential=True))
    assert cleared.credential_ref is None
    assert not (tmp_path / "secrets" / "magpie.json").exists()


def test_a_stored_credential_is_bound_to_its_endpoint(
    service: ProviderConfigService, tmp_path: Path
) -> None:
    service.create(draft(credential=SECRET_VALUE))

    # The state earlier builds left behind: the file is bound to another endpoint
    # than the row's. It must not be read back for the address the row names.
    secret_store.save_secret(
        tmp_path / "secrets" / "magpie.json",
        SECRET_VALUE,
        service.credential_target("magpie", "http://elsewhere:1/v1"),
    )

    assert service.resolve_credential("magpie", base_url="http://elsewhere:1/v1").secret == SECRET_VALUE
    assert service.resolve_credential("magpie", base_url="http://127.0.0.1:3425/v1").secret is None


def test_moving_the_endpoint_requires_the_key_again(
    service: ProviderConfigService, db_path: Path, tmp_path: Path
) -> None:
    """A silent endpoint move used to leave a key nothing would ever send.

    The row kept its ``credential_ref`` while the secret file stayed bound to the
    old target, so every request went out without ``Authorization`` and the
    provider answered 401 - which reads as "the key is wrong" (#75/#153).
    """

    service.create(draft(credential=SECRET_VALUE))

    with pytest.raises(ProviderInvalid) as excinfo:
        service.update("magpie", draft(base_url="http://elsewhere:1/v1"))

    assert excinfo.value.code == "MODEL_CAPABILITY_UNSUPPORTED"
    assert excinfo.value.detail["reason"] == CREDENTIAL_REQUIRES_REENTRY
    assert excinfo.value.detail["field"] == "apiKey"
    assert SECRET_VALUE not in str(excinfo.value)
    # Nothing was written and nothing was overwritten.
    assert rows(db_path, "SELECT base_url FROM agent_providers") == [
        {"base_url": "http://127.0.0.1:3425/v1"}
    ]
    assert service.get("magpie").credential_ref == "secret:agent/magpie"
    assert secret_store.load_secret(tmp_path / "secrets" / "magpie.json") == SECRET_VALUE
    assert service.resolve_credential("magpie", base_url="http://127.0.0.1:3425/v1").secret == SECRET_VALUE

    # Re-entering the key is the way through, and it binds to the new address.
    moved = service.update(
        "magpie", draft(base_url="http://elsewhere:1/v1", credential="sk-second")
    )
    assert moved.base_url == "http://elsewhere:1/v1"
    assert service.resolve_credential("magpie", base_url="http://elsewhere:1/v1").secret == "sk-second"
    assert service.resolve_credential("magpie", base_url="http://127.0.0.1:3425/v1").secret is None


def test_a_rejected_credential_write_does_not_leave_a_provider(
    service: ProviderConfigService, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_args, **_kwargs):
        raise secret_store.SecretStoreError("credential file could not be written")

    monkeypatch.setattr(secret_store, "save_secret", boom)

    with pytest.raises(ProviderInvalid):
        service.create(draft(credential=SECRET_VALUE))

    assert service.list() == ()


# ---------------------------------------------------------------------------
# Prices
# ---------------------------------------------------------------------------


def test_the_price_unit_is_converted_in_exactly_one_place(
    service: ProviderConfigService,
) -> None:
    service.create(draft())
    service.set_price(
        "magpie",
        model_id=MODEL,
        input_per_mtok=0.25,
        output_per_mtok=1.50,
        currency="USD",
        price_version="2026-11-13",
    )

    entry = service.lookup("magpie", MODEL)

    assert entry is not None
    # 0.25 per million tokens is 0.00025 per thousand.
    assert entry.input_per_1k == pytest.approx(0.00025)
    assert entry.output_per_1k == pytest.approx(0.0015)
    assert (entry.currency, entry.price_version) == ("USD", "2026-11-13")
    # The end-to-end number: 2000 prompt + 1000 completion tokens.
    assert estimate_cost(entry, 2000, 1000) == pytest.approx(0.0005 + 0.0015)


def test_a_price_row_maps_to_per_1k_without_drifting() -> None:
    entry = price_entry_from_row(
        {
            "provider_id": "p",
            "model_id": "m",
            "input_per_mtok": 3.0,
            "output_per_mtok": 15.0,
            "currency": "USD",
            "price_version": "v",
        }
    )
    assert entry.input_per_1k == pytest.approx(0.003)
    assert entry.output_per_1k == pytest.approx(0.015)


def test_no_price_row_means_no_cost(service: ProviderConfigService) -> None:
    service.create(draft())

    assert service.lookup("magpie", MODEL) is None
    # A price for another model of the same provider is not reused.
    service.set_price(
        "magpie",
        model_id="other-model",
        input_per_mtok=1.0,
        output_per_mtok=1.0,
        currency="USD",
        price_version="v1",
    )
    assert service.lookup("magpie", MODEL) is None


def test_prices_can_be_replaced_and_deleted(service: ProviderConfigService) -> None:
    service.create(draft())
    service.set_price(
        "magpie",
        model_id=MODEL,
        input_per_mtok=1.0,
        output_per_mtok=2.0,
        currency="USD",
        price_version="v1",
    )
    service.set_price(
        "magpie",
        model_id=MODEL,
        input_per_mtok=3.0,
        output_per_mtok=4.0,
        currency="CNY",
        price_version="v2",
    )

    prices = service.list_prices("magpie")
    assert [(price.currency, price.price_version) for price in prices] == [("CNY", "v2")]

    service.delete_price("magpie", MODEL)

    assert service.list_prices("magpie") == ()
    with pytest.raises(ProviderNotFound):
        service.delete_price("magpie", MODEL)


def test_a_price_for_an_unknown_provider_is_rejected(service: ProviderConfigService) -> None:
    with pytest.raises(ProviderNotFound):
        service.set_price(
            "nope",
            model_id=MODEL,
            input_per_mtok=1.0,
            output_per_mtok=2.0,
            currency="USD",
            price_version="v1",
        )


@pytest.mark.parametrize(
    "kwargs",
    [
        {"input_per_mtok": -1.0},
        {"output_per_mtok": "1.5"},
        {"currency": "  "},
        {"price_version": ""},
        {"model_id": ""},
    ],
)
def test_invalid_prices_are_rejected(service: ProviderConfigService, kwargs: dict) -> None:
    service.create(draft())
    values = {
        "model_id": MODEL,
        "input_per_mtok": 1.0,
        "output_per_mtok": 2.0,
        "currency": "USD",
        "price_version": "v1",
    }
    values.update(kwargs)

    with pytest.raises(ProviderInvalid):
        service.set_price("magpie", **values)


def test_a_broken_database_means_unpriced_not_an_exception(tmp_path: Path) -> None:
    service = ProviderConfigService(db_path=tmp_path / "missing" / "zhifan.sqlite3")

    assert service.lookup("magpie", MODEL) is None


# ---------------------------------------------------------------------------
# Assembly: a persisted provider drives a real run and its cost
# ---------------------------------------------------------------------------


def test_a_persisted_provider_drives_a_run_and_its_cost(db_path: Path, tmp_path: Path) -> None:
    """The whole chain, through the composition root the app uses at startup.

    provider row -> registry projection -> run snapshot -> provider_call row ->
    stored price -> estimated cost. Before this slice the registry was empty and
    the price argument was never filled, so this test could not exist.
    """

    from app.services.agent.fake_runtime import FakeRuntime, ScriptedEvent
    from app.services.agent.runtime_adapter import EventType, FinishReason, RuntimeOutcome
    from app.services.agent.wiring import build_services
    from app.services.agent_store_sqlite import build_store

    services = build_services(store=build_store(db_path), db_path=db_path)
    services.providers._secret_dir = tmp_path / "secrets"
    services.providers.create(draft())
    services.providers.set_price(
        "magpie",
        model_id=MODEL,
        input_per_mtok=1.0,
        output_per_mtok=2.0,
        currency="USD",
        price_version="v1",
    )
    runtime = FakeRuntime(
        script=[
            ScriptedEvent(
                EventType.USAGE,
                {"prompt_tokens": 1000, "completion_tokens": 500, "total_tokens": 1500},
            )
        ],
        # A completed run must carry an answer (F1): the accounting subject here
        # is the provider call, so give it the text it always should have had.
        outcome=RuntimeOutcome(finish_reason=FinishReason.COMPLETED, final_response="ok"),
    )
    services.runtimes.register(runtime)

    snapshot = services.profiles.snapshot("magpie")
    conversation = services.conversations.create(title="provider assembly")
    run = services.runs.create_run(
        conversation_id=conversation.id,
        user_input="x",
        runtime_kind=runtime.kind,
        config=snapshot,
    )
    finished = services.runs.start_run(run.id, adapter=runtime)

    calls = services.store.list_provider_calls(finished.id)
    assert len(calls) == 1
    call = calls[0]
    assert call.status == "ok"
    assert (call.provider_profile_id, call.model_id) == ("magpie", MODEL)
    assert (call.prompt_tokens, call.completion_tokens) == (1000, 500)
    # 1.0/Mtok input + 2.0/Mtok output: 1000 tokens = 0.001, 500 = 0.001.
    assert call.cost_estimate == pytest.approx(0.002)
    assert (call.cost_currency, call.price_version) == ("USD", "v1")
    assert services.usage.summary(finished.id)["cost"] == pytest.approx(0.002)


def test_a_run_without_a_configured_price_reports_no_cost(db_path: Path, tmp_path: Path) -> None:
    from app.services.agent.fake_runtime import FakeRuntime, ScriptedEvent
    from app.services.agent.runtime_adapter import EventType, FinishReason, RuntimeOutcome
    from app.services.agent.wiring import build_services
    from app.services.agent_store_sqlite import build_store

    services = build_services(store=build_store(db_path), db_path=db_path)
    services.providers._secret_dir = tmp_path / "secrets"
    services.providers.create(draft())
    runtime = FakeRuntime(
        script=[
            ScriptedEvent(
                EventType.USAGE,
                {"prompt_tokens": 1000, "completion_tokens": 500, "total_tokens": 1500},
            )
        ],
        # A completed run must carry an answer (F1): the accounting subject here
        # is the provider call, so give it the text it always should have had.
        outcome=RuntimeOutcome(finish_reason=FinishReason.COMPLETED, final_response="ok"),
    )
    services.runtimes.register(runtime)
    conversation = services.conversations.create(title="unpriced")
    run = services.runs.create_run(
        conversation_id=conversation.id,
        user_input="x",
        runtime_kind=runtime.kind,
        config=services.profiles.snapshot("magpie"),
    )
    finished = services.runs.start_run(run.id, adapter=runtime)

    call = services.store.list_provider_calls(finished.id)[0]
    # Tokens were measured; the cost is unknown, not zero.
    assert call.total_tokens == 1500
    assert call.cost_estimate is None
    summary = services.usage.summary(finished.id)
    assert summary["cost"] is None
    assert summary["unpricedCalls"] == 1
    assert summary["pricedCalls"] == 0


def test_a_failed_commit_does_not_leave_an_orphan_credential(
    service: ProviderConfigService, tmp_path: Path
) -> None:
    path = tmp_path / "secrets" / "magpie.json"
    service.create(draft())

    # Simulate the row write failing after the credential file was already in
    # place: the named artifact must be cleaned up (ARCHITECTURE_CONTRACT §6).
    import app.services.agent.provider_service as provider_module

    original = provider_module.repo.insert_agent_provider

    def boom(*args, **kwargs):
        raise sqlite3.IntegrityError("simulated write failure")

    provider_module.repo.insert_agent_provider = boom
    try:
        with pytest.raises(ProviderInvalid):
            service.create(named_draft(credential=SECRET_VALUE))
    finally:
        provider_module.repo.insert_agent_provider = original

    assert not path.exists()
    assert [config.id for config in service.list()] == ["magpie"]


def test_a_failed_update_restores_the_previous_credential(
    service: ProviderConfigService, tmp_path: Path
) -> None:
    service.create(draft(credential=SECRET_VALUE))
    path = tmp_path / "secrets" / "magpie.json"

    import app.services.agent.provider_service as provider_module

    original = provider_module.repo.update_agent_provider

    def boom(*args, **kwargs):
        raise sqlite3.IntegrityError("simulated write failure")

    provider_module.repo.update_agent_provider = boom
    try:
        with pytest.raises(ProviderInvalid):
            service.update("magpie", draft(credential="sk-second-value", name="renamed"))
    finally:
        provider_module.repo.update_agent_provider = original

    # The row still references the old credential, so the old value is back.
    assert service.get("magpie").credential_ref == "secret:agent/magpie"
    assert secret_store.load_secret(path) == SECRET_VALUE


def named_draft(**overrides: object):
    return draft(id="second", name="second", **overrides)


# ---------------------------------------------------------------------------
# Duplicate create / failed write must not destroy a live credential
# ---------------------------------------------------------------------------


def test_a_duplicate_create_with_a_credential_leaves_the_existing_one_intact(
    service: ProviderConfigService, tmp_path: Path
) -> None:
    """Re-adding the same provider (a double click) is a no-op on its credential.

    The defect this pins: the credential file used to be written *before* the
    duplicate check, and the failure path deleted it unconditionally — the row
    kept its ``credential_ref`` and the interface kept saying "configured", while
    the key was gone, so no run could be started with it.
    """

    path = tmp_path / "secrets" / "magpie.json"
    service.create(draft(credential=SECRET_VALUE))
    before = service.get("magpie")

    with pytest.raises(ProviderConflict) as excinfo:
        service.create(draft(credential="sk-second-value"))

    assert excinfo.value.code == "REVISION_CONFLICT"
    after = service.get("magpie")
    assert after == before
    assert after.credential_ref == "secret:agent/magpie"
    assert after.public_view()["credentialConfigured"] is True
    # The live credential is still there and still readable for its endpoint.
    assert secret_store.load_secret(path) == SECRET_VALUE
    assert service.resolve_credential("magpie", base_url=after.base_url).secret == SECRET_VALUE


def test_a_duplicate_create_without_a_credential_touches_no_file(
    service: ProviderConfigService, tmp_path: Path
) -> None:
    service.create(draft(credential=SECRET_VALUE))
    path = tmp_path / "secrets" / "magpie.json"
    stamp = path.stat().st_mtime_ns

    with pytest.raises(ProviderConflict):
        service.create(draft())

    assert path.stat().st_mtime_ns == stamp
    assert secret_store.load_secret(path) == SECRET_VALUE


def test_a_failed_create_never_deletes_a_file_it_did_not_write(
    service: ProviderConfigService, tmp_path: Path
) -> None:
    """A losing concurrent create must leave the winner's file alone.

    Modelled deterministically: the row insert fails *after* another writer has
    replaced the file, so the file no longer holds this call's value.
    """

    path = tmp_path / "secrets" / "magpie.json"

    import app.services.agent.provider_service as provider_module

    target = {"provider": "magpie", "base_url": "http://127.0.0.1:3425/v1"}

    def winner_wrote_then_failed(*_args, **_kwargs):
        # Another create for the same provider id won the race and wrote its own
        # credential to the same file, then our insert failed.
        secret_store.save_secret(path, "sk-winner", target)
        raise sqlite3.IntegrityError("simulated write failure")

    original = provider_module.repo.insert_agent_provider
    provider_module.repo.insert_agent_provider = winner_wrote_then_failed
    try:
        with pytest.raises(ProviderInvalid):
            service.create(draft(credential=SECRET_VALUE))
    finally:
        provider_module.repo.insert_agent_provider = original

    # This call's value is gone from disk, but the winner's is not: it was not
    # ours to delete.
    assert secret_store.load_secret(path) == "sk-winner"


def test_a_failed_create_keeps_a_file_a_committed_row_now_references(
    service: ProviderConfigService, tmp_path: Path
) -> None:
    """The committed row is the authority: its referenced file is never removed.

    A concurrent winner can commit its row between this call's file write and its
    own failing insert. The file still holds this call's value, but a row now
    references that path — the path *is* the reference — so removing it would
    leave the winner pointing at nothing. Exercised on the rollback guard itself,
    because the interleaving needs two independent commits.
    """

    path = tmp_path / "secrets" / "magpie.json"
    service.create(draft(credential=SECRET_VALUE))
    # The file disappears (the winner's row is what keeps the reference alive).
    path.unlink()

    write = service._write_credential(
        "magpie", draft(credential="sk-of-this-call"), "http://127.0.0.1:3425/v1"
    )
    assert write.previous is None and write.wrote
    assert secret_store.load_secret(path) == "sk-of-this-call"

    service._rollback_credential("magpie", write=write)

    # Kept because ``agent_providers.credential_ref`` still points at this path.
    assert path.exists()
    assert secret_store.load_secret(path) == "sk-of-this-call"


def test_a_failed_update_does_not_overwrite_a_concurrent_write(
    service: ProviderConfigService, tmp_path: Path
) -> None:
    path = tmp_path / "secrets" / "magpie.json"
    service.create(draft(credential=SECRET_VALUE))

    import app.services.agent.provider_service as provider_module

    def other_writer_then_failed(*_args, **_kwargs):
        secret_store.save_secret(
            path,
            "sk-someone-else",
            {"provider": "magpie", "base_url": "http://127.0.0.1:3425/v1"},
        )
        raise sqlite3.IntegrityError("simulated write failure")

    original = provider_module.repo.update_agent_provider
    provider_module.repo.update_agent_provider = other_writer_then_failed
    try:
        with pytest.raises(ProviderInvalid):
            service.update("magpie", draft(credential="sk-second-value"))
    finally:
        provider_module.repo.update_agent_provider = original

    # Our rollback must not resurrect the old value over the other writer's file.
    assert secret_store.load_secret(path) == "sk-someone-else"
