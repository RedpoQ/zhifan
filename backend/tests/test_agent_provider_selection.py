"""One selection fact: which provider a run uses, and what capability reports.

These are the observable contracts of the config unification (ADR §4.2/§4.3):

* ``GET /agent/capability`` no longer reads the legacy desktop ``llm`` section.
  ``credential_configured`` is "the provider a run would use has a credential
  reference whose file is readable";
* the three legacy fields keep their names; ``activeProviderId`` and
  ``selectionReady`` are added, and ``reason`` gains ``no_active_provider``;
* ``POST /agent/runs`` without ``profileId`` uses the active provider, falls back
  to the only candidate, and refuses to guess when two exist (never
  ``profiles[0]``, never SQL order);
* ``PUT /agent/active-provider`` is the only write entry, an explicit
  ``profileId`` overrides one run without changing it, and the first provider
  created becomes active.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import agent as agent_api
from app.services import desktop_config_service
from app.services.agent import wiring
from app.services.agent.fake_runtime import FakeRuntime
from app.services.agent.memory_store import MemoryAgentStore
from app.services.agent.wiring import build_services
from app.storage import database
from tests.agent_support import MutableClock

FAKE_KEY = "sk-fake-for-selection-tests-only"
LEGACY_KEY = "sk-legacy-desktop-only"


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(agent_api.router, prefix="/api")
    return TestClient(app)


@pytest.fixture(autouse=True)
def _reset_wiring(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    wiring.reset()
    # Never let a provider service fall back to the developer's real ~/.zhifan
    # if the private ``_secret_dir`` hook below ever changes (review L4).
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    yield
    wiring.reset()


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


@pytest.fixture()
def runtime() -> FakeRuntime:
    return FakeRuntime()


def _wire(
    db_path: Path, tmp_path: Path, runtime: FakeRuntime | None = None, profiles=None, *,
    clock: MutableClock | None = None,
):
    """Compose the way production does, against a real migrated database."""

    from app.services.agent.runtime_registry import ConfigurableRuntimeProvider

    runtimes = ConfigurableRuntimeProvider()
    if runtime is not None:
        runtimes.register(runtime)
    services = build_services(
        store=MemoryAgentStore(),
        db_path=db_path,
        clock=clock or MutableClock(),
        runtimes=runtimes,
        profiles=profiles,
    )
    # Keep credential files out of the developer's home directory.
    services.providers._secret_dir = tmp_path / "agent-secrets"
    wiring.configure(services)
    return services


def _create(provider_id: str, *, api_key: str | None = FAKE_KEY, model: str = "model-a") -> dict:
    body = {
        "name": provider_id,
        "kind": "api_key",
        "protocol": "openai-compatible",
        "baseUrl": f"https://{provider_id}.example.invalid/v1",
        "models": [{"id": model, "name": model}],
        "currentModelId": model,
    }
    if api_key is not None:
        body["apiKey"] = api_key
    response = _client().post("/api/agent/providers", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _isolate_legacy_config(tmp_path: Path, monkeypatch, *, api_key: str | None) -> Path:
    config_file = tmp_path / "legacy" / "config.json"
    if api_key is not None:
        config_file.parent.mkdir(parents=True, exist_ok=True)
        config_file.write_text(
            json.dumps(
                {
                    "llm": {
                        "provider": "deepseek",
                        "api_key": api_key,
                        "base_url": "https://legacy.example.invalid/v1",
                        "model": "legacy-model",
                        "enabled": True,
                    },
                    "backend_port": 8010,
                }
            ),
            encoding="utf-8",
            newline="\n",
        )
    monkeypatch.setattr(desktop_config_service, "CONFIG_FILE", config_file)
    monkeypatch.setattr(desktop_config_service, "CONFIG_DIR", config_file.parent)
    return config_file


# ---------------------------------------------------------------------------
# Capability is decided by the provider side
# ---------------------------------------------------------------------------


def test_capability_ignores_a_legacy_desktop_key(
    db_path: Path, tmp_path: Path, runtime: FakeRuntime, monkeypatch
) -> None:
    _isolate_legacy_config(tmp_path, monkeypatch, api_key=LEGACY_KEY)
    _wire(db_path, tmp_path, runtime)

    body = _client().get("/api/agent/capability").json()

    # The legacy key is still on disk for the non-Agent chains, but it is no
    # longer what "the Agent is configured" means.
    assert body["credential_configured"] is False
    assert body["profile_ready"] is False
    assert body["reason"] == "no_profile"
    assert body["activeProviderId"] is None
    assert body["selectionReady"] is False


def test_capability_reads_the_selected_provider_credential(
    db_path: Path, tmp_path: Path, runtime: FakeRuntime, monkeypatch
) -> None:
    _isolate_legacy_config(tmp_path, monkeypatch, api_key=None)
    _wire(db_path, tmp_path, runtime)
    _create("alpha")

    body = _client().get("/api/agent/capability").json()

    assert body["runtime_ready"] is True
    assert body["profile_ready"] is True
    assert body["credential_configured"] is True
    assert body["reason"] is None
    assert body["activeProviderId"] == "alpha"
    assert body["selectionReady"] is True


def test_capability_reports_a_provider_whose_credential_file_is_missing(
    db_path: Path, tmp_path: Path, runtime: FakeRuntime
) -> None:
    """A reference that does not resolve is still not ready (unlike keyless).

    ``credential_ref`` non-NULL says "a key is required"; a missing/unreadable file
    for it is a real gap the user has to fill. A ``NULL`` reference is the other
    state (a local gateway needs none) and reads as capable - see
    ``test_agent_keyless_capability.py``.
    """

    services = _wire(db_path, tmp_path, runtime)
    _create("alpha")
    services.providers.credential_path("alpha").unlink()

    body = _client().get("/api/agent/capability").json()

    assert body["profile_ready"] is True
    assert body["credential_configured"] is False
    assert body["reason"] == "no_credential"
    assert body["activeProviderId"] == "alpha"
    assert body["selectionReady"] is True


def test_capability_refuses_to_pick_between_two_providers(
    db_path: Path, tmp_path: Path, runtime: FakeRuntime
) -> None:
    _wire(db_path, tmp_path, runtime)
    _create("alpha")
    _create("beta")
    _create("gamma")
    # Deleting the active provider clears the selection by foreign key while two
    # candidates remain: no fallback may be invented.
    assert _client().delete("/api/agent/providers/alpha").status_code == 204

    body = _client().get("/api/agent/capability").json()

    assert body["profile_ready"] is True
    assert body["activeProviderId"] is None
    assert body["selectionReady"] is False
    assert body["credential_configured"] is False
    assert body["reason"] == "no_active_provider"


def test_capability_reason_order_starts_with_the_runtime(
    db_path: Path, tmp_path: Path
) -> None:
    _wire(db_path, tmp_path, runtime=None)
    _create("alpha")
    _create("beta")
    _create("gamma")
    _client().delete("/api/agent/providers/alpha")

    body = _client().get("/api/agent/capability").json()

    assert body["runtime_ready"] is False
    assert body["reason"] == "no_runtime"


def test_capability_reports_the_single_candidate_fallback(
    db_path: Path, tmp_path: Path, runtime: FakeRuntime
) -> None:
    _wire(db_path, tmp_path, runtime)
    _create("alpha")
    _create("beta")
    _client().delete("/api/agent/providers/alpha")

    body = _client().get("/api/agent/capability").json()

    assert body["activeProviderId"] is None
    assert body["selectionReady"] is True
    assert body["credential_configured"] is True
    assert body["reason"] is None


# ---------------------------------------------------------------------------
# Connectivity: "configured" and "answers" are two different facts (#413)
# ---------------------------------------------------------------------------


def _http_client(
    status: int,
    *,
    models: tuple[str, ...] = (),
    calls: list[tuple[str, float | None]] | None = None,
):
    """A provider that answers ``status``; records what it was asked.

    ``calls`` keeps the URL and the timeout the probe handed to the client, so a
    test can prove both the request count and that the budget is bounded without
    sleeping.
    """

    class _Response:
        status_code = status

        def json(self) -> dict[str, object]:
            return {"data": [{"id": model_id} for model_id in models]}

    class _Client:
        def __init__(self, **kwargs: object) -> None:
            self._timeout = kwargs.get("timeout")

        def __enter__(self) -> "_Client":
            return self

        def __exit__(self, *_exc: object) -> bool:
            return False

        def get(self, url: str, **_kwargs: object) -> _Response:
            if calls is not None:
                calls.append((url, self._timeout))  # type: ignore[arg-type]
            return _Response()

        def post(self, _url: str, **_kwargs: object) -> _Response:
            # The startup probe reads the model list only: one chat request would
            # cost money for an answer the settings screen cannot use.
            raise AssertionError("the connectivity probe must not send a chat request")

    return lambda **kwargs: _Client(**kwargs)


def test_capability_separates_an_unreachable_provider_from_a_missing_one(
    db_path: Path, tmp_path: Path, runtime: FakeRuntime
) -> None:
    """A key that is refused is not the same state as no configuration at all."""

    services = _wire(db_path, tmp_path, runtime)
    _create("alpha")
    services.providers._http_client = _http_client(401)

    connectivity = services.connectivity.probe_once()
    assert connectivity.status == "unreachable"

    body = _client().get("/api/agent/capability").json()

    # Nothing is *missing* (the configuration is complete and authenticates), yet
    # the endpoint refuses the request: the two facts stay apart.
    assert body["reason"] is None
    assert body["selectionReady"] is True
    assert body["providerConnectivity"]["status"] == "unreachable"
    assert body["providerConnectivity"]["httpStatus"] == 401
    assert body["providerConnectivity"]["providerId"] == "alpha"


def test_capability_reads_a_reachable_provider_as_reachable(
    db_path: Path, tmp_path: Path, runtime: FakeRuntime
) -> None:
    services = _wire(db_path, tmp_path, runtime)
    _create("alpha")
    services.providers._http_client = _http_client(200, models=("model-a",))

    services.connectivity.probe_once()

    body = _client().get("/api/agent/capability").json()

    assert body["providerConnectivity"]["status"] == "reachable"
    assert body["providerConnectivity"]["httpStatus"] == 200


def test_capability_reports_unknown_connectivity_before_any_probe(
    db_path: Path, tmp_path: Path, runtime: FakeRuntime
) -> None:
    """"Not checked yet" must not read as "broken" (a probe is not free)."""

    services = _wire(db_path, tmp_path, runtime)
    _create("alpha")

    body = _client().get("/api/agent/capability").json()

    assert body["providerConnectivity"]["status"] == "unknown"
    assert body["providerConnectivity"]["httpStatus"] is None
    assert body["providerConnectivity"]["providerId"] is None


def test_the_startup_probe_asks_the_provider_once_with_a_bounded_timeout(
    db_path: Path, tmp_path: Path, runtime: FakeRuntime
) -> None:
    """One ``GET /models`` on a background thread: no retry loop, no hang."""

    services = _wire(db_path, tmp_path, runtime)
    _create("alpha")
    calls: list[tuple[str, float | None]] = []
    services.providers._http_client = _http_client(401, calls=calls)

    thread = services.connectivity.start()
    assert thread is not None
    thread.join(timeout=10)

    assert len(calls) == 1
    url, timeout = calls[0]
    assert url.endswith("/models")
    assert timeout is not None and timeout <= 8.0
    # A repeated startup hook (a second composition in the same process) must not
    # probe again: the slot is taken and the answer is already published.
    assert services.connectivity.start() is None
    assert len(calls) == 1
    assert services.connectivity.snapshot().status == "unreachable"


def test_expired_connectivity_is_refreshed_on_the_next_check(
    db_path: Path, tmp_path: Path, runtime: FakeRuntime
) -> None:
    clock = MutableClock()
    services = _wire(db_path, tmp_path, runtime, clock=clock)
    _create("alpha")
    calls: list[tuple[str, float | None]] = []
    services.providers._http_client = _http_client(401, calls=calls)
    first = services.connectivity.start()
    assert first is not None
    first.join(timeout=10)
    assert services.connectivity.snapshot().status == "unreachable"

    clock.advance(600)
    services.providers._http_client = _http_client(200, models=("model-a",), calls=calls)
    refresh = services.connectivity.start()
    assert refresh is not None
    refresh.join(timeout=10)

    assert _client().get("/api/agent/capability").json()["providerConnectivity"]["status"] == "reachable"
    assert len(calls) == 2


def test_capability_replaces_an_expired_answer_with_unknown_until_refresh(
    db_path: Path, tmp_path: Path, runtime: FakeRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = MutableClock()
    services = _wire(db_path, tmp_path, runtime, clock=clock)
    _create("alpha")
    services.providers._http_client = _http_client(401)
    assert services.connectivity.probe_once().status == "unreachable"
    clock.advance(600)
    services.providers._http_client = _http_client(200, models=("model-a",))
    real_start = services.connectivity.start
    threads = []

    def start():
        thread = real_start()
        threads.append(thread)
        return thread

    monkeypatch.setattr(services.connectivity, "start", start)
    client = _client()
    expired = client.get("/api/agent/capability").json()["providerConnectivity"]
    assert expired["status"] == "unknown"
    assert len(threads) == 1 and threads[0] is not None
    threads[0].join(timeout=10)
    refreshed = client.get("/api/agent/capability").json()["providerConnectivity"]
    assert refreshed["status"] == "reachable"
    assert len(threads) == 1


# ---------------------------------------------------------------------------
# A run without profileId follows the same rule
# ---------------------------------------------------------------------------


def test_run_without_profile_id_uses_the_active_provider(
    db_path: Path, tmp_path: Path, runtime: FakeRuntime
) -> None:
    _wire(db_path, tmp_path, runtime)
    _create("alpha")
    _create("beta")
    assert _client().put("/api/agent/active-provider", json={"providerId": "beta"}).status_code == 200

    response = _client().post("/api/agent/runs", json={"input": "教我二分查找"})

    assert response.status_code == 202, response.text
    assert runtime.start_requests[0].config.provider_profile_id == "beta"


def test_run_without_profile_id_uses_the_only_candidate(
    db_path: Path, tmp_path: Path, runtime: FakeRuntime
) -> None:
    _wire(db_path, tmp_path, runtime)
    _create("alpha")
    _create("beta")
    _client().delete("/api/agent/providers/alpha")

    response = _client().post("/api/agent/runs", json={"input": "教我二分查找"})

    assert response.status_code == 202, response.text
    assert runtime.start_requests[0].config.provider_profile_id == "beta"


def test_run_with_two_providers_and_no_active_is_rejected(
    db_path: Path, tmp_path: Path, runtime: FakeRuntime
) -> None:
    services = _wire(db_path, tmp_path, runtime)
    _create("alpha")
    _create("beta")
    _create("gamma")
    _client().delete("/api/agent/providers/alpha")

    response = _client().post("/api/agent/runs", json={"input": "教我二分查找"})

    assert response.status_code == 503
    error = response.json()["detail"]
    assert error["code"] == "MODEL_NOT_CONFIGURED"
    assert error["reason"] == "no_active_provider"
    # Nothing was created: no run, no conversation, and the runtime never started.
    assert runtime.start_requests == []
    assert services.store.list_runs_in_states(
        frozenset({"queued", "running", "completed", "failed", "cancelled"})
    ) == []


def test_explicit_profile_id_overrides_one_run_without_changing_the_active_one(
    db_path: Path, tmp_path: Path, runtime: FakeRuntime
) -> None:
    _wire(db_path, tmp_path, runtime)
    _create("alpha")
    _create("beta")
    assert _client().put("/api/agent/active-provider", json={"providerId": "alpha"}).status_code == 200

    response = _client().post(
        "/api/agent/runs", json={"input": "教我二分查找", "profileId": "beta"}
    )

    assert response.status_code == 202, response.text
    assert runtime.start_requests[0].config.provider_profile_id == "beta"
    body = _client().get("/api/agent/capability").json()
    assert body["activeProviderId"] == "alpha"


# ---------------------------------------------------------------------------
# The active provider has one write entry
# ---------------------------------------------------------------------------


def test_put_active_provider_is_the_single_write_entry(
    db_path: Path, tmp_path: Path
) -> None:
    _wire(db_path, tmp_path)
    _create("alpha")
    _create("beta")

    response = _client().put("/api/agent/active-provider", json={"providerId": "beta"})

    assert response.status_code == 200
    assert response.json() == {"activeProviderId": "beta"}
    listing = _client().get("/api/agent/providers").json()
    assert listing["activeProviderId"] == "beta"


def test_put_active_provider_rejects_an_unknown_provider(
    db_path: Path, tmp_path: Path
) -> None:
    _wire(db_path, tmp_path)
    _create("alpha")

    response = _client().put("/api/agent/active-provider", json={"providerId": "missing"})

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"
    assert _client().get("/api/agent/providers").json()["activeProviderId"] == "alpha"


def test_the_first_created_provider_is_active_without_a_second_request(
    db_path: Path, tmp_path: Path
) -> None:
    _wire(db_path, tmp_path)

    created = _create("alpha")

    assert created["providerId"] == "alpha"
    assert _client().get("/api/agent/providers").json()["activeProviderId"] == "alpha"


def test_legacy_registry_only_profiles_still_resolve_the_single_candidate(
    db_path: Path, tmp_path: Path, runtime: FakeRuntime
) -> None:
    """A test/runtime-assembled registry keeps the pre-existing single-profile path.

    The registry is the runtime's candidate view; production fills it from the
    provider table, and a special assembly may inject it. One candidate still
    runs, and the capability endpoint does not claim a readable credential it
    cannot resolve (there is no provider row behind that profile).
    """

    from tests.agent_support import default_profile

    from app.services.agent.usage_service import ProviderProfileRegistry

    registry = ProviderProfileRegistry()
    registry.register(default_profile())
    _wire(db_path, tmp_path, runtime, profiles=registry)

    response = _client().post("/api/agent/runs", json={"input": "教我二分查找"})
    assert response.status_code == 202, response.text
    assert runtime.start_requests[0].config.provider_profile_id == "profile-test"

    body = _client().get("/api/agent/capability").json()
    assert body["profile_ready"] is True
    assert body["selectionReady"] is True
    assert body["credential_configured"] is False
