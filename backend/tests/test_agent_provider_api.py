"""Agent provider/price/usage API shape.

The API layer only validates input, calls the Application layer and maps error
codes; these tests pin the wire contract the settings screen will consume:

* a credential is answered as a mask and never as a value or a reference;
* a provider may legally have no credential (local gateway);
* "test connection" is an honest probe: the model list **and** one real
  1-token chat, because a readable list does not mean a run can talk (#173);
* a missing price and an unmeasured token count are ``null``, distinguishable
  from a real 0 by ``pricedCalls`` / ``unpricedCalls`` / ``usageSource``.
"""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime, timedelta
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import agent as agent_api
from app.api import agent_usage as agent_usage_api
from app.services import secret_store
from app.services.agent import wiring
from app.services.agent.agent_store import ProviderCallRecord
from app.services.agent.runtime_adapter import RuntimeConfigSnapshot
from app.services.agent.wiring import build_services
from app.services.provider_headers import KEYLESS_AUTH_PLACEHOLDER
from app.services.agent_store_sqlite import build_store
from app.storage import database
from tests.agent_support import START, MutableClock

MODEL = "opencode-go/deepseek-v4.1-flash"

#: The usage report windows default to "the last N days relative to the real clock",
#: so a fixture that pins calls to ``START`` silently falls out of the window once
#: enough calendar days pass (the same class of bug as #448). Every usage-report
#: request in this file pins the window around the fixture clock instead.
USAGE_WINDOW = {
    "from": (START - timedelta(days=1)).isoformat(),
    "to": (START + timedelta(days=3)).isoformat(),
}
SECRET_VALUE = "sk-test-only-not-a-real-key"


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(agent_api.router, prefix="/api")
    app.include_router(agent_usage_api.router, prefix="/api")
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


def test_a_chinese_name_is_saved_with_an_ascii_location(db_path: Path, tmp_path: Path) -> None:
    """A create must answer 201, not fail after the row is already committed.

    The slug keeps the characters of the name, so a Chinese name reaches the
    ``Location`` header as non-latin-1 text and the response blows up *after*
    the insert: the user sees "save failed", the row exists and is selected, and
    a retry collides with it. The header carries the id percent-encoded instead,
    and following it resolves to the same row.
    """

    _wire(db_path, tmp_path)
    client = _client()
    body = _provider_body(name="本机网关")

    created = client.post("/api/agent/providers", json=body)

    assert created.status_code == 201
    assert created.json()["providerId"] == "本机网关"
    location = created.headers["Location"]
    assert location.isascii()
    assert location == (
        "/api/agent/providers/%E6%9C%AC%E6%9C%BA%E7%BD%91%E5%85%B3"
    )

    followed = client.get(location)
    assert followed.status_code == 200
    assert followed.json()["providerId"] == "本机网关"
    assert followed.json()["name"] == "本机网关"

    duplicate = client.post("/api/agent/providers", json=body)
    assert duplicate.status_code == 409
    listed = client.get("/api/agent/providers").json()["providers"]
    assert [item["providerId"] for item in listed] == ["本机网关"]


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
def _models_server(
    *,
    status: int = 200,
    body: object | None = None,
    chat_status: int = 200,
    chat_body: object | None = None,
):
    """A fake provider: a ``/models`` read and a ``/chat/completions`` call.

    Both requests are recorded, so a test can assert not only what came back but
    *how many* requests the probe made - the chat probe must not run when the
    list read already failed.
    """

    payload = json.dumps(body if body is not None else {"data": [{"id": MODEL}]})
    chat_payload = json.dumps(
        chat_body
        if chat_body is not None
        else {"choices": [{"message": {"role": "assistant", "content": "p"}}]}
    )
    seen: list[dict[str, str]] = []

    class Handler(BaseHTTPRequestHandler):
        def _answer(self, status_code: int, text: str) -> None:
            encoded = text.encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def do_GET(self):  # noqa: N802 - http.server API
            seen.append({"path": self.path, "authorization": self.headers.get("Authorization", "")})
            self._answer(status, payload)

        def do_POST(self):  # noqa: N802 - http.server API
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            seen.append(
                {
                    "path": self.path,
                    "authorization": self.headers.get("Authorization", ""),
                    "body": raw.decode("utf-8"),
                }
            )
            self._answer(chat_status, chat_payload)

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


def test_a_keyless_provider_is_probed_with_the_run_marker_not_a_bearer(
    db_path: Path, tmp_path: Path
) -> None:
    """A loopback provider needs no key: the probe carries the shared marker (#695).

    The Agent run declares the same fixed, non-secret value, so "test connection"
    answers the question the run will actually ask. Sending **no** header here was
    how the two paths came to disagree.
    """

    _wire(db_path, tmp_path)
    client = _client()

    with _models_server() as (base_url, seen):
        client.post("/api/agent/providers", json=_provider_body(baseUrl=base_url))
        client.post("/api/agent/providers/magpie/test")

    assert seen[0]["authorization"] == KEYLESS_AUTH_PLACEHOLDER


def test_a_remote_provider_without_a_credential_is_probed_without_authorization(
    db_path: Path, tmp_path: Path
) -> None:
    """No key and no keyless declaration: the probe still sends nothing (#75/#153).

    A 401 after this request never saw a key, so it must not be reported as a
    refused key.
    """

    _wire(db_path, tmp_path)
    client = _client()

    with _models_server() as (base_url, seen):
        client.post(
            "/api/agent/providers",
            json=_provider_body(baseUrl=base_url, authMode="custom"),
        )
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


def test_a_probe_that_can_chat_reports_the_chat_as_verified(
    db_path: Path, tmp_path: Path
) -> None:
    """A readable list is not enough: the probe also sends one 1-token chat."""

    _wire(db_path, tmp_path)
    client = _client()

    with _models_server() as (base_url, seen):
        client.post(
            "/api/agent/providers",
            json=_provider_body(baseUrl=base_url, apiKey=SECRET_VALUE),
        )
        response = client.post("/api/agent/providers/magpie/test")

    body = response.json()
    assert body["reachable"] is True
    assert body["chatVerified"] is True
    assert body["chatHttpStatus"] == 200
    assert isinstance(body["chatLatencyMs"], int) and body["chatLatencyMs"] >= 0
    assert body["chatErrorCode"] is None
    assert body["chatMessage"] == "HTTP 200，对话可用"
    assert body["message"] == "HTTP 200，对话可用"
    # The list first, then exactly one chat call, for the current model only.
    assert [entry["path"] for entry in seen] == ["/v1/models", "/v1/chat/completions"]
    assert json.loads(seen[1]["body"]) == {
        "model": MODEL,
        "messages": [{"role": "user", "content": "ping"}],
        "max_tokens": 1,
    }
    assert seen[1]["authorization"] == f"Bearer {SECRET_VALUE}"


def test_a_readable_model_list_with_a_refused_chat_is_not_verified(
    db_path: Path, tmp_path: Path
) -> None:
    """The bug this covers: ``/models`` says yes, the first run gets a 401."""

    _wire(db_path, tmp_path)
    client = _client()

    with _models_server(
        chat_status=401, chat_body={"error": {"message": "Invalid API Key"}}
    ) as (base_url, _seen):
        client.post(
            "/api/agent/providers",
            json=_provider_body(baseUrl=base_url, apiKey=SECRET_VALUE),
        )
        response = client.post("/api/agent/providers/magpie/test")

    body = response.json()
    # The list really is readable - that fact is not withdrawn.
    assert body["reachable"] is True
    assert body["httpStatus"] == 200
    assert body["modelIds"] == [MODEL]
    # ...but the provider is not usable for a run, and the code says why.
    assert body["chatVerified"] is False
    assert body["chatHttpStatus"] == 401
    assert body["chatErrorCode"] == "AUTH_INVALID"
    assert body["chatMessage"] == "模型列表可读，但对话被拒（HTTP 401）：密钥被拒绝"
    assert body["message"] == "模型列表可读，但对话被拒（HTTP 401）：密钥被拒绝"
    # The key really was attached, so the 401 is about the key, not about a
    # request that never carried one.
    assert body["authDelivery"] == "sent"


def test_a_chat_that_refuses_the_model_is_not_reported_as_a_bad_key(
    db_path: Path, tmp_path: Path
) -> None:
    """A 404 that names the model is "no access to this model", not "bad key"."""

    _wire(db_path, tmp_path)
    client = _client()

    with _models_server(
        chat_status=404, chat_body={"error": {"message": f"model {MODEL} not found"}}
    ) as (base_url, _seen):
        client.post(
            "/api/agent/providers",
            json=_provider_body(baseUrl=base_url, apiKey=SECRET_VALUE),
        )
        response = client.post("/api/agent/providers/magpie/test")

    body = response.json()
    assert body["reachable"] is True
    assert body["chatVerified"] is False
    assert body["chatHttpStatus"] == 404
    assert body["chatErrorCode"] == "MODEL_NOT_ENTITLED"
    # The model id is named: "the key is fine, this model is not available".
    assert MODEL in body["chatMessage"]
    assert "密钥" not in body["chatMessage"]
    assert body["chatMessage"] == (
        f"模型列表可读，但模型「{MODEL}」不在该服务商的可用范围（HTTP 404）"
    )


def test_a_refused_model_list_does_not_send_a_chat_request(
    db_path: Path, tmp_path: Path
) -> None:
    """One doomed request is enough: a failed list read skips the chat probe."""

    _wire(db_path, tmp_path)
    client = _client()

    with _models_server(status=401, body={"error": {"message": "no"}}) as (base_url, seen):
        client.post(
            "/api/agent/providers",
            json=_provider_body(baseUrl=base_url, apiKey=SECRET_VALUE),
        )
        response = client.post("/api/agent/providers/magpie/test")

    body = response.json()
    assert body["reachable"] is False
    assert [entry["path"] for entry in seen] == ["/v1/models"]
    assert len(seen) == 1
    assert body["chatVerified"] is False
    assert body["chatHttpStatus"] is None
    assert body["chatErrorCode"] is None
    assert body["chatMessage"] == ""


def test_a_model_missing_from_the_list_is_not_asked_for(
    db_path: Path, tmp_path: Path
) -> None:
    """A preset model id the provider does not serve must not cost a 404.

    ``/models`` already answered ``[{"id": "other"}]``. Sending a chat for a
    model that is not in that list can only fail, so the probe says so locally.
    """

    _wire(db_path, tmp_path)
    client = _client()

    with _models_server(body={"data": [{"id": "other-model"}]}) as (base_url, seen):
        client.post(
            "/api/agent/providers",
            json=_provider_body(baseUrl=base_url, apiKey=SECRET_VALUE),
        )
        response = client.post("/api/agent/providers/magpie/test")

    body = response.json()
    assert body["reachable"] is True
    assert body["modelIds"] == ["other-model"]
    # No chat request at all: the answer is already known.
    assert [entry["path"] for entry in seen] == ["/v1/models"]
    assert body["chatVerified"] is False
    assert body["chatHttpStatus"] is None
    assert body["chatErrorCode"] == "MODEL_NOT_ENTITLED"
    assert f"「{MODEL}」" in body["chatMessage"]
    assert "没有发出对话请求" in body["chatMessage"]
    assert body["message"] == body["chatMessage"]


def test_a_probe_reports_the_urls_it_called_and_the_key_it_sent(
    db_path: Path, tmp_path: Path
) -> None:
    """Two checkable facts: which URLs, and whether a key was attached."""

    _wire(db_path, tmp_path)
    client = _client()

    with _models_server() as (base_url, _seen):
        client.post(
            "/api/agent/providers",
            json=_provider_body(baseUrl=base_url, apiKey=SECRET_VALUE),
        )
        body = client.post("/api/agent/providers/magpie/test").json()

    host = base_url.removeprefix("http://")
    assert body["modelsEndpoint"] == f"{host}/models"
    assert body["chatEndpoint"] == f"{host}/chat/completions"
    assert body["authDelivery"] == "sent"
    assert SECRET_VALUE not in json.dumps(body, ensure_ascii=False)


def test_a_key_bound_to_another_address_is_reported_as_not_sent(
    db_path: Path, tmp_path: Path
) -> None:
    """The 401 root cause: no key was attached, so the key is not the problem."""

    _wire(db_path, tmp_path)
    client = _client()

    with _models_server(
        chat_status=401, chat_body={"error": {"message": "Invalid API Key"}}
    ) as (base_url, seen):
        client.post(
            "/api/agent/providers",
            json=_provider_body(baseUrl=base_url, apiKey=SECRET_VALUE),
        )
        # What an earlier build left behind after an address change: the file is
        # bound to another endpoint, so it is deliberately not sent.
        secret_store.save_secret(
            tmp_path / "secrets" / "magpie.json",
            SECRET_VALUE,
            {"provider": "magpie", "base_url": "https://elsewhere.invalid/v1"},
        )
        body = client.post("/api/agent/providers/magpie/test").json()

    # No request carried a key, and the chat probe was skipped instead of being
    # sent anonymously (a 401 there would read as a rejected key).
    assert [entry["authorization"] for entry in seen] == [""]
    assert body["authDelivery"] == "mismatch"
    assert body["credentialReadable"] is False
    assert "已保存的密钥属于另一个服务地址" in body["chatMessage"]
    assert "密钥被拒绝" not in body["chatMessage"]


def test_a_probe_result_never_carries_the_credential(
    db_path: Path, tmp_path: Path
) -> None:
    """The chat request sends the key; the answer to the user never contains it."""

    _wire(db_path, tmp_path)
    client = _client()

    with _models_server() as (base_url, seen):
        client.post(
            "/api/agent/providers",
            json=_provider_body(baseUrl=base_url, apiKey=SECRET_VALUE),
        )
        response = client.post("/api/agent/providers/magpie/test")

    # It really was sent to the provider (both requests), and never echoed.
    assert [entry["authorization"] for entry in seen] == [
        f"Bearer {SECRET_VALUE}",
        f"Bearer {SECRET_VALUE}",
    ]
    assert SECRET_VALUE not in response.text
    body = response.json()
    for value in body.values():
        assert SECRET_VALUE not in str(value)
    assert SECRET_VALUE not in json.dumps(body, ensure_ascii=False)


def test_a_provider_with_no_usable_credential_skips_the_chat_probe(
    db_path: Path, tmp_path: Path
) -> None:
    """``run`` refuses this configuration, so the probe does not pretend to try.

    A stored-but-unreadable key is the case: ``resolve_snapshot_credential``
    raises before a runtime starts, so a 401 here would read as "the key was
    refused" when in fact none was sent (#173).
    """

    _wire(db_path, tmp_path)
    client = _client()

    with _models_server() as (base_url, seen):
        client.post(
            "/api/agent/providers",
            json=_provider_body(baseUrl=base_url, apiKey=SECRET_VALUE),
        )
        (tmp_path / "secrets" / "magpie.json").unlink()
        response = client.post("/api/agent/providers/magpie/test")

    body = response.json()
    assert body["reachable"] is True
    assert body["credentialReadable"] is False
    assert body["chatVerified"] is False
    assert body["chatHttpStatus"] is None
    assert body["chatErrorCode"] is None
    assert body["chatMessage"] == "模型列表可读，未验证对话：缺少可用凭据"
    assert [entry["path"] for entry in seen] == ["/v1/models"]


def test_test_connection_verify_chat_false_probes_only_models(
    db_path: Path, tmp_path: Path
) -> None:
    _wire(db_path, tmp_path)
    client = _client()

    with _models_server() as (base_url, seen):
        client.post(
            "/api/agent/providers",
            json=_provider_body(baseUrl=base_url, apiKey=SECRET_VALUE),
        )
        response = client.post(
            "/api/agent/providers/magpie/test", json={"verifyChat": False}
        )

    assert response.status_code == 200
    body = response.json()
    assert body["reachable"] is True
    assert body["chatVerified"] is False
    assert body["chatHttpStatus"] is None
    assert body["providerId"] == "magpie"
    assert body["modelId"] == MODEL
    assert body["endpoint"].endswith("/v1")
    assert [entry["path"] for entry in seen] == ["/v1/models"]
    assert "对话可用" not in body["message"]


def test_test_connection_models_failure_includes_sanitized_context(
    db_path: Path, tmp_path: Path
) -> None:
    _wire(db_path, tmp_path)
    client = _client()

    with _models_server(
        status=403, body={"error": {"message": f"IP not allowed for {SECRET_VALUE}"}}
    ) as (base_url, _seen):
        client.post(
            "/api/agent/providers",
            json=_provider_body(baseUrl=f"{base_url}?token=secret-query", apiKey=SECRET_VALUE),
        )
        response = client.post(
            "/api/agent/providers/magpie/test", json={"verifyChat": False}
        )

    assert response.status_code == 200
    body = response.json()
    assert body["reachable"] is False
    assert body["httpStatus"] == 403
    assert "token=secret-query" not in response.text
    assert SECRET_VALUE not in response.text
    assert body["providerId"] == "magpie"
    assert body["modelId"] == MODEL
    assert body["endpoint"].endswith("/v1")
    assert "IP not allowed" in body["message"]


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


def test_the_default_window_is_the_last_thirty_days(db_path: Path, tmp_path: Path) -> None:
    _wire(db_path, tmp_path)
    client = _client()

    payload = client.get("/api/agent/usage/daily").json()

    start = datetime.fromisoformat(payload["from"])
    end = datetime.fromisoformat(payload["to"])
    assert timedelta(days=30) < end - start < timedelta(days=32)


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
    daily = client.get("/api/agent/usage/daily", params=USAGE_WINDOW).json()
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

    by_model = client.get("/api/agent/usage/by-model", params=USAGE_WINDOW).json()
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


def _stamp_days_ago(days: int, *, offset: str = "", date_only: bool = False) -> str:
    """A timestamp relative to now, so this test cannot expire.

    These cases used to carry literal November 2026 stamps. One of them only
    sends ``to``, so ``from`` defaults to ``now - DEFAULT_USAGE_WINDOW_DAYS``
    (30): the fixed ``to`` was still inside the default window on 2026-12-04 and
    already outside it at 00:42Z the next day, which turned a mixed-awareness
    regression test into a calendar time bomb that broke every pull request.
    """
    stamp = datetime.now(UTC) - timedelta(days=days)
    if date_only:
        return stamp.strftime("%Y-%m-%d")
    return stamp.strftime("%Y-%m-%dT%H:%M") + offset


@pytest.mark.parametrize(
    "params",
    [
        # ``datetime-local`` shape: no offset. Parsed as UTC, so this is a usable
        # window instead of a naive/aware comparison.
        {"from": _stamp_days_ago(10), "to": _stamp_days_ago(6)},
        # The same wall-clock time in two zones: +08:00 is 8 hours earlier in
        # UTC, so the pair is a valid window only once the offset is honoured.
        {"from": _stamp_days_ago(5, offset="+08:00"), "to": _stamp_days_ago(5, offset="+00:00")},
        # Mixed forms: date-only lower bound, offset upper bound.
        {"from": _stamp_days_ago(20, date_only=True), "to": _stamp_days_ago(6, offset="-05:00")},
        # Mixed awareness is the case that used to raise TypeError (500): the
        # omitted bound defaults to an aware "now", so a naive value met an aware
        # one in the ``to <= from`` comparison.
        {"from": _stamp_days_ago(20)},
        # Only ``to``: ``from`` defaults to ``now - 30 days``, so this stays
        # inside the default window on every calendar day.
        {"to": _stamp_days_ago(1)},
        {"from": _stamp_days_ago(20), "to": _stamp_days_ago(6, offset="+00:00")},
        {"from": _stamp_days_ago(20, offset="+00:00"), "to": _stamp_days_ago(6)},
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

    body = _client().get("/api/agent/usage/daily", params=USAGE_WINDOW).json()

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


# ---------------------------------------------------------------------------
# A draft probe: the settings screen must be able to check a typed config
# before it is saved (#413)
# ---------------------------------------------------------------------------


def _static_http_client(status: int, models: tuple[str, ...] = (), seen: list[str | None] | None = None):
    """A provider that answers ``status``; records the header it received."""

    class _Response:
        status_code = status

        def json(self) -> dict[str, object]:
            return {"data": [{"id": model_id} for model_id in models]}

    class _Client:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def __enter__(self) -> "_Client":
            return self

        def __exit__(self, *_exc: object) -> bool:
            return False

        def get(self, _url: str, *, headers: dict[str, str]) -> _Response:
            if seen is not None:
                seen.append(headers.get("Authorization"))
            return _Response()

        def post(self, _url: str, **_kwargs: object) -> _Response:
            raise AssertionError("a draft probe must not send a chat request")

    return lambda **_kwargs: _Client()


def test_a_draft_probe_reads_the_model_list_and_stores_nothing(
    db_path: Path, tmp_path: Path
) -> None:
    services = _wire(db_path, tmp_path)
    client = _client()
    seen: list[str | None] = []
    services.providers._http_client = _static_http_client(
        200, ("alpha-1", "alpha-2"), seen
    )

    response = client.post(
        "/api/agent/providers/probe",
        json={
            "name": "Alpha",
            "baseUrl": "https://alpha.example.invalid/v1",
            "apiKey": SECRET_VALUE,
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["reachable"] is True
    assert body["modelIds"] == ["alpha-1", "alpha-2"]
    assert body["authDelivery"] == "sent"
    # The id a create would derive, so the report names the provider the same way
    # the saved row will.
    assert body["providerId"] == "alpha"
    assert seen == [f"Bearer {SECRET_VALUE}"]
    # A probe is a read: no row, no credential file, nothing in the registry.
    assert client.get("/api/agent/providers").json()["providers"] == []
    assert services.providers.list() == ()
    assert not (tmp_path / "secrets").exists()
    # The typed key is used to build one header and never echoed back.
    assert SECRET_VALUE not in response.text


def test_a_draft_probe_reports_a_refusal_without_storing_the_key(
    db_path: Path, tmp_path: Path
) -> None:
    services = _wire(db_path, tmp_path)
    client = _client()
    services.providers._http_client = _static_http_client(401)

    body = client.post(
        "/api/agent/providers/probe",
        json={
            "name": "Alpha",
            "baseUrl": "https://alpha.example.invalid/v1",
            "apiKey": SECRET_VALUE,
        },
    ).json()

    assert body["reachable"] is False
    assert body["httpStatus"] == 401
    # The report says an Authorization header was attached: a 401 here is the key
    # being refused, not a key that was never sent (#75/#153).
    assert body["authDelivery"] == "sent"
    assert body["modelsEndpoint"] == "alpha.example.invalid/v1/models"
    assert SECRET_VALUE not in json.dumps(body)
