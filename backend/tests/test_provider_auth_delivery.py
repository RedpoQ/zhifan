"""One provider, one auth delivery - whatever path asks (#695).

"Test connection" and an Agent run are two senders for one configuration. When
they authenticate differently the settings screen can answer "对话可用" while
every sidebar run is refused with HTTP 401, which is the report this file pins:
the two paths must put the *same* ``Authorization`` on the wire, or neither may
send a user key at all.

The gateway below is the isolated fixture (``tests/support/fake_openai_provider``)
on a loopback port; the credential is a throwaway string. Three deliveries are
compared for the same saved provider:

* the settings probe (``ProviderConfigService.test_connection``, real ``httpx``);
* the Agent run (the per-run patch plus the child environment, which is the whole
  contract the DSH adapter hands over - ``apiKeyEnv`` names the variable, and no
  key ever travels in the patch text);
* the direct model call, pinned where every sender asks: the header builder the
  clients call (``provider_headers.request_headers``).

Invariants, not shapes: a saved key reaches all three as the same bearer, a
keyless provider sends the same fixed non-secret marker as the run, and a key
bound to another address is sent by nobody.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from app.services import model_budget
from app.services.agent.provider_service import (
    AUTH_MODE_API_KEY,
    CREDENTIAL_REF_PREFIX,
    ProviderConfigService,
    ProviderDraft,
    ProviderModel,
)
from app.services.agent.run_credential_delivery import (
    KEYLESS_AUTH_PLACEHOLDER,
    CredentialUnavailable,
    PerRunRuntimeEnvironment,
)
from app.services.llm_client import DeepSeekClient
from app.storage import database
from tests.support.fake_openai_provider import (
    AUTHORIZATION_ABSENT,
    AUTHORIZATION_EXPECTED,
    AUTHORIZATION_OTHER,
    FakeOpenAIProvider,
)


class _RecordingClient:
    """Replaces ``httpx.Client`` for one test: records the headers it was sent."""

    seen: list[dict[str, str]] = []

    def __init__(self, *args: object, **kwargs: object) -> None:
        pass

    def __enter__(self) -> "_RecordingClient":
        return self

    def __exit__(self, *exc_info: object) -> None:
        return None

    def post(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        json: object = None,
        **kwargs: object,
    ) -> httpx.Response:
        type(self).seen.append({"headers": dict(headers or {})})
        return httpx.Response(
            status_code=200,
            json={"choices": [{"message": {"role": "assistant", "content": "pong"}}]},
            request=httpx.Request("POST", url, json=json),
        )


@pytest.fixture()
def recorded_client() -> type[_RecordingClient]:
    """A fresh recorder class per test (no state leaks between tests)."""

    return type("_RecordingClientForTest", (_RecordingClient,), {"seen": []})


MODEL = "fixture-model"
FAKE_KEY = "sk-fixture-695-not-a-real-key"




@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


@pytest.fixture()
def service(db_path: Path, tmp_path: Path) -> ProviderConfigService:
    return ProviderConfigService(db_path=db_path, secret_dir=tmp_path / "secrets")


def _draft(base_url: str, **overrides: object) -> ProviderDraft:
    values: dict[str, object] = {
        "id": "gateway",
        "name": "gateway",
        "kind": "api_key",
        "protocol": "openai-compatible",
        "base_url": base_url,
        "models": (ProviderModel(MODEL, MODEL),),
    }
    values.update(overrides)
    return ProviderDraft(**values)


def _move_row_to(db_path: Path, provider_id: str, base_url: str) -> None:
    """Rewrite a row's endpoint behind the service, as a legacy row can be.

    The service refuses this save (#75/#153), so the state a credential file
    bound to another address can still reach a run is created the only other way
    it exists: a row that was written before that guard.
    """

    with database.connection(db_path) as conn:
        conn.execute(
            "UPDATE agent_providers SET base_url = ? WHERE id = ?;",
            (base_url, provider_id),
        )
        conn.commit()




def _run_authorization(prepared) -> str:
    """The ``Authorization`` the DSH child is told to send, from patch + env.

    ``apiKeyEnv`` names the variable whose value becomes the bearer; without it
    the patch declares the header itself. This is the adapter's whole credential
    contract - the value is never in the patch text.
    """

    text = prepared.patches[0].read_text(encoding="utf-8")
    env_name: str | None = None
    declared: dict[str, str] = {}
    in_headers = False
    for line in text.splitlines():
        if line.startswith("        apiKeyEnv:"):
            env_name = line.split(":", 1)[1].strip()
        elif line.strip() == "headers:":
            in_headers = True
        elif in_headers and line.startswith("          ") and ":" in line:
            name, value = line.strip().split(":", 1)
            declared[name.lower()] = json.loads(value.strip())
        elif in_headers:
            in_headers = False
    if env_name is not None:
        assert env_name in prepared.env, "the patch names a variable the run does not carry"
        return f"Bearer {prepared.env[env_name]}"
    return declared.get("authorization", AUTHORIZATION_ABSENT)


def _prepare(service: ProviderConfigService, tmp_path: Path, provider_id: str, run_id: str):
    """The run's artifacts for the saved provider, exactly as the adapter builds them."""

    environment = PerRunRuntimeEnvironment(
        root=tmp_path / "agent-runtime" / "run-config",
        credentials=service,
    )
    snapshot = service.get(provider_id).profile().snapshot()
    return environment.prepare(snapshot, run_id=run_id)




def test_a_saved_key_is_the_same_bearer_for_the_probe_and_the_run(
    service: ProviderConfigService, tmp_path: Path
) -> None:
    with FakeOpenAIProvider(auth=f"Bearer {FAKE_KEY}") as gateway:
        service.create(
            _draft(
                gateway.base_url,
                id="deepseek",
                name="DeepSeek",
                auth_mode=AUTH_MODE_API_KEY,
                credential=FAKE_KEY,
            )
        )
        prepared = _prepare(service, tmp_path, "deepseek", "run-keyed")
        try:
            run_authorization = _run_authorization(prepared)
        finally:
            prepared.cleanup()

        probe = service.test_connection("deepseek")

        assert run_authorization == f"Bearer {FAKE_KEY}"
        assert set(gateway.capture.authorizations()) == {AUTHORIZATION_EXPECTED}
        assert probe.reachable is True
        assert probe.chat_verified is True
        assert probe.chat_http_status == 200
        assert probe.auth_delivery == "sent"


def test_the_probe_and_the_run_are_refused_together_when_the_key_is_wrong(
    service: ProviderConfigService, tmp_path: Path
) -> None:
    """A refused key must not read as "the run works" on only one path."""

    with FakeOpenAIProvider(auth=f"Bearer {FAKE_KEY}-other") as gateway:
        service.create(
            _draft(
                gateway.base_url,
                id="deepseek",
                name="DeepSeek",
                auth_mode=AUTH_MODE_API_KEY,
                credential=FAKE_KEY,
            )
        )
        prepared = _prepare(service, tmp_path, "deepseek", "run-refused")
        try:
            assert _run_authorization(prepared) == f"Bearer {FAKE_KEY}"
        finally:
            prepared.cleanup()

        probe = service.test_connection("deepseek")

        assert set(gateway.capture.authorizations()) == {AUTHORIZATION_OTHER}
        assert probe.reachable is False
        assert probe.http_status == 401
        assert probe.auth_delivery == "sent"




def test_a_keyless_provider_sends_the_run_marker_from_the_probe_too(
    service: ProviderConfigService, tmp_path: Path
) -> None:
    """The settings probe must not authenticate differently from the run.

    A local gateway that reads any ``Authorization`` it is given will refuse a
    request carrying a value it did not issue. Before #695 the run sent the fixed
    marker and the probe sent **no** header at all, so "test connection" was green
    while every sidebar run was answered 401.
    """

    with FakeOpenAIProvider(auth="anonymous") as gateway:
        service.create(_draft(gateway.base_url, id="ollama-local", name="Ollama 本地"))
        prepared = _prepare(service, tmp_path, "ollama-local", "run-keyless")
        try:
            run_authorization = _run_authorization(prepared)
            assert prepared.env == {}, "a keyless run places no credential in the child env"
        finally:
            prepared.cleanup()

        probe = service.test_connection("ollama-local")

        assert run_authorization == KEYLESS_AUTH_PLACEHOLDER
        assert set(gateway.capture.authorizations()) == {AUTHORIZATION_EXPECTED}
        assert probe.auth_delivery == "missing"
        assert probe.reachable is False
        assert probe.http_status == 401


def test_a_keyless_provider_sends_no_bearer_on_any_path(
    service: ProviderConfigService, tmp_path: Path
) -> None:
    """#695 safety: "no key" stays "no key" - the marker is never a bearer shape."""

    with FakeOpenAIProvider(auth="anonymous") as gateway:
        service.create(_draft(gateway.base_url, id="ollama-local", name="Ollama 本地"))
        prepared = _prepare(service, tmp_path, "ollama-local", "run-keyless-shape")
        try:
            run_authorization = _run_authorization(prepared)
        finally:
            prepared.cleanup()
        service.test_connection("ollama-local")

    assert run_authorization == KEYLESS_AUTH_PLACEHOLDER
    assert not run_authorization.lower().startswith("bearer")
    assert gateway.capture.authorizations() == [AUTHORIZATION_EXPECTED]


def test_the_direct_model_path_keeps_its_own_keyless_value(
    monkeypatch: pytest.MonkeyPatch, recorded_client: type[_RecordingClient]
) -> None:
    """The direct clients are **not** moved onto the run's marker (#695 review).

    ``model_access`` hands ``llm_client`` the placeholder as its key, so a direct
    call sends ``Bearer <placeholder>``. That delivery was working before this
    issue; aligning it with the run would move a working caller onto a bare
    marker header, which a gateway that tolerates the bearer shape may refuse.
    The value is pinned here so nobody "aligns" it again by accident.
    """

    monkeypatch.setattr("app.services.llm_client.httpx.Client", recorded_client)
    client = DeepSeekClient(api_key=KEYLESS_AUTH_PLACEHOLDER, base_url="http://127.0.0.1:11434/v1")
    client.answer_with_context(question="Q", context="C", budget=model_budget.EXPLAINER)

    sent = recorded_client.seen[-1]["headers"]
    assert sent["Authorization"] == f"Bearer {KEYLESS_AUTH_PLACEHOLDER}"
    assert sent["Authorization"] != KEYLESS_AUTH_PLACEHOLDER




def test_a_gateway_that_refuses_any_authorization_refuses_the_sidebar_run(
    service: ProviderConfigService, tmp_path: Path
) -> None:
    """A keyless run against an "anonymous only" gateway is still refused.

    pi-ai's request-auth assertion accepts only a real key or one of three auth
    headers, so the run cannot send *no* ``Authorization`` at all (ADR §1.4). A
    gateway that accepts an anonymous request and refuses any present header
    therefore refuses the run: no safe code change inside this constraint fixes
    the sidebar for that shape. What this issue fixed is that the settings screen
    no longer reports "对话可用" first.
    """

    with FakeOpenAIProvider(auth="anonymous") as gateway:
        service.create(_draft(gateway.base_url, id="ollama-local", name="Ollama 本地"))
        prepared = _prepare(service, tmp_path, "ollama-local", "run-anonymous-gateway")
        try:
            run_authorization = _run_authorization(prepared)
        finally:
            prepared.cleanup()

        probe = service.test_connection("ollama-local")

        assert run_authorization == KEYLESS_AUTH_PLACEHOLDER
        assert probe.reachable is False
        assert probe.http_status == 401


def test_the_settings_test_surfaces_the_refusal_as_no_key_sent(
    service: ProviderConfigService,
) -> None:
    """Confirm what the settings screen now reports - the wire facts it reads.

    A keyless provider has no key to be "refused", so the probe reports
    ``authDelivery='missing'`` and the screen composes "未发送密钥（没有可用密钥）"
    from it (``frontend/src/components/settings/agent-provider/format.ts``, pinned
    by ``format.test.ts`` — no frontend change is needed for #695). The refusal
    itself is now observed at test time instead of appearing only in the sidebar.
    """

    with FakeOpenAIProvider(auth="anonymous") as gateway:
        service.create(_draft(gateway.base_url, id="ollama-local", name="Ollama 本地"))
        probe = service.test_connection("ollama-local")

    assert probe.auth_delivery == "missing"
    assert probe.reachable is False
    assert probe.http_status == 401
    assert "密钥被拒绝" not in probe.message
    assert "Ollama 本地" in probe.message




def test_a_key_bound_to_another_address_is_sent_by_neither_path(
    service: ProviderConfigService, db_path: Path, tmp_path: Path
) -> None:
    with FakeOpenAIProvider(auth=f"Bearer {FAKE_KEY}") as gateway:
        service.create(
            _draft(
                gateway.base_url,
                id="deepseek",
                name="DeepSeek",
                auth_mode=AUTH_MODE_API_KEY,
                credential=FAKE_KEY,
            )
        )
        moved_to = gateway.base_url.replace("/v1", "/moved/v1")
        _move_row_to(db_path, "deepseek", moved_to)

        environment = PerRunRuntimeEnvironment(
            root=tmp_path / "agent-runtime" / "run-config",
            credentials=service,
        )
        snapshot = service.get("deepseek").profile().snapshot()
        with pytest.raises(CredentialUnavailable) as caught:
            environment.prepare(snapshot, run_id="run-moved")

        probe = service.test_connection("deepseek")

        assert caught.value.reason == "credential_target_mismatch"
        assert caught.value.code == "MODEL_NOT_CONFIGURED"
        assert probe.auth_delivery == "mismatch"
        assert set(gateway.capture.authorizations()) == {AUTHORIZATION_ABSENT}
        assert not any(
            item.get("authorization") == AUTHORIZATION_EXPECTED
            for item in gateway.capture.requests
        )


def test_the_credential_reference_stays_a_reference(service: ProviderConfigService) -> None:
    """#695 safety: the delivery fix may not turn the reference into a value."""

    config = service.create(
        _draft(
            "http://127.0.0.1:11434/v1",
            id="deepseek",
            name="DeepSeek",
            auth_mode=AUTH_MODE_API_KEY,
            credential=FAKE_KEY,
        )
    )

    assert config.credential_ref == f"{CREDENTIAL_REF_PREFIX}deepseek"
    assert FAKE_KEY not in json.dumps(config.public_view(), ensure_ascii=False)
