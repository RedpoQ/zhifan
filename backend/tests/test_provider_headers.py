"""Which fixed request headers a provider endpoint requires (#512).

``opencode.ai``'s gateway refuses a request that carries no
``x-opencode-session`` header (HTTP 400 ``MissingSessionID``). The DSH run path
sent it from the conversation id, so runs worked; every direct HTTP caller
(``llm_client``, the provider probe) sent only ``Authorization`` and was
refused, which the user saw as "模型出题失败 / 模型点评失败" (L3 evidence: 6 of 13
calls rejected upstream).

``app/services/provider_headers.py`` is now the single owner of the rule. These
tests pin it at each caller, so a new direct request cannot silently drop the
header again, and they pin the merge rule that keeps a declared header from
being overwritten.

Nothing here touches the network: the httpx client and the probe's http client
are fakes that only record what was sent. No test asserts a credential value
beyond the throwaway fixture strings.
"""

from __future__ import annotations

import asyncio
import random
import threading
from datetime import UTC, datetime
from typing import Any, Mapping

import httpx
import pytest

from app.models.desktop_config import LLMProviderConfig
from app.services import desktop_config_service, model_budget
from app.services.agent.provider_probe import probe_connection
from app.services.agent.provider_service import (
    AUTH_STATUS_READY,
    ProviderAuthReadiness,
    ProviderConfig,
    ProviderModel,
    CredentialResolution,
    CREDENTIAL_OK,
)
from app.services.agent import dsh_launch
from app.services.agent.run_credential_delivery import dsh_provider_patch
from app.services.agent.runtime_adapter import RuntimeConfigSnapshot, RuntimeStartRequest
from app.services.llm_client import DeepSeekClient
from app.services.provider_headers import (
    MAGPIE_SESSION_HEADER,
    OPENCODE_SESSION_HEADER,
    USER_AGENT_HEADER,
    app_user_agent,
    default_session_id,
    gateway_session_for,
    request_headers,
    session_header_for,
    session_id_for,
)

OPENCODE_APEX = "https://opencode.ai/inference/go/openai/v1"


# ---------------------------------------------------------------------------
# fakes
# ---------------------------------------------------------------------------


class _RecordingClient:
    """Replaces ``httpx.Client``: records headers, answers with one response."""

    seen: list[dict[str, Any]] = []

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        pass

    def __enter__(self) -> "_RecordingClient":
        return self

    def __exit__(self, *exc_info: object) -> None:
        return None

    def get(
        self, url: str, *, headers: Mapping[str, str] | None = None, **kwargs: Any
    ) -> httpx.Response:
        type(self).seen.append({"method": "GET", "url": url, "headers": dict(headers or {})})
        return httpx.Response(
            status_code=200,
            json={"data": [{"id": "opencode-go/deepseek-v4.1-flash"}]},
            request=httpx.Request("GET", url),
        )

    def post(
        self,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        json: Any = None,
        **kwargs: Any,
    ) -> httpx.Response:
        type(self).seen.append({"method": "POST", "url": url, "headers": dict(headers or {})})
        return httpx.Response(
            status_code=200,
            json={"choices": [{"message": {"role": "assistant", "content": "pong"}}]},
            request=httpx.Request("POST", url, json=json),
        )


@pytest.fixture()
def recorded_client() -> type[_RecordingClient]:
    """A fresh recorder class per test (no state leaks between tests)."""

    recorder = type("_RecordingClientForTest", (_RecordingClient,), {"seen": []})
    return recorder


def _provider_config(base_url: str) -> ProviderConfig:
    now = datetime.now(UTC)
    model = ProviderModel(id="opencode-go/deepseek-v4.1-flash", name="DeepSeek Flash")
    return ProviderConfig(
        id="opencode-go",
        name="opencode-go",
        kind="remote",
        protocol="openai-compatible",
        base_url=base_url,
        credential_ref="secret://opencode-go",
        models=(model,),
        current_model_id=model.id,
        created_at=now,
        updated_at=now,
    )


# ---------------------------------------------------------------------------
# the rule itself
# ---------------------------------------------------------------------------


class TestTheRule:
    def test_the_apex_host_requires_the_session_header(self) -> None:
        # The real provider row uses the apex, not a subdomain: a suffix-only
        # rule would miss it, which is how the direct path stayed broken.
        assert session_header_for(OPENCODE_APEX) == OPENCODE_SESSION_HEADER

    def test_every_subdomain_requires_it(self) -> None:
        assert (
            session_header_for("https://go.opencode.ai/v1") == OPENCODE_SESSION_HEADER
        )

    def test_an_unrelated_host_requires_nothing(self) -> None:
        assert session_header_for("https://api.deepseek.com") is None
        assert session_header_for("https://notopencode.ai/v1") is None
        assert session_header_for("http://127.0.0.1:11434/v1") is None

    def test_the_default_session_id_is_minted_once_per_process(self) -> None:
        first = default_session_id()
        assert first
        assert default_session_id() == first

    def test_a_concurrent_first_call_still_yields_one_value(self) -> None:
        seen: list[str] = []
        lock = threading.Lock()

        def worker() -> None:
            value = default_session_id()
            with lock:
                seen.append(value)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert len(set(seen)) == 1


class TestRequestHeaders:
    def test_the_session_header_is_added_for_opencode(self) -> None:
        headers = request_headers(OPENCODE_APEX, api_key="sk-fixture")
        assert headers[OPENCODE_SESSION_HEADER] == default_session_id()
        assert headers["Authorization"] == "Bearer sk-fixture"

    def test_a_caller_session_id_wins_over_the_process_default(self) -> None:
        headers = request_headers(OPENCODE_APEX, session_id="conversation-42")
        assert headers[OPENCODE_SESSION_HEADER] == "conversation-42"

    def test_no_session_header_for_other_hosts(self) -> None:
        headers = request_headers("https://api.deepseek.com", api_key="sk-fixture")
        assert OPENCODE_SESSION_HEADER not in headers
        assert headers == {
            "Authorization": "Bearer sk-fixture",
            USER_AGENT_HEADER: app_user_agent(),
        }

    def test_declared_headers_are_merged_not_overwritten(self) -> None:
        headers = request_headers(
            OPENCODE_APEX,
            api_key="sk-fixture",
            headers={"Accept": "application/json"},
        )
        # The caller's own header survives, and nothing else is replaced.
        assert headers["Accept"] == "application/json"
        assert headers[OPENCODE_SESSION_HEADER] == default_session_id()
        assert headers["Authorization"] == "Bearer sk-fixture"

    def test_a_declared_authorization_is_not_overwritten(self) -> None:
        headers = request_headers(
            OPENCODE_APEX,
            api_key="sk-fixture",
            headers={"Authorization": "Bearer declared"},
        )
        assert headers["Authorization"] == "Bearer declared"

    def test_no_key_means_no_authorization_header(self) -> None:
        headers = request_headers(OPENCODE_APEX)
        assert "Authorization" not in headers


# ---------------------------------------------------------------------------
# the value rule: who wins, the conversation or the caller's own fallback
# ---------------------------------------------------------------------------


class TestTheValueRule:
    def test_a_conversation_wins_where_the_endpoint_needs_the_header(self) -> None:
        assert session_id_for(OPENCODE_APEX, "conversation-42") == "conversation-42"
        assert (
            session_id_for("https://go.opencode.ai/v1", "conversation-42")
            == "conversation-42"
        )

    def test_a_conversation_never_reaches_an_endpoint_that_needs_no_header(self) -> None:
        # The DSH precedent: the conversation is used only for the gateway that
        # requires the header; elsewhere the caller's own value stands.
        assert (
            session_id_for("https://api.deepseek.com", "conversation-42")
            == default_session_id()
        )

    def test_without_a_conversation_the_process_default_stands(self) -> None:
        assert session_id_for(OPENCODE_APEX, None) == default_session_id()
        # A raw column value: blank counts as no conversation, not as a value.
        assert session_id_for(OPENCODE_APEX, "   ") == default_session_id()

    def test_the_callers_own_fallback_replaces_the_process_default(self) -> None:
        # The run path names its own run; a direct call has no run to name.
        assert (
            session_id_for(OPENCODE_APEX, None, fallback="zhifan-run-1")
            == "zhifan-run-1"
        )
        assert (
            session_id_for(
                "https://api.deepseek.com", "conversation-42", fallback="zhifan-run-1"
            )
            == "zhifan-run-1"
        )


# ---------------------------------------------------------------------------
# the direct client (llm_client) -- this is the path #512 broke
# ---------------------------------------------------------------------------


class TestDirectClient:
    def test_answer_with_context_carries_the_session_header(
        self, monkeypatch: pytest.MonkeyPatch, recorded_client: type[_RecordingClient]
    ) -> None:
        monkeypatch.setattr("app.services.llm_client.httpx.Client", recorded_client)
        client = DeepSeekClient(api_key="sk-fixture", base_url=OPENCODE_APEX)

        client.answer_with_context(question="Q", context="C", budget=model_budget.EXPLAINER)

        sent = recorded_client.seen[-1]["headers"]
        assert sent[OPENCODE_SESSION_HEADER] == default_session_id()
        assert sent["Authorization"] == "Bearer sk-fixture"
        assert sent["Content-Type"] == "application/json"

    def test_two_calls_use_the_same_session_id(
        self, monkeypatch: pytest.MonkeyPatch, recorded_client: type[_RecordingClient]
    ) -> None:
        monkeypatch.setattr("app.services.llm_client.httpx.Client", recorded_client)
        client = DeepSeekClient(api_key="sk-fixture", base_url=OPENCODE_APEX)

        client.answer_with_context(question="Q1", context="C1", budget=model_budget.EXPLAINER)
        client.answer_with_context(question="Q2", context="C2", budget=model_budget.EXPLAINER)

        first, second = (call["headers"] for call in recorded_client.seen)
        assert first[OPENCODE_SESSION_HEADER] == second[OPENCODE_SESSION_HEADER]
        assert first[OPENCODE_SESSION_HEADER]

    def test_one_conversation_sends_one_session_id(
        self, monkeypatch: pytest.MonkeyPatch, recorded_client: type[_RecordingClient]
    ) -> None:
        """#520: a caller holding a conversation pins that id, not the process one."""
        monkeypatch.setattr("app.services.llm_client.httpx.Client", recorded_client)
        client = DeepSeekClient(
            api_key="sk-fixture", base_url=OPENCODE_APEX, conversation_id="conversation-42"
        )

        client.answer_with_context(question="Q1", context="C1", budget=model_budget.EXPLAINER)
        client.answer_with_context(question="Q2", context="C2", budget=model_budget.EXPLAINER)

        first, second = (call["headers"] for call in recorded_client.seen)
        assert first[OPENCODE_SESSION_HEADER] == "conversation-42"
        assert second[OPENCODE_SESSION_HEADER] == "conversation-42"
        # Two conversations must not collapse onto the process-wide id.
        assert first[OPENCODE_SESSION_HEADER] != default_session_id()

    def test_two_conversations_send_two_session_ids(
        self, monkeypatch: pytest.MonkeyPatch, recorded_client: type[_RecordingClient]
    ) -> None:
        monkeypatch.setattr("app.services.llm_client.httpx.Client", recorded_client)
        for conversation in ("conversation-42", "conversation-7"):
            client = DeepSeekClient(
                api_key="sk-fixture",
                base_url=OPENCODE_APEX,
                conversation_id=conversation,
            )
            client.answer_with_context(
                question="Q", context="C", budget=model_budget.EXPLAINER
            )

        first, second = (call["headers"] for call in recorded_client.seen)
        assert first[OPENCODE_SESSION_HEADER] == "conversation-42"
        assert second[OPENCODE_SESSION_HEADER] == "conversation-7"
        assert first[OPENCODE_SESSION_HEADER] != second[OPENCODE_SESSION_HEADER]

    def test_another_provider_gets_no_session_header(
        self, monkeypatch: pytest.MonkeyPatch, recorded_client: type[_RecordingClient]
    ) -> None:
        monkeypatch.setattr("app.services.llm_client.httpx.Client", recorded_client)
        client = DeepSeekClient(
            api_key="sk-fixture", base_url="https://api.deepseek.com"
        )

        client.answer_with_context(question="Q", context="C", budget=model_budget.EXPLAINER)

        assert OPENCODE_SESSION_HEADER not in recorded_client.seen[-1]["headers"]

    def test_the_app_names_itself_and_its_conversation_on_every_call(
        self, monkeypatch: pytest.MonkeyPatch, recorded_client: type[_RecordingClient]
    ) -> None:
        """A gateway counts the call as ours, and as this conversation (#520)."""
        monkeypatch.setattr("app.services.llm_client.httpx.Client", recorded_client)
        client = DeepSeekClient(
            api_key="magpie-zhifan",
            base_url="http://127.0.0.1:3425/v1",
            conversation_id="conversation-42",
        )

        client.answer_with_context(question="Q1", context="C1", budget=model_budget.EXPLAINER)
        client.answer_with_context(question="Q2", context="C2", budget=model_budget.EXPLAINER)

        for call in recorded_client.seen:
            sent = call["headers"]
            assert sent[USER_AGENT_HEADER] == app_user_agent()
            assert sent[MAGPIE_SESSION_HEADER] == "conversation-42"
            # The configured key is the app's own name: not replaced, not rewritten.
            assert sent["Authorization"] == "Bearer magpie-zhifan"

    def test_a_call_with_no_conversation_sends_no_gateway_session(
        self, monkeypatch: pytest.MonkeyPatch, recorded_client: type[_RecordingClient]
    ) -> None:
        monkeypatch.setattr("app.services.llm_client.httpx.Client", recorded_client)
        client = DeepSeekClient(
            api_key="magpie-zhifan", base_url="http://127.0.0.1:3425/v1"
        )

        client.answer_with_context(question="Q", context="C", budget=model_budget.EXPLAINER)

        assert MAGPIE_SESSION_HEADER not in recorded_client.seen[-1]["headers"]


# ---------------------------------------------------------------------------
# the provider probe ("test connection")
# ---------------------------------------------------------------------------


class TestProviderProbe:
    def _probe(self, base_url: str, recorded_client: type[_RecordingClient]):
        config = _provider_config(base_url)
        return probe_connection(
            config=config,
            resolution=CredentialResolution(CREDENTIAL_OK, secret="sk-fixture"),
            readiness=ProviderAuthReadiness(
                auth_mode="api_key",
                auth_status=AUTH_STATUS_READY,
                credential_configured=True,
                credential_readable=True,
            ),
            delivery="sent",
            http_client=recorded_client,
            clock=lambda: datetime.now(UTC),
            verify_chat=True,
        )

    def test_both_probe_requests_carry_the_session_header(
        self, recorded_client: type[_RecordingClient]
    ) -> None:
        probe = self._probe(OPENCODE_APEX, recorded_client)

        assert probe.chat_verified is True
        assert [call["method"] for call in recorded_client.seen] == ["GET", "POST"]
        for call in recorded_client.seen:
            assert call["headers"][OPENCODE_SESSION_HEADER] == default_session_id()
            assert call["headers"]["Authorization"] == "Bearer sk-fixture"

    def test_another_provider_is_probed_without_the_session_header(
        self, recorded_client: type[_RecordingClient]
    ) -> None:
        self._probe("https://api.deepseek.com", recorded_client)

        for call in recorded_client.seen:
            assert OPENCODE_SESSION_HEADER not in call["headers"]


class _RecordingAsyncClient:
    """Replaces ``httpx.AsyncClient``: records what ``fetch_models`` sends."""

    seen: list[dict[str, Any]] = []

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        pass

    async def __aenter__(self) -> "_RecordingAsyncClient":
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        return None

    async def get(
        self, url: str, *, headers: Mapping[str, str] | None = None, **kwargs: Any
    ) -> httpx.Response:
        type(self).seen.append({"url": url, "headers": dict(headers or {})})
        return httpx.Response(
            status_code=200,
            json={"data": [{"id": "opencode-go/deepseek-v4.1-flash"}]},
            request=httpx.Request("GET", url),
        )


@pytest.fixture()
def recorded_async_client() -> type[_RecordingAsyncClient]:
    """A fresh recorder class per test (no state leaks between tests)."""

    return type("_RecordingAsyncClientForTest", (_RecordingAsyncClient,), {"seen": []})


class TestModelsFetch:
    """``GET /models`` is a direct HTTP call, so it asks the same one owner.

    #520 tail 2: the desktop ``fetch_models`` used to build its own
    ``Bearer`` header. It now asks :func:`request_headers`, so the endpoint's
    fixed headers -- including the gateway's session header -- cannot drift
    from every other direct caller.

    Evidence level for the gateway: refusing a request that carries no
    ``x-opencode-session`` is measured upstream for ``chat/completions`` (HTTP
    400 ``MissingSessionID``, #512 L3: 6 of 13 calls rejected). For ``/models``
    nothing is measured, so "``/models`` is refused without it" is an
    **inference** (``推断``). Sending a header the gateway requires is safe under
    either premise: it is accepted wherever it is ignored, and required where
    it is not.
    """

    def _fetch(
        self,
        base_url: str,
        recorder: type[_RecordingAsyncClient],
        monkeypatch: pytest.MonkeyPatch,
    ) -> desktop_config_service.ModelFetchResult:
        monkeypatch.setattr(
            "app.services.desktop_config_service.httpx.AsyncClient", recorder
        )
        config = LLMProviderConfig(
            provider="deepseek",
            api_key="sk-fixture",
            base_url=base_url,
            model="deepseek-v4-flash",
            enabled=True,
        )
        return asyncio.run(desktop_config_service.fetch_models(config))

    def test_the_opencode_gateway_gets_the_session_header(
        self,
        monkeypatch: pytest.MonkeyPatch,
        recorded_async_client: type[_RecordingAsyncClient],
    ) -> None:
        result = self._fetch(OPENCODE_APEX, recorded_async_client, monkeypatch)

        assert result.source == "remote"
        sent = recorded_async_client.seen[-1]
        assert sent["url"] == f"{OPENCODE_APEX}/models"
        assert sent["headers"][OPENCODE_SESSION_HEADER] == default_session_id()
        assert sent["headers"]["Authorization"] == "Bearer sk-fixture"

    def test_another_provider_gets_no_session_header(
        self,
        monkeypatch: pytest.MonkeyPatch,
        recorded_async_client: type[_RecordingAsyncClient],
    ) -> None:
        self._fetch("https://api.deepseek.com/v1", recorded_async_client, monkeypatch)

        assert OPENCODE_SESSION_HEADER not in recorded_async_client.seen[-1]["headers"]

    def test_the_request_headers_are_the_owner_s_answer_not_a_second_judgement(
        self,
        monkeypatch: pytest.MonkeyPatch,
        recorded_async_client: type[_RecordingAsyncClient],
    ) -> None:
        """Fails if ``fetch_models`` ever builds a header the owner does not."""
        self._fetch(OPENCODE_APEX, recorded_async_client, monkeypatch)

        assert recorded_async_client.seen[-1]["headers"] == request_headers(
            OPENCODE_APEX, api_key="sk-fixture"
        )

    def test_two_fetches_use_the_same_process_session(
        self,
        monkeypatch: pytest.MonkeyPatch,
        recorded_async_client: type[_RecordingAsyncClient],
    ) -> None:
        self._fetch(OPENCODE_APEX, recorded_async_client, monkeypatch)
        self._fetch(OPENCODE_APEX, recorded_async_client, monkeypatch)

        first, second = (call["headers"] for call in recorded_async_client.seen)
        assert first[OPENCODE_SESSION_HEADER] == second[OPENCODE_SESSION_HEADER]


def _snapshot(base_url: str) -> RuntimeConfigSnapshot:
    return RuntimeConfigSnapshot(
        provider_profile_id="opencode-go",
        provider="opencode-go",
        model_id="opencode-go/deepseek-v4.1-flash",
        base_url=base_url,
        credential_ref="secret://opencode-go",
        max_output_tokens=4096,
    )


# ---------------------------------------------------------------------------
# DSH patch regression: the run path keeps the header it already sent
# ---------------------------------------------------------------------------


class TestDshPatchKeepsTheHeader:
    def test_the_patch_carries_the_conversation_session(self) -> None:
        text = dsh_provider_patch(
            _snapshot(OPENCODE_APEX),
            route="zhifan",
            env_name="ZHIFAN_RUN_KEY_X",
            run_id="run-1",
            conversation_id="conversation-42",
        )

        assert f'{OPENCODE_SESSION_HEADER}: "conversation-42"' in text

    def test_without_a_conversation_the_run_names_itself(self) -> None:
        # The same value ``dsh_launch._session_id`` hands the runtime, so the
        # header and the SDK session cannot name two sessions.
        text = dsh_provider_patch(
            _snapshot(OPENCODE_APEX),
            route="zhifan",
            env_name="ZHIFAN_RUN_KEY_X",
            run_id="run-1",
        )

        assert f'{OPENCODE_SESSION_HEADER}: "zhifan-run-1"' in text
        assert f'{MAGPIE_SESSION_HEADER}: "zhifan-run-1"' in text


class TestDshPatchNamesTheGatewayConversation:
    """The run path's turns are one session in a gateway's report.

    Measured on magpie's gateway before this rule existed: a real coaching run's
    three turns had no session, so its Context report could not draw the run.
    """

    def test_the_patch_carries_the_conversation_for_the_gateway(self) -> None:
        text = dsh_provider_patch(
            _snapshot("http://127.0.0.1:3425/v1"),
            route="zhifan",
            env_name="ZHIFAN_RUN_KEY_X",
            conversation_id="conversation-42",
            run_id="run-1",
        )

        assert f'{MAGPIE_SESSION_HEADER}: "conversation-42"' in text

    def test_a_run_without_a_conversation_names_itself(self) -> None:
        # A run is a conversation of its own: one session, not one per turn.
        text = dsh_provider_patch(
            _snapshot("http://127.0.0.1:3425/v1"),
            route="zhifan",
            env_name="ZHIFAN_RUN_KEY_X",
            run_id="run-1",
        )

        assert f'{MAGPIE_SESSION_HEADER}: "zhifan-run-1"' in text

    def test_the_patch_carries_no_user_agent_the_runtime_would_replace(self) -> None:
        # ``dsh-llm``'s attributionHeaders removes a declared user-agent from the
        # profile's headers, so a line here would be text the runtime never sends.
        text = dsh_provider_patch(
            _snapshot("http://127.0.0.1:3425/v1"),
            route="zhifan",
            env_name="ZHIFAN_RUN_KEY_X",
            run_id="run-1",
            conversation_id="conversation-42",
        )

        assert f"{USER_AGENT_HEADER}:" not in text

    def test_the_keyless_placeholder_is_still_the_only_authorization(self) -> None:
        text = dsh_provider_patch(
            _snapshot("http://127.0.0.1:3425/v1"),
            route="zhifan",
            env_name=None,
            run_id="run-1",
            conversation_id="conversation-42",
        )

        assert text.count("authorization:") == 1

class TestTheRunPathAndADirectCallAgree:
    """#520: one rule, two senders. They must produce the same value.

    A direct call and the DSH run of the same conversation talking to the same
    gateway must land in one upstream session; two answers here would split the
    conversation's billing and rate limit without any test noticing.
    """

    def _request(self, base_url: str, conversation_id: str | None) -> RuntimeStartRequest:
        return RuntimeStartRequest(
            run_id="run-1",
            config=_snapshot(base_url),
            user_input="讲讲二分查找",
            conversation_id=conversation_id,
        )

    def test_one_conversation_one_value_on_the_wire(self) -> None:
        for base_url in (OPENCODE_APEX, "https://go.opencode.ai/v1"):
            request = self._request(base_url, "conversation-42")

            run_value = dsh_launch._session_id(request)
            direct_value = request_headers(base_url, session_id="conversation-42")[
                OPENCODE_SESSION_HEADER
            ]

            assert run_value == direct_value == "conversation-42"

    def test_without_a_conversation_each_path_names_its_own(self) -> None:
        # The run has a run id to fall back to; a direct call has only the process.
        request = self._request(OPENCODE_APEX, None)

        assert dsh_launch._session_id(request) == "zhifan-run-1"
        assert (
            request_headers(OPENCODE_APEX)[OPENCODE_SESSION_HEADER]
            == default_session_id()
        )

    def test_a_host_that_needs_no_header_uses_no_conversation(self) -> None:
        request = self._request("https://api.deepseek.com", "conversation-42")

        assert dsh_launch._session_id(request) == "zhifan-run-1"
        assert OPENCODE_SESSION_HEADER not in request_headers(
            "https://api.deepseek.com", session_id="conversation-42"
        )


def test_merge_treats_header_names_case_insensitively() -> None:
    """HTTP header names are case-insensitive: a caller's own casing counts."""

    headers = request_headers(
        "https://opencode.ai/inference/go/openai/v1",
        api_key="sk-fixture",
        session_id="conv-1",
        headers={
            "authorization": "Bearer caller",
            "X-OpenCode-Session": "caller-session",
            "user-agent": "caller/1.0",
            "x-magpie-session": "caller-conversation",
        },
    )

    assert headers == {
        "authorization": "Bearer caller",
        "X-OpenCode-Session": "caller-session",
        "user-agent": "caller/1.0",
        "x-magpie-session": "caller-conversation",
    }


# ---------------------------------------------------------------------------
# the app's own name, and its conversation: what a gateway counts us by
# ---------------------------------------------------------------------------


class TestTheAppNamesItself:
    """A gateway counts a call by its User-Agent; a vendor ignores the header.

    Measured on magpie's gateway before this rule existed: a direct call sent
    ``python-httpx/0.28.1`` and was counted as ``python-httpx``, the HTTP library,
    beside the app nobody could name.
    """

    def test_every_request_carries_the_app_user_agent(self) -> None:
        for base_url in (OPENCODE_APEX, "https://api.deepseek.com", "http://127.0.0.1:3425/v1"):
            assert request_headers(base_url)[USER_AGENT_HEADER] == app_user_agent()

    def test_the_value_names_the_app_and_its_version(self) -> None:
        assert app_user_agent().startswith("zhifan/")
        assert app_user_agent() == app_user_agent()

    def test_a_declared_user_agent_is_kept(self) -> None:
        headers = request_headers(
            "https://api.deepseek.com", headers={USER_AGENT_HEADER: "caller/1.0"}
        )
        assert headers[USER_AGENT_HEADER] == "caller/1.0"


class TestTheGatewaySession:
    """One conversation, one session in the gateway's report.

    Measured on magpie's gateway before this rule existed: a real coaching run's
    three turns were three rows with no session at all, so the Context report
    could not draw one conversation's growth.
    """

    def test_a_conversation_is_the_session(self) -> None:
        assert gateway_session_for("conversation-42") == "conversation-42"
        assert (
            request_headers("http://127.0.0.1:3425/v1", session_id="conversation-42")[
                MAGPIE_SESSION_HEADER
            ]
            == "conversation-42"
        )

    def test_a_blank_conversation_is_no_conversation(self) -> None:
        assert gateway_session_for("   ") is None
        assert gateway_session_for(None) is None

    def test_the_callers_own_fallback_stands_in_for_a_conversation(self) -> None:
        assert gateway_session_for(None, fallback="zhifan-run-1") == "zhifan-run-1"
        assert gateway_session_for("conversation-42", fallback="zhifan-run-1") == (
            "conversation-42"
        )

    def test_no_process_wide_default_is_ever_sent(self) -> None:
        # The process id exists for an endpoint that bills per session; this
        # header names a conversation, so unrelated calls must not share one.
        assert gateway_session_for(None) is None
        assert MAGPIE_SESSION_HEADER not in request_headers(
            "http://127.0.0.1:3425/v1"
        )

    def test_a_declared_gateway_session_is_kept(self) -> None:
        headers = request_headers(
            "http://127.0.0.1:3425/v1",
            session_id="conversation-42",
            headers={MAGPIE_SESSION_HEADER: "caller-conversation"},
        )
        assert headers[MAGPIE_SESSION_HEADER] == "caller-conversation"



PROPERTY_SEED = 20261211

BASE_URLS = (
    "https://opencode.ai/inference/go/openai/v1",
    "https://api.opencode.ai/v1",
    "https://OPENCODE.AI/v1",
    "https://opencode.ai.evil.example/v1",
    "https://api.deepseek.com/v1",
    "https://gateway.example/v1",
    "",
    "not-a-url",
)

CALLER_VALUE = "sk-caller-value-0001"


def _fail(property_name: str, case: object) -> None:
    raise AssertionError(
        f"property {property_name} violated · seed={PROPERTY_SEED} · case={case!r}"
    )


def _cased(name: str, rng: Any) -> str:
    """One random casing of a header name (HTTP names are case-insensitive)."""

    if rng.random() < 0.5:
        return name.lower()
    return "".join(char.upper() if rng.random() < 0.5 else char.lower() for char in name)


def _header_cases(count: int = 40) -> list[dict]:
    rng = random.Random(PROPERTY_SEED)
    cases = []
    pool = ("Authorization", "User-Agent", "x-opencode-session", "X-Magpie-Session", "X-Trace-Id")
    for case_index in range(1, count + 1):
        chosen = rng.sample(pool, rng.randint(0, len(pool)))
        caller = {}
        for index, name in enumerate(chosen):
            caller[_cased(name, rng)] = f"caller-value-{case_index}-{index}"
        cases.append(
            {
                "caseIndex": case_index,
                "baseUrl": rng.choice(BASE_URLS),
                "callerHeaders": caller,
                "sessionId": rng.choice(("conv-1", " conv-2 ", "", None)),
                "fallback": rng.choice(("zhifan-run-1", None)),
                "apiKey": rng.choice((None, "sk-api-1")),
            }
        )
    return cases


def _lower_names(headers: dict[str, str]) -> list[str]:
    return [name.lower() for name in headers]


def test_request_headers_is_idempotent_and_names_each_header_once() -> None:
    """Adding headers twice adds nothing; no name appears in two cases."""

    for case in _header_cases():
        kwargs = {
            "session_id": case["sessionId"],
            "session_fallback": case["fallback"],
            "api_key": case["apiKey"],
            "headers": case["callerHeaders"],
        }
        first = request_headers(case["baseUrl"], **kwargs)
        again = request_headers(case["baseUrl"], **kwargs)
        if again != first:
            _fail("the same call returns the same headers", {**case, "first": first, "again": again})

        echoed = request_headers(case["baseUrl"], **{**kwargs, "headers": first})
        if echoed != first:
            _fail("feeding its own output back changes nothing", {**case, "echoed": echoed})

        names = _lower_names(first)
        if len(names) != len(set(names)):
            _fail("each header name appears once, compared lowercase", {**case, "headers": first})
        for name, value in first.items():
            if not isinstance(value, str) or not value:
                _fail("every header carries a value", {**case, "name": name, "value": value})


def test_a_caller_authorization_is_preserved_at_any_casing() -> None:
    """The caller's own credential is never replaced by a bearer copy."""

    for case in _header_cases():
        caller = {
            name: value
            for name, value in case["callerHeaders"].items()
            if name.lower() == "authorization"
        }
        headers = request_headers(
            case["baseUrl"],
            session_id=case["sessionId"],
            session_fallback=case["fallback"],
            api_key="sk-api-1",
            headers=caller,
        )
        found = {name: value for name, value in headers.items() if name.lower() == "authorization"}
        if caller:
            if found != caller:
                _fail(
                    "the caller's Authorization is preserved verbatim",
                    {**case, "caller": caller, "headers": headers},
                )
            continue
        if list(found) != ["Authorization"]:
            _fail("an absent Authorization is added once", {**case, "headers": headers})
        if found["Authorization"] != "Bearer sk-api-1":
            _fail("the added Authorization is the configured key", {**case, "headers": headers})
