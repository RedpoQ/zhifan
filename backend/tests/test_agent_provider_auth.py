"""One authentication-readiness judgement for every provider surface.

The product has to answer "can a run of this provider authenticate?" without
confusing three different states:

* a **known API-key provider** (DeepSeek/OpenAI/...) with no credential is
  ``missing_credential`` - the remote request would be refused;
* a **loopback endpoint** (Ollama / LM Studio included) with no credential is
  ``ready_keyless_local`` - the run path sends no key and succeeds;
* an endpoint the user **explicitly declared keyless** (the persisted
  ``auth_mode='local_no_key'`` of migration 0023) with no credential is
  ``ready_keyless_local`` - the explicit opt-in, not a guess from a renameable
  name, from ``kind='subscription'`` or from ``https://``;
* an **unclassified remote** with no credential is ``missing_credential``
  (fail closed: HTTPS alone is never evidence that a key is optional);
* a credential that **exists but cannot be read** (missing/corrupt file, or a
  secret bound to another baseUrl) is ``credential_unreadable`` with
  ``credentialConfigured=True`` / ``credentialReadable=False`` - different user
  action from never having saved one.

Provider identity wins over the URL: a provider called "DeepSeek" pointed at a
local proxy is still an API-key provider, so a loopback ``baseUrl`` cannot
accidentally downgrade it to keyless. Conversely, a remote endpoint merely named
"Ollama" is not granted keyless readiness.

The list, ``GET /agent/capability`` and the connection probe all read the same
facts, which is what these tests pin.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import agent as agent_api
from app.services import secret_store
from app.services.agent import wiring
from app.services.agent import provider_service as provider_service_module
from app.services.agent.fake_runtime import FakeRuntime
from app.services.agent.runtime_registry import ConfigurableRuntimeProvider
from app.services.agent.memory_store import MemoryAgentStore
from app.services.agent.provider_service import (
    AUTH_MODE_API_KEY,
    AUTH_MODE_CUSTOM,
    AUTH_MODE_LOCAL_NO_KEY,
    AUTH_STATUS_CREDENTIAL_UNREADABLE,
    AUTH_STATUS_DISABLED,
    AUTH_STATUS_MISSING_CREDENTIAL,
    AUTH_STATUS_READY,
    AUTH_STATUS_READY_KEYLESS_LOCAL,
    ProviderConfigService,
    ProviderDraft,
    ProviderModel,
)
from app.services.agent.wiring import build_services
from app.storage import database
from tests.agent_support import MutableClock

MODEL = "test-model"
SECRET_VALUE = "sk-test-only-not-a-real-key"


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(agent_api.router, prefix="/api")
    return TestClient(app)


@pytest.fixture(autouse=True)
def _reset_wiring(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    wiring.reset()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    yield
    wiring.reset()


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


@pytest.fixture()
def service(db_path: Path, tmp_path: Path) -> ProviderConfigService:
    return ProviderConfigService(
        db_path=db_path, secret_dir=tmp_path / "secrets"
    )


def _draft(**overrides: object) -> ProviderDraft:
    values: dict[str, object] = {
        "id": "magpie",
        "name": "magpie",
        "kind": "api_key",
        "protocol": "openai-compatible",
        "base_url": "http://127.0.0.1:3425/v1",
        "models": (ProviderModel(MODEL, MODEL),),
    }
    values.update(overrides)
    return ProviderDraft(**values)  # type: ignore[arg-type]


def _wire(db_path: Path, tmp_path: Path, runtime: FakeRuntime | None = None):
    runtimes = ConfigurableRuntimeProvider()
    if runtime is not None:
        runtimes.register(runtime)
    services = build_services(
        store=MemoryAgentStore(),
        db_path=db_path,
        clock=MutableClock(),
        runtimes=runtimes,
    )
    services.providers._secret_dir = tmp_path / "agent-secrets"
    wiring.configure(services)
    return services


def _create(body: dict[str, object]) -> dict:
    response = _client().post("/api/agent/providers", json=body)
    assert response.status_code == 201, response.text
    return response.json()


# ---------------------------------------------------------------------------
# Service-level judgement
# ---------------------------------------------------------------------------


def test_a_known_remote_provider_without_a_key_is_missing_not_keyless(
    service: ProviderConfigService,
) -> None:
    config = service.create(
        _draft(id="deepseek", name="DeepSeek", base_url="https://api.deepseek.com/v1")
    )

    auth = service.auth_readiness_for(config)

    assert auth.auth_mode == AUTH_MODE_API_KEY
    assert auth.auth_status == AUTH_STATUS_MISSING_CREDENTIAL
    assert auth.credential_configured is False
    assert auth.credential_readable is False
    assert auth.ready is False
    assert service.authentication_ready("deepseek") is False

    view = service.public_view("deepseek")
    assert view["authMode"] == AUTH_MODE_API_KEY
    assert view["authStatus"] == AUTH_STATUS_MISSING_CREDENTIAL
    assert view["credentialConfigured"] is False
    assert view["credentialReadable"] is False
    assert view["authentication_ready"] is False
    # Frozen field: a mask only when a credential reference exists.
    assert view["credentialMasked"] is None


@pytest.mark.parametrize(
    "overrides",
    [
        # Identity wins over the URL: a local proxy for DeepSeek still needs a key.
        {
            "id": "deepseek",
            "name": "DeepSeek",
            "base_url": "http://127.0.0.1:8080/v1",
        },
        # A generic name does not hide a hosted endpoint that always wants a key.
        {
            "id": "proxy",
            "name": "proxy",
            "base_url": "https://api.openai.com/v1",
        },
    ],
)
def test_provider_identity_is_not_overridden_by_a_loopback_url(
    service: ProviderConfigService, overrides: dict[str, object]
) -> None:
    config = service.create(_draft(**overrides))

    auth = service.auth_readiness_for(config)

    assert auth.auth_mode == AUTH_MODE_API_KEY
    assert auth.auth_status == AUTH_STATUS_MISSING_CREDENTIAL
    assert auth.ready is False


@pytest.mark.parametrize(
    ("provider_id", "name", "base_url"),
    [
        ("ollama", "Ollama 本地", "http://127.0.0.1:11434/v1"),
        ("lm-studio", "LM Studio", "http://localhost:1234/v1"),
        ("gateway", "gateway", "http://[::1]:3425/v1"),
    ],
)
def test_local_runners_are_ready_without_a_key(
    service: ProviderConfigService, provider_id: str, name: str, base_url: str
) -> None:
    config = service.create(_draft(id=provider_id, name=name, base_url=base_url))

    auth = service.auth_readiness_for(config)

    assert auth.auth_mode == AUTH_MODE_LOCAL_NO_KEY
    assert auth.auth_status == AUTH_STATUS_READY_KEYLESS_LOCAL
    assert auth.credential_configured is False  # nothing is stored
    assert auth.credential_readable is False
    assert auth.ready is True
    assert service.authentication_ready(provider_id) is True


def test_an_unclassified_endpoint_without_a_key_is_not_ready(
    service: ProviderConfigService,
) -> None:
    """Fail closed: HTTPS alone never grants keyless readiness.

    An unknown remote endpoint without a credential is assumed to need one. The
    user can still declare it keyless explicitly (next test); guessing from a
    renameable name or from the URL scheme is not an authorisation.
    """

    config = service.create(
        _draft(id="magpie", name="magpie", base_url="https://mock.invalid/v1")
    )

    auth = service.auth_readiness_for(config)

    assert auth.auth_mode == AUTH_MODE_CUSTOM
    assert auth.auth_status == AUTH_STATUS_MISSING_CREDENTIAL
    assert auth.credential_configured is False
    assert auth.ready is False


def test_an_explicit_local_no_key_provider_is_ready(
    service: ProviderConfigService,
) -> None:
    """The persisted ``auth_mode`` declaration is the explicit keyless opt-in."""

    config = service.create(
        _draft(
            id="gateway",
            name="gateway",
            base_url="https://gateway.invalid/v1",
            auth_mode="local_no_key",
        )
    )

    assert config.auth_mode == "local_no_key"
    auth = service.auth_readiness_for(config)

    assert auth.auth_mode == AUTH_MODE_LOCAL_NO_KEY
    assert auth.auth_status == AUTH_STATUS_READY_KEYLESS_LOCAL
    assert auth.credential_configured is False
    assert auth.credential_readable is False
    assert auth.ready is True
    assert service.public_view("gateway")["authentication_ready"] is True


def test_kind_subscription_does_not_mean_keyless(
    service: ProviderConfigService,
) -> None:
    """``kind='subscription'`` is a subscription *account*, not a no-key mode."""

    config = service.create(
        _draft(
            id="gateway",
            name="gateway",
            kind="subscription",
            base_url="https://gateway.invalid/v1",
        )
    )

    assert config.auth_mode is None
    auth = service.auth_readiness_for(config)

    assert auth.auth_status == AUTH_STATUS_MISSING_CREDENTIAL
    assert auth.ready is False


def test_an_explicit_api_key_mode_needs_a_key_on_a_loopback_endpoint(
    service: ProviderConfigService,
) -> None:
    config = service.create(
        _draft(
            id="gateway",
            name="gateway",
            base_url="http://127.0.0.1:3425/v1",
            auth_mode="api_key",
        )
    )

    auth = service.auth_readiness_for(config)

    assert auth.auth_mode == AUTH_MODE_API_KEY
    assert auth.auth_status == AUTH_STATUS_MISSING_CREDENTIAL
    assert auth.ready is False


def test_omitting_auth_mode_keeps_the_stored_declaration(
    service: ProviderConfigService,
) -> None:
    service.create(
        _draft(
            id="gateway",
            name="gateway",
            base_url="https://gateway.invalid/v1",
            auth_mode="local_no_key",
        )
    )

    updated = service.update("gateway", _draft(id="gateway", name="renamed"))

    assert updated.auth_mode == "local_no_key"
    assert service.authentication_ready("gateway") is True


def test_a_renameable_name_alone_does_not_grant_keyless_readiness(
    service: ProviderConfigService,
) -> None:
    """A remote endpoint called "Ollama" is still an unclassified endpoint."""

    config = service.create(
        _draft(id="ollama", name="Ollama", base_url="https://remote.invalid/v1")
    )

    auth = service.auth_readiness_for(config)

    assert auth.auth_status == AUTH_STATUS_MISSING_CREDENTIAL
    assert auth.ready is False


def test_a_readable_key_is_ready(service: ProviderConfigService) -> None:
    config = service.create(
        _draft(
            id="deepseek",
            name="DeepSeek",
            base_url="https://api.deepseek.com/v1",
            credential=SECRET_VALUE,
        )
    )

    auth = service.auth_readiness_for(config)

    assert auth.auth_mode == AUTH_MODE_API_KEY
    assert auth.auth_status == AUTH_STATUS_READY
    assert auth.credential_configured is True
    assert auth.credential_readable is True
    assert SECRET_VALUE not in repr(auth)


def test_a_configured_but_unreadable_key_is_not_reported_as_never_saved(
    service: ProviderConfigService,
) -> None:
    config = service.create(
        _draft(
            id="deepseek",
            name="DeepSeek",
            base_url="https://api.deepseek.com/v1",
            credential=SECRET_VALUE,
        )
    )
    service.credential_path("deepseek").unlink()

    auth = service.auth_readiness_for(config)

    assert auth.auth_mode == AUTH_MODE_API_KEY
    assert auth.auth_status == AUTH_STATUS_CREDENTIAL_UNREADABLE
    assert auth.credential_configured is True
    assert auth.credential_readable is False
    assert auth.ready is False
    assert service.authentication_ready("deepseek") is False

    view = service.public_view("deepseek")
    assert view["credentialMasked"] is not None
    assert view["credentialConfigured"] is True
    assert view["credentialReadable"] is False
    assert view["authentication_ready"] is False


def test_a_key_saved_for_another_endpoint_is_unreadable_not_missing(
    service: ProviderConfigService,
) -> None:
    config = service.create(
        _draft(
            id="deepseek",
            name="DeepSeek",
            base_url="https://api.deepseek.com/v1",
            credential=SECRET_VALUE,
        )
    )
    # A file bound to another endpoint (what earlier builds left behind after an
    # address change) is still not the key for *this* address.
    secret_store.save_secret(
        service.credential_path("deepseek"),
        SECRET_VALUE,
        service.credential_target("deepseek", "https://proxy.invalid/v1"),
    )
    moved = service.get("deepseek")

    auth = service.auth_readiness_for(moved)

    assert config.credential_ref is not None
    assert auth.auth_status == AUTH_STATUS_CREDENTIAL_UNREADABLE
    assert auth.credential_configured is True
    assert auth.credential_readable is False


def test_an_unknown_provider_is_disabled_instead_of_raising(
    service: ProviderConfigService,
) -> None:
    auth = service.auth_readiness("does-not-exist")

    assert auth.auth_mode == AUTH_MODE_CUSTOM
    assert auth.auth_status == AUTH_STATUS_DISABLED
    assert auth.ready is False


def test_the_probe_never_sends_an_unreadable_or_misbound_secret(
    service: ProviderConfigService,
) -> None:
    """One read decides both facts; a secret for another endpoint is not sent."""

    service.create(
        _draft(
            id="deepseek",
            name="DeepSeek",
            base_url="https://api.deepseek.com/v1",
            credential=SECRET_VALUE,
        )
    )
    # Same state as above: the stored key belongs to another address, so it is
    # never attached to this one.
    secret_store.save_secret(
        service.credential_path("deepseek"),
        SECRET_VALUE,
        service.credential_target("deepseek", "https://proxy.invalid/v1"),
    )
    seen: list[dict[str, str]] = []

    class _Response:
        status_code = 401

        def json(self) -> dict[str, object]:
            return {}

    class _Client:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def __enter__(self) -> "_Client":
            return self

        def __exit__(self, *_exc: object) -> bool:
            return False

        def get(self, _url: str, *, headers: dict[str, str]) -> _Response:
            seen.append(headers)
            return _Response()

    service._http_client = lambda **_kwargs: _Client()
    probe = service.test_connection("deepseek")

    assert probe.auth is not None
    assert probe.auth.auth_status == AUTH_STATUS_CREDENTIAL_UNREADABLE
    assert probe.auth.credential_configured is True
    assert probe.auth.credential_readable is False
    assert [entry.get("Authorization") for entry in seen] == [None]
    assert SECRET_VALUE not in repr(probe)


def test_the_probe_reads_the_credential_once(
    service: ProviderConfigService, monkeypatch: pytest.MonkeyPatch
) -> None:
    service.create(
        _draft(
            id="deepseek",
            name="DeepSeek",
            base_url="https://api.deepseek.com/v1",
            credential=SECRET_VALUE,
        )
    )
    reads: list[Path] = []
    real_load_record = provider_service_module.secret_store.load_record

    def counting(path: Path):
        reads.append(path)
        return real_load_record(path)

    monkeypatch.setattr(provider_service_module.secret_store, "load_record", counting)

    class _Response:
        status_code = 200

        def json(self) -> dict[str, object]:
            return {"data": [{"id": MODEL}]}

    class _Client:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def __enter__(self) -> "_Client":
            return self

        def __exit__(self, *_exc: object) -> bool:
            return False

        def get(self, _url: str, **_kwargs: object) -> _Response:
            return _Response()

        # The probe also sends one 1-token chat (#173); this provider accepts it.
        def post(self, _url: str, **_kwargs: object) -> _Response:
            return _Response()

    service._http_client = lambda **_kwargs: _Client()
    probe = service.test_connection("deepseek")

    assert probe.auth is not None and probe.auth.ready is True
    assert len(reads) == 1


# ---------------------------------------------------------------------------
# Wire surfaces read the same facts
# ---------------------------------------------------------------------------


def _provider_body(**overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "name": "DeepSeek",
        "kind": "api_key",
        "protocol": "openai-compatible",
        "baseUrl": "https://api.deepseek.com/v1",
        "models": [{"id": MODEL}],
        "currentModelId": MODEL,
    }
    body.update(overrides)
    return body


def test_list_capability_and_probe_agree_for_a_missing_key(
    db_path: Path, tmp_path: Path
) -> None:
    services = _wire(db_path, tmp_path, FakeRuntime())
    created = _create(_provider_body())

    assert created["authMode"] == AUTH_MODE_API_KEY
    assert created["authStatus"] == AUTH_STATUS_MISSING_CREDENTIAL
    assert created["credentialConfigured"] is False
    assert created["credentialReadable"] is False
    assert created["authentication_ready"] is False

    listed = _client().get("/api/agent/providers").json()["providers"][0]
    assert listed["authStatus"] == created["authStatus"]
    assert listed["authentication_ready"] is False

    capability = _client().get("/api/agent/capability").json()
    assert capability["runtime_ready"] is True
    assert capability["credential_configured"] is False  # a run cannot send
    assert capability["reason"] == "no_credential"
    assert capability["authMode"] == AUTH_MODE_API_KEY
    assert capability["authStatus"] == AUTH_STATUS_MISSING_CREDENTIAL
    assert capability["credentialConfigured"] is False
    assert capability["credentialReadable"] is False
    assert capability["authentication_ready"] is False

    class _Response:
        status_code = 401

        def json(self) -> dict[str, object]:
            return {}

    class _Client:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def __enter__(self) -> "_Client":
            return self

        def __exit__(self, *_exc: object) -> bool:
            return False

        def get(self, _url: str, **_kwargs: object) -> _Response:
            return _Response()

    services.providers._http_client = lambda **_kwargs: _Client()
    probe = _client().post("/api/agent/providers/deepseek/test").json()
    assert probe["reachable"] is False
    assert probe["httpStatus"] == 401
    assert probe["authMode"] == AUTH_MODE_API_KEY
    assert probe["authStatus"] == AUTH_STATUS_MISSING_CREDENTIAL
    assert probe["authentication_ready"] is False


def test_capability_reports_a_keyless_local_provider_as_ready(
    db_path: Path, tmp_path: Path
) -> None:
    _wire(db_path, tmp_path, FakeRuntime())
    created = _create(
        _provider_body(
            name="Ollama",
            baseUrl="http://127.0.0.1:11434/v1",
        )
    )

    assert created["authMode"] == AUTH_MODE_LOCAL_NO_KEY
    assert created["authStatus"] == AUTH_STATUS_READY_KEYLESS_LOCAL
    assert created["credentialConfigured"] is False
    assert created["authentication_ready"] is True

    capability = _client().get("/api/agent/capability").json()
    assert capability["credential_configured"] is True
    assert capability["reason"] is None
    assert capability["authMode"] == AUTH_MODE_LOCAL_NO_KEY
    assert capability["authStatus"] == AUTH_STATUS_READY_KEYLESS_LOCAL
    assert capability["authentication_ready"] is True


def test_capability_reports_an_explicit_keyless_provider_as_ready(
    db_path: Path, tmp_path: Path
) -> None:
    _wire(db_path, tmp_path, FakeRuntime())
    created = _create(
        _provider_body(
            name="gateway",
            baseUrl="https://gateway.invalid/v1",
            authMode="local_no_key",
        )
    )

    assert created["authMode"] == AUTH_MODE_LOCAL_NO_KEY
    assert created["authStatus"] == AUTH_STATUS_READY_KEYLESS_LOCAL
    assert created["credentialConfigured"] is False
    assert created["authentication_ready"] is True

    capability = _client().get("/api/agent/capability").json()
    assert capability["credential_configured"] is True
    assert capability["reason"] is None
    assert capability["authStatus"] == AUTH_STATUS_READY_KEYLESS_LOCAL
    assert capability["authentication_ready"] is True


def test_capability_reports_an_unreadable_credential_after_saving_a_key(
    db_path: Path, tmp_path: Path
) -> None:
    services = _wire(db_path, tmp_path, FakeRuntime())
    _create(_provider_body(apiKey=SECRET_VALUE))
    services.providers.credential_path("deepseek").unlink()

    capability = _client().get("/api/agent/capability").json()

    assert capability["credential_configured"] is False
    assert capability["reason"] == "no_credential"
    assert capability["authStatus"] == AUTH_STATUS_CREDENTIAL_UNREADABLE
    assert capability["credentialConfigured"] is True
    assert capability["credentialReadable"] is False
    assert capability["authentication_ready"] is False


def test_capability_reports_ready_after_a_readable_key_is_saved(
    db_path: Path, tmp_path: Path
) -> None:
    _wire(db_path, tmp_path, FakeRuntime())
    _create(_provider_body(apiKey=SECRET_VALUE))

    capability = _client().get("/api/agent/capability").json()

    assert capability["credential_configured"] is True
    assert capability["reason"] is None
    assert capability["authStatus"] == AUTH_STATUS_READY
    assert capability["credentialConfigured"] is True
    assert capability["credentialReadable"] is True
    assert capability["authentication_ready"] is True


def test_capability_is_disabled_when_no_provider_is_selected(
    db_path: Path, tmp_path: Path
) -> None:
    _wire(db_path, tmp_path, FakeRuntime())
    _create(_provider_body(name="alpha", baseUrl="https://alpha.example.invalid/v1"))
    _create(_provider_body(name="beta", baseUrl="https://beta.example.invalid/v1"))
    _create(_provider_body(name="gamma", baseUrl="https://gamma.example.invalid/v1"))
    # Deleting the active provider clears the selection while two remain.
    assert _client().delete("/api/agent/providers/alpha").status_code == 204

    capability = _client().get("/api/agent/capability").json()

    assert capability["reason"] == "no_active_provider"
    assert capability["credential_configured"] is False
    assert capability["authMode"] == AUTH_MODE_CUSTOM
    assert capability["authStatus"] == AUTH_STATUS_DISABLED
    assert capability["credentialConfigured"] is False
    assert capability["credentialReadable"] is False
    assert capability["authentication_ready"] is False


# ---------------------------------------------------------------------------
# The explicit declaration is persisted (migration 0023)
# ---------------------------------------------------------------------------


def test_the_auth_mode_column_is_registered_and_nullable(db_path: Path) -> None:
    from app.storage import migrations
    from app.storage.migrations import m0023_agent_provider_auth_mode as m0023

    assert m0023.MIGRATION.version in migrations.baseline_and_steps()
    with database.readonly_connection(db_path) as conn:
        columns = {
            str(row[1]): row for row in conn.execute("PRAGMA table_info(agent_providers)")
        }
    assert "auth_mode" in columns
    # NULL is the legacy value: inference applies, nothing was declared.
    assert columns["auth_mode"][3] == 0  # notnull flag
    with database.readonly_connection(db_path) as conn:
        row = conn.execute("SELECT auth_mode FROM agent_providers LIMIT 1").fetchone()
    assert row is None  # no provider yet, but the column exists after init


def test_an_old_client_keeps_the_declaration_it_did_not_send(
    db_path: Path, tmp_path: Path
) -> None:
    _wire(db_path, tmp_path, FakeRuntime())
    created = _create(
        _provider_body(name="gateway", baseUrl="https://gateway.invalid/v1", authMode="local_no_key")
    )
    body = _provider_body(name="gateway", baseUrl="https://gateway.invalid/v1")
    body.pop("authMode", None)
    updated = _client().put("/api/agent/providers/gateway", json=body)

    assert created["authStatus"] == AUTH_STATUS_READY_KEYLESS_LOCAL
    assert updated.status_code == 200, updated.text
    assert updated.json()["authMode"] == AUTH_MODE_LOCAL_NO_KEY
    assert updated.json()["authentication_ready"] is True


def test_an_unknown_auth_mode_is_rejected_by_the_request_model(
    db_path: Path, tmp_path: Path
) -> None:
    _wire(db_path, tmp_path, FakeRuntime())

    response = _client().post(
        "/api/agent/providers",
        json=_provider_body(authMode="subscription"),
    )

    assert response.status_code == 422


def test_an_explicit_custom_mode_is_still_fail_closed(
    service: ProviderConfigService,
) -> None:
    config = service.create(
        _draft(id="magpie", name="magpie", base_url="https://mock.invalid/v1", auth_mode="custom")
    )

    auth = service.auth_readiness_for(config)

    assert auth.auth_mode == AUTH_MODE_CUSTOM
    assert auth.auth_status == AUTH_STATUS_MISSING_CREDENTIAL
    assert auth.ready is False
