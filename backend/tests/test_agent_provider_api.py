"""Agent provider/price/usage API shape.

The API layer only validates input, calls the Application layer and maps error
codes; these tests pin the wire contract the settings screen will consume:

* a credential is answered as a mask and never as a value or a reference;
* a provider may legally have no credential (local gateway);
* "test connection" is an honest probe of the provider's own ``/models``;
* a missing price and an unmeasured token count are ``null``, distinguishable
  from a real 0 by ``pricedCalls`` / ``unpricedCalls`` / ``usageSource``.
"""

from __future__ import annotations

import json
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import agent as agent_api
from app.services.agent import wiring
from app.services.agent.agent_store import ProviderCallRecord
from app.services.agent.runtime_adapter import RuntimeConfigSnapshot
from app.services.agent.wiring import build_services
from app.services.agent_store_sqlite import build_store
from app.storage import database
from tests.agent_support import START, MutableClock

MODEL = "opencode-go/deepseek-v4.1-flash"
SECRET_VALUE = "sk-test-only-not-a-real-key"


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(agent_api.router, prefix="/api")
    return TestClient(app)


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


def _wire(db_path: Path, tmp_path: Path, clock: MutableClock | None = None):
    """Compose the services the way startup does, with no injected profiles.

    ``profiles=None`` is what makes ``build_services`` load the persisted
    configuration into the registry — the production assembly path.
    """

    resolved_clock = clock or MutableClock()
    services = build_services(
        store=build_store(db_path),
        db_path=db_path,
        clock=resolved_clock,
    )
    # Keep the credential file out of the developer's home directory.
    services.providers._secret_dir = tmp_path / "secrets"
    wiring.configure(services)
    return services


def _provider_body(**overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "name": "magpie",
        "kind": "subscription",
        "protocol": "openai-compatible",
        "baseUrl": "http://127.0.0.1:3425/v1",
        "models": [{"id": MODEL, "name": "DeepSeek V4.1 Flash", "maxTokens": 384000}],
    }
    body.update(overrides)
    return body


# ---------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------


def test_create_list_update_delete_round_trip(db_path: Path, tmp_path: Path) -> None:
    _wire(db_path, tmp_path)
    client = _client()

    created = client.post("/api/agent/providers", json=_provider_body())
    assert created.status_code == 201
    body = created.json()
    assert body["providerId"] == "magpie"
    assert body["currentModelId"] == MODEL
    assert body["credentialConfigured"] is False
    assert body["credentialMasked"] is None
    assert created.headers["Location"] == "/api/agent/providers/magpie"

    listed = client.get("/api/agent/providers")
    assert [item["providerId"] for item in listed.json()["providers"]] == ["magpie"]

    updated = client.put(
        "/api/agent/providers/magpie",
        json=_provider_body(baseUrl="http://127.0.0.1:9999/v1", name="magpie local"),
    )
    assert updated.status_code == 200
    assert updated.json()["baseUrl"] == "http://127.0.0.1:9999/v1"

    assert client.delete("/api/agent/providers/magpie").status_code == 204
    assert client.get("/api/agent/providers/magpie").status_code == 404


def test_a_credential_is_needed_by_nobody_and_always_masked(
    db_path: Path, tmp_path: Path
) -> None:
    services = _wire(db_path, tmp_path)
    client = _client()

    created = client.post("/api/agent/providers", json=_provider_body(apiKey=SECRET_VALUE))
    body = created.json()
    assert body["credentialConfigured"] is True
    assert body["credentialMasked"] == "••••••••"
    assert SECRET_VALUE not in created.text
    assert "secret:agent" not in created.text
    assert services.providers.get("magpie").profile().credential_ref == "secret:agent/magpie"

    # A local gateway: no credential at all is a valid configuration.
    local = client.post(
        "/api/agent/providers",
        json=_provider_body(name="local-gateway", baseUrl="http://127.0.0.1:1234/v1"),
    )
    assert local.status_code == 201
    assert local.json()["credentialConfigured"] is False


def test_error_mapping_uses_the_frozen_codes(db_path: Path, tmp_path: Path) -> None:
    _wire(db_path, tmp_path)
    client = _client()
    client.post("/api/agent/providers", json=_provider_body())

    duplicate = client.post("/api/agent/providers", json=_provider_body())
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"]["code"] == "REVISION_CONFLICT"

    unknown = client.get("/api/agent/providers/nope")
    assert unknown.status_code == 404
    assert unknown.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"

    invalid = client.post("/api/agent/providers", json=_provider_body(kind="oauth"))
    assert invalid.status_code == 422  # rejected by the request model

    invalid_catalog = client.post(
        "/api/agent/providers",
        json=_provider_body(name="other", models=[{"id": MODEL}], currentModelId="missing"),
    )
    assert invalid_catalog.status_code == 400
    assert invalid_catalog.json()["detail"]["code"] == "MODEL_CAPABILITY_UNSUPPORTED"


def test_unwired_composition_answers_source_unavailable() -> None:
    response = _client().get("/api/agent/providers")

    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "SOURCE_UNAVAILABLE"


def test_the_existing_profiles_contract_still_answers(
    db_path: Path, tmp_path: Path
) -> None:
    _wire(db_path, tmp_path)
    client = _client()
    client.post("/api/agent/providers", json=_provider_body(apiKey=SECRET_VALUE))

    response = client.get("/api/agent/profiles")

    assert response.status_code == 200
    (profile,) = response.json()["profiles"]
    # Backward compatible shape, now backed by the persisted row.
    assert profile["profileId"] == "magpie"
    assert profile["modelId"] == MODEL
    assert profile["hasCredentialRef"] is True
    assert SECRET_VALUE not in response.text


# ---------------------------------------------------------------------------
# Connection test
# ---------------------------------------------------------------------------


@contextmanager
def _models_server(*, status: int = 200, body: object | None = None):
    payload = json.dumps(body if body is not None else {"data": [{"id": MODEL}]})
    seen: list[dict[str, str]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - http.server API
            seen.append({"path": self.path, "authorization": self.headers.get("Authorization", "")})
            encoded = payload.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, *_args):  # keep the test output clean
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/v1", seen
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_test_connection_reports_what_the_provider_answered(
    db_path: Path, tmp_path: Path
) -> None:
    _wire(db_path, tmp_path)
    client = _client()

    with _models_server() as (base_url, seen):
        client.post(
            "/api/agent/providers",
            json=_provider_body(baseUrl=base_url, apiKey=SECRET_VALUE),
        )
        response = client.post("/api/agent/providers/magpie/test")

    assert response.status_code == 200
    body = response.json()
    assert body["reachable"] is True
    assert body["httpStatus"] == 200
    assert body["modelIds"] == [MODEL]
    assert seen and seen[0]["path"] == "/v1/models"
    # The credential is sent to the provider and never echoed back.
    assert seen[0]["authorization"] == f"Bearer {SECRET_VALUE}"
    assert SECRET_VALUE not in response.text


def test_a_provider_without_credential_is_probed_without_authorization(
    db_path: Path, tmp_path: Path
) -> None:
    _wire(db_path, tmp_path)
    client = _client()

    with _models_server() as (base_url, seen):
        client.post("/api/agent/providers", json=_provider_body(baseUrl=base_url))
        client.post("/api/agent/providers/magpie/test")

    assert seen[0]["authorization"] == ""


def test_a_refusing_provider_is_reported_as_not_reachable(
    db_path: Path, tmp_path: Path
) -> None:
    _wire(db_path, tmp_path)
    client = _client()

    with _models_server(status=401, body={"error": {"message": "no"}}) as (base_url, _seen):
        client.post("/api/agent/providers", json=_provider_body(baseUrl=base_url))
        response = client.post("/api/agent/providers/magpie/test")

    body = response.json()
    assert body["reachable"] is False
    assert body["httpStatus"] == 401
    assert body["modelIds"] == []


def test_an_unreachable_endpoint_is_reported_honestly(
    db_path: Path, tmp_path: Path
) -> None:
    _wire(db_path, tmp_path)
    client = _client()
    # Port 1 on loopback refuses the connection immediately.
    client.post("/api/agent/providers", json=_provider_body(baseUrl="http://127.0.0.1:1/v1"))

    response = client.post("/api/agent/providers/magpie/test")

    body = response.json()
    assert body["reachable"] is False
    assert body["httpStatus"] is None
    assert "could not be reached" in body["message"]


# ---------------------------------------------------------------------------
# Prices and usage aggregation
# ---------------------------------------------------------------------------


def test_prices_round_trip_and_unknown_models_are_rejected(
    db_path: Path, tmp_path: Path
) -> None:
    _wire(db_path, tmp_path)
    client = _client()
    client.post("/api/agent/providers", json=_provider_body())

    saved = client.put(
        "/api/agent/providers/magpie/prices",
        json={
            "modelId": MODEL,
            "inputPerMtok": 0.25,
            "outputPerMtok": 1.5,
            "currency": "USD",
            "priceVersion": "2026-11-13",
        },
    )
    assert saved.status_code == 200
    assert saved.json()["inputPerMtok"] == 0.25

    listed = client.get("/api/agent/providers/magpie/prices").json()
    assert listed["providerId"] == "magpie"
    assert [price["modelId"] for price in listed["prices"]] == [MODEL]

    assert client.delete(
        "/api/agent/providers/magpie/prices", params={"modelId": MODEL}
    ).status_code == 204
    assert client.get("/api/agent/providers/magpie/prices").json()["prices"] == []
    missing = client.delete("/api/agent/providers/magpie/prices", params={"modelId": MODEL})
    assert missing.status_code == 404


def test_daily_and_by_model_reports_separate_unknown_from_zero(
    db_path: Path, tmp_path: Path
) -> None:
    services = _wire(db_path, tmp_path)
    services.providers.create(_draft())
    store = services.store

    def call(call_id: str, *, day: int, prompt: int | None, cost: float | None) -> None:
        store.record_provider_call(
            ProviderCallRecord(
                id=call_id,
                run_id=_run(store, services, call_id),
                provider_profile_id="magpie",
                provider="magpie",
                model_id=MODEL,
                started_at=START.replace(day=day),
                ended_at=START.replace(day=day),
                status="ok",
                prompt_tokens=prompt,
                completion_tokens=None if prompt is None else prompt // 2,
                total_tokens=None if prompt is None else prompt + prompt // 2,
                usage_source="unknown" if prompt is None else "provider",
                cost_estimate=cost,
                cost_currency="USD" if cost is not None else None,
                price_version="v1" if cost is not None else None,
            )
        )

    call("call-measured", day=5, prompt=1000, cost=None)
    call("call-unknown", day=5, prompt=None, cost=None)
    call("call-priced", day=6, prompt=2000, cost=0.5)

    client = _client()
    daily = client.get("/api/agent/usage/daily").json()
    assert daily["groupBy"] == "day"
    by_day = {bucket["day"]: bucket for bucket in daily["buckets"]}
    assert set(by_day) == {"2026-11-05", "2026-11-06"}

    mixed = by_day["2026-11-05"]
    # Two calls, one unmeasured: the total is unknown, not the measured subtotal.
    assert mixed["calls"] == 2
    assert mixed["measuredCalls"] == 1
    assert mixed["unknownCalls"] == 1
    assert mixed["totalTokens"] is None
    assert mixed["usageSource"] == "provider"
    # Nothing was priced: cost is null with the counts that explain why.
    assert mixed["cost"] is None
    assert (mixed["pricedCalls"], mixed["unpricedCalls"]) == (0, 1)

    assert mixed["mixedCurrency"] is False

    priced = by_day["2026-11-06"]
    assert priced["totalTokens"] == 3000
    assert priced["cost"] == 0.5
    assert priced["costCurrency"] == "USD"
    assert priced["costSource"] == "estimated"

    by_model = client.get("/api/agent/usage/by-model").json()
    assert by_model["groupBy"] == "model"
    (bucket,) = by_model["buckets"]
    assert (bucket["provider"], bucket["modelId"]) == ("magpie", MODEL)
    assert bucket["calls"] == 3


def test_a_report_window_must_be_ordered_and_parsable(
    db_path: Path, tmp_path: Path
) -> None:
    _wire(db_path, tmp_path)
    client = _client()

    assert client.get("/api/agent/usage/daily", params={"from": "not-a-date"}).status_code == 422
    reversed_window = client.get(
        "/api/agent/usage/daily", params={"from": "2026-11-10", "to": "2026-11-01"}
    )
    assert reversed_window.status_code == 422


def _draft():
    from app.services.agent.provider_service import ProviderDraft, ProviderModel

    return ProviderDraft(
        id="magpie",
        name="magpie",
        kind="subscription",
        protocol="openai-compatible",
        base_url="http://127.0.0.1:3425/v1",
        models=(ProviderModel(MODEL, "DeepSeek V4.1 Flash", 384000),),
    )


def _run(store, services, label: str) -> str:
    """A real run row, because ``provider_calls.run_id`` is a foreign key."""

    conversation = services.conversations.create(title=label)
    record = services.runs.create_run(
        conversation_id=conversation.id,
        user_input=label,
        runtime_kind="fake",
        config=RuntimeConfigSnapshot(
            provider_profile_id="magpie",
            provider="magpie",
            model_id=MODEL,
            base_url="http://127.0.0.1:3425/v1",
            credential_ref="",
        ),
    )
    return record.id


def test_re_adding_a_provider_does_not_break_the_working_credential(
    db_path: Path, tmp_path: Path
) -> None:
    """The duplicate POST is the realistic path: a settings screen sent twice.

    It must be rejected *and* leave the stored key usable — the whole point of a
    credential is that the next run and the next connection test still work.
    """

    services = _wire(db_path, tmp_path)
    client = _client()

    with _models_server() as (base_url, seen):
        first = client.post(
            "/api/agent/providers",
            json=_provider_body(baseUrl=base_url, apiKey=SECRET_VALUE),
        )
        assert first.status_code == 201

        duplicate = client.post(
            "/api/agent/providers",
            json=_provider_body(baseUrl=base_url, apiKey="sk-second-value"),
        )
        assert duplicate.status_code == 409
        assert duplicate.json()["detail"]["code"] == "REVISION_CONFLICT"

        # The provider is unchanged and still says "configured".
        current = client.get("/api/agent/providers/magpie").json()
        assert current["credentialConfigured"] is True
        assert current["baseUrl"] == base_url

        probe = client.post("/api/agent/providers/magpie/test")

    assert probe.status_code == 200
    assert probe.json()["reachable"] is True
    # The first (live) key is the one that was sent; the rejected one never was.
    assert seen[-1]["authorization"] == f"Bearer {SECRET_VALUE}"
    assert services.providers.get("magpie").credential_ref == "secret:agent/magpie"


@pytest.mark.parametrize(
    "params",
    [
        # ``datetime-local`` shape: no offset. Parsed as UTC, so this is a usable
        # window instead of a naive/aware comparison.
        {"from": "2026-11-01T00:00", "to": "2026-11-05T00:00"},
        # Ordered on the wall clock *and* in UTC (+08:00 is 8h earlier in UTC).
        {"from": "2026-11-02T00:30+08:00", "to": "2026-11-02T00:00+00:00"},
        # Mixed forms: date-only lower bound, offset upper bound.
        {"from": "2026-11-01", "to": "2026-11-03T10:00-05:00"},
        # Mixed awareness is the case that used to raise TypeError (500): the
        # omitted bound defaults to an aware "now", so a naive value met an aware
        # one in the ``to <= from`` comparison. Each of these four pairs one naive
        # timestamp with an aware one.
        {"from": "2026-11-01T00:00"},
        {"to": "2026-11-05T00:00"},
        {"from": "2026-11-01T00:00", "to": "2026-11-05T00:00+00:00"},
        {"from": "2026-11-01T00:00+00:00", "to": "2026-11-05T00:00"},
    ],
)
def test_usage_windows_accept_naive_and_offset_timestamps(
    db_path: Path, tmp_path: Path, params: dict[str, str]
) -> None:
    _wire(db_path, tmp_path)

    response = _client().get("/api/agent/usage/daily", params=params)

    assert response.status_code == 200
    assert response.json()["buckets"] == []


@pytest.mark.parametrize(
    "params",
    [
        # Reversed on the wall clock *and* in UTC: a real validation error.
        {"from": "2026-11-05T00:00", "to": "2026-11-01T00:00"},
        # Same instant twice: the window is empty, which the endpoint rejects
        # (unchanged rule: ``to`` must be after ``from``).
        {"from": "2026-11-01T00:00", "to": "2026-11-01T00:00"},
        # Ordered on the wall clock but reversed in UTC (23:00-05:00 is 04:00Z
        # the next day): the UTC comparison is the one that counts.
        {"from": "2026-11-01T23:00-05:00", "to": "2026-11-02T00:00+00:00"},
        {"from": "nonsense", "to": "2026-11-01"},
    ],
)
def test_a_usage_window_that_cannot_be_read_is_a_validation_error(
    db_path: Path, tmp_path: Path, params: dict[str, str]
) -> None:
    _wire(db_path, tmp_path)

    response = _client().get("/api/agent/usage/daily", params=params)

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "VALIDATION_FAILED"


def test_the_wire_says_why_a_cost_is_withheld(db_path: Path, tmp_path: Path) -> None:
    """Two currencies never become one number; the flag travels to the client."""

    services = _wire(db_path, tmp_path)
    services.providers.create(_draft())
    store = services.store

    for index, currency in enumerate(("USD", "CNY"), start=1):
        store.record_provider_call(
            ProviderCallRecord(
                id=f"call-{currency}",
                run_id=_run(store, services, f"mixed-{currency}"),
                provider_profile_id="magpie",
                provider="magpie",
                model_id=MODEL,
                started_at=START,
                ended_at=START,
                status="ok",
                prompt_tokens=1000,
                completion_tokens=500,
                total_tokens=1500,
                usage_source="provider",
                cost_estimate=float(index),
                cost_currency=currency,
                price_version="v1",
            )
        )

    body = _client().get("/api/agent/usage/daily").json()

    (bucket,) = body["buckets"]
    assert bucket["pricedCalls"] == 2
    assert bucket["unpricedCalls"] == 0
    assert bucket["totalTokens"] == 3000
    assert bucket["cost"] is None
    assert bucket["costCurrency"] is None
    assert bucket["costSource"] is None
    assert bucket["mixedCurrency"] is True
    assert body["totals"]["cost"] is None
    assert body["totals"]["mixedCurrency"] is True
