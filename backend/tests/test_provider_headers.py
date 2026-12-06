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

import threading
from datetime import UTC, datetime
from typing import Any, Mapping

import httpx
import pytest

from app.services import model_budget
from app.services.agent.provider_probe import probe_connection
from app.services.agent.provider_service import (
    AUTH_STATUS_READY,
    ProviderAuthReadiness,
    ProviderConfig,
    ProviderModel,
    CredentialResolution,
    CREDENTIAL_OK,
)
from app.services.agent.run_credential_delivery import dsh_provider_patch
from app.services.agent.runtime_adapter import RuntimeConfigSnapshot
from app.services.llm_client import DeepSeekClient
from app.services.provider_headers import (
    OPENCODE_SESSION_HEADER,
    default_session_id,
    request_headers,
    session_header_for,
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
        assert headers == {"Authorization": "Bearer sk-fixture"}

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

    def test_another_provider_gets_no_session_header(
        self, monkeypatch: pytest.MonkeyPatch, recorded_client: type[_RecordingClient]
    ) -> None:
        monkeypatch.setattr("app.services.llm_client.httpx.Client", recorded_client)
        client = DeepSeekClient(
            api_key="sk-fixture", base_url="https://api.deepseek.com"
        )

        client.answer_with_context(question="Q", context="C", budget=model_budget.EXPLAINER)

        assert OPENCODE_SESSION_HEADER not in recorded_client.seen[-1]["headers"]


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
            conversation_id="conversation-42",
        )

        assert f'{OPENCODE_SESSION_HEADER}: "conversation-42"' in text

    def test_the_patch_adds_no_session_header_without_a_conversation(self) -> None:
        text = dsh_provider_patch(
            _snapshot(OPENCODE_APEX), route="zhifan", env_name="ZHIFAN_RUN_KEY_X"
        )

        assert OPENCODE_SESSION_HEADER not in text

def test_merge_treats_header_names_case_insensitively() -> None:
    """HTTP header names are case-insensitive: a caller's own casing counts."""

    headers = request_headers(
        "https://opencode.ai/inference/go/openai/v1",
        api_key="sk-fixture",
        session_id="conv-1",
        headers={"authorization": "Bearer caller", "X-OpenCode-Session": "caller-session"},
    )

    assert headers == {
        "authorization": "Bearer caller",
        "X-OpenCode-Session": "caller-session",
    }
