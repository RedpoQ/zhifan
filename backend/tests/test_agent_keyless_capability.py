"""A provider that needs no credential is *ready*, not "missing a key".

``agent_providers.credential_ref`` is a locator that may legally be ``NULL``
(migration 0015: a local gateway answers without authentication). ``GET
/agent/capability`` therefore has to answer "can the Agent send with the selected
provider", not "was a key stored": with ``credential_ref IS NULL`` there is
nothing to read and nothing missing, and a run of that provider really does
succeed. A non-``NULL`` reference whose file cannot be read is still not ready.

The settings list keeps reporting the other fact per row ("is a credential
stored", ``credentialConfigured``), which stays ``false`` for a keyless provider;
this module pins that the two facts are not the same question.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import agent as agent_api
from app.services.agent import wiring
from app.services.agent.fake_runtime import FakeRuntime
from app.services.agent.runtime_registry import ConfigurableRuntimeProvider
from app.services.agent.memory_store import MemoryAgentStore
from app.services.agent.wiring import build_services
from app.storage import database
from tests.agent_support import MutableClock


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


def _wire(db_path: Path, tmp_path: Path, runtime: FakeRuntime | None) -> None:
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


def _create_keyless(provider_id: str = "gateway") -> dict:
    """A local gateway: no ``apiKey`` in the request, so ``credential_ref`` is NULL."""

    response = _client().post(
        "/api/agent/providers",
        json={
            "name": provider_id,
            "kind": "api_key",
            "protocol": "openai-compatible",
            "baseUrl": f"http://127.0.0.1:3425/{provider_id}/v1",
            "models": [{"id": "local-model", "name": "Local Model"}],
            "currentModelId": "local-model",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_a_keyless_provider_is_capable_without_a_credential(
    db_path: Path, tmp_path: Path
) -> None:
    runtime = FakeRuntime()
    _wire(db_path, tmp_path, runtime)
    created = _create_keyless()

    body = _client().get("/api/agent/capability").json()

    assert created["credentialConfigured"] is False  # the row stores no credential
    assert body["runtime_ready"] is True
    assert body["profile_ready"] is True
    # Nothing to read and nothing missing: the keyless provider needs no credential.
    assert body["credential_configured"] is True
    assert body["reason"] is None
    assert body["activeProviderId"] == "gateway"
    assert body["selectionReady"] is True


def test_a_keyless_provider_run_really_succeeds(
    db_path: Path, tmp_path: Path
) -> None:
    """The contradiction that started this: capability said "no key", the run worked."""

    runtime = FakeRuntime()
    _wire(db_path, tmp_path, runtime)
    _create_keyless()

    response = _client().post("/api/agent/runs", json={"input": "本地网关跑一次"})

    assert response.status_code == 202, response.text
    assert response.json()["state"] == "completed"
    started = runtime.start_requests[0]
    assert started.config.provider_profile_id == "gateway"
    # A keyless provider carries no credential reference into the run.
    assert started.config.credential_ref == ""
    assert _client().get("/api/agent/capability").json()["reason"] is None


def test_a_keyless_provider_without_a_runtime_still_reports_no_runtime(
    db_path: Path, tmp_path: Path
) -> None:
    _wire(db_path, tmp_path, runtime=None)
    _create_keyless()

    body = _client().get("/api/agent/capability").json()

    # Order is unchanged: the runtime is the outer fact.
    assert body["credential_configured"] is True
    assert body["reason"] == "no_runtime"


def test_the_provider_list_still_reports_an_absent_credential_per_row(
    db_path: Path, tmp_path: Path
) -> None:
    """The list answers "is a credential stored", which is a different fact."""

    _wire(db_path, tmp_path, FakeRuntime())
    _create_keyless()

    listing = _client().get("/api/agent/providers").json()

    row = listing["providers"][0]
    assert row["providerId"] == "gateway"
    assert row["credentialConfigured"] is False
    assert row["credentialMasked"] is None
    assert listing["activeProviderId"] == "gateway"
