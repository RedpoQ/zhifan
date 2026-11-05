"""DSH adapter: spawn, handshake, event mapping, cancellation, pollution.

Everything runs against ``tests/fixtures/fake_dsh_runtime.py``, a stand-in that
speaks the same stdio protocol and accepts the same launch arguments. The real
SDK, a real model and a real credential are never involved.
"""

from __future__ import annotations

import json
import os
import sys
import time
import types
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from app.services.agent.dsh_runtime import (
    DshRuntime,
    DshRuntimeConfig,
    DshTransportClosed,
    assistant_text,
    map_session_event,
    turn_finish_reason,
)
from app.services.agent.runtime_adapter import (
    EventType,
    FinishReason,
    RuntimeCallbacks,
    RuntimeConfigSnapshot,
    RuntimeEventDraft,
    RuntimeOutcome,
    RuntimeStartError,
    RuntimeStartRequest,
    RuntimeUnavailable,
)

FIXTURE = Path(__file__).parent / "fixtures" / "fake_dsh_runtime.py"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


@dataclass
class Recorder(RuntimeCallbacks):
    events: list[RuntimeEventDraft] = field(default_factory=list)
    outcomes: list[RuntimeOutcome] = field(default_factory=list)

    def on_event(self, draft: RuntimeEventDraft) -> None:
        self.events.append(draft)

    def on_finished(self, outcome: RuntimeOutcome) -> None:
        self.outcomes.append(outcome)

    def wait(self, timeout: float = 10.0) -> RuntimeOutcome:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.outcomes:
                return self.outcomes[0]
            time.sleep(0.02)
        raise AssertionError(f"run did not finish within {timeout}s (events={len(self.events)})")

    def settle(self, timeout: float = 2.0) -> None:
        """Give a cancelled/closed session a moment to report anything."""

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            time.sleep(0.02)


def _install_interpreter_launch(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the adapter launch ``<interpreter> fake_dsh_runtime.py``.

    The fake runtime used to be reached through a shebang launcher with the
    shape of the real single-file ``dsh`` binary. That shape is POSIX-only:
    Windows ``CreateProcess`` cannot execute a script, and a ``.cmd`` wrapper
    needs a shell the adapter deliberately does not use, so every spawn failed
    with ``[WinError 193]``. A CPython script plus ``sys.executable`` is the
    one launch command that works unchanged on both platforms, and it uses the
    adapter's existing multi-argument launch path (the one
    ``resolve_bundled_launch_args`` feeds), so spawn, handshake, pollution,
    cancel and approval handling stay exactly the code under test.

    Only the launch-command resolution is stubbed; nothing else about the run
    is faked. ``test_explicit_dsh_bin_wins_over_the_bundled_runtime`` keeps the
    ``dsh_bin`` branch of that resolution covered.
    """

    module = types.ModuleType("deepseek_harness_runtime")
    module.resolve_bundled_launch_args = lambda: (sys.executable, str(FIXTURE))  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "deepseek_harness_runtime", module)


@pytest.fixture(autouse=True)
def _launch_via_interpreter(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_interpreter_launch(monkeypatch)


def make_runtime(
    tmp_path: Path,
    *,
    mode: str = "ok",
    patches: tuple[Path, ...] = (),
    env: dict[str, str] | None = None,
    home_root: Path | None = None,
) -> tuple[DshRuntime, Path]:
    environment = {"FAKE_DSH_MODE": mode}
    if os.name == "nt":
        # The fake runtime is a CPython process, so it needs the few Windows
        # variables the interpreter's loader reads. The adapter's env stays a
        # whitelist - nothing here comes from blindly inheriting os.environ.
        for name in ("SYSTEMROOT", "SystemRoot", "TEMP", "TMP"):
            value = os.environ.get(name)
            if value:
                environment[name] = value
    environment.update(env or {})
    config = DshRuntimeConfig(
        home_root=(home_root or (tmp_path / "homes")).resolve(),
        dsh_bin=None,
        patches=patches,
        env=environment,
        initialize_timeout_seconds=5.0,
        request_timeout_seconds=2.0,
        shutdown_timeout_seconds=0.5,
        cancel_timeout_seconds=1.0,
        run_timeout_seconds=20.0,
    )
    return DshRuntime(config), tmp_path / "homes"


def snapshot(**overrides: object) -> RuntimeConfigSnapshot:
    values: dict[str, object] = {
        "provider_profile_id": "profile-1",
        "provider": "deepseek-official",
        "model_id": "deepseek-v4-flash",
        "base_url": "https://api.deepseek.com",
        "credential_ref": "secret://deepseek",
        "max_output_tokens": 128,
    }
    values.update(overrides)
    return RuntimeConfigSnapshot(**values)  # type: ignore[arg-type]


def start(runtime: DshRuntime, *, run_id: str = "run-1", text: str = "ping") -> tuple[Recorder, object]:
    recorder = Recorder()
    handle = runtime.start(
        RuntimeStartRequest(run_id=run_id, config=snapshot(), user_input=text), recorder
    )
    return recorder, handle


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


def test_completed_run_maps_events_and_finishes_once(tmp_path: Path) -> None:
    log = tmp_path / "runtime.log"
    runtime, homes = make_runtime(tmp_path, mode="ok", env={"FAKE_DSH_LOG": str(log)})
    recorder, handle = start(runtime)

    outcome = recorder.wait()

    assert outcome.finish_reason is FinishReason.COMPLETED
    assert outcome.final_response == "二分查找"
    assert outcome.error_code is None
    assert len(recorder.outcomes) == 1

    kinds = [draft.type for draft in recorder.events]
    assert kinds.count(EventType.TEXT_DELTA) == 2
    assert EventType.TOOL_PROPOSED in kinds
    assert EventType.TOOL_RESULT in kinds
    assert EventType.USAGE in kinds
    texts = [draft.payload["text"] for draft in recorder.events if draft.type is EventType.TEXT_DELTA]
    assert "".join(texts) == "二分查找"

    proposed = next(d for d in recorder.events if d.type is EventType.TOOL_PROPOSED)
    assert proposed.payload["tool"] == "document_list"
    assert proposed.payload["callId"] == "c-1"
    completed = next(d for d in recorder.events if d.type is EventType.TOOL_RESULT)
    assert completed.payload["ok"] is True

    # Launch shape and isolation: explicit home under home_root, --profile sdk.
    lines = log.read_text(encoding="utf-8").splitlines()
    assert any("launch profile=sdk" in line for line in lines)
    assert any(str(homes) in line for line in lines)
    assert "session_wait" in lines

    # No stdout pollution in the healthy case.
    assert runtime.stdout_violations("run-1") == ()

    runtime.close(handle, timeout_seconds=2.0)
    assert not runtime.is_alive(handle)


def test_message_without_deltas_still_surfaces_the_answer(tmp_path: Path) -> None:
    runtime, _homes = make_runtime(tmp_path, mode="message_only")
    recorder, handle = start(runtime)

    outcome = recorder.wait()

    deltas = [d for d in recorder.events if d.type is EventType.TEXT_DELTA]
    assert [d.payload["text"] for d in deltas] == ["二分查找"]
    assert outcome.final_response == "二分查找"
    assert outcome.finish_reason is FinishReason.COMPLETED
    runtime.close(handle, timeout_seconds=2.0)


def test_patch_and_home_are_passed_to_the_runtime(tmp_path: Path) -> None:
    patch = tmp_path / "converged.patch.yml"
    patch.write_text("- id: tool-bash\n  disabled: true\n", encoding="utf-8", newline="\n")
    log = tmp_path / "runtime.log"
    runtime, _homes = make_runtime(
        tmp_path, mode="ok", patches=(patch,), env={"FAKE_DSH_LOG": str(log)}
    )
    recorder, handle = start(runtime)
    recorder.wait()

    lines = log.read_text(encoding="utf-8").splitlines()
    # The log records each patch as its own raw path, so this compares the value
    # the runtime actually received instead of a repr that escapes separators.
    received = [line.split("=", 1)[1] for line in lines if line.startswith("patch=")]
    assert received == [str(patch.resolve())]
    runtime.close(handle, timeout_seconds=2.0)


def test_explicit_dsh_bin_wins_over_the_bundled_runtime(tmp_path: Path) -> None:
    """An explicit binary stays a single-path launch command (the real layout)."""

    binary = tmp_path / "dsh"
    binary.write_text("", encoding="utf-8", newline="\n")
    runtime = DshRuntime(
        DshRuntimeConfig(home_root=(tmp_path / "homes").resolve(), dsh_bin=binary)
    )

    # The bundled-runtime stub the autouse fixture installs resolves to the
    # interpreter; the configured binary must win over it, unresolved-to-args.
    assert runtime._resolve_launch_args() == (str(binary.resolve()),)  # noqa: SLF001


# ---------------------------------------------------------------------------
# Failure paths
# ---------------------------------------------------------------------------


def test_missing_credential_maps_to_model_not_configured(tmp_path: Path) -> None:
    runtime, _homes = make_runtime(tmp_path, mode="missing_credential")
    recorder, handle = start(runtime)

    outcome = recorder.wait()

    assert outcome.finish_reason is FinishReason.ERROR
    assert outcome.error_code == "MODEL_NOT_CONFIGURED"
    assert outcome.error_message == "no API key"
    assert outcome.final_response == "二分查找"
    runtime.close(handle, timeout_seconds=2.0)


def test_runtime_crash_before_idle_is_reported_not_hung(tmp_path: Path) -> None:
    runtime, _homes = make_runtime(tmp_path, mode="crash")
    recorder, handle = start(runtime)

    outcome = recorder.wait(timeout=10.0)

    assert outcome.finish_reason is FinishReason.ERROR
    assert outcome.error_code == "PROVIDER_UNAVAILABLE"
    assert outcome.error_message is not None
    runtime.close(handle, timeout_seconds=2.0)


def test_stdout_pollution_is_detected_and_recorded(tmp_path: Path) -> None:
    runtime, _homes = make_runtime(tmp_path, mode="pollute")
    recorder, handle = start(runtime)

    outcome = recorder.wait()

    # The run still completes (the frame is not treated as data)...
    assert outcome.finish_reason is FinishReason.COMPLETED
    # ...but the violation is recorded rather than silently skipped.
    violations = runtime.stdout_violations("run-1")
    assert len(violations) == 1
    assert "not a JSON-RPC frame" in violations[0]
    runtime.close(handle, timeout_seconds=2.0)


def test_missing_profile_patch_fails_before_spawning(tmp_path: Path) -> None:
    runtime, homes = make_runtime(tmp_path, mode="ok", patches=(tmp_path / "does-not-exist.yml",))
    recorder = Recorder()

    with pytest.raises(RuntimeStartError) as excinfo:
        runtime.start(
            RuntimeStartRequest(run_id="run-1", config=snapshot(), user_input="ping"), recorder
        )

    assert "patch does not exist" in str(excinfo.value)
    # Nothing ran: no home was created and no event was produced.
    assert not (homes / "run-1").exists()
    assert recorder.events == []


def test_absent_runtime_package_reports_model_not_configured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = DshRuntimeConfig(home_root=(tmp_path / "homes").resolve())
    runtime = DshRuntime(config)
    monkeypatch.setitem(sys.modules, "deepseek_harness_runtime", None)

    with pytest.raises(RuntimeUnavailable) as excinfo:
        runtime.start(
            RuntimeStartRequest(run_id="run-1", config=snapshot(), user_input="ping"),
            Recorder(),
        )

    assert excinfo.value.code == "MODEL_NOT_CONFIGURED"
    assert "deepseek-harness-runtime-bin" in str(excinfo.value)


def test_approval_request_is_rejected_explicitly(tmp_path: Path) -> None:
    log = tmp_path / "runtime.log"
    runtime, _homes = make_runtime(
        tmp_path, mode="approval", env={"FAKE_DSH_LOG": str(log)}
    )
    recorder, handle = start(runtime)

    recorder.wait()

    answers = [
        line
        for line in log.read_text(encoding="utf-8").splitlines()
        if line.startswith("approval_answer=")
    ]
    assert answers, "the runtime never received an answer for its approval request"
    assert json.loads(answers[0].split("=", 1)[1]) == {"outcome": "rejected"}
    runtime.close(handle, timeout_seconds=2.0)


# ---------------------------------------------------------------------------
# Cancellation
# ---------------------------------------------------------------------------


def test_cancel_terminates_the_process_without_reporting_an_outcome(tmp_path: Path) -> None:
    runtime, _homes = make_runtime(tmp_path, mode="hang")
    recorder, handle = start(runtime)
    assert runtime.is_alive(handle)

    runtime.cancel(handle, reason="user")
    recorder.settle()

    assert recorder.outcomes == []
    assert not runtime.is_alive(handle)
    # The terminated session is dropped, so a second cancel is a no-op.
    runtime.cancel(handle, reason="user")
    assert runtime.stdout_violations("run-1") == ()


def test_close_after_cancel_reaps_the_process(tmp_path: Path) -> None:
    runtime, _homes = make_runtime(tmp_path, mode="hang")
    recorder, handle = start(runtime)

    runtime.cancel(handle, reason="shutdown")
    runtime.close(handle, timeout_seconds=1.0)
    recorder.settle()

    assert recorder.outcomes == []
    assert not runtime.is_alive(handle)


def test_transport_closed_after_cancel(tmp_path: Path) -> None:
    runtime, _homes = make_runtime(tmp_path, mode="hang")
    _recorder, handle = start(runtime)
    session = runtime._sessions[handle.run_id]  # noqa: SLF001 - transport-level assertion

    runtime.cancel(handle, reason="user")
    recorder_like = Recorder()

    with pytest.raises(DshTransportClosed):
        session.process.request("ping", None, timeout_seconds=1.0)
    assert recorder_like.outcomes == []


# ---------------------------------------------------------------------------
# Pure mapping
# ---------------------------------------------------------------------------


def test_map_session_event_covers_the_contract_types() -> None:
    text = map_session_event(
        {
            "type": "assistant/attempt",
            "data": {"stream": [{"chunk": {"type": "text", "text": "hi"}}, {"chunk": {"type": "finish"}}]},
        }
    )
    assert [draft.type for draft in text] == [EventType.TEXT_DELTA]
    assert text[0].payload == {"text": "hi"}

    proposed = map_session_event({"type": "tool/call", "data": {"callId": "c1", "name": "document_list"}})
    assert proposed[0].type is EventType.TOOL_PROPOSED
    assert proposed[0].payload["tool"] == "document_list"

    result = map_session_event({"type": "tool/result", "data": {"callId": "c1", "isError": True}})
    assert result[0].type is EventType.TOOL_RESULT
    assert result[0].payload["ok"] is False

    usage = map_session_event({"type": "llm/usage", "data": {"total_tokens": 5}})
    assert usage[0].type is EventType.USAGE

    artifact = map_session_event({"type": "artifact/ready", "data": {"id": "a1"}})
    assert artifact[0].type is EventType.ARTIFACT_READY

    # Bookkeeping events never reach the UI event stream.
    assert map_session_event({"type": "turn/start", "data": {}}) == ()
    assert map_session_event({"type": "system/message", "data": {}}) == ()
    assert map_session_event({"type": "agent/inbox/spliced", "data": {}}) == ()
    assert map_session_event({"data": {}}) == ()


def test_assistant_text_and_turn_reason_helpers() -> None:
    assert (
        assistant_text(
            {
                "type": "assistant/message",
                "data": {"message": {"content": [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]}},
            }
        )
        == "ab"
    )
    assert assistant_text({"type": "turn/end", "data": {}}) is None

    completed = turn_finish_reason(
        {"type": "turn/end", "data": {"reason": {"kind": "completed"}}}
    )
    assert completed is not None
    assert (completed.kind, completed.provider_code, completed.message) == (
        "completed",
        None,
        None,
    )
    assert completed.http_status is None

    failed = turn_finish_reason(
        {
            "type": "turn/end",
            "data": {
                "reason": {
                    "kind": "error",
                    "error": {"code": "MISSING_CREDENTIAL", "message": "no key"},
                }
            },
        }
    )
    assert failed is not None
    assert (failed.kind, failed.provider_code, failed.message) == (
        "error",
        "MISSING_CREDENTIAL",
        "no key",
    )
    assert turn_finish_reason({"type": "turn/end", "data": {}}) is None
    assert turn_finish_reason({"type": "assistant/message", "data": {}}) is None


def test_home_root_must_be_absolute() -> None:
    with pytest.raises(ValueError):
        DshRuntimeConfig(home_root=Path("relative/homes"))


def test_home_is_inside_home_root_and_isolated(tmp_path: Path) -> None:
    runtime, homes = make_runtime(tmp_path, mode="ok")
    recorder, handle = start(runtime, run_id="run/../escape")
    recorder.wait()

    created = list(homes.iterdir())
    assert created, "the run home was not created under home_root"
    for entry in created:
        assert entry.resolve().is_relative_to(homes.resolve())
    # The user's own DSH home is never used.
    assert ".dsh" not in str(created[0]).replace(str(homes), "")
    runtime.close(handle, timeout_seconds=2.0)


def test_environment_does_not_leak_between_runs(tmp_path: Path) -> None:
    runtime, _homes = make_runtime(tmp_path, mode="ok")
    recorder, handle = start(runtime, run_id="run-a")
    recorder.wait()
    runtime.close(handle, timeout_seconds=2.0)

    assert "DEEPSEEK_API_KEY" not in os.environ


def test_stdout_violations_survive_the_session(tmp_path: Path) -> None:
    runtime, _homes = make_runtime(tmp_path, mode="pollute")
    recorder, handle = start(runtime)
    recorder.wait()

    runtime.close(handle, timeout_seconds=2.0)

    # The session is gone, but the diagnostic is still available to the caller
    # that reports the failed deployment.
    assert runtime.stdout_violations("run-1")


# ---------------------------------------------------------------------------
# Provider failure classification (W2-07)
# ---------------------------------------------------------------------------


def test_classify_provider_error_table() -> None:
    from app.services.agent.dsh_runtime import classify_provider_error
    from app.services.agent.runtime_adapter import ProviderErrorKind

    cases = [
        # (kwargs, expected kind, expected domain code, expected status)
        (
            {"provider_code": "MISSING_CREDENTIAL"},
            ProviderErrorKind.MISSING_CREDENTIAL,
            "MODEL_NOT_CONFIGURED",
            None,
        ),
        (
            {
                "message": 'llm-deepseek: no API key for provider route "deepseek-official"',
            },
            ProviderErrorKind.MISSING_CREDENTIAL,
            "MODEL_NOT_CONFIGURED",
            None,
        ),
        # llm-pi-ai's shape: code AUTH plus a "401: {…}" message, no status field.
        (
            {"provider_code": "AUTH", "message": '401: {"message":"nope"}'},
            ProviderErrorKind.AUTH_INVALID,
            "AUTH_INVALID",
            401,
        ),
        (
            {"http_status": 403, "message": "forbidden"},
            ProviderErrorKind.AUTH_INVALID,
            "AUTH_INVALID",
            403,
        ),
        (
            {"message": "fetch failed: connect ECONNREFUSED 192.168.1.173:3425"},
            ProviderErrorKind.PROVIDER_UNAVAILABLE,
            "PROVIDER_UNAVAILABLE",
            None,
        ),
        (
            {"http_status": 503, "message": "service unavailable"},
            ProviderErrorKind.PROVIDER_UNAVAILABLE,
            "PROVIDER_UNAVAILABLE",
            503,
        ),
        (
            {
                "message": (
                    'pi-ai provider "magpie" has no configured model '
                    '"opencode-go/nope"'
                )
            },
            ProviderErrorKind.MODEL_NOT_CONFIGURED,
            "MODEL_NOT_CONFIGURED",
            None,
        ),
        # "no API key" must not be reported as a rejected key.
        (
            {"message": "401 unauthorized: api key is not set"},
            ProviderErrorKind.MISSING_CREDENTIAL,
            "MODEL_NOT_CONFIGURED",
            None,
        ),
    ]
    for kwargs, kind, domain, status in cases:
        failure = classify_provider_error(**kwargs)
        assert failure.kind is kind, kwargs
        assert failure.domain_code == domain, kwargs
        assert failure.http_status == status, kwargs


def test_extract_http_status_only_accepts_explicit_shapes() -> None:
    from app.services.agent.dsh_runtime import extract_http_status

    assert extract_http_status({"status": 401}) == 401
    assert extract_http_status({"error": {"statusCode": "nope"}}) is None
    assert extract_http_status('401: {"message":"nope"}') == 401
    assert extract_http_status("HTTP 502 from gateway") == 502
    # A stack-trace line number is not an HTTP status.
    assert extract_http_status("at file:///x/profile-boot.js:245:42") is None
    assert extract_http_status(None) is None


def test_auth_failure_carries_the_gateway_status(tmp_path: Path) -> None:
    runtime, _homes = make_runtime(tmp_path, mode="auth401")
    recorder, handle = start(runtime)

    outcome = recorder.wait()

    assert outcome.finish_reason is FinishReason.ERROR
    assert outcome.error_code == "AUTH_INVALID"
    assert outcome.provider_code == "AUTH"
    assert outcome.http_status == 401
    assert "not an enabled magpie gateway key" in (outcome.error_message or "")
    runtime.close(handle, timeout_seconds=2.0)


def test_unreachable_gateway_is_provider_unavailable(tmp_path: Path) -> None:
    runtime, _homes = make_runtime(tmp_path, mode="unreachable")
    recorder, handle = start(runtime)

    outcome = recorder.wait()

    assert outcome.error_code == "PROVIDER_UNAVAILABLE"
    assert outcome.http_status is None
    runtime.close(handle, timeout_seconds=2.0)


def test_unknown_model_fails_at_initialize_as_model_not_configured(tmp_path: Path) -> None:
    runtime, homes = make_runtime(tmp_path, mode="model_unknown")

    with pytest.raises(RuntimeStartError) as excinfo:
        runtime.start(
            RuntimeStartRequest(run_id="run-1", config=snapshot(), user_input="ping"),
            Recorder(),
        )

    assert excinfo.value.code == "MODEL_NOT_CONFIGURED"
    assert "no configured model" in str(excinfo.value)
    assert homes.exists()  # home may exist, but no run was reported


def test_missing_credential_has_no_http_status(tmp_path: Path) -> None:
    runtime, _homes = make_runtime(tmp_path, mode="missing_credential")
    recorder, handle = start(runtime)

    outcome = recorder.wait()

    assert outcome.error_code == "MODEL_NOT_CONFIGURED"
    assert outcome.http_status is None
    runtime.close(handle, timeout_seconds=2.0)
