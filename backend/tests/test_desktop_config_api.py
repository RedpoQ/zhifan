from __future__ import annotations

import asyncio
import json
import os
import stat
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import desktop_config_service
from app.services.llm_client import create_llm_client_from_env


client = TestClient(app)
SECRET = "sk-test-secret-should-not-leak"


def _wire_agent(tmp_path: Path) -> None:
    """Compose the agent services so the desktop probes have a real provider.

    The probes answer their default target from the unified provider
    configuration; without this a probe correctly refuses to read the retired
    ``llm`` section, which is what the "unconfigured" tests pin.
    """

    from app.services.agent import wiring
    from app.services.agent.runtime_registry import ConfigurableRuntimeProvider
    from app.services.agent.memory_store import MemoryAgentStore
    from app.services.agent.wiring import build_services
    from app.storage import database
    from tests.agent_support import MutableClock

    db_path = tmp_path / "agent-index" / "zhifan.sqlite3"
    database.init_database(db_path)
    services = build_services(
        store=MemoryAgentStore(),
        db_path=db_path,
        clock=MutableClock(),
        runtimes=ConfigurableRuntimeProvider(),
    )
    services.providers._secret_dir = tmp_path / "agent-secrets"
    wiring.configure(services)
    created = client.post(
        "/api/agent/providers",
        json={
            "name": "deepseek",
            "kind": "api_key",
            "protocol": "openai-compatible",
            "baseUrl": "https://a.example/v1",
            "models": [{"id": "deepseek-chat"}],
            "currentModelId": "deepseek-chat",
            "apiKey": SECRET,
        },
    )
    assert created.status_code == 201, created.text


def _save_llm(llm: dict) -> None:
    """Persist an ``llm`` configuration through the legacy writer (service level).

    Since the provider-config unification no request path may write the retired
    ``llm`` section: ``PUT /api/desktop/config`` answers ``409 llm_config_moved``.
    These tests still cover the writer itself - the startup migration path and
    its credential-rollback rules - so they call the service directly instead of
    pretending the HTTP contract allows it.
    """

    desktop_config_service.save_config(
        desktop_config_service.DesktopConfigRequest(llm=llm)
    )


def _update_llm(**fields: object) -> None:
    """Service-level equivalent of the retired ``PUT /api/desktop/config/llm``."""

    desktop_config_service.update_llm_config(**fields)  # type: ignore[arg-type]


class _AsyncResponse:
    def __init__(self, status_code: int, payload: dict | None = None, text: str = "") -> None:
        self.status_code = status_code
        self._payload = payload or {}
        self.text = text

    def json(self) -> dict:
        return self._payload


class _OkModelsClient:
    def __init__(self, *args, **kwargs) -> None:
        pass

    async def __aenter__(self) -> _OkModelsClient:
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        return None

    async def get(self, url: str, headers: dict | None = None) -> _AsyncResponse:
        if url.endswith("/models"):
            return _AsyncResponse(
                200,
                {
                    "data": [
                        {"id": "deepseek-chat"},
                        {"id": "deepseek-reasoner"},
                    ]
                },
            )
        raise AssertionError(f"unexpected url: {url}")


class _FailingModelsClient:
    def __init__(self, *args, **kwargs) -> None:
        pass

    async def __aenter__(self) -> _FailingModelsClient:
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        return None

    async def get(self, url: str, headers: dict | None = None) -> _AsyncResponse:
        return _AsyncResponse(503, text="service unavailable")


@pytest.fixture(autouse=True)
def reset_agent_wiring():
    """No provider composition leaks between tests in this module."""

    from app.services.agent import wiring

    wiring.reset()
    yield
    wiring.reset()


@pytest.fixture(autouse=True)
def isolate_desktop_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config_dir = tmp_path / ".zhifan"
    config_file = config_dir / "config.json"
    monkeypatch.setattr(desktop_config_service, "CONFIG_DIR", config_dir)
    monkeypatch.setattr(desktop_config_service, "CONFIG_FILE", config_file)
    # A provider service built here would otherwise reach into the real
    # ~/.zhifan for its credential directory (L4).
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))

    for env_name in (
        "DEEPSEEK_API_KEY",
        "DEEPSEEK_BASE_URL",
        "DEEPSEEK_MODEL",
        "ZHIFAN_LLM_API_KEY",
        "ZHIFAN_LLM_BASE_URL",
        "ZHIFAN_LLM_MODEL",
        "ZHIFAN_LLM_ENABLED",
    ):
        monkeypatch.delenv(env_name, raising=False)


def test_list_providers_returns_supported_desktop_defaults() -> None:
    response = client.get("/api/desktop/providers")

    assert response.status_code == 200
    assert response.json() == [
        {
            "id": "deepseek",
            "name": "DeepSeek",
            "default_base_url": "https://api.deepseek.com/v1",
            "default_model": "deepseek-v4-flash",
            "models": ["deepseek-v4-flash", "deepseek-v4-pro"],
            "models_source": "builtin",
            "api_format": "openai-compatible",
            "auth_header": "Authorization: Bearer",
            "supports_remote_models": True,
        },
        {
            "id": "mimo",
            "name": "MiMo",
            "default_base_url": "https://api.xiaomimimo.com/v1",
            "default_model": "mimo-v2.5-pro",
            "models": ["mimo-v2.5-pro", "mimo-v2.5"],
            "models_source": "builtin",
            "api_format": "openai-compatible",
            "auth_header": "Authorization: Bearer",
            "supports_remote_models": True,
        },
    ]


@pytest.mark.parametrize("legacy_model", ["deepseek-chat", "deepseek-reasoner"])
def test_legacy_model_is_preserved_without_rewriting_config(legacy_model: str) -> None:
    path = desktop_config_service.CONFIG_FILE
    path.parent.mkdir(parents=True)
    original = json.dumps({"llm": {"provider": "deepseek", "model": legacy_model}})
    path.write_text(original, encoding="utf-8")

    loaded = desktop_config_service.load_config()

    assert loaded.llm.model == legacy_model
    assert path.read_text(encoding="utf-8") == original


def test_fresh_deepseek_config_and_offline_catalog_use_current_defaults() -> None:
    config = desktop_config_service.load_config()
    public = desktop_config_service.build_public_config(config)
    fallback = asyncio.run(desktop_config_service.fetch_models(config.llm))

    assert public.llm.model == "deepseek-v4-flash"
    assert fallback.source == "builtin"
    assert fallback.models == ["deepseek-v4-flash", "deepseek-v4-pro"]


def test_get_config_response_never_carries_the_stored_secret() -> None:
    # The legacy writer still stores the key; the read endpoint must not echo it,
    # and it no longer reports the legacy store as "configured" either.
    _save_llm(
        {
            "provider": "mimo",
            "api_key": SECRET,
            "base_url": "https://api.xiaomimimo.com/v1",
            "model": "mimo-v2.5-pro",
            "enabled": True,
        }
    )

    response = client.get("/api/desktop/config")

    assert response.status_code == 200
    assert SECRET not in response.text
    assert "api_key" not in response.json()["llm"]
    body = response.json()["llm"]
    # Projected from the unified provider configuration (none configured here).
    assert body["has_api_key"] is False
    assert body["masked_api_key"] is None
    # The secret is stored but excluded from the ordinary configuration file.
    assert SECRET not in desktop_config_service.CONFIG_FILE.read_text(encoding="utf-8")


def test_the_saved_config_still_feeds_the_non_agent_llm_environment() -> None:
    """A2 phase 1 keeps the legacy env hand-off for 题目生成/资料问答.

    That chain is switched to the provider route in phase 2; until then the
    startup entry (``apply_saved_config_to_env``) is how it learns the model, and
    the value must never appear in a response.
    """

    _save_llm(
        {
            "provider": "mimo",
            "api_key": SECRET,
            "base_url": "https://api.xiaomimimo.com/v1",
            "model": "mimo-v2.5-pro",
            "enabled": True,
        }
    )

    assert desktop_config_service.os.environ["ZHIFAN_LLM_API_KEY"] == SECRET
    assert desktop_config_service.os.environ["ZHIFAN_LLM_BASE_URL"] == "https://api.xiaomimimo.com/v1"
    assert desktop_config_service.os.environ["ZHIFAN_LLM_MODEL"] == "mimo-v2.5-pro"
    assert desktop_config_service.os.environ["ZHIFAN_LLM_ENABLED"] == "1"
    response = client.get("/api/desktop/config")
    assert SECRET not in response.text
    assert '"api_key"' not in json.dumps(response.json(), ensure_ascii=False)


def test_compatibility_update_drops_old_key_when_target_changes() -> None:
    _save_llm(
        {
            "provider": "deepseek",
            "api_key": SECRET,
            "base_url": "https://api.deepseek.com/v1",
            "model": "deepseek-chat",
            "enabled": True,
        }
    )

    # The compatibility write path is closed over HTTP; the service-level
    # equivalent keeps the target-binding rule the startup migration relies on.
    _update_llm(
        provider="mimo",
        api_key="",
        base_url="https://api.xiaomimimo.com/v1",
        model="mimo-v2.5",
        enabled=True,
    )

    saved = desktop_config_service.load_config().llm
    assert saved.provider == "mimo"
    assert saved.model == "mimo-v2.5"
    assert saved.enabled is True
    assert saved.api_key == ""
    assert "ZHIFAN_LLM_API_KEY" not in os.environ
    config_file_text = desktop_config_service.CONFIG_FILE.read_text(encoding="utf-8")
    assert SECRET not in config_file_text


def test_config_status_only_exposes_has_api_key() -> None:
    _save_llm(
        {
            "provider": "deepseek",
            "api_key": SECRET,
            "base_url": "https://api.deepseek.com/v1",
            "model": "deepseek-chat",
            "enabled": True,
        }
    )

    response = client.get("/api/desktop/config/status")

    assert response.status_code == 200
    assert SECRET not in response.text
    assert '"api_key"' not in json.dumps(response.json(), ensure_ascii=False)
    # Intentional semantic change: ``has_api_key`` now answers "the provider the
    # Agent would use has a readable credential", and there is no such provider.
    assert response.json()["has_api_key"] is False


def test_test_connection_uses_the_request_body_without_persisting_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _wire_agent(tmp_path)
    monkeypatch.setattr("app.services.desktop_config_service.httpx.AsyncClient", _OkModelsClient)
    before = _file_digest()

    response = client.post(
        "/api/desktop/config/test-connection",
        json={
            "provider": "deepseek",
            "api_key": SECRET,
            "base_url": "https://api.deepseek.com/v1",
            "model": "deepseek-chat",
            "enabled": True,
        },
    )

    assert response.status_code == 200
    assert response.json()["success"] is True
    # No equivalent column: the unified model does not persist a probe result, so
    # claiming it was applied would be false and writing it would revive the
    # retired section on a request path.
    assert response.json()["applied"] is False
    assert SECRET not in response.text
    assert _file_digest() == before
    # The read endpoint reports the projected configuration (the provider), not
    # this probe's result.
    status_response = client.get("/api/desktop/config/status")
    assert status_response.status_code == 200
    assert status_response.json()["state"] == "configured"
    assert status_response.json()["provider"] == "deepseek"


def test_fetch_models_falls_back_to_builtin_models_when_remote_request_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # The probe now needs a configured provider (the default target is unified).
    _wire_agent(tmp_path)
    monkeypatch.setattr("app.services.desktop_config_service.httpx.AsyncClient", _FailingModelsClient)

    response = client.post(
        "/api/desktop/models/fetch",
        json={
            "provider": "mimo",
            "api_key": "sk-mimo-secret",
            "base_url": "https://api.xiaomimimo.com/v1",
            "model": "mimo-v2.5-pro",
            "enabled": True,
        },
    )

    assert response.status_code == 200
    assert SECRET not in response.text
    assert response.json() == {
        "provider": "mimo",
        "models": ["mimo-v2.5-pro", "mimo-v2.5"],
        "source": "builtin",
        "success": False,
        "message": "无法获取远端模型列表，已显示内置推荐模型",
    }


def test_test_connection_failure_response_does_not_leak_api_key(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _wire_agent(tmp_path)
    monkeypatch.setattr("app.services.desktop_config_service.httpx.AsyncClient", _FailingModelsClient)

    response = client.post(
        "/api/desktop/config/test-connection",
        json={
            "provider": "mimo",
            "api_key": SECRET,
            "base_url": "https://api.xiaomimimo.com/v1",
            "model": "mimo-v2.5-pro",
            "enabled": True,
        },
    )

    assert response.status_code == 200
    assert response.json() == {
        "success": False,
        "applied": False,
        "message": "无法获取远端模型列表，已显示内置推荐模型",
        "provider": "mimo",
        "model": "mimo-v2.5-pro",
    }
    assert SECRET not in response.text


def _file_digest() -> list[str | None]:
    """sha256 of both legacy stores; ``None`` when a file does not exist."""

    import hashlib

    digest: list[str | None] = []
    for path in (
        desktop_config_service.CONFIG_FILE,
        desktop_config_service._secret_file_path(),
    ):
        digest.append(hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None)
    return digest


def _seed_saved_key() -> dict:
    llm = {
        "provider": "deepseek",
        "api_key": SECRET,
        "base_url": "https://a.example/v1",
        "model": "deepseek-chat",
        "enabled": True,
    }
    _save_llm(llm)
    return {key: value for key, value in llm.items() if key != "api_key"}


@pytest.mark.parametrize(("changes", "expected_key"), [
    ({}, SECRET),
    ({"api_key": ""}, SECRET),
    ({"api_key": "  "}, SECRET),
    ({"base_url": " https://a.example/v1/ "}, SECRET),
    ({"provider": "mimo"}, ""),
    ({"provider": "mimo", "api_key": ""}, ""),
    ({"base_url": "https://b.example/v1"}, ""),
    ({"base_url": "https://b.example/v1", "api_key": "  "}, ""),
    ({"base_url": "https://a.example/v2"}, ""),
    ({"base_url": "http://a.example/v1"}, ""),
    ({"model": "deepseek-reasoner"}, SECRET),
    ({"api_key": " replacement-key "}, "replacement-key"),
    ({"provider": "mimo", "base_url": "https://b.example/v1", "api_key": "new-target-key"}, "new-target-key"),
    ({"api_key": None}, ""),
])
def test_saved_key_is_bound_to_normalized_target(changes: dict, expected_key: str) -> None:
    """A stored key is only reused for the exact target it was saved for.

    This rule still governs the startup migration and the compatibility probe,
    so it is exercised through the service writer rather than the retired HTTP
    write path (which now answers ``llm_config_moved``; see
    ``test_desktop_config_llm_moved.py``).
    """

    request = _seed_saved_key() | changes
    _save_llm(request)
    assert desktop_config_service.load_config().llm.api_key == expected_key
    config_file_text = desktop_config_service.CONFIG_FILE.read_text(encoding="utf-8")
    assert json.loads(config_file_text)["llm"]["api_key"] == ""
    assert SECRET not in config_file_text
    assert desktop_config_service._secret_file_path().exists() is bool(expected_key)
    for name in ("DEEPSEEK_API_KEY", "ZHIFAN_LLM_API_KEY"):
        assert os.environ.get(name, "") == expected_key


@pytest.mark.parametrize("query", [
    "model=deepseek-reasoner",
    "api_key=",
    "base_url=https://a.example/v1/",
    "provider=mimo",
    "base_url=https://b.example/v1",
])
def test_compatibility_updates_use_same_target_binding(query: str) -> None:
    """The service-level ``update_llm_config`` keeps the compatibility rule.

    ``PUT /api/desktop/config/llm`` is refused over HTTP now; the same resolution
    still runs for the compatibility probe and the startup migration.
    """

    from urllib.parse import parse_qs

    _seed_saved_key()
    fields = {key: values[0] for key, values in parse_qs(query).items()}
    _update_llm(**fields)
    changed = query in ("provider=mimo", "base_url=https://b.example/v1")
    assert desktop_config_service.load_config().llm.api_key == ("" if changed else SECRET)


@pytest.mark.parametrize("endpoint", ["/config/test-connection", "/models/fetch"])
@pytest.mark.parametrize(("changes", "expected_key"), [
    ({}, SECRET),
    ({"model": "deepseek-reasoner"}, SECRET),
    ({"provider": "mimo"}, ""),
    ({"base_url": "https://b.example/v1"}, ""),
    ({"base_url": "https://b.example/v1", "api_key": "new-target-key"}, "new-target-key"),
    ({"api_key": None}, ""),
])
def test_outgoing_requests_use_resolved_key_only(
    endpoint: str,
    changes: dict,
    expected_key: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """An outbound request carries the *resolved* key, never the stored one blindly.

    The probes now default to the active provider (not the retired ``llm``
    section), so the provider is the seeded target; the request body still decides
    which key is resolved for it. A cleared key sends **no** request at all, and no
    probe writes either legacy store.
    """

    _wire_agent(tmp_path)
    # Both chains seeded with the same target: the probe must use the provider's
    # copy, and the legacy writer's retention rule is asserted further down.
    _seed_saved_key()
    legacy_before = _file_digest()
    request = {
        "provider": "deepseek",
        "base_url": "https://a.example/v1",
        "model": "deepseek-chat",
        "enabled": True,
    } | changes
    sent: list[httpx.Request] = []

    def handle(outgoing: httpx.Request) -> httpx.Response:
        sent.append(outgoing)
        if outgoing.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "deepseek-chat"}]})
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    transport = httpx.MockTransport(handle)
    async_client = httpx.AsyncClient
    monkeypatch.setattr(
        "app.services.desktop_config_service.httpx.AsyncClient",
        lambda **kwargs: async_client(transport=transport, **kwargs),
    )

    response = client.post(f"/api/desktop{endpoint}", json=request)
    assert response.status_code == 200
    assert response.json()["success"] is bool(expected_key)
    if expected_key:
        assert len(sent) == 1
        assert sent[0].headers["Authorization"] == f"Bearer {expected_key}"
        assert str(sent[0].url).startswith(request["base_url"] + "/")
    else:
        # Nothing is sent without a resolved key (restored from the original test).
        assert sent == []

    # Neither probe writes the retired llm stores.
    assert _file_digest() == legacy_before

    # The resolution rule is still the legacy writer's rule (phase-1 env hand-off).
    _save_llm(request)
    assert desktop_config_service.load_config().llm.api_key == expected_key
    for name in ("DEEPSEEK_API_KEY", "ZHIFAN_LLM_API_KEY"):
        assert os.environ.get(name, "") == expected_key
    availability = create_llm_client_from_env()
    assert availability.configured is bool(expected_key)


def test_existing_config_load_and_same_target_save_preserve_key() -> None:
    desktop_config_service.CONFIG_DIR.mkdir()
    desktop_config_service.CONFIG_FILE.write_text(json.dumps({
        "llm": {"api_key": SECRET, "base_url": "https://a.example/v1/", "model": "deepseek-chat"},
    }), encoding="utf-8", newline="\n")
    loaded = desktop_config_service.load_config()
    assert loaded.llm.provider == "deepseek"
    assert loaded.llm.api_key == SECRET
    assert loaded.llm.base_url == "https://a.example/v1"
    _save_llm({
        "provider": "deepseek", "base_url": "https://a.example/v1", "model": "deepseek-reasoner",
    })
    assert desktop_config_service.load_config().llm.api_key == SECRET
    assert SECRET not in desktop_config_service.CONFIG_FILE.read_text(encoding="utf-8")


def test_model_only_body_retains_nondefault_provider_target() -> None:
    request = _seed_saved_key() | {"provider": "mimo", "api_key": SECRET}
    _save_llm(request)
    _save_llm({"model": "mimo-v2.5"})
    saved = desktop_config_service.load_config().llm
    assert saved.provider == "mimo"
    assert saved.base_url == "https://a.example/v1"
    assert saved.model == "mimo-v2.5"
    assert saved.api_key == SECRET


def test_provider_change_with_omitted_url_uses_new_default_without_old_key() -> None:
    _seed_saved_key()
    _save_llm({"provider": "mimo"})
    saved = desktop_config_service.load_config().llm
    assert saved.base_url == "https://api.xiaomimimo.com/v1"
    assert saved.api_key == ""


@pytest.mark.parametrize(("changes", "expected_key"), [
    pytest.param({}, SECRET, id="unchanged"),
    pytest.param({"api_key": None}, "", id="clear"),
    pytest.param({"provider": "mimo"}, "", id="provider-change"),
    pytest.param({"base_url": "https://b.example/v1"}, "", id="url-change"),
    pytest.param({"base_url": "https://b.example/v1", "api_key": "target-b-key"}, "target-b-key", id="new-target-key"),
    pytest.param({"api_key": "replacement-key"}, "replacement-key", id="same-target-new-key"),
    pytest.param({"model": "deepseek-reasoner"}, SECRET, id="model-only"),
    pytest.param({"enabled": False}, SECRET, id="disabled"),
    pytest.param({"base_url": " https://a.example/v1/// "}, SECRET, id="normalized-url"),
])
@pytest.mark.parametrize("remote_success", [True, False], ids=["success", "failure"])
def test_connection_result_preserves_config_saved_during_network_wait(
    changes: dict, expected_key: str, remote_success: bool,
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """A probe result cannot overwrite configuration written while it waits.

    Since the unification the probe does not write at all, which is the strongest
    form of this guarantee: whatever the user saves during the network wait is
    still exactly what is stored afterwards.
    """

    original = _seed_saved_key()
    _wire_agent(tmp_path)
    async_client = httpx.AsyncClient

    async def scenario() -> None:
        request_started = asyncio.Event()
        release_request = asyncio.Event()

        async def remote(outgoing: httpx.Request) -> httpx.Response:
            assert str(outgoing.url) == "https://a.example/v1/models"
            assert outgoing.headers["Authorization"] == f"Bearer {SECRET}"
            # The connection check authenticates GET /models; it does not test
            # inference or the selected model.
            assert outgoing.content == b""
            request_started.set()
            await release_request.wait()
            return httpx.Response(200, json={"data": [{"id": "deepseek-chat"}]}) if remote_success else httpx.Response(503)

        monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: async_client(
            transport=httpx.MockTransport(remote), **kwargs,
        ))
        async with async_client(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
            pending = asyncio.create_task(api.post("/api/desktop/config/test-connection", json=original))
            try:
                await asyncio.wait_for(request_started.wait(), timeout=5)
                # The user saves through the writer while the probe is in flight
                # (a request may not write the retired section any more, so the
                # writer is called directly).
                _save_llm(original | changes)
                desktop_config_service.save_backend_port(8020)
                expected_file = json.loads(
                    desktop_config_service.CONFIG_FILE.read_text(encoding="utf-8")
                )
                assert expected_file["llm"]["api_key"] == ""
                assert expected_file["backend_port"] == 8020
                assert desktop_config_service.load_config().llm.api_key == expected_key
                for name in ("DEEPSEEK_API_KEY", "ZHIFAN_LLM_API_KEY"):
                    assert os.environ.get(name, "") == expected_key
                expected_env = {name: os.environ.get(name) for name in desktop_config_service._ENV_VAR_NAMES}
            finally:
                release_request.set()
                completed = await asyncio.wait_for(pending, timeout=5)

            assert completed.status_code == 200
            assert completed.json()["success"] is remote_success
            # Nothing is applied: the unified model has no "last test result" and
            # a request path must not write the retired section.
            assert completed.json()["applied"] is False
            assert SECRET not in completed.text
            # The concurrent save survives byte for byte.
            assert json.loads(
                desktop_config_service.CONFIG_FILE.read_text(encoding="utf-8")
            ) == expected_file
            assert {name: os.environ.get(name) for name in desktop_config_service._ENV_VAR_NAMES} == expected_env
            actual = await api.get("/api/desktop/config")
            # The read projects the unified provider, which has a readable
            # credential; the value itself never appears.
            assert actual.json()["llm"]["has_api_key"] is True
            assert actual.json()["llm"]["masked_api_key"] == "••••••••"
            assert actual.json()["backend_port"] == 8020
            assert SECRET not in actual.text
            assert "replacement-key" not in actual.text
            assert "target-b-key" not in actual.text
            # Simulate startup with the resulting persisted config. A cleared
            # credential must stay absent and cannot configure a later client.
            desktop_config_service.apply_saved_config_to_env()
            availability = create_llm_client_from_env()
            assert availability.configured is bool(
                expected_key and expected_file["llm"]["enabled"]
            )
            for name in ("DEEPSEEK_API_KEY", "ZHIFAN_LLM_API_KEY"):
                assert os.environ.get(name, "") == expected_key
            if os.name == "posix":
                assert stat.S_IMODE(desktop_config_service.CONFIG_FILE.stat().st_mode) == 0o600

    asyncio.run(scenario())


@pytest.mark.parametrize("with_body", [False, True], ids=["saved-config", "request-body"])
def test_older_connection_result_cannot_overwrite_newer_test(
    with_body: bool, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """Overlapping probes cannot clobber each other or the stored configuration.

    Both results report ``applied=false``: with the unified configuration a probe
    is a stateless observation, so the "older completion loses" rule is reduced to
    "nothing is written at all".
    """

    request = _seed_saved_key()
    _wire_agent(tmp_path)
    before = _file_digest()
    async_client = httpx.AsyncClient

    async def scenario() -> None:
        started = [asyncio.Event(), asyncio.Event()]
        release = [asyncio.Event(), asyncio.Event()]
        call_count = 0

        async def remote(outgoing: httpx.Request) -> httpx.Response:
            nonlocal call_count
            index = call_count
            call_count += 1
            assert outgoing.headers["Authorization"] == f"Bearer {SECRET}"
            started[index].set()
            await release[index].wait()
            if index == 0:
                return httpx.Response(200, json={"data": [{"id": "deepseek-chat"}]})
            return httpx.Response(503)

        monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: async_client(
            transport=httpx.MockTransport(remote), **kwargs,
        ))
        async with async_client(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
            pending = []
            try:
                for index in range(2):
                    kwargs = {"json": request} if with_body else {}
                    pending.append(asyncio.create_task(api.post("/api/desktop/config/test-connection", **kwargs)))
                    await asyncio.wait_for(started[index].wait(), timeout=5)
                release[1].set()
                newer = await asyncio.wait_for(pending[1], timeout=5)
                assert newer.status_code == 200
                assert newer.json()["success"] is False
                assert newer.json()["applied"] is False
                release[0].set()
                older = await asyncio.wait_for(pending[0], timeout=5)
                assert older.status_code == 200
                assert older.json()["success"] is True
                assert older.json()["applied"] is False
                assert _file_digest() == before
                assert desktop_config_service.load_config().llm.api_key == SECRET
            finally:
                for event in release:
                    event.set()
                await asyncio.wait_for(asyncio.gather(*pending), timeout=5)

    asyncio.run(scenario())


@pytest.mark.skipif(os.name != "posix", reason="Unix file mode contract")
def test_config_file_is_private_on_creation_and_rewrite() -> None:
    previous_umask = os.umask(0)
    try:
        _seed_saved_key()
    finally:
        os.umask(previous_umask)
    assert stat.S_IMODE(desktop_config_service.CONFIG_FILE.stat().st_mode) == 0o600
    desktop_config_service.CONFIG_FILE.chmod(0o644)
    _seed_saved_key()
    assert stat.S_IMODE(desktop_config_service.CONFIG_FILE.stat().st_mode) == 0o600


def test_non_posix_save_does_not_call_chmod(monkeypatch: pytest.MonkeyPatch) -> None:
    chmod = Mock(side_effect=AssertionError("Unix chmod must not run on Windows"))
    monkeypatch.setattr(desktop_config_service, "os", SimpleNamespace(
        name="nt", environ=os.environ, open=os.open, fdopen=os.fdopen,
        O_WRONLY=os.O_WRONLY, O_CREAT=os.O_CREAT, O_TRUNC=os.O_TRUNC, fchmod=chmod,
    ))
    _seed_saved_key()
    chmod.assert_not_called()
    assert desktop_config_service.load_config().llm.api_key == SECRET


def test_saved_key_lives_only_in_protected_secret_store() -> None:
    _seed_saved_key()

    config_text = desktop_config_service.CONFIG_FILE.read_text(encoding="utf-8")
    assert SECRET not in config_text
    assert json.loads(config_text)["llm"]["api_key"] == ""

    secret_path = desktop_config_service._secret_file_path()
    secret_text = secret_path.read_text(encoding="utf-8")
    payload = json.loads(secret_text)
    if os.name == "nt":
        assert SECRET not in secret_text
        assert payload["backend"] == desktop_config_service.secret_store.DPAPI_BACKEND
    else:
        assert payload["backend"] == desktop_config_service.secret_store.FILE_BACKEND
    assert desktop_config_service.load_config().llm.api_key == SECRET


def test_legacy_plaintext_config_is_migrated_idempotently() -> None:
    desktop_config_service.CONFIG_DIR.mkdir()
    legacy = {
        "llm": {
            "api_key": SECRET,
            "base_url": "https://a.example/v1",
            "model": "deepseek-chat",
        }
    }
    desktop_config_service.CONFIG_FILE.write_text(json.dumps(legacy), encoding="utf-8", newline="\n")

    # Since R1-010 the read path never writes; migration is an explicit entry.
    desktop_config_service.migrate_legacy_credentials()
    first = desktop_config_service.load_config()

    assert first.llm.api_key == SECRET
    migrated_text = desktop_config_service.CONFIG_FILE.read_text(encoding="utf-8")
    assert SECRET not in migrated_text
    assert json.loads(migrated_text)["llm"]["api_key"] == ""

    second = desktop_config_service.load_config()
    assert second.llm.api_key == SECRET
    assert desktop_config_service.CONFIG_FILE.read_text(encoding="utf-8") == migrated_text


def test_migration_failure_preserves_legacy_plaintext(monkeypatch, caplog) -> None:
    desktop_config_service.CONFIG_DIR.mkdir()
    legacy_text = json.dumps(
        {
            "llm": {
                "api_key": SECRET,
                "base_url": "https://a.example/v1",
                "model": "deepseek-chat",
            }
        }
    )
    desktop_config_service.CONFIG_FILE.write_text(legacy_text, encoding="utf-8", newline="\n")

    def fail(*args, **kwargs):
        raise desktop_config_service.secret_store.SecretStoreError("store unavailable")

    monkeypatch.setattr(desktop_config_service.secret_store, "save_secret", fail)

    with caplog.at_level("WARNING"):
        loaded = desktop_config_service.load_config()

    assert loaded.llm.api_key == SECRET
    assert desktop_config_service.CONFIG_FILE.read_text(encoding="utf-8") == legacy_text
    assert SECRET not in caplog.text


def test_interrupted_migration_recovers_and_rewrites_config() -> None:
    desktop_config_service.CONFIG_DIR.mkdir()
    desktop_config_service.secret_store.save_secret(
        desktop_config_service._secret_file_path(),
        "pending-key",
        {"provider": "deepseek", "base_url": "https://a.example/v1"},
    )
    desktop_config_service.CONFIG_FILE.write_text(
        json.dumps(
            {
                "llm": {
                    "api_key": "pending-key",
                    "base_url": "https://a.example/v1",
                    "model": "deepseek-chat",
                }
            }
        ),
        encoding="utf-8", newline="\n",
    )

    # Since R1-010 the read path never writes; migration is an explicit entry.
    desktop_config_service.migrate_legacy_credentials()
    loaded = desktop_config_service.load_config()

    assert loaded.llm.api_key == "pending-key"
    migrated = desktop_config_service.CONFIG_FILE.read_text(encoding="utf-8")
    assert "pending-key" not in migrated
    assert json.loads(migrated)["llm"]["api_key"] == ""


def test_plaintext_config_replaces_differing_stored_secret() -> None:
    desktop_config_service.CONFIG_DIR.mkdir()
    desktop_config_service.secret_store.save_secret(
        desktop_config_service._secret_file_path(),
        "older-stored-key",
        {"provider": "deepseek", "base_url": "https://a.example/v1"},
    )
    desktop_config_service.CONFIG_FILE.write_text(
        json.dumps(
            {
                "llm": {
                    "api_key": "newer-plaintext-key",
                    "base_url": "https://a.example/v1",
                    "model": "deepseek-chat",
                }
            }
        ),
        encoding="utf-8", newline="\n",
    )

    # Since R1-010 the read path never writes; migration is an explicit entry.
    desktop_config_service.migrate_legacy_credentials()
    loaded = desktop_config_service.load_config()

    assert loaded.llm.api_key == "newer-plaintext-key"
    record = desktop_config_service.secret_store.load_record(
        desktop_config_service._secret_file_path()
    )
    assert record is not None and record.secret == "newer-plaintext-key"
    assert "newer-plaintext-key" not in desktop_config_service.CONFIG_FILE.read_text(
        encoding="utf-8"
    )


def test_corrupt_secret_is_unconfigured_and_log_has_no_credential(caplog) -> None:
    desktop_config_service.CONFIG_DIR.mkdir()
    desktop_config_service.CONFIG_FILE.write_text(
        json.dumps({"llm": {"base_url": "https://a.example/v1"}}), encoding="utf-8", newline="\n"
    )
    desktop_config_service._secret_file_path().write_text(
        '{"schemaVersion": 1, "backend": "unknown", "secret": "broken-value"}',
        encoding="utf-8", newline="\n",
    )

    with caplog.at_level("WARNING"):
        loaded = desktop_config_service.load_config()

    assert loaded.llm.api_key == ""
    assert "broken-value" not in caplog.text
    assert client.get("/api/desktop/config/status").json()["state"] == "unconfigured"


def test_clearing_key_removes_protected_secret_and_keeps_service() -> None:
    _seed_saved_key()

    _save_llm({"api_key": None})

    assert desktop_config_service.load_config().llm.api_key == ""
    assert not desktop_config_service._secret_file_path().exists()
    assert "ZHIFAN_LLM_API_KEY" not in os.environ
    assert client.get("/api/desktop/config/status").json()["state"] == "unconfigured"

def test_config_write_failure_rolls_back_credential() -> None:
    _seed_saved_key()
    secret_path = desktop_config_service._secret_file_path()

    original_write = desktop_config_service._write_config_file

    def fail_write(config):
        raise OSError("disk full")

    desktop_config_service._write_config_file = fail_write
    try:
        with pytest.raises(OSError):
            _save_llm(
                {
                    "provider": "mimo",
                    "api_key": "replacement-key",
                    "base_url": "https://b.example/v1",
                    "model": "mimo-v2.5",
                }
            )
    finally:
        desktop_config_service._write_config_file = original_write

    loaded = desktop_config_service.load_config()
    assert loaded.llm.provider == "deepseek"
    assert loaded.llm.base_url == "https://a.example/v1"
    assert loaded.llm.api_key == SECRET
    record = desktop_config_service.secret_store.load_record(secret_path)
    assert record is not None
    assert record.target == {"provider": "deepseek", "base_url": "https://a.example/v1"}


def test_credential_bound_to_another_target_is_not_used() -> None:
    desktop_config_service.CONFIG_DIR.mkdir()
    desktop_config_service.CONFIG_FILE.write_text(
        json.dumps(
            {
                "llm": {
                    "provider": "deepseek",
                    "base_url": "https://a.example/v1",
                    "model": "deepseek-chat",
                }
            }
        ),
        encoding="utf-8", newline="\n",
    )
    desktop_config_service.secret_store.save_secret(
        desktop_config_service._secret_file_path(),
        "key-for-another-target",
        {"provider": "mimo", "base_url": "https://b.example/v1"},
    )

    loaded = desktop_config_service.load_config()

    assert loaded.llm.api_key == ""
    assert client.get("/api/desktop/config/status").json()["state"] == "unconfigured"


def test_unreadable_credential_is_not_deleted_by_ordinary_save() -> None:
    desktop_config_service.CONFIG_DIR.mkdir()
    desktop_config_service.CONFIG_FILE.write_text(
        json.dumps({"llm": {"provider": "deepseek", "base_url": "https://a.example/v1"}}),
        encoding="utf-8", newline="\n",
    )
    secret_path = desktop_config_service._secret_file_path()
    secret_path.write_bytes(b"\xff\xfe-not-utf8")

    _save_llm({"model": "deepseek-reasoner"})

    assert secret_path.exists()
    assert desktop_config_service.load_config().llm.api_key == ""


def test_explicit_clear_removes_unreadable_credential() -> None:
    desktop_config_service.CONFIG_DIR.mkdir()
    desktop_config_service.CONFIG_FILE.write_text(
        json.dumps({"llm": {"provider": "deepseek", "base_url": "https://a.example/v1"}}),
        encoding="utf-8", newline="\n",
    )
    secret_path = desktop_config_service._secret_file_path()
    secret_path.write_bytes(b"\xff\xfe-not-utf8")

    _save_llm({"api_key": None})

    assert not secret_path.exists()


def test_non_utf8_secret_does_not_break_config_load(caplog) -> None:
    desktop_config_service.CONFIG_DIR.mkdir()
    desktop_config_service.CONFIG_FILE.write_text(
        json.dumps({"llm": {"provider": "deepseek", "base_url": "https://a.example/v1"}}),
        encoding="utf-8", newline="\n",
    )
    desktop_config_service._secret_file_path().write_bytes(b"\xff\xfe-not-utf8")

    with caplog.at_level("WARNING"):
        loaded = desktop_config_service.load_config()

    assert loaded.llm.api_key == ""
    assert "credential file is unreadable" in caplog.text
    assert client.get("/api/desktop/config/status").status_code == 200


@pytest.mark.skipif(os.name != "nt", reason="DPAPI upgrade is Windows-only")
def test_windows_upgrades_plaintext_file_backend_to_dpapi(monkeypatch: pytest.MonkeyPatch) -> None:
    desktop_config_service.CONFIG_DIR.mkdir()
    desktop_config_service.CONFIG_FILE.write_text(
        json.dumps({"llm": {"provider": "deepseek", "base_url": "https://a.example/v1"}}),
        encoding="utf-8", newline="\n",
    )
    secret_path = desktop_config_service._secret_file_path()
    with monkeypatch.context() as scoped:
        scoped.setattr(desktop_config_service.secret_store, "IS_WINDOWS", False)
        desktop_config_service.secret_store.save_secret(
            secret_path,
            SECRET,
            {"provider": "deepseek", "base_url": "https://a.example/v1"},
        )
    assert json.loads(secret_path.read_text(encoding="utf-8"))["backend"] == "file-0600"

    # Since R1-010 the read path never writes; migration is an explicit entry.
    desktop_config_service.migrate_legacy_credentials()
    loaded = desktop_config_service.load_config()

    assert loaded.llm.api_key == SECRET
    upgraded = json.loads(secret_path.read_text(encoding="utf-8"))
    assert upgraded["backend"] == "dpapi-current-user"
    assert SECRET not in secret_path.read_text(encoding="utf-8")

def test_secret_verification_failure_rolls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_saved_key()
    real_save = desktop_config_service.secret_store.save_secret

    def flaky(path, secret, target):
        real_save(path, secret, target)
        if secret == "replacement-key":
            raise desktop_config_service.secret_store.SecretStoreError("verification failed")
        return None

    monkeypatch.setattr(desktop_config_service.secret_store, "save_secret", flaky)

    with pytest.raises(desktop_config_service.secret_store.SecretStoreError):
        _save_llm(
            {
                "provider": "deepseek",
                "api_key": "replacement-key",
                "base_url": "https://a.example/v1",
                "model": "deepseek-chat",
            }
        )

    assert desktop_config_service.load_config().llm.api_key == SECRET


@pytest.mark.skipif(os.name != "nt", reason="DPAPI upgrade is Windows-only")
def test_plaintext_migration_upgrades_matching_file_backend(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    desktop_config_service.CONFIG_DIR.mkdir()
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
    secret_path = desktop_config_service._secret_file_path()
    with monkeypatch.context() as scoped:
        scoped.setattr(desktop_config_service.secret_store, "IS_WINDOWS", False)
        desktop_config_service.secret_store.save_secret(
            secret_path,
            SECRET,
            {"provider": "deepseek", "base_url": "https://a.example/v1"},
        )
    assert json.loads(secret_path.read_text(encoding="utf-8"))["backend"] == "file-0600"

    # Since R1-010 the read path never writes; migration is an explicit entry.
    desktop_config_service.migrate_legacy_credentials()
    loaded = desktop_config_service.load_config()

    assert loaded.llm.api_key == SECRET
    assert json.loads(secret_path.read_text(encoding="utf-8"))["backend"] == "dpapi-current-user"
    assert SECRET not in secret_path.read_text(encoding="utf-8")

def test_failed_replacement_keeps_unreadable_credential_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    desktop_config_service.CONFIG_DIR.mkdir()
    desktop_config_service.CONFIG_FILE.write_text(
        json.dumps({"llm": {"provider": "deepseek", "base_url": "https://a.example/v1"}}),
        encoding="utf-8", newline="\n",
    )
    secret_path = desktop_config_service._secret_file_path()
    unreadable = b"\xff\xfe-still-recoverable"
    secret_path.write_bytes(unreadable)

    def fail_before_write(path, secret, target):
        raise desktop_config_service.secret_store.SecretStoreError("encryption failed")

    monkeypatch.setattr(
        desktop_config_service.secret_store, "save_secret", fail_before_write
    )

    with pytest.raises(desktop_config_service.secret_store.SecretStoreError):
        _save_llm(
            {
                "provider": "deepseek",
                "api_key": "new-key",
                "base_url": "https://a.example/v1",
                "model": "deepseek-chat",
            }
        )

    assert secret_path.read_bytes() == unreadable

def test_unavailable_snapshot_refuses_to_replace_credential(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_saved_key()
    monkeypatch.setattr(desktop_config_service, "_snapshot_secret_file", lambda: None)

    with pytest.raises(desktop_config_service.secret_store.SecretStoreError):
        _save_llm(
            {
                "provider": "deepseek",
                "api_key": "replacement-key",
                "base_url": "https://a.example/v1",
                "model": "deepseek-chat",
            }
        )

    assert desktop_config_service.load_config().llm.api_key == SECRET
