"""The one owner of the child environment, and the call sites that must use it.

These tests never start a process: they pin the *list* (which parent variables a
DSH child inherits) and pin the two production call sites to that list. The
failure this prevents is a child that cannot start at all - exit status 127 from
a missing ``PATH`` or ``LD_LIBRARY_PATH`` - which reads like a missing binary.
"""

from __future__ import annotations

import io
import threading
from pathlib import Path

import pytest

from app.services.agent import dsh_transport, runtime_assembly
from app.services.agent.child_env import (
    INHERITED_VARIABLES,
    child_environment,
    inherited_names,
)

#: Variables a POSIX child must never inherit, and a Windows child must.
WINDOWS_ONLY = ("SystemRoot", "SYSTEMROOT", "TEMP", "TMP")
#: Variables a Windows child must never inherit, and a POSIX child must.
POSIX_ONLY = ("LD_LIBRARY_PATH", "HOME")


@pytest.fixture
def clean_child_vars(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    """Drop every variable the owner knows about, so each test states its own."""

    for names in INHERITED_VARIABLES.values():
        for name in names:
            monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_posix_child_keeps_search_path_loader_path_and_home(
    clean_child_vars: pytest.MonkeyPatch,
) -> None:
    clean_child_vars.setenv("PATH", "/usr/local/bin:/usr/bin:/bin")
    clean_child_vars.setenv("LD_LIBRARY_PATH", "/opt/python/lib")
    clean_child_vars.setenv("HOME", "/home/learner")

    environment = child_environment()

    assert environment["PATH"] == "/usr/local/bin:/usr/bin:/bin"
    # The interpreter the launcher resolves may live on a build whose shared
    # library is found only through this variable; dropping it is exit 127.
    assert environment["LD_LIBRARY_PATH"] == "/opt/python/lib"
    assert environment["HOME"] == "/home/learner"
    assert set(environment) == set(inherited_names())
    for name in WINDOWS_ONLY:
        assert name not in environment


def test_posix_child_omits_variables_that_are_absent_or_empty(
    clean_child_vars: pytest.MonkeyPatch,
) -> None:
    clean_child_vars.setenv("LD_LIBRARY_PATH", "")  # set, but empty: absent

    environment = child_environment({"DSH_HOME": "/run/home"})

    assert environment == {"DSH_HOME": "/run/home"}
    # An empty value would *disable* the search path instead of leaving it alone.
    assert all(value != "" for value in environment.values())


def test_windows_child_keeps_system_root_and_temp_but_not_posix_only_variables(
    clean_child_vars: pytest.MonkeyPatch,
) -> None:
    for name, value in (
        ("PATH", r"C:\Windows\System32"),
        ("SystemRoot", r"C:\Windows"),
        ("SYSTEMROOT", r"C:\Windows"),
        ("TEMP", r"C:\Temp"),
        ("TMP", r"C:\Temp"),
        ("LD_LIBRARY_PATH", "/opt/python/lib"),
        ("HOME", "/home/learner"),
    ):
        clean_child_vars.setenv(name, value)

    environment = child_environment(platform="nt")

    assert environment["SystemRoot"] == r"C:\Windows"
    assert environment["SYSTEMROOT"] == r"C:\Windows", "either spelling may survive"
    assert environment["TEMP"] == r"C:\Temp"
    assert environment["TMP"] == r"C:\Temp"
    assert environment["PATH"] == r"C:\Windows\System32"
    for name in POSIX_ONLY:
        assert name not in environment


def test_windows_child_omits_a_missing_system_root(
    clean_child_vars: pytest.MonkeyPatch,
) -> None:
    clean_child_vars.setenv("PATH", r"C:\Windows\System32")

    environment = child_environment(platform="nt")

    assert environment == {"PATH": r"C:\Windows\System32"}


def test_nothing_outside_the_list_is_inherited(
    clean_child_vars: pytest.MonkeyPatch,
) -> None:
    clean_child_vars.setenv("PATH", "/usr/bin")
    clean_child_vars.setenv("DEEPSEEK_API_KEY", "parent-process-key")
    clean_child_vars.setenv("DSH_TELEMETRY_DISABLED", "0")

    environment = child_environment()

    assert environment == {"PATH": "/usr/bin"}
    assert "DEEPSEEK_API_KEY" not in environment


def test_run_owned_values_win_over_inherited_ones(
    clean_child_vars: pytest.MonkeyPatch,
) -> None:
    clean_child_vars.setenv("DSH_TELEMETRY_DISABLED", "0")

    environment = child_environment({"DSH_HOME": "/run/home", "DSH_TELEMETRY_DISABLED": "1"})

    assert environment == {"DSH_HOME": "/run/home", "DSH_TELEMETRY_DISABLED": "1"}


def test_probe_child_gets_the_inherited_environment(
    clean_child_vars: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    clean_child_vars.setenv("PATH", "/usr/bin")
    clean_child_vars.setenv("LD_LIBRARY_PATH", "/opt/python/lib")
    captured: dict[str, object] = {}

    class _Result:
        returncode = 0
        stdout = "0.2.1-rc.5\n"

    def fake_run(args, **kwargs):
        captured["env"] = dict(kwargs["env"])
        return _Result()

    clean_child_vars.setattr(runtime_assembly.subprocess, "run", fake_run)

    runtime_assembly._run_dsh_probe(("/opt/dsh/bin/dsh",), ("--version",), tmp_path)

    environment = captured["env"]
    assert environment["PATH"] == "/usr/bin"
    assert environment["LD_LIBRARY_PATH"] == "/opt/python/lib"
    assert environment["DSH_HOME"] == str(tmp_path)
    assert "DEEPSEEK_API_KEY" not in environment


class _QuietStdout:
    """No protocol lines, and no EOF before the constructor finishes starting its
    readers: an instantly-EOF stream would race the second reader thread's
    ``start()``, which is a property of the transport, not of the env contract
    under test."""

    def __init__(self) -> None:
        self.released = threading.Event()

    def __iter__(self):
        self.released.wait(timeout=5.0)
        return iter(())


def test_spawned_runtime_child_gets_the_inherited_environment(
    clean_child_vars: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    clean_child_vars.setenv("PATH", "/usr/bin")
    clean_child_vars.setenv("LD_LIBRARY_PATH", "/opt/python/lib")
    captured: dict[str, object] = {}

    class _FakeProcess:
        pid = 4242
        stdin = io.StringIO()
        stdout = _QuietStdout()
        stderr = io.StringIO()

        def poll(self) -> int:
            return 0

    fake = _FakeProcess()

    def fake_popen(args, **kwargs):
        captured["env"] = dict(kwargs["env"])
        return fake

    clean_child_vars.setattr(dsh_transport.subprocess, "Popen", fake_popen)

    try:
        process = dsh_transport.RuntimeProcess(
            ("/opt/dsh/bin/dsh",), env={"DSH_HOME": str(tmp_path)}, cwd=None
        )
    finally:
        fake.stdout.released.set()

    environment = captured["env"]
    assert environment["PATH"] == "/usr/bin"
    assert environment["LD_LIBRARY_PATH"] == "/opt/python/lib"
    assert environment["DSH_HOME"] == str(tmp_path), "the run-owned half still travels"
    assert process.pid == 4242
