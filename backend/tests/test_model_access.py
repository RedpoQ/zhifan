"""``model_access`` is the one judgement of "is there a model, and why not".

These tests pin the resolution order, not the wording of an endpoint:

* the persisted provider configuration is the source (the model the settings
  screen shows is the model that answers);
* ambient credentials cannot make an unconfigured application ready;
* the reason values come from the shared vocabulary in
  ``app.services.agent.settings_service``;
* reading availability writes nothing.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import agent as agent_api
from app.services import live_reply, model_access
from app.services.agent import settings_service, wiring
from app.services.agent.provider_service import (
    ProviderConfig,
    ProviderDraft,
    ProviderModel,
)
from app.services.agent.run_credential_delivery import KEYLESS_AUTH_PLACEHOLDER
from app.services.agent.wiring import build_services
from app.services.agent_store_sqlite import build_store
from app.services.llm_client import DeepSeekClient
from app.storage import database
from tests.agent_support import MutableClock

MODEL = "deepseek-chat"
SECRET_VALUE = "sk-test-only-not-a-real-key"


@pytest.fixture(autouse=True)
def _reset_wiring():
    wiring.reset()
    yield
    wiring.reset()


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


@pytest.fixture(autouse=True)
def _no_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "DEEPSEEK_API_KEY",
        "ZHIFAN_LLM_API_KEY",
        "ZHIFAN_LLM_ENABLED",
        "ZHIFAN_LLM_BASE_URL",
        "ZHIFAN_LLM_MODEL",
    ):
        monkeypatch.delenv(name, raising=False)


def _wire(db_path: Path, tmp_path: Path):
    services = build_services(
        store=build_store(db_path),
        db_path=db_path,
        clock=MutableClock(),
    )
    services.providers._secret_dir = tmp_path / "secrets"
    wiring.configure(services)
    return services


def _add_provider(tmp_path: Path, db_path: Path, **overrides: object) -> None:
    _wire(db_path, tmp_path)
    app = FastAPI()
    app.include_router(agent_api.router, prefix="/api")
    body: dict[str, object] = {
        "name": "magpie",
        "kind": "api_key",
        "protocol": "openai-compatible",
        "baseUrl": "https://mock.invalid/v1",
        "models": [{"id": MODEL}],
    }
    body.update(overrides)
    created = TestClient(app).post("/api/agent/providers", json=body)
    assert created.status_code == 201, created.text


def test_no_provider_and_no_environment_is_no_profile(tmp_path: Path, db_path: Path) -> None:
    _wire(db_path, tmp_path)

    access = model_access.resolve()

    assert access.ready is False
    assert access.client is None
    assert access.reason == settings_service.REASON_NO_PROFILE
    assert access.message == model_access.UNAVAILABLE_MESSAGE


def test_a_provider_with_a_readable_credential_is_the_client(
    tmp_path: Path, db_path: Path
) -> None:
    _add_provider(tmp_path, db_path, apiKey=SECRET_VALUE)

    access = model_access.resolve()

    assert access.ready is True
    assert access.provenance == "magpie"
    assert isinstance(access.client, DeepSeekClient)
    assert access.client._base_url == "https://mock.invalid/v1"
    assert access.client._model == MODEL
    assert access.client._api_key == SECRET_VALUE
    assert access.reason is None


def test_a_keyless_provider_is_usable_with_the_same_placeholder_a_run_sends(
    tmp_path: Path, db_path: Path
) -> None:
    """A local gateway needs no key: do not lock it out, and do not ask for one.

    The Agent capability already treats ``credential_ref IS NULL`` as ready and the
    run path sends ``KEYLESS_AUTH_PLACEHOLDER``; these features send the same
    value, so "no key stored" is a configuration rather than a gap.
    """

    # Explicitly declared keyless (migration 0023). An unknown HTTPS endpoint is
    # no longer assumed keyless: a false "ready" would be a fake green light.
    _add_provider(tmp_path, db_path, authMode="local_no_key")

    access = model_access.resolve()

    assert access.ready is True
    assert access.provenance == "magpie"
    assert access.reason is None
    assert isinstance(access.client, DeepSeekClient)
    assert access.client._api_key == KEYLESS_AUTH_PLACEHOLDER
    assert access.client._base_url == "https://mock.invalid/v1"


def test_a_required_but_unreadable_credential_is_no_credential(
    tmp_path: Path, db_path: Path
) -> None:
    """A stored reference whose file is gone is a real gap the user has to fill."""

    _add_provider(tmp_path, db_path, apiKey=SECRET_VALUE)
    services = wiring.peek_services()
    assert services is not None
    secret_dir = services.providers._secret_dir
    assert secret_dir is not None
    stored = list(secret_dir.iterdir())
    assert stored
    for path in stored:
        path.unlink()

    access = model_access.resolve()

    assert access.ready is False
    assert access.reason == settings_service.REASON_NO_CREDENTIAL


def test_a_persisted_provider_wins_over_a_stale_registry(
    tmp_path: Path, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The source is the provider table, not the composition's registry snapshot.

    The provider table supplies the selected settings even when another
    composition’s registry snapshot predates the provider.
    """

    first = _wire(db_path, tmp_path)
    assert first.profiles.list() == ()

    other = build_services(
        store=build_store(db_path), db_path=db_path, clock=MutableClock()
    )
    other.providers._secret_dir = tmp_path / "secrets"
    other.providers.create(
        ProviderDraft(
            id="magpie",
            name="magpie",
            kind="api_key",
            protocol="openai-compatible",
            base_url="https://mock.invalid/v1",
            models=(ProviderModel(id=MODEL, name=MODEL),),
            current_model_id=MODEL,
            auth_mode="local_no_key",
        )
    )

    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-env-only")
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://env.invalid/v1")
    monkeypatch.setenv("DEEPSEEK_MODEL", "env-model")

    # The configured composition still sees the startup snapshot: nothing in it.
    assert wiring.peek_services() is first
    assert first.profiles.list() == ()

    access = model_access.resolve()

    assert access.provenance != "env"
    assert access.provenance == "magpie"
    assert access.client is not None
    assert access.client._base_url == "https://mock.invalid/v1"
    assert access.client._api_key == KEYLESS_AUTH_PLACEHOLDER


def test_two_providers_without_a_selection_is_no_active_provider(
    tmp_path: Path, db_path: Path
) -> None:
    _wire(db_path, tmp_path)
    app = FastAPI()
    app.include_router(agent_api.router, prefix="/api")
    client = TestClient(app)
    for name in ("alpha", "beta"):
        created = client.post(
            "/api/agent/providers",
            json={
                "name": name,
                "kind": "api_key",
                "protocol": "openai-compatible",
                "baseUrl": f"https://{name}.invalid/v1",
                "models": [{"id": MODEL}],
                "apiKey": SECRET_VALUE,
            },
        )
        assert created.status_code == 201, created.text
    # The first provider is auto-selected; clear it to reach "two, none chosen".
    services = wiring.peek_services()
    assert services is not None
    services.settings.set_active(None)

    access = model_access.resolve()

    assert access.ready is False
    assert access.reason == settings_service.REASON_NO_ACTIVE_PROVIDER


def test_environment_credentials_cannot_configure_a_model(
    tmp_path: Path, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _wire(db_path, tmp_path)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test-not-a-real-key")
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://env.invalid/v1")
    monkeypatch.setenv("DEEPSEEK_MODEL", "env-model")

    access = model_access.resolve()
    assert access.ready is False
    assert access.client is None
    assert access.reason == settings_service.REASON_NO_PROFILE

    _add_provider(tmp_path, db_path, authMode="local_no_key")
    provider_side = model_access.resolve()
    assert provider_side.provenance == "magpie"
    assert provider_side.client is not None
    assert provider_side.client._api_key == KEYLESS_AUTH_PLACEHOLDER


def test_the_retired_environment_switch_cannot_disable_a_configured_model(
    tmp_path: Path, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _add_provider(tmp_path, db_path, apiKey=SECRET_VALUE)
    monkeypatch.setenv("ZHIFAN_LLM_ENABLED", "0")

    access = model_access.resolve()

    assert access.ready is True
    assert access.provenance == "magpie"
    assert access.reason is None


def test_require_client_raises_the_one_error_shape(tmp_path: Path, db_path: Path) -> None:
    _wire(db_path, tmp_path)

    with pytest.raises(model_access.ModelUnavailable) as failure:
        model_access.require_client()

    body = failure.value.body()
    assert body == {
        "code": "MODEL_NOT_CONFIGURED",
        "reason": settings_service.REASON_NO_PROFILE,
        "message": model_access.UNAVAILABLE_MESSAGE,
        "settingsPath": "/settings?tab=settings-learning",
    }


def test_require_client_hands_a_conversation_id_to_the_client(
    tmp_path: Path, db_path: Path
) -> None:
    """#520: a caller holding a conversation pins it on the client it gets back."""
    _add_provider(tmp_path, db_path, apiKey=SECRET_VALUE)

    client, provenance = model_access.require_client(conversation_id="conversation-42")

    assert provenance == "magpie"
    assert client._conversation_id == "conversation-42"


def test_require_client_without_a_conversation_keeps_the_process_default(
    tmp_path: Path, db_path: Path
) -> None:
    """The behaviour every caller had before #520, and the ones without a
    conversation context still keep: the client carries no id and
    ``provider_headers`` uses the process-wide one."""
    _add_provider(tmp_path, db_path, apiKey=SECRET_VALUE)

    client, _provenance = model_access.require_client()

    assert client._conversation_id is None


def test_resolving_writes_nothing(tmp_path: Path, db_path: Path) -> None:
    _add_provider(tmp_path, db_path, apiKey=SECRET_VALUE)

    def snapshot() -> dict[str, int]:
        with database.get_connection(db_path) as conn:
            return {
                table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in ("agent_providers", "agent_settings", "questions")
            }

    before = snapshot()
    model_access.resolve()
    assert snapshot() == before

class TestStreamingIsDeclaredByTheEndpoint:
    """#1230 review: a stream is a claim about an endpoint, never about a label.

    A custom OpenAI-compatible proxy is the common case this must not break: it is
    usually named after the API it imitates, serves ``/v1`` under its own host, and
    the URL even contains the word. A substring match on the provider row would
    turn streaming on for it and change the protocol it was working with.
    """

    def _selected(self, tmp_path: Path, db_path: Path, **overrides: object):
        """The stored row the endpoint judgement reads."""
        _add_provider(tmp_path, db_path, apiKey=SECRET_VALUE, **overrides)
        services = wiring.peek_services()
        assert services is not None
        provider_id = services.settings.selection(
            [config.id for config in services.providers.list()]
        ).selected_provider_id
        return next(
            config
            for config in services.providers.list()
            if config.id == provider_id
        )

    def _client_for(self, tmp_path: Path, db_path: Path, **overrides: object):
        """The client an observed attempt gets, which is where a stream is decided."""
        self._selected(tmp_path, db_path, **overrides)
        with live_reply.attempt("exs_stream_test"):
            return model_access.client_for_attempt()[0]

    def test_a_named_proxy_on_another_host_keeps_the_plain_protocol(
        self, tmp_path: Path, db_path: Path
    ) -> None:
        client = self._client_for(
            tmp_path,
            db_path,
            name="openai-proxy",
            baseUrl="https://openai-proxy.internal.example/v1",
        )

        assert client is not None
        assert client._stream is False, "a proxy named openai is not api.openai.com"

    def test_a_url_that_contains_a_known_host_keeps_the_plain_protocol(
        self, tmp_path: Path, db_path: Path
    ) -> None:
        """The hostname decides, not the path or a suffix in it."""
        client = self._client_for(
            tmp_path,
            db_path,
            name="gateway",
            baseUrl="https://gateway.internal.example/api.deepseek.com/v1",
        )

        assert client is not None
        assert client._stream is False

    def test_a_known_host_with_a_custom_path_may_stream(
        self, tmp_path: Path, db_path: Path
    ) -> None:
        client = self._client_for(
            tmp_path,
            db_path,
            name="deepseek",
            baseUrl="https://api.deepseek.com/v1",
        )

        assert client is not None
        assert client._stream is True

    def test_the_operator_can_declare_an_endpoint_that_streams(
        self, tmp_path: Path, db_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An unknown host is allowed when someone says so, and only then."""
        monkeypatch.setenv(model_access.STREAMING_OPT_IN_ENV, "gateway.internal.example")

        client = self._client_for(
            tmp_path,
            db_path,
            name="gateway",
            baseUrl="https://gateway.internal.example/v1",
        )

        assert client is not None
        assert client._stream is True

    def test_a_malformed_opt_in_widens_nothing(
        self, tmp_path: Path, db_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(model_access.STREAMING_OPT_IN_ENV, " , ,gateway internal ,")

        client = self._client_for(
            tmp_path,
            db_path,
            name="gateway",
            baseUrl="https://gateway.internal.example/v1",
        )

        assert client is not None
        assert client._stream is False

    def test_no_base_url_means_no_stream(self) -> None:
        selected = ProviderConfig(
            id="broken",
            name="broken",
            kind="api_key",
            protocol="openai-compatible",
            base_url="",
            credential_ref=None,
            models=(ProviderModel(id=MODEL, name=MODEL),),
            current_model_id=MODEL,
            created_at=datetime(2024, 1, 1, tzinfo=UTC),
            updated_at=datetime(2024, 1, 1, tzinfo=UTC),
        )

        assert model_access._supports_streaming(selected) is False

    def test_the_endpoint_judgement_ignores_the_name_entirely(
        self, tmp_path: Path, db_path: Path
    ) -> None:
        """Two rows, same host: only the host decides, whatever they are called."""
        selected = self._selected(
            tmp_path,
            db_path,
            name="not-remotely-openai",
            baseUrl="https://api.deepseek.com/v1",
        )
        assert model_access._supports_streaming(selected) is True
