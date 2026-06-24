from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import desktop_config_service


client = TestClient(app)
SECRET = "sk-test-secret-should-not-leak"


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
def isolate_desktop_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config_dir = tmp_path / ".zhifan"
    config_file = config_dir / "config.json"
    monkeypatch.setattr(desktop_config_service, "CONFIG_DIR", config_dir)
    monkeypatch.setattr(desktop_config_service, "CONFIG_FILE", config_file)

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
            "default_model": "deepseek-chat",
            "models": ["deepseek-chat", "deepseek-reasoner"],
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


def test_get_config_response_is_masked_after_save() -> None:
    save_response = client.put(
        "/api/desktop/config",
        json={
            "llm": {
                "provider": "mimo",
                "api_key": SECRET,
                "base_url": "https://api.xiaomimimo.com/v1",
                "model": "mimo-v2.5-pro",
                "enabled": True,
            },
            "backend_port": 8010,
        },
    )

    assert save_response.status_code == 200
    assert SECRET not in save_response.text
    assert "api_key" not in save_response.json()["llm"]

    response = client.get("/api/desktop/config")

    assert response.status_code == 200
    assert SECRET not in response.text
    assert response.json() == {
        "llm": {
            "provider": "mimo",
            "base_url": "https://api.xiaomimimo.com/v1",
            "model": "mimo-v2.5-pro",
            "enabled": True,
            "has_api_key": True,
            "masked_api_key": "••••••••",
            "last_test_success": None,
            "last_test_message": None,
        },
        "backend_port": 8010,
    }


def test_save_config_updates_runtime_env_vars_without_leaking_api_key() -> None:
    response = client.put(
        "/api/desktop/config",
        json={
            "llm": {
                "provider": "mimo",
                "api_key": SECRET,
                "base_url": "https://api.xiaomimimo.com/v1",
                "model": "mimo-v2.5-pro",
                "enabled": True,
            },
            "backend_port": 8010,
        },
    )

    assert response.status_code == 200
    assert SECRET not in response.text
    assert '"api_key"' not in json.dumps(response.json(), ensure_ascii=False)
    assert desktop_config_service.os.environ["ZHIFAN_LLM_API_KEY"] == SECRET
    assert desktop_config_service.os.environ["ZHIFAN_LLM_BASE_URL"] == "https://api.xiaomimimo.com/v1"
    assert desktop_config_service.os.environ["ZHIFAN_LLM_MODEL"] == "mimo-v2.5-pro"
    assert desktop_config_service.os.environ["ZHIFAN_LLM_ENABLED"] == "1"


def test_update_llm_config_response_is_masked_and_blank_key_preserves_existing_secret() -> None:
    initial_response = client.put(
        "/api/desktop/config",
        json={
            "llm": {
                "provider": "deepseek",
                "api_key": SECRET,
                "base_url": "https://api.deepseek.com/v1",
                "model": "deepseek-chat",
                "enabled": True,
            },
            "backend_port": 8010,
        },
    )
    assert initial_response.status_code == 200

    response = client.put(
        "/api/desktop/config/llm?provider=mimo&api_key=&base_url=https://api.xiaomimimo.com/v1&model=mimo-v2.5&enabled=true"
    )

    assert response.status_code == 200
    assert SECRET not in response.text
    assert '"api_key"' not in json.dumps(response.json(), ensure_ascii=False)
    assert response.json()["llm"] == {
        "provider": "mimo",
        "base_url": "https://api.xiaomimimo.com/v1",
        "model": "mimo-v2.5",
        "enabled": True,
        "has_api_key": True,
        "masked_api_key": "••••••••",
        "last_test_success": None,
        "last_test_message": None,
    }
    assert desktop_config_service.os.environ["ZHIFAN_LLM_API_KEY"] == SECRET

    config_file_text = desktop_config_service.CONFIG_FILE.read_text(encoding="utf-8")
    assert SECRET in config_file_text


def test_config_status_only_exposes_has_api_key() -> None:
    save_response = client.put(
        "/api/desktop/config",
        json={
            "llm": {
                "provider": "deepseek",
                "api_key": SECRET,
                "base_url": "https://api.deepseek.com/v1",
                "model": "deepseek-chat",
                "enabled": True,
            },
            "backend_port": 8010,
        },
    )
    assert save_response.status_code == 200

    response = client.get("/api/desktop/config/status")

    assert response.status_code == 200
    assert SECRET not in response.text
    assert '"api_key"' not in json.dumps(response.json(), ensure_ascii=False)
    assert response.json()["has_api_key"] is True


def test_test_connection_uses_request_body_and_persists_connected_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.services.desktop_config_service.httpx.AsyncClient", _OkModelsClient)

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
    assert SECRET not in response.text

    status_response = client.get("/api/desktop/config/status")
    assert status_response.status_code == 200
    assert status_response.json()["state"] == "connected"


def test_fetch_models_falls_back_to_builtin_models_when_remote_request_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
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
    monkeypatch: pytest.MonkeyPatch,
) -> None:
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
        "message": "无法获取远端模型列表，已显示内置推荐模型",
        "provider": "mimo",
        "model": "mimo-v2.5-pro",
    }
    assert SECRET not in response.text
