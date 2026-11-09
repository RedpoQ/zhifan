"""A run that outlives its time budget ends as interrupted, and the child dies.

The run state machine already records ``interrupted``, and cancellation is
covered in ``test_agent_dsh_runtime``. What is pinned here is the adapter's own
budget, ``DshRuntimeConfig.run_timeout_seconds``, because nothing else asserts
it: without the deadline branch the pump would wait for an idle the runtime may
never send, and the run would only be stopped by whatever is outside it.

Three consequences, all observed from the parent process:

* the pump reports ``RUN_INTERRUPTED`` once the budget elapses — not the 10s the
  recorder waits for, not the 20s default budget;
* the same branch terminates the runtime process, so the child pid is gone;
* nothing is left behind: no live session and no ``dsh-*`` thread.

Kept in its own file so the launch helper stays the single definition in
``test_agent_dsh_runtime``. The child is ``tests/fixtures/fake_dsh_runtime.py``
in ``FAKE_DSH_MODE=hang``: this proves the adapter's budget against the real
spawn/handshake/terminate code, and it proves nothing about a real model or the
real SDK.
"""

from __future__ import annotations

import ctypes
import os
import threading
import time
from pathlib import Path
from typing import Callable

import pytest

from app.services.agent.dsh_runtime import DshRuntime, DshRuntimeConfig
from app.services.agent.runtime_adapter import FinishReason, RuntimeStartRequest
from tests.test_agent_dsh_runtime import (
    Recorder,
    _install_interpreter_launch,
    snapshot,
)

# Small enough to keep the test fast, long enough that the handshake (initialize
# + prompt against a local process) finishes first, so the deadline branch is
# what ends the run rather than a slow start.
BUDGET_SECONDS = 0.5
RUN_ID = "run-budget"


@pytest.fixture(autouse=True)
def _launch_via_interpreter(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_interpreter_launch(monkeypatch)


def _environment(mode: str) -> dict[str, str]:
    environment = {"FAKE_DSH_MODE": mode}
    if os.name == "nt":
        # The fake runtime is a CPython process, so it needs the few Windows
        # variables the interpreter's loader reads. The adapter's env stays a
        # whitelist - nothing here comes from inheriting os.environ.
        for name in ("SYSTEMROOT", "SystemRoot", "TEMP", "TMP"):
            value = os.environ.get(name)
            if value:
                environment[name] = value
    return environment


def _process_exited(pid: int) -> bool:
    """Whether the OS no longer has a live process with this pid.

    Signals are not portable, so both branches ask the OS directly: a zombie is
    already reaped by ``_RuntimeProcess.terminate`` (it waits on the child), and
    a pid that no longer resolves is the observable proof that termination
    happened. Nothing here inspects adapter internals.
    """

    if os.name == "nt":  # pragma: no cover - exercised by the Windows gate run
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        synchronize = 0x00100000
        handle = kernel32.OpenProcess(synchronize, False, pid)
        if not handle:
            return True
        try:
            return kernel32.WaitForSingleObject(handle, 0) == 0
        finally:
            kernel32.CloseHandle(handle)

    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:  # pragma: no cover - pid taken by another user
        return False
    return False


def _await(condition: Callable[[], bool], *, timeout: float = 5.0) -> bool:
    """Poll ``condition`` so the assertion does not race the pump thread."""

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return condition()


def _dsh_threads() -> set[str]:
    return {thread.name for thread in threading.enumerate() if thread.name.startswith("dsh-")}


def test_a_run_over_its_budget_is_interrupted_and_the_child_is_terminated(
    tmp_path: Path,
) -> None:
    runtime = DshRuntime(
        DshRuntimeConfig(
            home_root=(tmp_path / "homes").resolve(),
            env=_environment("hang"),
            initialize_timeout_seconds=5.0,
            request_timeout_seconds=2.0,
            shutdown_timeout_seconds=0.5,
            cancel_timeout_seconds=1.0,
            run_timeout_seconds=BUDGET_SECONDS,
        )
    )
    recorder = Recorder()
    started = time.monotonic()
    handle = runtime.start(
        RuntimeStartRequest(run_id=RUN_ID, config=snapshot(), user_input="ping"),
        recorder,
    )
    pid = int(handle.native_id)
    assert not _process_exited(pid), "the fixture runtime never started"

    outcome = recorder.wait(timeout=10.0)
    elapsed = time.monotonic() - started

    # (a) the budget ends the run, once, as interrupted.
    assert outcome.finish_reason is FinishReason.INTERRUPTED
    assert outcome.error_code == "RUN_INTERRUPTED"
    assert len(recorder.outcomes) == 1
    # A run that ignored the 0.5s budget would instead be ended by the 10s
    # recorder wait above or by the 20s default budget.
    assert elapsed < 2.0, f"the run budget was not honoured ({elapsed:.1f}s)"

    # (b) the deadline branch also stops the child. It runs after the outcome is
    # reported, so poll instead of asserting on the same instant.
    assert _await(lambda: _process_exited(pid)), (
        f"runtime process {pid} survived the interrupted run"
    )

    # (c) closing leaves neither a session nor a worker/reader thread behind.
    runtime.close(handle, timeout_seconds=2.0)

    assert not runtime.is_alive(handle)
    assert _await(lambda: f"dsh-run-{RUN_ID}" not in {t.name for t in threading.enumerate()}), (
        "the pump thread outlived close()"
    )
    assert _await(lambda: _dsh_threads() == set()), (
        f"threads leaked after close(): {sorted(_dsh_threads())}"
    )
    assert _process_exited(pid), f"runtime process {pid} survived close()"
