"""DSH adapter: spawn, handshake, event mapping, cancellation, pollution.

Everything runs against ``tests/fixtures/stub_dsh.py``, a stand-in that
speaks the same stdio protocol and accepts the same launch arguments. The real
SDK, a real model and a real credential are never involved.
"""

from __future__ import annotations

import json
import os
import signal
import sys
import time
import types
from dataclasses import dataclass, field, replace
from pathlib import Path

import pytest

from app.services.agent.child_env import child_environment
from app.services.agent.dsh_runtime import (
    DshRuntime,
    DshRuntimeConfig,
    DshTransportClosed,
    assistant_text,
    map_session_event,
    turn_finish_reason,
    usage_totals,
)
from app.services.agent.learning_context import MaterialContext
from app.services.agent.learning_profile import (
    MCP_CONFIG_FILENAME,
    PROFILE_ID,
    materialize_learning_profile,
    validate_profile_receipt,
)
from app.services.agent.policy_snapshot import create_tool_policy_snapshot
from app.services.agent.runtime_adapter import (
    EventType,
    FinishReason,
    RunState,
    RuntimeCallbacks,
    RuntimeConfigSnapshot,
    RuntimeEventDraft,
    RuntimeOutcome,
    RuntimeStartError,
    RuntimeStartRequest,
    RuntimeUnavailable,
)
from app.services.agent.skills.routing import IN_RUN_SELECTION
from app.services.agent.tools import ToolRisk, build_default_catalog
from tests.agent_support import make_services

FIXTURE = Path(__file__).parent / "fixtures" / "stub_dsh.py"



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
    profile_root: Path | None = None,
    db_path: Path | None = None,
    keep_home: bool = False,
    initialize_timeout_seconds: float = 5.0,
    cancel_timeout_seconds: float = 1.0,
) -> tuple[DshRuntime, Path]:
    # The fixture is a CPython process, so the child needs the platform
    # variables its loader reads. The list has one owner (``child_env``): this
    # file must not keep its own copy of it.
    environment = child_environment({"FAKE_DSH_MODE": mode, **(env or {})})
    config = DshRuntimeConfig(
        home_root=(home_root or (tmp_path / "homes")).resolve(),
        dsh_bin=None,
        patches=patches,
        profile_root=profile_root,
        db_path=db_path,
        env=environment,
        keep_home=keep_home,
        initialize_timeout_seconds=initialize_timeout_seconds,
        request_timeout_seconds=2.0,
        shutdown_timeout_seconds=0.5,
        cancel_timeout_seconds=cancel_timeout_seconds,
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


def profile_request(*, text: str = "考我") -> RuntimeStartRequest:
    return RuntimeStartRequest(
        run_id="run-profile",
        config=snapshot(),
        user_input=text,
        context={"teaching": {
            "mode": "independent_practice",
            "route": {
                "semanticSelection": IN_RUN_SELECTION,
                "candidates": ["retrieval-practice"],
                "selected": None,
                "versions": {"retrieval-practice": "1"},
            },
        }},
    )


def mcp_material() -> MaterialContext:
    return MaterialContext(
        document_id="doc-a", learning_unit_id="unit-a", content_revision_id="rev-a",
        document_title="Document A", unit_title="Unit A", excerpt="AUTHORIZED_EXCERPT_A",
        char_count=19, truncated=False, unit_status="RESOLVED", fingerprint="fingerprint-a",
    )


def mcp_request() -> RuntimeStartRequest:
    catalog = build_default_catalog()
    selected = tuple(spec.name for spec in catalog.all() if spec.risk is ToolRisk.READ)
    policy = create_tool_policy_snapshot(
        catalog, selected_tools=selected, source="test", runtime_kind="dsh",
        authorized_material=mcp_material(),
    )
    return replace(profile_request(), tool_policy=policy)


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
    # The live fixture reports usage on the committed assistant message, and the
    # measurement must survive the mapping with its own key spelling.
    usage = next(d for d in recorder.events if d.type is EventType.USAGE)
    # prompt = inputTokens (10) + cacheReadTokens (2); total as reported.
    assert usage.payload == {"prompt_tokens": 12, "completion_tokens": 3, "total_tokens": 15}
    texts = [draft.payload["text"] for draft in recorder.events if draft.type is EventType.TEXT_DELTA]
    assert "".join(texts) == "二分查找"

    proposed = next(d for d in recorder.events if d.type is EventType.TOOL_PROPOSED)
    assert proposed.payload["tool"] == "document_list"
    assert proposed.payload["callId"] == "c-1"
    completed = next(d for d in recorder.events if d.type is EventType.TOOL_RESULT)
    assert completed.payload["ok"] is True
    # The fixture answers in the live shape, so every identity field must survive.
    assert completed.payload["callId"] == "c-1"
    assert completed.payload["tool"] == "document_list"
    assert completed.payload["result"] == '{"documents": [], "total": 0}'

    # Launch shape and isolation: explicit home under home_root, --profile sdk.
    lines = log.read_text(encoding="utf-8").splitlines()
    assert any("launch profile=sdk" in line for line in lines)
    assert any(str(homes) in line for line in lines)
    assert "session_wait" in lines

    # No stdout pollution in the healthy case.
    assert runtime.stdout_violations("run-1") == ()

    runtime.close(handle, timeout_seconds=2.0)
    assert not runtime.is_alive(handle)


def test_failed_tool_result_surfaces_the_live_error_flag(tmp_path: Path) -> None:
    runtime, _homes = make_runtime(tmp_path, mode="tool_error")
    recorder, handle = start(runtime)

    outcome = recorder.wait()

    assert outcome.finish_reason is FinishReason.COMPLETED
    result = next(d for d in recorder.events if d.type is EventType.TOOL_RESULT)
    assert result.payload["ok"] is False
    assert result.payload["callId"] == "c-1"
    assert result.payload["tool"] == "document_list"
    assert result.payload["result"] is not None
    runtime.close(handle, timeout_seconds=2.0)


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
    assert received == [str(patch.resolve()), str(_homes / "run-1" / "zhifan-teaching.yaml")]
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
# Learning Profile
# ---------------------------------------------------------------------------


def test_learning_profile_publishes_only_routed_skills_and_requires_receipt(tmp_path: Path) -> None:
    assets = materialize_learning_profile(tmp_path / "profile")
    prompt_log = tmp_path / "prompt.jsonl"
    runtime, homes = make_runtime(
        tmp_path,
        mode="profile_skill",
        profile_root=assets.root,
        keep_home=True,
        env={"STUB_DSH_PROMPT_LOG": str(prompt_log)},
    )
    recorder = Recorder()
    handle = runtime.start(profile_request(), recorder)
    outcome = recorder.wait()

    assert outcome.finish_reason is FinishReason.COMPLETED
    assert handle.kind == "dsh"
    assert next(draft for draft in recorder.events if draft.type is EventType.TOOL_PROPOSED).payload["tool"] == "skill"
    home = homes / "run-profile"
    assert sorted(path.name for path in (home / "skills").iterdir()) == ["retrieval-practice.md"]
    receipt = json.loads((home / ".zhifan-profile-ready.json").read_text(encoding="utf-8"))
    assert receipt["profileId"] == PROFILE_ID
    validate_profile_receipt(home / ".zhifan-profile-ready.json")

    records = [json.loads(line) for line in prompt_log.read_text(encoding="utf-8").splitlines()]
    persona = next(record for record in records if record["method"] == "launch/patches"
                   and any("personaPrefix" in patch["text"] for patch in record["patches"]))
    assert not any("用 skill 工具按 id 加载" in patch["text"] for patch in persona["patches"])
    assert not any("`retrieval-practice`" in patch["text"] for patch in persona["patches"])
    assert not any("activate_skill" in patch["text"] for patch in persona["patches"])
    session_prompt = next(record for record in records if record["method"] == "session/prompt")
    prompt_text = "\n".join(
        block.get("text", "")
        for block in session_prompt["params"].get("contentBlocks", [])
    )
    assert "用 skill 工具按 id 加载" in prompt_text
    assert "`retrieval-practice`" in prompt_text


def test_learning_profile_activation_failure_sends_no_prompt(tmp_path: Path) -> None:
    assets = materialize_learning_profile(tmp_path / "profile")
    prompt_log = tmp_path / "prompt.jsonl"
    runtime, homes = make_runtime(
        tmp_path,
        mode="profile_not_ready",
        profile_root=assets.root,
        env={"STUB_DSH_PROMPT_LOG": str(prompt_log)},
    )

    with pytest.raises(RuntimeStartError) as excinfo:
        runtime.start(profile_request(), Recorder())

    assert excinfo.value.code == "MODEL_NOT_CONFIGURED"
    assert "did not activate" in str(excinfo.value)
    assert not homes.exists() or not (homes / "run-profile").exists()
    records = [json.loads(line) for line in prompt_log.read_text(encoding="utf-8").splitlines()]
    assert all(record["method"] != "session/prompt" for record in records)


def test_learning_profile_rejects_a_tool_outside_its_controlled_surface(tmp_path: Path) -> None:
    assets = materialize_learning_profile(tmp_path / "profile")
    runtime, _homes = make_runtime(tmp_path, mode="ok", profile_root=assets.root)
    recorder = Recorder()
    runtime.start(profile_request(), recorder)
    outcome = recorder.wait()

    assert outcome.finish_reason is FinishReason.ERROR
    assert outcome.error_code == "TOOL_NOT_ALLOWED"
    assert not any(draft.type is EventType.TOOL_PROPOSED for draft in recorder.events)


def test_learning_profile_refuses_an_unrouted_request_before_launch(tmp_path: Path) -> None:
    assets = materialize_learning_profile(tmp_path / "profile")
    runtime, homes = make_runtime(tmp_path, mode="profile_skill", profile_root=assets.root)

    with pytest.raises(RuntimeStartError) as excinfo:
        runtime.start(RuntimeStartRequest(
            run_id="run-profile", config=snapshot(), user_input="ping",
        ), Recorder())

    assert excinfo.value.code == "MODEL_NOT_CONFIGURED"
    assert not homes.exists() or not (homes / "run-profile").exists()


def test_learning_profile_writes_per_run_mcp_config_and_allows_its_tool(tmp_path: Path) -> None:
    assets = materialize_learning_profile(tmp_path / "profile")
    prompt_log = tmp_path / "prompt.jsonl"
    runtime, homes = make_runtime(
        tmp_path,
        mode="profile_mcp",
        profile_root=assets.root,
        db_path=tmp_path / "index.sqlite3",
        keep_home=True,
        env={
            "STUB_DSH_PROMPT_LOG": str(prompt_log),
            "ZHIFAN_MCP_CONFIG": str(tmp_path / "homes" / "run-profile" / MCP_CONFIG_FILENAME),
        },
    )
    recorder = Recorder()
    runtime.start(mcp_request(), recorder)
    outcome = recorder.wait()

    assert outcome.finish_reason is FinishReason.COMPLETED
    proposed = next(draft for draft in recorder.events if draft.type is EventType.TOOL_PROPOSED)
    assert proposed.payload["tool"] == "mcp__zhifan__document_read_unit"
    home = homes / "run-profile"
    config = json.loads((home / MCP_CONFIG_FILENAME).read_text(encoding="utf-8"))
    assert config["runId"] == "run-profile"
    assert config["policy"]["allowedTools"] == [
        "attempt.detail",
        "attempt.search",
        "document.read_unit",
    ]
    assert config["policy"]["authorizedMaterial"]["excerpt"] == "AUTHORIZED_EXCERPT_A"
    assert "@deepseek-ai/dsh-mcp-client" in (home / "zhifan-mcp.patch.json").read_text(encoding="utf-8")


def test_learning_profile_mcp_activation_failure_sends_no_prompt(tmp_path: Path) -> None:
    assets = materialize_learning_profile(tmp_path / "profile")
    prompt_log = tmp_path / "prompt.jsonl"
    runtime, homes = make_runtime(
        tmp_path,
        mode="mcp_not_ready",
        profile_root=assets.root,
        db_path=tmp_path / "index.sqlite3",
        env={
            "STUB_DSH_PROMPT_LOG": str(prompt_log),
            "ZHIFAN_MCP_CONFIG": str(tmp_path / "homes" / "run-profile" / MCP_CONFIG_FILENAME),
        },
    )

    with pytest.raises(RuntimeStartError) as excinfo:
        runtime.start(mcp_request(), Recorder())

    assert excinfo.value.code == "MODEL_NOT_CONFIGURED"
    assert "MCP" in str(excinfo.value)
    records = [json.loads(line) for line in prompt_log.read_text(encoding="utf-8").splitlines()]
    assert all(record["method"] != "session/prompt" for record in records)
    assert not homes.exists() or not (homes / "run-profile").exists()


# ---------------------------------------------------------------------------
# Failure paths
# ---------------------------------------------------------------------------


def test_missing_credential_maps_to_model_not_configured(tmp_path: Path) -> None:
    runtime, _homes = make_runtime(tmp_path, mode="missing_credential")
    recorder, handle = start(runtime)

    outcome = recorder.wait()

    assert outcome.finish_reason is FinishReason.ERROR
    assert outcome.error_code == "MODEL_NOT_CONFIGURED"
    assert (outcome.error_message or "").startswith("no API key [")
    assert "endpoint=api.deepseek.com" in (outcome.error_message or "")
    assert outcome.final_response == "二分查找"
    runtime.close(handle, timeout_seconds=2.0)


def _capture_runtime_process(monkeypatch: pytest.MonkeyPatch):
    import app.services.agent.dsh_runtime as runtime_module

    original = runtime_module._RuntimeProcess
    instances = []

    def capture(*args, **kwargs):
        process = original(*args, **kwargs)
        instances.append(process)
        return process

    monkeypatch.setattr(runtime_module, "_RuntimeProcess", capture)
    return instances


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


def test_changed_profile_patch_fails_before_spawning(tmp_path: Path) -> None:
    patch = tmp_path / "convergence.yml"
    patch.write_text("- id: tool-fs\n  disabled: true\n", encoding="utf-8")
    runtime, homes = make_runtime(tmp_path, mode="ok", patches=(patch,))
    patch.write_text("", encoding="utf-8")
    recorder = Recorder()

    with pytest.raises(RuntimeStartError, match="profile patch changed"):
        runtime.start(
            RuntimeStartRequest(run_id="run-1", config=snapshot(), user_input="ping"), recorder
        )
    assert not (homes / "run-1").exists()
    assert recorder.events == []


def test_symlinked_profile_patch_after_assembly_fails_before_spawning(tmp_path: Path) -> None:
    patch = tmp_path / "convergence.yml"
    patch.write_text("- id: tool-fs\n  disabled: true\n", encoding="utf-8")
    replacement = tmp_path / "replacement.yml"
    replacement.write_text("- id: tool-fs\n  disabled: false\n", encoding="utf-8")
    runtime, homes = make_runtime(tmp_path, mode="ok", patches=(patch,))
    patch.unlink()
    patch.symlink_to(replacement)
    recorder = Recorder()

    with pytest.raises(RuntimeStartError, match="symlink|changed|patch"):
        runtime.start(
            RuntimeStartRequest(run_id="run-1", config=snapshot(), user_input="ping"), recorder
        )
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


def test_cancel_forces_term_then_kill_and_reaps_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    processes = _capture_runtime_process(monkeypatch)
    runtime, _homes = make_runtime(
        tmp_path,
        mode="hang",
        env={"STUB_DSH_MODE": "hang-ignore-term"},
        cancel_timeout_seconds=0.15,
    )
    services, store, _clock = make_services()
    conversation = services.conversations.create(title="DSH cancellation")
    record = services.runs.create_run(
        conversation_id=conversation.id,
        user_input="ping",
        runtime_kind=runtime.kind,
        config=snapshot(),
    )
    started = services.runs.start_run(record.id, adapter=runtime)
    assert started.state is RunState.RUNNING
    assert runtime._sessions[record.id].is_alive  # noqa: SLF001
    process = processes[0]
    signalled: list[int] = []
    original_signal = process._signal_group
    original_close_stdin = process._close_stdin

    def assert_cancelled_before_stdin_close() -> None:
        assert services.runs.get_run(record.id).state is RunState.CANCELLED
        original_close_stdin()

    def record_signal(signum: int) -> None:
        signalled.append(signum)
        original_signal(signum)

    monkeypatch.setattr(process, "_close_stdin", assert_cancelled_before_stdin_close)
    monkeypatch.setattr(process, "_signal_group", record_signal)
    before = time.monotonic()
    cancelled = services.runs.cancel(record.id, reason="user")
    elapsed = time.monotonic() - before

    assert signalled == [signal.SIGTERM, signal.SIGKILL]
    assert elapsed < 3.0
    assert cancelled.state is RunState.CANCELLED
    assert process.proc.poll() is not None
    assert services.runs.get_run(record.id).state is RunState.CANCELLED
    assert len([event for event in store.events_for(record.id) if event.type == EventType.TERMINAL]) == 1


def test_short_initialize_timeout_reaps_child(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    processes = _capture_runtime_process(monkeypatch)
    runtime, homes = make_runtime(
        tmp_path,
        env={"STUB_DSH_MODE": "hang-init"},
        initialize_timeout_seconds=0.3,
        cancel_timeout_seconds=0.2,
    )

    with pytest.raises(RuntimeStartError):
        start(runtime)

    assert len(processes) == 1
    assert processes[0].proc.poll() is not None
    assert not (homes / "run-1").exists()


def test_immediate_exit_with_code_one_has_no_zombie(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    processes = _capture_runtime_process(monkeypatch)
    runtime, _homes = make_runtime(tmp_path, env={"STUB_DSH_MODE": "exit-one"})

    with pytest.raises(RuntimeStartError):
        start(runtime)

    assert len(processes) == 1
    assert processes[0].proc.poll() is not None


def test_stdout_garbage_is_reported_and_process_is_reaped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    processes = _capture_runtime_process(monkeypatch)
    runtime, _homes = make_runtime(tmp_path, env={"STUB_DSH_MODE": "garbage"})
    recorder, handle = start(runtime)
    recorder.wait()
    runtime.close(handle, timeout_seconds=1.0)

    assert runtime.stdout_violations("run-1")
    assert processes[0].proc.poll() is not None


def test_initialize_error_and_garbage_output_reap_child(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    processes = _capture_runtime_process(monkeypatch)
    runtime, _homes = make_runtime(tmp_path, env={"STUB_DSH_MODE": "init-error"})

    with pytest.raises(RuntimeStartError, match="init failed"):
        start(runtime)

    assert len(processes) == 1
    assert processes[0].stdout_violations
    assert processes[0].proc.poll() is not None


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

    result = map_session_event(
        {
            "type": "tool/result",
            "data": {
                "turn": 1,
                "message": {
                    "role": "tool",
                    "toolCallId": "c1",
                    "content": [{"type": "text", "text": "{}"}],
                    "isError": True,
                },
            },
        }
    )
    assert result[0].type is EventType.TOOL_RESULT
    assert result[0].payload["callId"] == "c1"
    assert result[0].payload["result"] == "{}"
    assert result[0].payload["ok"] is False

    # Usage has exactly one source in a real session: the committed assistant
    # message. An ``llm/usage``-style event does not exist in the contract, so it
    # must not be invented into a measurement.
    assert map_session_event({"type": "llm/usage", "data": {"total_tokens": 5}}) == ()
    artifact = map_session_event({"type": "artifact/ready", "data": {"id": "a1"}})
    assert artifact[0].type is EventType.ARTIFACT_READY

    # Bookkeeping events never reach the UI event stream.
    assert map_session_event({"type": "turn/start", "data": {}}) == ()
    assert map_session_event({"type": "system/message", "data": {}}) == ()
    assert map_session_event({"type": "agent/inbox/spliced", "data": {}}) == ()
    assert map_session_event({"data": {}}) == ()


def test_tool_result_reads_the_live_dsh_message_shape() -> None:
    """The live answer is a tool-role message, not top-level callId/name/result.

    This is the shape a real dsh run sends (dsh-session's ``tool/result``
    projection): reading ``callId``/``name``/``result`` off ``data`` yields
    ``null`` for all three and a bogus ``ok = true``.
    """

    event = {
        "type": "tool/result",
        "seq": 11,
        "data": {
            "turn": 1,
            "step": 1,
            "message": {
                "id": "m-tool-1",
                "role": "tool",
                "source": {"kind": "tool", "callId": "call-1"},
                "toolCallId": "call-1",
                "content": [
                    {"type": "text", "text": '{"tool": "document.list", '},
                    {"type": "text", "text": '"total": 2}'},
                ],
                "isError": False,
            },
        },
    }

    (draft,) = map_session_event(event)
    assert draft.type is EventType.TOOL_RESULT
    assert draft.payload["callId"] == "call-1"
    # The name is never repeated in the answer; it comes from the matching call.
    assert draft.payload["tool"] is None
    assert draft.payload["result"] == '{"tool": "document.list", "total": 2}'
    assert draft.payload["ok"] is True

    (named,) = map_session_event(event, {"call-1": "mcp__zhifan__document_list"})
    assert named.payload["tool"] == "mcp__zhifan__document_list"

    failed = {
        "type": "tool/result",
        "data": {
            "message": {
                "role": "tool",
                "toolCallId": "call-1",
                "content": [{"type": "text", "text": "boom"}],
                "isError": True,
            }
        },
    }
    (failure,) = map_session_event(failed, {"call-1": "document_list"})
    assert failure.payload["ok"] is False
    assert failure.payload["result"] == "boom"

    # A rewritten result supersedes the earlier one instead of adding a new answer.
    assert map_session_event({**event, "surfaceOp": "replace"}) == ()


def test_assistant_message_reports_usage_in_the_live_shape() -> None:
    """A live session reports usage on ``assistant/message``, not as its own event.

    Contract shape (dsh-session SessionEventMap): ``data.usage: TokenUsage`` =
    ``{inputTokens, outputTokens, totalTokens?, cacheReadTokens?,
    cacheWriteTokens?, reasoningTokens?}``. The cached tokens are part of the
    prompt the provider processed, so they are added to ``prompt_tokens``; the
    price of a cached token is lower, which the estimate does not model.
    """

    event = {
        "type": "assistant/message",
        "data": {
            "turn": 1,
            "step": 1,
            "message": {"role": "assistant", "content": [{"type": "text", "text": "答"}]},
            "usage": {
                "inputTokens": 254,
                "outputTokens": 66,
                "totalTokens": 5952,
                "cacheReadTokens": 5632,
                "reasoningTokens": 0,
            },
            "stream": [
                {"type": "chunk", "chunk": {"type": "usage", "usage": {"inputTokens": 254}}}
            ],
        },
    }

    (draft,) = map_session_event(event)
    assert draft.type is EventType.USAGE
    assert draft.payload == {
        "prompt_tokens": 254 + 5632,
        "completion_tokens": 66,
        "total_tokens": 5952,
    }

    # The text of the same event is read by ``assistant_text``, not here.
    assert assistant_text(event) == "答"


def test_usage_totals_follow_the_contract_fields() -> None:
    # ``totalTokens`` is optional: without it the total is the sum of the parts.
    assert usage_totals({"inputTokens": 10, "outputTokens": 5}) == {
        "prompt_tokens": 10,
        "completion_tokens": 5,
        "total_tokens": 15,
    }
    # Both cache counters widen the prompt.
    assert usage_totals(
        {"inputTokens": 10, "cacheReadTokens": 100, "cacheWriteTokens": 7, "outputTokens": 1}
    ) == {"prompt_tokens": 117, "completion_tokens": 1, "total_tokens": 118}
    # A metric nobody measured stays absent instead of becoming a zero.
    assert usage_totals({"outputTokens": 3}) == {"completion_tokens": 3}
    assert usage_totals({}) == {}
    # Non-integers and negatives are not measurements.
    assert usage_totals({"inputTokens": -1, "outputTokens": "3"}) == {}


def test_an_interrupted_or_rewritten_message_does_not_report_usage() -> None:
    base = {
        "type": "assistant/message",
        "data": {
            "turn": 1,
            "step": 1,
            "message": {"role": "assistant", "content": []},
            "usage": {"inputTokens": 10, "outputTokens": 5, "totalTokens": 15},
        },
    }
    assert map_session_event(base)[0].type is EventType.USAGE

    interrupted = {
        "type": "assistant/message",
        "data": {**base["data"], "interrupted": True},
    }
    # The step never settled: its numbers are not a complete measurement of it.
    assert map_session_event(interrupted) == ()

    # A rewrite supersedes the earlier message and carries the numbers that count.
    assert map_session_event({**base, "surfaceOp": "replace"}) == ()
    assert map_session_event({**base, "surfaceOp": "append"})[0].type is EventType.USAGE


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
    # ``keep_home`` only for this assertion: production removes the home when the
    # run settles (covered by tests/test_agent_runtime_assembly.py).
    runtime, homes = make_runtime(tmp_path, mode="ok", keep_home=True)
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
        # #173: the key was accepted and this model is not available to it. The
        # model id has to appear in the provider's own message for this to be
        # decided; without it a 403 stays an auth failure (case above).
        (
            {
                "http_status": 403,
                "message": "model mimo-v2.5-pro is not enabled for this key",
                "model_id": "mimo-v2.5-pro",
            },
            ProviderErrorKind.MODEL_NOT_ENTITLED,
            "MODEL_NOT_ENTITLED",
            403,
        ),
        (
            {
                "http_status": 404,
                "message": "The model `MIMO-V2.5-PRO` does not exist",
                "model_id": "mimo-v2.5-pro",
            },
            ProviderErrorKind.MODEL_NOT_ENTITLED,
            "MODEL_NOT_ENTITLED",
            404,
        ),
        # A model id the message does not name is not evidence of anything.
        (
            {
                "http_status": 403,
                "message": "forbidden",
                "model_id": "mimo-v2.5-pro",
            },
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
        (
            {"http_status": 403, "message": "insufficient quota for account"},
            ProviderErrorKind.PROVIDER_UNAVAILABLE,
            "PROVIDER_UNAVAILABLE",
            403,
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


def test_failed_dsh_run_includes_provider_model_and_sanitized_endpoint(
    tmp_path: Path,
) -> None:
    runtime, _homes = make_runtime(tmp_path, mode="auth401")
    recorder = Recorder()
    handle = runtime.start(
        RuntimeStartRequest(
            run_id="run-ctx",
            config=snapshot(
                base_url="https://user:topsecret@api.example.com:8443/v1?api_key=leak#frag"
            ),
            user_input="ping",
        ),
        recorder,
    )

    outcome = recorder.wait()

    assert outcome.finish_reason is FinishReason.ERROR
    msg = outcome.error_message or ""
    assert "provider=deepseek-official/profile-1" in msg
    assert "model=deepseek-v4-flash" in msg
    assert "endpoint=api.example.com:8443/v1" in msg
    assert "topsecret" not in msg
    assert "api_key=leak" not in msg
    assert "frag" not in msg
    runtime.close(handle, timeout_seconds=2.0)
