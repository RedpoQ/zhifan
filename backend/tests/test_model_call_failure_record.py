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

import json
import logging
import os
import random
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from app.services.llm_client import (
    DeepSeekClient,
    LLMResponseError,
    LLMTimeoutError,
)
from app.services import model_budget, model_call_record
from app.storage import database

BACKEND_DIR = Path(__file__).resolve().parents[1]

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
    for field in ("entry", "model_id", "reason", "position", "rule"):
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


def test_rule_domain_is_closed_and_prints_allowed_code() -> None:
    """A rejection rule is one code from the single owner's closed set."""

    allowed = model_call_record.RULE_CORRECTION_APPROACH_MISMATCH
    assert allowed in model_call_record.RULES
    assert _fields(_line(rule=allowed))["rule"] == allowed
    assert _fields(_line(rule="sk-abc123def456"))["rule"] == (
        model_call_record.OUT_OF_DOMAIN
    )
    assert _fields(_line())["rule"] == model_call_record.UNKNOWN
    for rule in model_call_record.RULES:
        assert _fields(_line(rule=rule))["rule"] == rule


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


# ---------------------------------------------------------------------------
# the durable sink: the same line survives the process that wrote it (#545)
# ---------------------------------------------------------------------------


@pytest.fixture()
def data_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """One isolated data root per test, injected at the single resolution point."""

    monkeypatch.setattr(database, "get_default_data_dir", lambda: tmp_path)
    return tmp_path


#: A reader in a *fresh* process: it imports the module, resolves the data root
#: from ``ZHIFAN_IPC_DATA_DIR`` and prints what it read. Nothing of the writing
#: process survives into it, which is the whole claim of the sink.
_READER_SNIPPET = """
import json
from app.services import model_call_record as record

log = record.read_failure_records()
print(json.dumps({
    "state": log.state,
    "skipped": log.skipped_lines,
    "records": [dict(item) for item in log.records],
    "path": str(record.failure_log_path()),
}))
"""


def _read_in_a_new_process(data_root: Path) -> dict:
    completed = subprocess.run(
        [sys.executable, "-c", _READER_SNIPPET],
        cwd=str(BACKEND_DIR),
        env={**os.environ, "ZHIFAN_IPC_DATA_DIR": str(data_root)},
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout.strip().splitlines()[-1])


def _drive_one_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    """One failure through the real client, so the production writer is under test."""

    reply = _truncated_reply()
    monkeypatch.setattr(
        "app.services.llm_client.httpx.Client",
        lambda **kwargs: _FakeTransport(reply, **kwargs),
    )
    _call(_client(reply))


def test_a_failure_is_readable_after_a_restart(
    data_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#545's acceptance: entry, status, elapsed and finish_reason after a restart."""

    _drive_one_failure(monkeypatch)

    # Same assertion in this process first, so a failure below is about the
    # restart and not about the write.
    here = model_call_record.read_failure_records()
    assert here.state == model_call_record.STATE_OK, here
    assert len(here.records) == 1

    there = _read_in_a_new_process(data_root)

    assert there["path"] == str(model_call_record.failure_log_path())
    assert there["state"] == model_call_record.STATE_OK
    assert there["skipped"] == 0
    assert len(there["records"]) == 1
    record = there["records"][0]
    assert record["status"] == "error"
    assert record["entry"] == "question_generation"
    assert record["model_id"] == "deepseek-v4-flash"
    assert record["finish_reason"] == "length"
    assert record["elapsed_ms"].isdigit()
    assert record["position"] == "choices[0].message.content"


def test_the_file_carries_no_prompt_no_reply_no_key_no_uuid(
    data_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same privacy boundary as the log line, now on disk."""

    _drive_one_failure(monkeypatch)
    plain = httpx.Response(
        status_code=200,
        content=REPLY_MARKER.encode(),
        headers={"content-type": "text/plain"},
        request=httpx.Request("POST", "https://api.deepseek.com/chat/completions"),
    )
    monkeypatch.setattr(
        "app.services.llm_client.httpx.Client",
        lambda **kwargs: _FakeTransport(plain, **kwargs),
    )
    with pytest.raises(LLMResponseError):
        _client(plain).answer_with_context(
            question=PROMPT_MARKER,
            context=CONTEXT_MARKER,
            budget=model_budget.QUESTION_GENERATION,
        )

    raw = model_call_record.failure_log_path().read_text(encoding="utf-8")

    assert raw.count(f"{model_call_record.FAILURE_EVENT} ") == 2
    for marker in (PROMPT_MARKER, CONTEXT_MARKER, KEY_MARKER, REPLY_MARKER):
        assert marker not in raw
    assert not re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}", raw)
    # Both lines are records of the one shape, not text that merely looks close.
    readable = model_call_record.read_failure_records()
    assert len(readable.records) == 2
    assert readable.skipped_lines == 0


def test_the_file_is_bounded_and_keeps_one_archive(
    data_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Retention is a size cap plus one archive — no scheduler, no growth."""

    cap = 900
    monkeypatch.setattr(model_call_record, "MAX_FILE_BYTES", cap)
    now = datetime.now(UTC)

    def one(index: int) -> None:
        model_call_record.record_failure(
            entry="question_generation",
            model_id="deepseek-v4-flash",
            known_model_ids=CONFIGURED_MODEL_IDS,
            started_at=now,
            ended_at=now,
            elapsed_ms=index,
            reason="LLMResponseError",
            position=model_call_record.POSITION_CONTENT,
            finish_reason="length",
        )

    for index in range(30):
        one(index)

    target = model_call_record.failure_log_path()
    archive = target.with_name(target.name + model_call_record.ARCHIVE_SUFFIX)
    assert target.exists() and archive.exists()
    assert sorted(path.name for path in target.parent.iterdir()) == [
        target.name,
        archive.name,
    ]
    total = target.stat().st_size + archive.stat().st_size
    assert target.stat().st_size <= cap
    assert total <= 2 * cap

    log = model_call_record.read_failure_records(limit=1000)
    assert log.state == model_call_record.STATE_OK
    assert 0 < len(log.records) < 30
    assert log.records[-1]["elapsed_ms"] == "29"
    # Oldest first, so the window reads as a timeline and the oldest records are
    # exactly what the cap dropped.
    assert int(log.records[0]["elapsed_ms"]) > 0


def test_reader_state_is_a_closed_vocabulary(data_root: Path) -> None:
    """missing / empty / corrupt / unreadable are states, not empty lists."""

    target = model_call_record.failure_log_path()

    nothing = model_call_record.read_failure_records()
    assert nothing.state == model_call_record.STATE_NO_SOURCE
    assert nothing.state in model_call_record.FILE_STATES
    assert nothing.records == ()
    # A read does not create the directory it looked in.
    assert not target.parent.exists()

    target.parent.mkdir()
    target.write_bytes(b"")
    assert model_call_record.read_failure_records().state == model_call_record.STATE_EMPTY

    target.write_text("not a record\nprovider_call status=error\n", encoding="utf-8")
    corrupt = model_call_record.read_failure_records()
    assert corrupt.state == model_call_record.STATE_CORRUPT
    assert corrupt.records == ()
    assert corrupt.skipped_lines == 2
    # ... and the reader left the file exactly as it found it.
    assert target.read_text(encoding="utf-8") == "not a record\nprovider_call status=error\n"

    intact = _line()
    target.write_text(f"garbage\n{intact}\n", encoding="utf-8")
    mixed = model_call_record.read_failure_records()
    assert mixed.state == model_call_record.STATE_OK
    assert mixed.skipped_lines == 1
    assert [record["entry"] for record in mixed.records] == ["question_generation"]

    unreadable = target.with_name(target.name + model_call_record.ARCHIVE_SUFFIX)
    unreadable.mkdir()
    assert model_call_record.read_failure_records().state == (
        model_call_record.STATE_UNREADABLE
    )
    # Every state the reader can answer is in the declared closed set.
    assert model_call_record.FILE_STATES == {
        model_call_record.STATE_OK,
        model_call_record.STATE_EMPTY,
        model_call_record.STATE_CORRUPT,
        model_call_record.STATE_NO_SOURCE,
        model_call_record.STATE_UNREADABLE,
    }


def test_a_write_that_cannot_land_never_raises(
    data_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A diagnostics write must not turn one model failure into another."""

    (data_root / model_call_record.DIAGNOSTICS_DIRNAME).write_text(
        "a file where the directory should be", encoding="utf-8"
    )
    now = datetime.now(UTC)

    line = model_call_record.record_failure(
        entry="question_generation",
        model_id="deepseek-v4-flash",
        known_model_ids=CONFIGURED_MODEL_IDS,
        started_at=now,
        ended_at=now,
        elapsed_ms=1,
        reason="LLMResponseError",
        position=model_call_record.POSITION_CONTENT,
        finish_reason="length",
    )

    assert line.startswith(f"{model_call_record.FAILURE_EVENT} status=error ")
    assert model_call_record.read_failure_records().state == (
        model_call_record.STATE_NO_SOURCE
    )


def test_a_line_the_writer_could_not_produce_is_not_read_back(data_root: Path) -> None:
    """One shape: the reader accepts exactly what the writer prints."""

    target = model_call_record.failure_log_path()
    target.parent.mkdir(parents=True)
    good = _line()
    overlong = good.replace(
        "elapsed_ms=12", f"elapsed_ms={'9' * (model_call_record.MAX_FIELD_CHARS + 1)}"
    )
    duplicated = good.replace(" status=error", " status=error status=error")
    target.write_text(f"{good}\n{overlong}\n{duplicated}\n", encoding="utf-8")

    log = model_call_record.read_failure_records()

    assert log.state == model_call_record.STATE_OK
    assert len(log.records) == 1
    assert log.skipped_lines == 2
    assert [token.split("=")[0] for token in good.split(" ")][1:] == list(
        model_call_record.RECORD_KEYS
    )


# ---------------------------------------------------------------------------
# the review of 38401ac1: one shape means one shape on both sides
# ---------------------------------------------------------------------------

#: A ``str`` no UTF-8 encoder accepts (review S3). It can only arrive as
#: ``model_id`` through a configuration value, which is exactly where the
#: renderer's domain comes from — so this is the reachable repro, not a fuzzer
#: string.
LONE_SURROGATE_MODEL_ID = "a\ud800b"


def test_a_value_utf8_cannot_encode_is_dropped_and_never_raised(
    data_root: Path,
) -> None:
    """S3: an encoding failure may not change the outcome of the recorded call."""

    now = datetime.now(UTC)
    known = frozenset({LONE_SURROGATE_MODEL_ID})

    line = model_call_record.record_failure(
        entry="question_generation",
        model_id=LONE_SURROGATE_MODEL_ID,
        known_model_ids=known,
        started_at=now,
        ended_at=now,
        elapsed_ms=1,
        reason="LLMResponseError",
        position=model_call_record.POSITION_CONTENT,
    )

    # The value is dropped, not printed: the line stayed printable ASCII.
    assert _fields(line)["model_id"] == model_call_record.OUT_OF_DOMAIN
    assert line.isascii() and len(line.splitlines()) == 1

    # ... and the durable line is still readable, so the record was not lost.
    log = model_call_record.read_failure_records()
    assert log.state == model_call_record.STATE_OK
    assert log.skipped_lines == 0
    assert [record["model_id"] for record in log.records] == [
        model_call_record.OUT_OF_DOMAIN
    ]


def test_a_config_value_the_reader_cannot_split_is_not_written(
    data_root: Path,
) -> None:
    """S4a: a saved model id with internal whitespace must not write a dead line."""

    now = datetime.now(UTC)

    for spaced in ("my model", "my\tmodel", "my\u00a0model"):
        line = model_call_record.record_failure(
            entry="question_generation",
            model_id=spaced,
            known_model_ids=frozenset({spaced}),
            started_at=now,
            ended_at=now,
            elapsed_ms=1,
            reason="LLMResponseError",
            position=model_call_record.POSITION_CONTENT,
        )
        assert _fields(line)["model_id"] == model_call_record.OUT_OF_DOMAIN, spaced
        assert len(line.splitlines()) == 1, spaced

    # One line per call, every one of them readable: nothing was written that the
    # reader has to throw away.
    log = model_call_record.read_failure_records()
    assert log.state == model_call_record.STATE_OK
    assert log.skipped_lines == 0
    assert [record["model_id"] for record in log.records] == [
        model_call_record.OUT_OF_DOMAIN
    ] * 3


def test_the_reader_requires_the_writers_field_order(data_root: Path) -> None:
    """S2: same tokens in another order is a line this module did not write."""

    target = model_call_record.failure_log_path()
    target.parent.mkdir(parents=True)
    event, *tokens = _line().split(" ")
    target.write_text(f"{event} {' '.join(reversed(tokens))}\n", encoding="utf-8")

    log = model_call_record.read_failure_records()

    assert log.state == model_call_record.STATE_CORRUPT
    assert log.records == ()
    assert log.skipped_lines == 1


def test_the_reader_rejects_a_value_holding_whitespace(data_root: Path) -> None:
    """The mirror of the writer's rule: a value is one token, or no record."""

    target = model_call_record.failure_log_path()
    target.parent.mkdir(parents=True)
    good = _line()
    target.write_text(
        "\n".join(
            [
                good,
                good.replace("deepseek-v4-flash", "deepseek\tv4-flash"),
                good.replace("deepseek-v4-flash", "deepseek\u00a0v4-flash"),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    log = model_call_record.read_failure_records()

    assert len(log.records) == 1
    assert log.skipped_lines == 2



PROPERTY_SEED = 20261211

SAFE_VALUE_DOMAINS = (
    model_call_record.STATUSES,
    model_call_record.ENTRIES,
    model_call_record.POSITIONS,
    model_call_record.FINISH_REASONS,
    model_call_record.REASONS,
)

HOSTILE_VALUES = (
    "line\nbreak",
    "carriage\rreturn",
    "tab\tvalue",
    'quote"value',
    "single'quote",
    "spaced value",
    "unit-test-prompt-marker",
    "sk-test-key-marker",
    "\ud800lone-surrogate",
    "a" * (model_call_record.MAX_FIELD_CHARS * 3),
)


def _fail(property_name: str, case: object) -> None:
    raise AssertionError(
        f"property {property_name} violated · seed={PROPERTY_SEED} · case={case!r}"
    )


def _one_printable_token(value: str) -> bool:
    """Test-owned restatement of the one-field rule, i.e. of ``_one_token``.

    The owner rejects exactly two things: whitespace (the reader splits the line
    on spaces) and a character UTF-8 cannot encode (the payload is written as
    UTF-8). A quote is *not* rejected there, so this property does not claim it
    is - it only requires that an out-of-domain value never prints.
    """

    if any(char.isspace() for char in value):
        return False
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _safe_value_cases(count: int = 60) -> list[dict]:
    rng = random.Random(PROPERTY_SEED)
    cases: list[dict] = []
    for case_index in range(1, count + 1):
        domain = rng.choice(SAFE_VALUE_DOMAINS)
        allowed = frozenset(domain)
        kind = rng.choice(
            (
                "in-domain",
                "hostile",
                "blank",
                "overlong",
                "unhashable",
                "other",
            )
        )
        if kind == "in-domain":
            raw: object = rng.choice(sorted(domain))
        elif kind == "hostile":
            raw = rng.choice(HOSTILE_VALUES)
            allowed = frozenset({raw})
        elif kind == "blank":
            raw = rng.choice((None, "", "   ", "\n\t ", " \u3000 "))
        elif kind == "overlong":
            raw = rng.choice(sorted(domain)) * 20
            allowed = frozenset({str(raw)})
        elif kind == "unhashable":
            raw = rng.choice((["stop"], {"stop": 1}, {"a", "b"}))
        else:
            raw = f"unknown-value-{case_index}"
        cases.append(
            {
                "caseIndex": case_index,
                "raw": raw,
                "allowed": allowed,
                "kind": kind,
            }
        )
    return cases


def _expected_safe_value(raw: object, allowed: frozenset[object]) -> str:
    """The module's own rules, restated: blank, out of domain, or the token itself."""

    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return model_call_record.UNKNOWN
    try:
        in_domain = raw in allowed
    except TypeError:
        in_domain = False
    if not in_domain:
        return model_call_record.OUT_OF_DOMAIN
    printed = str(raw)[: model_call_record.MAX_FIELD_CHARS]
    if not printed:
        return model_call_record.UNKNOWN
    return printed if _one_printable_token(printed) else model_call_record.OUT_OF_DOMAIN


def test_safe_value_prints_one_bounded_token_and_never_echoes_hostile_text() -> None:
    """Every field is one whitespace-free token inside ``MAX_FIELD_CHARS``.

    An out-of-domain value - and any in-domain value that cannot be one field,
    i.e. one carrying whitespace or a surrogate - prints the named substitute,
    never itself.
    """

    for case in _safe_value_cases():
        rendered = model_call_record._safe_value(case["raw"], allowed=case["allowed"])
        if not isinstance(rendered, str) or not rendered:
            _fail("a field renders as non-empty text", {**case, "rendered": rendered})
        if any(char.isspace() for char in rendered):
            _fail("a field holds no whitespace", {**case, "rendered": rendered})
        if len(rendered) > model_call_record.MAX_FIELD_CHARS:
            _fail("a field stays inside the record's bound", {**case, "rendered": rendered})

        expected = _expected_safe_value(case["raw"], case["allowed"])
        if rendered != expected:
            _fail(
                "a field prints the owner's answer for it",
                {**case, "rendered": rendered, "expected": expected},
            )

        if expected != model_call_record.OUT_OF_DOMAIN:
            continue

        raw_text = str(case["raw"])
        if raw_text.strip() and raw_text.replace(" ", "") in rendered.replace(" ", ""):
            _fail("the substituted value never leaks", {**case, "rendered": rendered})

        again = model_call_record._safe_value(rendered, allowed=frozenset({rendered}))
        if again != rendered:
            _fail("re-rendering a printed token is stable", {**case, "again": again})
