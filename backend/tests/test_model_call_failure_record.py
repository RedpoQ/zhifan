"""One structured record per failed direct model call (#524 F2).

A direct call (question generation, commentary, explainer, probe, Q&A) used to
fail into nothing: ``finish_reason``, elapsed time and ``usage`` lived in process
memory, ``provider_calls`` only ever had Agent-run rows, and the learner got a
502 with one generic sentence. These tests drive the real client through a fake
transport — the provider is never contacted — and assert the record the operator
can actually read.

Nothing secret may ride along: no prompt text, no reply text, no credential.
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime

import httpx
import pytest

from app.services.llm_client import (
    DeepSeekClient,
    LLMResponseError,
    LLMTimeoutError,
)
from app.services import model_budget, model_call_record

PROMPT_MARKER = "单元测试用的题干标记-PROMPT"
CONTEXT_MARKER = "单元测试用的资料标记-CONTEXT"
KEY_MARKER = "sk-test-key-marker"
REPLY_MARKER = "单元测试用的响应标记-REPLY"


def _client(response: httpx.Response | Exception) -> DeepSeekClient:
    return DeepSeekClient(api_key=KEY_MARKER, model="deepseek-v4-flash")


class _FakeTransport:
    """Stands in for ``httpx.Client``; never opens a socket."""

    def __init__(self, result: httpx.Response | Exception, **_: object) -> None:
        self._result = result

    def post(self, url: str, **_: object) -> httpx.Response:
        if isinstance(self._result, Exception):
            raise self._result
        return self._result

    def __enter__(self) -> _FakeTransport:
        return self

    def __exit__(self, *_: object) -> bool:
        return False


def _response(status_code: int, body: dict) -> httpx.Response:
    return httpx.Response(
        status_code=status_code,
        json=body,
        request=httpx.Request("POST", "https://api.deepseek.com/chat/completions"),
    )


def _truncated_reply() -> httpx.Response:
    """The #522 shape: the budget ran out before any content was emitted."""

    return _response(
        200,
        {
            "model": "deepseek-v4-flash",
            "choices": [
                {"message": {"role": "assistant", "content": ""}, "finish_reason": "length"}
            ],
            "usage": {"prompt_tokens": 1200, "completion_tokens": 8000, "total_tokens": 9200},
        },
    )


def _record(caplog: pytest.LogCaptureFixture) -> str:
    records = [
        record.getMessage()
        for record in caplog.records
        if record.name == "app.services.model_call_record"
        and "status=" in record.getMessage()
    ]
    assert len(records) == 1, records
    return records[0]


def _fields(record: str) -> dict[str, str]:
    return dict(re.findall(r"(\w+)=(\S+)", record))


def _call(client: DeepSeekClient, budget=model_budget.QUESTION_GENERATION) -> None:
    with pytest.raises(LLMResponseError):
        client.answer_with_context(
            question=PROMPT_MARKER, context=CONTEXT_MARKER, budget=budget
        )


def test_truncated_reply_leaves_one_record(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    client = _client(_truncated_reply())
    monkeypatch.setattr(
        "app.services.llm_client.httpx.Client", lambda **kwargs: _FakeTransport(
            _truncated_reply(), **kwargs
        )
    )

    with caplog.at_level(logging.WARNING, logger="app.services.model_call_record"):
        _call(client)

    fields = _fields(_record(caplog))
    assert fields["status"] == "error"
    # 入口: the action that made the call owns the name, not a second vocabulary.
    assert fields["entry"] == "question_generation"
    assert fields["model_id"] == "deepseek-v4-flash"
    assert fields["finish_reason"] == "length"
    # 解析错误位置: which part of the reply failed, so a 502 is diagnosable.
    assert fields["position"] == "choices[0].message.content"
    assert fields["reason"] == "LLMResponseError"
    # 耗时
    assert fields["elapsed_ms"].isdigit()
    # usage, named after provider_calls's own columns.
    assert fields["usage_source"] == "provider"
    assert fields["prompt_tokens"] == "1200"
    assert fields["completion_tokens"] == "8000"
    assert fields["total_tokens"] == "9200"


def test_record_carries_no_prompt_no_reply_no_key(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(
        "app.services.llm_client.httpx.Client",
        lambda **kwargs: _FakeTransport(_truncated_reply(), **kwargs),
    )
    client = _client(_truncated_reply())

    with caplog.at_level(logging.WARNING, logger="app.services.model_call_record"):
        _call(client)
        failing = caplog.text
        # A non-JSON body carries provider text; it must not reach the record.
        monkeypatch.setattr(
            "app.services.llm_client.httpx.Client",
            lambda **kwargs: _FakeTransport(
                httpx.Response(
                    status_code=200,
                    content=REPLY_MARKER.encode(),
                    headers={"content-type": "text/plain"},
                    request=httpx.Request(
                        "POST", "https://api.deepseek.com/chat/completions"
                    ),
                ),
                **kwargs,
            ),
        )
        with pytest.raises(LLMResponseError):
            client.answer_with_context(
                question=PROMPT_MARKER, context=CONTEXT_MARKER,
                budget=model_budget.QUESTION_GENERATION,
            )

    everything = caplog.text
    assert PROMPT_MARKER not in everything
    assert CONTEXT_MARKER not in everything
    assert KEY_MARKER not in everything
    assert REPLY_MARKER not in everything
    assert "status=error" in failing


def test_provider_refusal_records_http_status(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A 502 from the gateway used to arrive as one sentence with no cause."""

    refusal = _response(502, {"error": {"message": REPLY_MARKER}})
    monkeypatch.setattr(
        "app.services.llm_client.httpx.Client",
        lambda **kwargs: _FakeTransport(refusal, **kwargs),
    )

    with caplog.at_level(logging.WARNING, logger="app.services.model_call_record"):
        with pytest.raises(Exception):  # noqa: B017 - the client's own error type
            DeepSeekClient(
                api_key=KEY_MARKER, model="deepseek-v4-flash"
            ).answer_with_context(
                question=PROMPT_MARKER,
                context=CONTEXT_MARKER,
                budget=model_budget.RESPONSE_COMMENTARY,
            )

    fields = _fields(_record(caplog))
    assert fields["entry"] == "response_commentary"
    assert fields["status"] == "error"
    assert fields["http_status"] == "502"
    assert fields["position"] == "http"
    assert fields["finish_reason"] == "-"
    assert fields["usage_source"] == "unknown"
    assert REPLY_MARKER not in caplog.text


def test_timeout_is_recorded(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(
        "app.services.llm_client.httpx.Client",
        lambda **kwargs: _FakeTransport(
            httpx.TimeoutException("timed out"), **kwargs
        ),
    )

    with caplog.at_level(logging.WARNING, logger="app.services.model_call_record"):
        with pytest.raises(LLMTimeoutError):
            DeepSeekClient(
                api_key=KEY_MARKER, model="deepseek-v4-flash"
            ).answer_with_context(
                question=PROMPT_MARKER,
                context=CONTEXT_MARKER,
                budget=model_budget.EXPLAINER,
            )

    fields = _fields(_record(caplog))
    assert fields["entry"] == "explainer"
    assert fields["reason"] == "LLMTimeoutError"
    assert fields["position"] == "request"
    assert fields["http_status"] == "-"


# ---------------------------------------------------------------------------
# the provider probe ("test connection") leaves the same record
# ---------------------------------------------------------------------------


class _ProbeTransport:
    """``/models`` answers, ``chat/completions`` refuses with 401."""

    def __init__(self, *_: object, **__: object) -> None:
        pass

    def __enter__(self) -> "_ProbeTransport":
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def get(self, url: str, **_: object) -> httpx.Response:
        return httpx.Response(
            status_code=200,
            json={"data": [{"id": "deepseek-v4-flash"}]},
            request=httpx.Request("GET", url),
        )

    def post(self, url: str, *, json: object = None, **_: object) -> httpx.Response:
        return httpx.Response(
            status_code=401,
            json={"error": {"message": REPLY_MARKER}},
            request=httpx.Request("POST", url, json=json),
        )


def test_probe_refusal_is_recorded(caplog: pytest.LogCaptureFixture) -> None:
    from datetime import UTC, datetime

    from app.services.agent.provider_probe import probe_connection
    from app.services.agent.provider_service import (
        AUTH_STATUS_READY,
        CREDENTIAL_OK,
        CredentialResolution,
        ProviderAuthReadiness,
        ProviderConfig,
        ProviderModel,
    )

    now = datetime.now(UTC)
    model = ProviderModel(id="deepseek-v4-flash", name="flash")
    config = ProviderConfig(
        id="p1",
        name="p1",
        kind="remote",
        protocol="openai-compatible",
        base_url="https://api.deepseek.com",
        credential_ref="secret://p1",
        models=(model,),
        current_model_id=model.id,
        created_at=now,
        updated_at=now,
    )

    with caplog.at_level(logging.WARNING, logger="app.services.model_call_record"):
        probe = probe_connection(
            config=config,
            resolution=CredentialResolution(CREDENTIAL_OK, secret=KEY_MARKER),
            readiness=ProviderAuthReadiness(
                auth_mode="api_key",
                auth_status=AUTH_STATUS_READY,
                credential_configured=True,
                credential_readable=True,
            ),
            delivery="sent",
            http_client=_ProbeTransport,
            clock=lambda: now,
            verify_chat=True,
        )

    assert probe.chat_verified is False
    assert probe.chat_http_status == 401
    fields = _fields(_record(caplog))
    assert fields["entry"] == "chat_probe"
    assert fields["model_id"] == "deepseek-v4-flash"
    assert fields["http_status"] == "401"
    assert fields["position"] == "http"
    assert fields["finish_reason"] == "-"
    assert fields["usage_source"] == "unknown"
    assert KEY_MARKER not in caplog.text
    assert REPLY_MARKER not in caplog.text


# ---------------------------------------------------------------------------
# every field is an outside value: the line holds whatever arrives (#524)
# ---------------------------------------------------------------------------

KEY_IN_REASON = "Authorization: Bearer sk-xxxx"

#: A credential spelled only with characters a shape filter would keep: this is
#: the string the previous round's shape filter printed verbatim (#524 F2).
CREDENTIAL_SHAPED = "sk-legacy-desktop-key-not-real"
#: The same shape as a provider key stored on this machine, but a fake value:
#: no real credential is read or written by this suite.
FAKE_PROVIDER_SECRET = "sk-or-v1-0f4c2b7a91de58f3"

#: The model ids the test client's configuration declares. ``model_id`` prints
#: from this set and nowhere else.
CONFIGURED_MODEL_IDS = frozenset({"deepseek-v4-flash"})


def _line(**overrides: object) -> str:
    """One record from ordinary inputs, with the named field replaced."""

    now = datetime.now(UTC)
    fields: dict[str, object] = {
        "entry": "question_generation",
        "model_id": "deepseek-v4-flash",
        "known_model_ids": CONFIGURED_MODEL_IDS,
        "started_at": now,
        "ended_at": now,
        "elapsed_ms": 12,
        "reason": "LLMResponseError",
        "position": "choices[0].message.content",
    }
    fields.update(overrides)
    return model_call_record.failure_record(**fields)  # type: ignore[arg-type]


def test_finish_reason_cannot_carry_a_credential_or_a_newline() -> None:
    """The reported leak: the provider's ``finish_reason`` verbatim in the line."""

    line = _line(finish_reason=f"stop\n{KEY_IN_REASON}")

    assert "sk-xxxx" not in line
    assert "Bearer" not in line
    assert "\n" not in line and "\r" not in line
    assert len(line.splitlines()) == 1
    # an unrecognised value prints the placeholder, never the raw string
    assert _fields(line)["finish_reason"] == model_call_record.OUT_OF_DOMAIN


def test_provider_finish_reason_is_dropped_at_the_client_too(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The same leak through the real path: adapter -> client -> record."""

    reply = _response(
        200,
        {
            "model": "deepseek-v4-flash",
            "choices": [
                {
                    "message": {"role": "assistant", "content": ""},
                    "finish_reason": f"stop\n{KEY_IN_REASON}",
                }
            ],
        },
    )
    monkeypatch.setattr(
        "app.services.llm_client.httpx.Client",
        lambda **kwargs: _FakeTransport(reply, **kwargs),
    )

    with caplog.at_level(logging.WARNING, logger="app.services.model_call_record"):
        _call(_client(reply))

    record = _record(caplog)
    assert "sk-xxxx" not in record
    assert "\n" not in record
    assert _fields(record)["finish_reason"] == model_call_record.OUT_OF_DOMAIN


def test_every_allowed_finish_reason_still_prints() -> None:
    """The allow-list covers what the provider actually sends."""

    for value in ("stop", "length", "content_filter", "tool_calls", "function_call"):
        assert _fields(_line(finish_reason=value))["finish_reason"] == value
    assert _fields(_line())["finish_reason"] == model_call_record.UNKNOWN
    assert _fields(_line(finish_reason=""))["finish_reason"] == model_call_record.UNKNOWN


def test_model_id_outside_the_config_domain_prints_the_placeholder() -> None:
    """A shape-valid value is not an allowed value: the domain decides."""

    noisy = ("pro vider/" * 60)[:500]
    assert len(noisy) == 500

    line = _line(model_id=noisy)

    # the whole value, not the regex's first token, so a space cannot hide
    value = line.split("model_id=", 1)[1].split(" started_at=", 1)[0]
    assert noisy not in line
    assert value == model_call_record.OUT_OF_DOMAIN
    assert len(line.splitlines()) == 1
    # a declared model id still prints itself
    assert _fields(_line())["model_id"] == "deepseek-v4-flash"


def test_unknown_http_status_stays_one_line() -> None:
    """A status is a number or nothing; a hostile string is neither."""

    line = _line(http_status="200\nX: y")

    assert "\n" not in line
    assert len(line.splitlines()) == 1
    assert _fields(line)["http_status"] == model_call_record.OUT_OF_DOMAIN
    # a real code is still printed as itself
    assert _fields(_line(http_status=502))["http_status"] == "502"
    assert _fields(_line())["http_status"] == model_call_record.UNKNOWN


def test_no_field_can_end_the_line() -> None:
    """The rule is one renderer, so every field is covered at once."""

    poison = 'x\ny="quoted value"'
    for field in ("entry", "model_id", "reason", "position"):
        line = _line(**{field: poison})
        assert len(line.splitlines()) == 1, field
        value = _fields(line)[field]
        assert "\n" not in value and " " not in value and '"' not in value, field

    uid = "3f8a1c2e-5b7d-4e6f-8a9b-0c1d2e3f4a5b"
    assert uid not in _line(finish_reason=uid)


# ---------------------------------------------------------------------------
# closed domains: a value we do not recognise prints "other", never itself
# ---------------------------------------------------------------------------


def test_credential_shaped_model_id_never_prints() -> None:
    """The sixth-round finding: shape filtering let a whole credential through."""

    line = _line(model_id=CREDENTIAL_SHAPED)

    assert CREDENTIAL_SHAPED not in line
    assert _fields(line)["model_id"] == model_call_record.OUT_OF_DOMAIN


def test_credential_shaped_reason_never_prints() -> None:
    """``reason`` is our error vocabulary, so a key-shaped word is not a reason."""

    line = _line(reason="sk-abc123def456")

    assert "sk-abc123def456" not in line
    assert _fields(line)["reason"] == model_call_record.OUT_OF_DOMAIN


def test_configured_model_id_domain_rejects_a_provider_secret() -> None:
    """The shape a real provider config holds is not a model id either."""

    line = _line(model_id=FAKE_PROVIDER_SECRET)

    assert FAKE_PROVIDER_SECRET not in line
    assert _fields(line)["model_id"] == model_call_record.OUT_OF_DOMAIN
    # the same value in a closed field of a different owner
    assert _fields(_line(finish_reason=FAKE_PROVIDER_SECRET))["finish_reason"] == (
        model_call_record.OUT_OF_DOMAIN
    )


def test_allowed_entry_and_position_still_print() -> None:
    """Closed domains must keep the real vocabulary readable."""

    # entry: every value is a model_budget action; the task's "openai" spelling
    # is not one of this repository's entries, so it prints the placeholder.
    for action in sorted(model_budget.BY_ACTION):
        assert _fields(_line(entry=action))["entry"] == action
    assert _fields(_line(entry="openai"))["entry"] == model_call_record.OUT_OF_DOMAIN

    # position: our own parse stop points print as themselves.
    for position in sorted(model_call_record.POSITIONS):
        assert _fields(_line(position=position))["position"] == position
    assert _fields(_line(position="choices[9].message.content"))["position"] == (
        model_call_record.OUT_OF_DOMAIN
    )


def test_entry_domain_is_read_from_the_budget_table() -> None:
    """No second copy of the action list: the record reads its owner."""

    assert model_call_record.ENTRIES == frozenset(
        budget.action for budget in model_budget.ACTIONS
    )


def test_reason_domain_matches_its_two_owners() -> None:
    """A new client error class must be added here, not silently degraded."""

    from app.services import llm_client
    from app.services.agent.runtime_adapter import PROVIDER_ERROR_TO_DOMAIN

    seen: set[str] = set()
    stack = [llm_client.LLMClientError]
    while stack:
        cls = stack.pop()
        seen.add(cls.__name__)
        stack.extend(cls.__subclasses__())

    assert seen == set(model_call_record.CLIENT_ERROR_NAMES)
    assert set(PROVIDER_ERROR_TO_DOMAIN.values()) <= model_call_record.REASONS


def test_upstream_usage_text_cannot_print() -> None:
    """The counters are type-closed: only a non-negative int prints."""

    line = _line(usage={"prompt_tokens": "sk-abc123def456", "total_tokens": 7})

    assert "sk-abc123def456" not in line
    fields = _fields(line)
    assert fields["prompt_tokens"] == model_call_record.UNKNOWN
    assert fields["total_tokens"] == "7"
    assert fields["usage_source"] == "provider"
    # elapsed time is counted here too; text in its place is not a duration
    assert _fields(_line(elapsed_ms="12"))["elapsed_ms"] == model_call_record.UNKNOWN
    assert _fields(_line(elapsed_ms=True))["elapsed_ms"] == model_call_record.UNKNOWN
