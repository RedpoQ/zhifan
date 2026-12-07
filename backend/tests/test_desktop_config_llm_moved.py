"""``/api/desktop/config*`` degrades to a read-only compatibility surface.

The product decision (ADR §2.1, approved as A2) is that the desktop ``llm``
section is a **migration source**, not a second fact source. So:

* the read endpoints project their ``llm`` section from the unified provider
  configuration — they no longer report the old file;
* a write that touches ``llm`` is refused with a stable code
  (``409 llm_config_moved`` + a pointer to ``/agent/providers``) instead of being
  silently dropped or quietly written to the old store;
* a write that does not touch ``llm`` (``backend_port``) keeps working and leaves
  the ``llm`` section's values alone;
* the compatibility probe endpoints never persist anything, so no request path
  writes the legacy stores.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import agent as agent_api
from app.api import desktop_config as desktop_api
from app.services import desktop_config_service
from app.services.agent import wiring
from app.services.agent.fake_runtime import FakeRuntime
from app.services.agent.runtime_registry import ConfigurableRuntimeProvider
from app.services.agent.memory_store import MemoryAgentStore
from app.services.agent.wiring import build_services
from app.storage import database
from tests.agent_support import MutableClock
from tests.env_isolation import LEGACY_MODEL_ENV_NAMES

SECRET = "sk-compat-secret-should-not-leak"


def _compat_app() -> FastAPI:
    app = FastAPI()
    app.include_router(agent_api.router, prefix="/api")
    app.include_router(desktop_api.router, prefix="/api")
    return app


def _client() -> TestClient:
    return TestClient(_compat_app())


@pytest.fixture(autouse=True)
def _reset_wiring():
    wiring.reset()
    yield
    wiring.reset()


@pytest.fixture(autouse=True)
def isolated_desktop_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / ".zhifan"
    monkeypatch.setattr(desktop_config_service, "CONFIG_DIR", home)
    monkeypatch.setattr(desktop_config_service, "CONFIG_FILE", home / "config.json")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    for name in LEGACY_MODEL_ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    return home / "config.json"


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


def _wire(db_path: Path, tmp_path: Path) -> None:
    runtimes = ConfigurableRuntimeProvider()
    runtimes.register(FakeRuntime())
    services = build_services(
        store=MemoryAgentStore(),
        db_path=db_path,
        clock=MutableClock(),
        runtimes=runtimes,
    )
    services.providers._secret_dir = tmp_path / ".zhifan" / "agent-providers"
    wiring.configure(services)


def _create_provider(name: str = "alpha", *, api_key: str | None = SECRET) -> dict:
    body: dict[str, object] = {
        "name": name,
        "kind": "api_key",
        "protocol": "openai-compatible",
        "baseUrl": f"https://{name}.example.invalid/v1",
        "models": [{"id": "model-a", "name": "Model A"}],
        "currentModelId": "model-a",
    }
    if api_key is not None:
        body["apiKey"] = api_key
    response = _client().post("/api/agent/providers", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _seed_legacy_llm() -> None:
    """The legacy file an installed build wrote: pretty, plus a key from the future.

    ``future_setting`` is not a field any model knows; a port write must keep it
    anyway ("preserve every other key").
    """

    desktop_config_service.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    desktop_config_service.CONFIG_FILE.write_text(
        json.dumps(
            {
                "llm": {
                    "provider": "deepseek",
                    "api_key": SECRET,
                    "base_url": "https://legacy.example.invalid/v1",
                    "model": "legacy-model",
                    "enabled": True,
                },
                "backend_port": 8010,
                "future_setting": {"keep": True},
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _digest(paths: list[Path]) -> list[str | None]:
    return [
        hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None
        for path in paths
    ]


def _tracked() -> list[Path]:
    return [
        desktop_config_service.CONFIG_FILE,
        desktop_config_service._secret_file_path(),
    ]


# ---------------------------------------------------------------------------
# Writes that involve llm are refused, not silently dropped
# ---------------------------------------------------------------------------


def test_put_config_with_an_llm_section_is_moved(isolated_desktop_config: Path) -> None:
    _seed_legacy_llm()
    before = _digest(_tracked())

    response = _client().put(
        "/api/desktop/config",
        json={
            "llm": {
                "provider": "mimo",
                "api_key": "another-key",
                "base_url": "https://api.xiaomimimo.com/v1",
                "model": "mimo-v2.5",
                "enabled": True,
            },
            "backend_port": 8010,
        },
    )

    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "llm_config_moved"
    assert detail["movedTo"] == "/api/agent/providers"
    assert "another-key" not in response.text
    # Neither store changed a byte; the legacy data is preserved for rollback.
    assert _digest(_tracked()) == before


def test_put_config_llm_is_moved(isolated_desktop_config: Path) -> None:
    _seed_legacy_llm()
    before = _digest(_tracked())

    response = _client().put(
        "/api/desktop/config/llm",
        params={"provider": "mimo", "api_key": "", "base_url": "https://b.example/v1"},
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "llm_config_moved"
    assert _digest(_tracked()) == before


def test_a_body_without_llm_still_updates_the_port_and_leaves_llm_alone(
    isolated_desktop_config: Path,
) -> None:
    _seed_legacy_llm()
    before = isolated_desktop_config.read_text(encoding="utf-8")

    response = _client().put("/api/desktop/config", json={"backend_port": 8123})

    assert response.status_code == 200
    # The whole edit is the number: not one byte of the llm section (or of an
    # unknown key) may change, because this file is the migration and rollback
    # source.
    after = isolated_desktop_config.read_text(encoding="utf-8")
    assert after == before.replace('"backend_port": 8010', '"backend_port": 8123')
    stored = json.loads(after)
    assert stored["llm"]["api_key"] == SECRET  # untouched, not re-blanked or re-read
    assert stored["future_setting"] == {"keep": True}
    # Exact response shape: the projection fallback is part of the contract.
    assert response.json() == {
        "llm": {
            "provider": "deepseek",
            "base_url": "",
            "model": "",
            "enabled": False,
            "has_api_key": False,
            "masked_api_key": None,
            "last_test_success": None,
            "last_test_message": None,
        },
        "backend_port": 8123,
    }


def test_a_port_only_write_does_not_reserialize_the_rest_of_the_file(
    isolated_desktop_config: Path,
) -> None:
    """Hand-written or older-build JSON keeps its exact bytes apart from the number.

    A ``json.loads``/``json.dumps`` round trip would rewrite indentation, key order
    and unknown fields; this file is the migration and rollback source, so only the
    value being changed may move.
    """

    desktop_config_service.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    compact = (
        '{"llm":{"provider":"deepseek","api_key":"sk-legacy-key","base_url":"https://a.example/v1",'
        '"model":"m1","enabled":true},"backend_port":8010,"future_setting":[1,2]}'
    )
    isolated_desktop_config.write_text(compact, encoding="utf-8", newline="\n")

    response = _client().put("/api/desktop/config", json={"backend_port": 8123})

    assert response.status_code == 200
    after = isolated_desktop_config.read_text(encoding="utf-8")
    assert after == compact.replace('"backend_port":8010', '"backend_port":8123')
    assert json.loads(after)["llm"]["api_key"] == "sk-legacy-key"
    assert json.loads(after)["future_setting"] == [1, 2]


def test_an_unreadable_config_file_is_refused_instead_of_overwritten(
    isolated_desktop_config: Path,
) -> None:
    """A truncated/hand-broken file is not a licence to drop the llm section."""

    desktop_config_service.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    broken = '{"llm": {"provider": "mimo", "api_key": "sk-legacy'
    isolated_desktop_config.write_text(broken, encoding="utf-8", newline="\n")
    before = _digest(_tracked())

    response = _client().put("/api/desktop/config", json={"backend_port": 8123})

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "desktop_config_unreadable"
    # The file is exactly as it was: no `{"backend_port": N}` replacement.
    assert isolated_desktop_config.read_text(encoding="utf-8") == broken
    assert _digest(_tracked()) == before


def test_a_body_with_llm_in_the_payload_is_still_moved(isolated_desktop_config: Path) -> None:
    _seed_legacy_llm()

    response = _client().put("/api/desktop/config", json={"llm": {}, "backend_port": 8123})

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "llm_config_moved"


# ---------------------------------------------------------------------------
# Reads project the unified configuration
# ---------------------------------------------------------------------------


def test_the_config_read_projects_the_active_provider(
    isolated_desktop_config: Path, db_path: Path, tmp_path: Path
) -> None:
    _seed_legacy_llm()
    _wire(db_path, tmp_path)
    _create_provider("alpha")

    body = _client().get("/api/desktop/config").json()

    assert body["llm"] == {
        "provider": "alpha",
        "base_url": "https://alpha.example.invalid/v1",
        "model": "model-a",
        "enabled": True,
        "has_api_key": True,
        "masked_api_key": "••••••••",
        "last_test_success": None,
        "last_test_message": None,
    }
    assert body["backend_port"] == 8010
    assert SECRET not in json.dumps(body, ensure_ascii=False)


def test_the_status_read_projects_the_active_provider(
    isolated_desktop_config: Path, db_path: Path, tmp_path: Path
) -> None:
    _seed_legacy_llm()
    _wire(db_path, tmp_path)
    _create_provider("alpha")

    body = _client().get("/api/desktop/config/status").json()

    assert body["configured"] is True
    assert body["has_api_key"] is True
    assert body["provider"] == "alpha"
    assert body["base_url"] == "https://alpha.example.invalid/v1"
    assert body["model"] == "model-a"
    assert body["llm_enabled"] is True
    assert body["state"] == "configured"
    assert SECRET not in json.dumps(body, ensure_ascii=False)


def test_status_reports_keyless_provider_as_configured_without_a_saved_key(
    db_path: Path, tmp_path: Path
) -> None:
    _wire(db_path, tmp_path)
    created = _client().post(
        "/api/agent/providers",
        json={
            "name": "local gateway",
            "kind": "api_key",
            "protocol": "openai-compatible",
            "baseUrl": "http://127.0.0.1:11434/v1",
            "models": [{"id": "test-model"}],
            "authMode": "local_no_key",
        },
    )
    assert created.status_code == 201, created.text

    status = _client().get("/api/desktop/config/status").json()
    assert status["configured"] is True
    assert status["state"] == "configured"
    assert status["has_api_key"] is False


def test_the_read_is_unconfigured_when_the_legacy_file_is_all_there_is(
    isolated_desktop_config: Path,
) -> None:
    _seed_legacy_llm()

    config = _client().get("/api/desktop/config").json()
    status = _client().get("/api/desktop/config/status").json()

    # The legacy key is preserved on disk, but it no longer answers this question.
    assert config == {
        "llm": {
            "provider": "deepseek",
            "base_url": "",
            "model": "",
            "enabled": False,
            "has_api_key": False,
            "masked_api_key": None,
            "last_test_success": None,
            "last_test_message": None,
        },
        "backend_port": 8010,
    }
    assert status == {
        "configured": False,
        "provider": None,
        "has_api_key": False,
        "base_url": None,
        "model": None,
        "llm_enabled": False,
        "state": "unconfigured",
        "last_test_message": None,
    }
    assert SECRET in isolated_desktop_config.read_text(encoding="utf-8")


def test_the_read_reports_an_uncredentialed_provider_honestly(
    isolated_desktop_config: Path, db_path: Path, tmp_path: Path
) -> None:
    _wire(db_path, tmp_path)
    _create_provider("alpha", api_key=None)

    status = _client().get("/api/desktop/config/status").json()

    assert status["configured"] is False
    assert status["has_api_key"] is False
    assert status["provider"] == "alpha"
    assert status["state"] == "unconfigured"


# ---------------------------------------------------------------------------
# The compatibility probes never persist
# ---------------------------------------------------------------------------


class _Probe:
    """A fake ``httpx.AsyncClient`` that records what was sent and answers 200."""

    def __init__(self, *args: object, **kwargs: object) -> None:
        pass

    async def __aenter__(self) -> "_Probe":
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    async def get(self, url: str, headers: dict | None = None) -> httpx.Response:
        sent.append((url, dict(headers or {})))
        return httpx.Response(200, json={"data": [{"id": "model-a"}]})


sent: list[tuple[str, dict]] = []


@pytest.fixture()
def probe(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict]]:
    global sent
    sent = []
    monkeypatch.setattr(desktop_config_service.httpx, "AsyncClient", _Probe)
    return sent


def test_the_connection_probe_uses_the_request_without_storing_it(
    isolated_desktop_config: Path, db_path: Path, tmp_path: Path, probe
) -> None:
    _wire(db_path, tmp_path)
    _create_provider("alpha")
    before = _digest(_tracked())

    response = _client().post(
        "/api/desktop/config/test-connection", json={"model": "model-b"}
    )

    assert response.status_code == 200
    assert response.json()["success"] is True
    # The probe targeted the provider endpoint, with the provider credential.
    assert [url for url, _headers in probe] == ["https://alpha.example.invalid/v1/models"]
    assert [headers["Authorization"] for _url, headers in probe] == [f"Bearer {SECRET}"]
    # There is no equivalent column for "last test result"; claiming it was
    # applied would be a lie, and writing it would recreate the second source.
    assert response.json()["applied"] is False
    assert _digest(_tracked()) == before


def test_the_connection_probe_without_a_body_does_not_write_either(
    isolated_desktop_config: Path, db_path: Path, tmp_path: Path, probe
) -> None:
    _wire(db_path, tmp_path)
    _create_provider("alpha")
    before = _digest(_tracked())

    response = _client().post("/api/desktop/config/test-connection")

    assert response.status_code == 200
    assert response.json()["success"] is True
    assert response.json()["applied"] is False
    assert [url for url, _headers in probe] == ["https://alpha.example.invalid/v1/models"]
    assert _digest(_tracked()) == before


def test_the_compatibility_probes_default_to_the_active_provider(
    isolated_desktop_config: Path, db_path: Path, tmp_path: Path, probe
) -> None:
    """The default probe target is the unified configuration, not the old file.

    The legacy file points at another endpoint on purpose: a probe that reads it
    would send the wrong base URL (and potentially the wrong key).
    """

    _seed_legacy_llm()
    _wire(db_path, tmp_path)
    _create_provider("alpha")

    fetched = _client().post(
        "/api/desktop/models/fetch",
        json={"provider": "deepseek", "base_url": "", "model": "", "enabled": True},
    )

    assert fetched.status_code == 200
    assert fetched.json()["success"] is True
    assert fetched.json()["source"] == "remote"
    assert [url for url, _headers in probe] == ["https://alpha.example.invalid/v1/models"]
    assert all(headers["Authorization"] == f"Bearer {SECRET}" for _url, headers in probe)
    assert all("legacy.example.invalid" not in url for url, _headers in probe)


def test_the_probes_report_an_unconfigured_provider_instead_of_falling_back(
    isolated_desktop_config: Path, probe
) -> None:
    """No provider selected: say so, and never reach for the retired llm section."""

    _seed_legacy_llm()

    connection = _client().post("/api/desktop/config/test-connection")
    fetched = _client().post(
        "/api/desktop/models/fetch",
        json={"provider": "deepseek", "base_url": "", "model": "", "enabled": True},
    )

    assert connection.status_code == 200
    assert connection.json()["success"] is False
    assert connection.json()["applied"] is False
    assert "provider" in connection.json()["message"].lower()
    assert fetched.status_code == 200
    assert fetched.json()["success"] is False
    assert fetched.json()["models"] == []
    assert "provider" in fetched.json()["message"].lower()
    # Nothing was sent to the legacy endpoint that is still in config.json.
    assert probe == []


def test_a_port_write_during_a_probe_keeps_the_llm_bytes(
    isolated_desktop_config: Path, db_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A port save and a probe may overlap; the port save owns exactly its number."""

    _seed_legacy_llm()
    _wire(db_path, tmp_path)
    _create_provider("alpha")
    before = isolated_desktop_config.read_bytes()
    async_client = httpx.AsyncClient

    async def scenario() -> None:
        started = asyncio.Event()
        release = asyncio.Event()

        async def remote(outgoing: httpx.Request) -> httpx.Response:
            started.set()
            await release.wait()
            return httpx.Response(200, json={"data": [{"id": "model-a"}]})

        monkeypatch.setattr(
            httpx, "AsyncClient", lambda **kwargs: async_client(transport=httpx.MockTransport(remote), **kwargs)
        )
        async with async_client(transport=httpx.ASGITransport(app=_compat_app()), base_url="http://test") as api:
            pending = asyncio.create_task(api.post("/api/desktop/config/test-connection"))
            try:
                await asyncio.wait_for(started.wait(), timeout=5)
                saved = await api.put("/api/desktop/config", json={"backend_port": 8123})
                assert saved.status_code == 200
            finally:
                release.set()
                completed = await asyncio.wait_for(pending, timeout=5)

            assert completed.status_code == 200
            assert completed.json()["applied"] is False
            # Only the port number changed; every llm byte is still the seeded one.
            after = isolated_desktop_config.read_bytes()
            assert after == before.replace(b'"backend_port": 8010', b'"backend_port": 8123')

    asyncio.run(scenario())
