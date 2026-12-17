"""#712: the three ways a model request fails, and none of them is a success.

断网、超时、密钥失效都有一个用户能看到的结果，而且都不是 "完成了"。旧行为里
这三条要么没人断言，要么退化成一个 502 的通用句子（`PROVIDER_REQUEST_FAILED`），
要么把「凭据里根本没有值」的 provider 当成「已配置」（于是总有一天它在运行期被
上游 401 拒绝，而不是在选中的那一刻就说 `no_credential`）。

模拟手段（都是真 socket，不 replace 掉任何被测代码）:

* **断网**：先 bind 再 close 的本地端口，内核立刻回 ECONNREFUSED；
* **超时**：`listen()` 之后从 `accept()` 的本地端口，TCP 握手完成、请求永远没有
  应答，客户端只能在预算表的 ``timeout_seconds`` 处结束（预算行用
  ``dataclasses.replace`` 缩小到 0.6 秒，语义与登记表一致，只是更快）；
* **密钥失效**：``tests/support/fake_openai_provider.py`` 的真实 401（它按
  ``Authorization`` 是否等于它期望的值决定回不回 401）。

被测动作是产品里真实存在的模型学习动作 ``POST /api/documents/{doc}/learning-units/
{unit}/ai-tasks``，它读的是真实的 provider 行、真实的选择、真实的 httpx 传输；
不是被 mock 的客户端。运行路径那一条另外驱动 ``RunService`` 与真实 DSH 适配器
（子进程是 ``tests/fixtures/fake_dsh_runtime.py`` 的失败模式），并回查 sqlite 库。
"""

from __future__ import annotations

import json
import socket
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import model_budget
from app.services.agent import wiring
from app.services.agent.dsh_runtime import DshRuntime, DshRuntimeConfig
from app.services.agent.fake_runtime import FakeRuntime
from app.services.agent.provider_service import (
    AUTH_STATUS_MISSING_CREDENTIAL,
    ProviderDraft,
    ProviderModel,
)
from app.services.agent.run_command import start_conversation_run
from app.services.agent.runtime_adapter import RuntimeConfigSnapshot
from app.services.agent.runtime_registry import ConfigurableRuntimeProvider
from app.services.agent.wiring import build_services
from app.services.agent_store_sqlite import build_store
from app.services.llm_client import LLMRequestError
from app.storage import database
from tests.support import runtime_fixtures as fx
from tests.support.fake_openai_provider import FakeOpenAIProvider
from tests.test_document_reading import fixed_input, upload_and_units

MODEL = "fixture-model"
PROVIDER_ID = "mimo"
OTHER_PROVIDER_ID = "other-provider"
STORED_KEY = "sk-fixture-stored-key"
ACCEPTED_KEY = "Bearer sk-fixture-good-key"


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Every read of the app's data root lands in ``tmp_path``; wiring is fresh.

    The production composition is what the endpoint would build, so the test runs
    against the real providers/settings/run services and not a hand-built stub.
    """

    root = tmp_path / "data"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: root)
    monkeypatch.setattr(
        database, "get_default_database_path", lambda: root / "index" / "zhifan.sqlite3"
    )
    for name in (
        "DEEPSEEK_API_KEY",
        "ZHIFAN_LLM_API_KEY",
        "ZHIFAN_LLM_ENABLED",
        "ZHIFAN_DESKTOP_MODE",
    ):
        monkeypatch.delenv(name, raising=False)
    wiring.reset()
    yield root
    wiring.reset()


@pytest.fixture()
def learning_unit(tmp_path: Path) -> tuple[TestClient, str, str]:
    """One uploaded document with one learning unit: the action's subject."""

    client = TestClient(app)
    document_id, units = upload_and_units(client, fixed_input(tmp_path, "md"))
    return client, document_id, units[0].id


def _tasks_url(document_id: str, unit_id: str) -> str:
    return f"/api/documents/{document_id}/learning-units/{unit_id}/ai-tasks"


def _wire_provider(
    tmp_path: Path,
    base_url: str,
    *,
    credential: str | None = STORED_KEY,
    provider_id: str = PROVIDER_ID,
) -> object:
    """One persisted, selected provider plus the app-wide composition.

    ``credential=None`` creates the row without a credential reference, which is
    what the legacy import leaves behind when the old config held an empty key.
    """

    db_path = database.get_default_database_path()
    database.init_database(db_path)
    runtimes = ConfigurableRuntimeProvider()
    runtimes.register(FakeRuntime())
    services = build_services(
        store=build_store(db_path), db_path=db_path, runtimes=runtimes
    )
    services.providers._secret_dir = tmp_path / "secrets"
    services.providers.create(
        ProviderDraft(
            id=provider_id,
            name=provider_id,
            kind="api_key",
            protocol="openai-compatible",
            base_url=base_url,
            models=(ProviderModel(MODEL, MODEL),),
            credential=credential,
        )
    )
    services.providers.sync_registry()
    services.settings.set_active(provider_id)
    wiring.configure(services)
    return services


def _add_provider(services: object, *, provider_id: str, base_url: str) -> None:
    """A second persisted provider the run must not silently fall back to."""

    providers = services.providers
    providers.create(
        ProviderDraft(
            id=provider_id,
            name=provider_id,
            kind="api_key",
            protocol="openai-compatible",
            base_url=base_url,
            models=(ProviderModel(MODEL, MODEL),),
            credential=STORED_KEY,
        )
    )
    providers.sync_registry()


def _task_count(unit_id: str) -> int:
    """How many task rows this unit has; a failed generation must leave zero."""

    with database.get_connection(database.get_default_database_path()) as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM questions WHERE learning_unit_id = ?;",
            (unit_id,),
        ).fetchone()
    return int(row["n"])


def _refused_endpoint() -> str:
    """A loopback port nothing listens on: connect() is refused by the kernel."""

    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    finally:
        probe.close()
    return f"http://127.0.0.1:{port}/v1"


@contextmanager
def _silent_endpoint() -> Iterator[str]:
    """A listening socket that never answers: the request hangs until the budget.

    The kernel completes the TCP handshake from the backlog, so this is a real
    "upstream took the request and never replied", not a refused connection.
    """

    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(8)
    try:
        yield f"http://127.0.0.1:{listener.getsockname()[1]}/v1"
    finally:
        listener.close()


def _blank_credential_file(path: Path, target: dict[str, str]) -> None:
    """Write the file an older build left behind for an empty key: a stored value of "".

    ``secret_store.save_secret`` refuses to write this, which is exactly why it
    only arrives by import from an older configuration; the reader still has to
    classify it as "no key was ever saved" instead of "the key is unreadable".
    """

    import json

    from app.services import secret_store

    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schemaVersion": secret_store.SCHEMA_VERSION,
        "backend": secret_store.FILE_BACKEND,
        "target": target,
        "secret": "",
    }
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_a_refused_connection_fails_readably_and_is_retryable(
    tmp_path: Path, learning_unit: tuple[TestClient, str, str]
) -> None:
    """断网：可读的失败、可重试、库里没有半成品任务。"""

    client, document_id, unit_id = learning_unit
    _wire_provider(tmp_path, _refused_endpoint())

    first = client.post(_tasks_url(document_id, unit_id))

    assert first.status_code == 502, first.text
    detail = first.json()["detail"]
    assert detail["code"] == "PROVIDER_UNAVAILABLE", detail
    assert "连不上" in detail["message"], detail
    assert "重试" in detail["message"], detail
    assert _task_count(unit_id) == 0

    second = client.post(_tasks_url(document_id, unit_id))

    assert second.status_code == 502, second.text
    assert second.json()["detail"]["code"] == "PROVIDER_UNAVAILABLE", second.text
    assert _task_count(unit_id) == 0


def test_a_silent_upstream_ends_at_the_declared_budget(
    tmp_path: Path,
    learning_unit: tuple[TestClient, str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """超时：请求停在预算行的 timeout_seconds 上，不静默继续也不落库。

    The budget's *semantics* are the registered row's; only the number is
    shrunk so the test does not wait 30 seconds. ``model_budget.py`` itself is
    untouched.
    """

    short = replace(model_budget.AI_LEARNING_TASKS, timeout_seconds=0.6)
    monkeypatch.setattr(model_budget, "AI_LEARNING_TASKS", short)
    client, document_id, unit_id = learning_unit

    with _silent_endpoint() as base_url:
        _wire_provider(tmp_path, base_url)
        started = time.monotonic()
        response = client.post(_tasks_url(document_id, unit_id))
        elapsed = time.monotonic() - started

    assert response.status_code == 502, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "PROVIDER_TIMEOUT", detail
    assert "超时" in detail["message"], detail
    assert "预算" in detail["message"], detail
    assert 0.5 <= elapsed < 15.0, elapsed
    assert _task_count(unit_id) == 0


def test_a_refused_key_is_named_and_never_reaches_another_provider(
    tmp_path: Path, learning_unit: tuple[TestClient, str, str]
) -> None:
    """密钥失效：按名字失败（不是 502 的通用句子），且不换 provider 重试。"""

    client, document_id, unit_id = learning_unit
    with FakeOpenAIProvider(auth=ACCEPTED_KEY) as active, FakeOpenAIProvider() as other:
        services = _wire_provider(tmp_path, active.base_url, credential=STORED_KEY)
        _add_provider(services, provider_id=OTHER_PROVIDER_ID, base_url=other.base_url)

        selection = services.settings.selection(
            [config.id for config in services.providers.list()]
        )
        assert selection.selected_provider_id == PROVIDER_ID

        response = client.post(_tasks_url(document_id, unit_id))

        assert response.status_code == 401, response.text
        detail = response.json()["detail"]
        assert detail["code"] == "AUTH_INVALID", detail
        assert "密钥" in detail["message"], detail
        assert "AI Provider 请求失败" not in detail["message"], detail
        assert active.capture.chat_bodies(), active.capture.requests
        assert other.capture.requests == []
        assert _task_count(unit_id) == 0


def test_a_credential_holding_no_value_is_not_counted_as_configured(
    tmp_path: Path, learning_unit: tuple[TestClient, str, str]
) -> None:
    """凭据为空：配置层说「没保存过密钥」，选中的那一刻按 ``no_credential`` 拒绝。

    The row still points at a credential file (that is what the legacy import
    leaves behind), but the file holds no value. Reporting it as
    ``credential_unreadable`` tells the user their key is broken; the truth is
    that no key was ever saved, and the action to take is to enter one.
    """

    client, document_id, unit_id = learning_unit
    with FakeOpenAIProvider() as server:
        services = _wire_provider(tmp_path, server.base_url)
        providers = services.providers
        _blank_credential_file(
            providers.credential_path(PROVIDER_ID),
            providers.credential_target(PROVIDER_ID, server.base_url),
        )

        config = providers.get(PROVIDER_ID)
        assert config.credential_ref is not None

        auth = providers.auth_readiness_for(config)

        assert auth.auth_status == AUTH_STATUS_MISSING_CREDENTIAL, auth
        assert auth.credential_configured is False, auth
        assert auth.credential_readable is False, auth
        assert auth.ready is False, auth

        view = providers.public_view(PROVIDER_ID)
        assert view["credentialConfigured"] is False, view
        assert view["credentialMasked"] is None, view
        providers.sync_registry()

        capability = client.get("/api/agent/capability")

        assert capability.status_code == 200, capability.text
        assert capability.json()["reason"] == "no_credential", capability.json()

        response = client.post(_tasks_url(document_id, unit_id))

        assert response.status_code == 503, response.text
        detail = response.json()["detail"]
        assert detail["code"] == "MODEL_NOT_CONFIGURED", detail
        assert detail["reason"] == "no_credential", detail
        assert "设置" in detail["message"], detail
        assert server.capture.requests == []
        assert _task_count(unit_id) == 0


def test_a_run_preparation_refuses_a_blank_credential_without_writing_anything(
    tmp_path: Path,
) -> None:
    """The launch side of the same fact: no credential artifact, no run directory."""

    from app.services.agent.run_credential_delivery import (
        CredentialUnavailable,
        PerRunRuntimeEnvironment,
    )

    db_path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    services = build_services(store=build_store(db_path), db_path=db_path)
    services.providers._secret_dir = tmp_path / "secrets"
    services.providers.create(
        ProviderDraft(
            id=PROVIDER_ID,
            name=PROVIDER_ID,
            kind="api_key",
            protocol="openai-compatible",
            base_url="https://api.invalid/v1",
            models=(ProviderModel(MODEL, MODEL),),
            credential=STORED_KEY,
        )
    )
    providers = services.providers
    _blank_credential_file(
        providers.credential_path(PROVIDER_ID),
        providers.credential_target(PROVIDER_ID, "https://api.invalid/v1"),
    )
    config = RuntimeConfigSnapshot(
        provider_profile_id=PROVIDER_ID,
        provider=PROVIDER_ID,
        model_id=MODEL,
        base_url="https://api.invalid/v1",
        credential_ref=str(providers.get(PROVIDER_ID).credential_ref),
    )
    environment = PerRunRuntimeEnvironment(
        root=tmp_path / "agent-runtime", credentials=providers
    )

    with pytest.raises(CredentialUnavailable) as excinfo:
        environment.prepare(config, run_id="run-blank")

    assert excinfo.value.code == "MODEL_NOT_CONFIGURED"
    assert excinfo.value.provider_code == "MISSING_CREDENTIAL"
    assert excinfo.value.reason in {"no_credential", "empty_credential"}
    assert not (tmp_path / "agent-runtime").exists(), "a refused run left artifacts"


def _dsh_runtime(tmp_path: Path, mode: str) -> DshRuntime:
    """The real adapter against the stub runtime's scripted failure modes."""

    prompt_log, call_log = fx.dsh_logs(tmp_path)
    patches = fx.dsh_patches(tmp_path / "runtime")
    return DshRuntime(
        DshRuntimeConfig(
            home_root=(tmp_path / "homes").resolve(),
            dsh_bin=fx.write_stub_binary(tmp_path),
            patches=patches,
            env={
                "STUB_DSH_PROMPT_LOG": str(prompt_log),
                "STUB_DSH_CALL_LOG": str(call_log),
                "FAKE_DSH_MODE": mode,
            },
            initialize_timeout_seconds=10.0,
            request_timeout_seconds=10.0,
            shutdown_timeout_seconds=1.0,
            cancel_timeout_seconds=1.0,
            run_timeout_seconds=30.0,
        )
    )


@pytest.mark.parametrize(
    ("mode", "expected_code"),
    [("unreachable", "PROVIDER_UNAVAILABLE"), ("auth401", "AUTH_INVALID")],
)
def test_a_failed_run_is_never_stored_as_completed(
    tmp_path: Path, mode: str, expected_code: str
) -> None:
    """A failed provider call ends the run ``failed``: no completed row, no reply.

    ``unreachable`` is the adapter's own shape of a network failure
    (``fetch failed: connect ECONNREFUSED …``) and ``auth401`` is the gateway
    refusing the key; both used to be one sentence. What this pins is the
    database: the terminal state, the named code, and the absence of an answer.
    """

    services = _wire_provider(tmp_path, "https://api.invalid/v1")
    db_path = database.get_default_database_path()
    runtime = _dsh_runtime(tmp_path, mode)

    record = start_conversation_run(
        services=services, adapter=runtime, conversation_id=None, user_input=fx.INPUT
    )

    settled = fx.wait_terminal(services.runs, record.id)

    assert settled.state == "failed", settled
    assert settled.finish_reason == "error"
    assert settled.error_code == expected_code, settled
    assert settled.error_message, settled
    assert "provider=" in settled.error_message, settled

    with database.readonly_connection(db_path) as conn:
        run_row = conn.execute(
            "SELECT state, error_code FROM agent_runs WHERE id = ?;", (record.id,)
        ).fetchone()
        reply_rows = conn.execute(
            "SELECT role, refs_json FROM messages WHERE conversation_id = ?"
            " ORDER BY seq;",
            (record.conversation_id,),
        ).fetchall()

    assert run_row["state"] == "failed", dict(run_row)
    assert run_row["error_code"] == expected_code, dict(run_row)
    roles = [row["role"] for row in reply_rows]
    assert roles[0] == "user" and roles.count("user") == 1, roles
    states = [
        ref["state"]
        for row in reply_rows
        for ref in json.loads(row["refs_json"])
        if ref.get("kind") == "agent_run"
    ]
    assert "completed" not in states, states
    if "assistant" in roles:
        assert states == ["failed"], states


def test_a_keyless_local_provider_with_a_blank_stored_value_stays_ready(
    tmp_path: Path,
) -> None:
    """The fix must not turn a locally served endpoint into "no credential".

    A loopback endpoint answers without a key, so a leftover blank value is not a
    reason to refuse it; only a provider that requires a key draws that line.
    """

    db_path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    services = build_services(store=build_store(db_path), db_path=db_path)
    services.providers._secret_dir = tmp_path / "secrets"
    providers = services.providers
    providers.create(
        ProviderDraft(
            id="local-gateway",
            name="local-gateway",
            kind="api_key",
            protocol="openai-compatible",
            base_url="http://127.0.0.1:3425/v1",
            models=(ProviderModel(MODEL, MODEL),),
            credential=STORED_KEY,
        )
    )
    _blank_credential_file(
        providers.credential_path("local-gateway"),
        providers.credential_target("local-gateway", "http://127.0.0.1:3425/v1"),
    )

    auth = providers.auth_readiness("local-gateway")

    assert auth.auth_mode == "local_no_key"
    assert auth.auth_status == "ready_keyless_local", auth
    assert auth.credential_configured is False, auth
    assert auth.ready is True, auth


@pytest.mark.parametrize(
    ("status", "timed_out", "expected_code", "expected_status"),
    [
        (None, True, "PROVIDER_TIMEOUT", 502),
        (None, False, "PROVIDER_UNAVAILABLE", 502),
        (401, False, "AUTH_INVALID", 401),
        (500, False, "PROVIDER_UNAVAILABLE", 502),
        (400, False, "PROVIDER_REQUEST_FAILED", 502),
    ],
)
def test_the_direct_call_copy_is_one_owner(
    status: int | None, timed_out: bool, expected_code: str, expected_status: int
) -> None:
    """Every direct model call reads its code and sentence from ``call_failure``.

    The copy is the user-visible half of this ticket: an outage, a budget
    overrun and a refused key must not read the same, and none of them may echo
    the client library's own wording.
    """

    from app.services.agent.provider_failures import call_failure

    exc = LLMRequestError("Provider 请求异常。", http_status=status)

    code, message, http_status = call_failure(exc, timed_out=timed_out)

    assert (code, http_status) == (expected_code, expected_status)
    assert message and "Provider 请求异常" not in message
    if expected_code != "PROVIDER_REQUEST_FAILED":
        assert "重试" in message or "再试一次" in message, message


@pytest.mark.parametrize("status", [400, 404, 409, 422, 429])
def test_the_same_4xx_exception_gets_one_code_on_both_surfaces(status: int) -> None:
    """The run path and the direct path read one 4xx classification owner."""

    from app.services.agent.dsh_events import TurnEnd
    from app.services.agent.provider_failures import call_failure

    exc = LLMRequestError("Provider 请求异常。", http_status=status)

    direct_code, _message, _http_status = call_failure(exc, timed_out=False)
    run_code = TurnEnd(
        kind="error",
        provider_code=None,
        message=str(exc),
        http_status=exc.http_status,
    ).failure().domain_code

    assert direct_code == run_code == "PROVIDER_REQUEST_FAILED"
