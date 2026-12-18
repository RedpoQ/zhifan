"""Behavior tests for scripts/verify.sh using a fake execution boundary.

The fake Python wrapper records the exact pytest argv. This proves duplicate
architecture-gate removal at the public script boundary without running the
product suite.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
VERIFY = REPO_ROOT / "scripts" / "verify.sh"
EVIDENCE_TOOL = REPO_ROOT / "scripts" / "verification-evidence.py"
ARCH_GATE_PATTERNS = ("test_architecture_gate_*.py", "test_model_budget_gate.py")


def _repo_gate_names() -> list[str]:
    """Gate modules the repository has, in the order the script collects them.

    The path convention itself lives in `scripts/verify.sh` and is checked by
    `tests/test_architecture_gate_collection.py`. Mirroring it here keeps this
    fixture honest from the other side: a script that stops collecting an
    existing gate also fails these tests.
    """
    tests = REPO_ROOT / "backend" / "tests"
    names = {path.name for pattern in ARCH_GATE_PATTERNS for path in tests.glob(pattern)}
    return [f"tests/{name}" for name in sorted(names)]


ARCH_GATES = _repo_gate_names()
DSH_LOADER_SMOKE = "tests/test_agent_dsh_loader.py"
def _ruff_check(root: Path) -> list[str]:
    return [str(root / "scripts" / "check_ruff_baseline.py")]


def _mypy_check() -> list[str]:
    return [
        "-m",
        "mypy",
        "--follow-imports=silent",
        "--show-error-codes",
        "app/storage/database.py",
        "app/storage/write_scope.py",
        "app/storage/repositories.py",
        "app/services/answer_service.py",
        "app/services/document_ingestion.py",
        "app/services/note_service.py",
        "app/services/review_session_service.py",
        "app/services/study_thread_service.py",
        "app/services/review_session_errors.py",
        "app/services/agent/run_errors.py",
    ]


def _backend_lint(root: Path) -> list[str]:
    return [*_ruff_check(root), *_mypy_check()]


def _fake_root(tmp_path: Path, *, backend_exit: int = 0) -> Path:
    root = tmp_path / "repo"
    scripts = root / "scripts"
    scripts.mkdir(parents=True)
    shutil.copy2(VERIFY, scripts / "verify.sh")

    for name in [*ARCH_GATES, DSH_LOADER_SMOKE, "tests/test_health.py"]:
        path = root / "backend" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("def test_placeholder():\n    pass\n", encoding="utf-8")

    wrapper = scripts / "backend-python.sh"
    wrapper.write_text(
        "#!/usr/bin/env bash\n"
        "printf '%s\\n' \"$@\" >> \"$VERIFY_CALL_LOG\"\n"
        "if [[ ${1##*/} == check_ruff_baseline.py ]]; then exit \"$VERIFY_LINT_EXIT\"; fi\n"
        "if [[ ${1:-} == -m && ${2:-} == mypy ]]; then exit 0; fi\n"
        # A stage that takes a while is what makes a slot reservation
        # observable: with sleep 0 the whole run ends before a test can look.
        "sleep \"${VERIFY_SLEEP:-0}\"\n"
        "exit \"${VERIFY_BACKEND_EXIT:-0}\"\n",
        encoding="utf-8",
    )
    wrapper.chmod(0o755)
    (scripts / "check_ruff_baseline.py").write_text("# fake lint checker\n", encoding="utf-8")
    (scripts / "check_new_python_comments.py").write_text("print('Python comment policy: PASS — fixture')\n", encoding="utf-8")
    (root / ".logs").mkdir()
    (root / ".logs" / "backend-exit").write_text(str(backend_exit), encoding="utf-8")
    return root


def _env(
    root: Path,
    *,
    backend_exit: int = 0,
    lint_exit: int = 0,
    backend_jobs: str | None = None,
    extra_env: dict[str, str] | None = None,
) -> dict[str, str]:
    env = os.environ.copy()
    for key in tuple(env):
        # ``ZF_HEAVY_SLOT_HELD`` is *not* stripped here. These tests run inside
        # verify.sh on CI and locally, and the local pool has exactly one slot: a
        # nested run that forgets the pool its parent holds waits out SLOT_WAIT
        # (2400s) behind its own parent -- the #565 deadlock. Inheritance is the
        # whole point of the mechanism, so the default is to keep it, and a case
        # that wants to prove "this run had to acquire the slot itself" clears
        # the variable in its own ``extra_env``.
        if key in {"CI", "PYTHONPATH", "PYTEST_ADDOPTS", "NODE_OPTIONS"} or key.startswith(("ZHIFAN_", "VITE_", "TAURI_")):
            env.pop(key)
    env["VERIFY_CALL_LOG"] = str(root / ".logs" / "calls.txt")
    env["VERIFY_BACKEND_EXIT"] = str(backend_exit)
    env["VERIFY_LINT_EXIT"] = str(lint_exit)
    # Hermetic: the caller's BACKEND_JOBS must not decide these assertions.
    env.pop("BACKEND_JOBS", None)
    if backend_jobs is not None:
        env["BACKEND_JOBS"] = backend_jobs
    if extra_env:
        env.update(extra_env)
    return env


def _run(
    root: Path,
    *args: str,
    backend_exit: int = 0,
    lint_exit: int = 0,
    backend_jobs: str | None = None,
    extra_env: dict[str, str] | None = None,
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    log = root / ".logs" / "calls.txt"
    env = _env(
        root,
        backend_exit=backend_exit,
        lint_exit=lint_exit,
        backend_jobs=backend_jobs,
        extra_env=extra_env,
    )
    result = subprocess.run(
        ["bash", str(root / "scripts" / "verify.sh"), *args],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
    )
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return result, calls


def _spawn(root: Path, *args: str, extra_env: dict[str, str]) -> subprocess.Popen[str]:
    """Start a run that keeps its slot while the test looks at it."""
    env = _env(root, extra_env=extra_env)
    return subprocess.Popen(
        ["bash", str(root / "scripts" / "verify.sh"), *args],
        cwd=root,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        text=True,
    )


def _wait_until(predicate: Callable[[], bool], *, timeout_s: float = 30.0, interval_s: float = 0.1) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval_s)
    return False


def _stop(process: subprocess.Popen[str]) -> None:
    if process.poll() is not None:
        return
    process.kill()
    process.wait(timeout=10)


def _private_slot_env(slot_dir: Path, **extra: str) -> dict[str, str]:
    """A slot directory this test owns.

    ``ZF_HEAVY_SLOT_HELD`` is cleared on purpose: inside verify.sh the parent
    exports the pool it already holds, and a run that inherited it would reuse
    the parent's slot instead of ever touching this directory.
    """
    env = {
        "ZF_HEAVY_SLOT_DIR": str(slot_dir),
        "ZF_HEAVY_VERIFY_SLOTS": "1",
        "ZF_HEAVY_RUST_SLOTS": "1",
        "ZF_HEAVY_SLOT_HELD": "",
    }
    env.update(extra)
    return env


def test_explicit_gate_target_is_not_executed_twice(tmp_path: Path) -> None:
    root = _fake_root(tmp_path)

    result, calls = _run(
        root,
        "backend",
        "--test",
        "tests/test_architecture_gate_imports.py",
        "--test",
        DSH_LOADER_SMOKE,
        "--test",
        "tests/test_health.py",
    )

    assert result.returncode == 0, result.stderr
    assert calls == [
        *_backend_lint(root),
        "-m",
        "pytest",
        *ARCH_GATES,
        DSH_LOADER_SMOKE,
        "tests/test_health.py",
    ]
    assert calls.count("tests/test_architecture_gate_imports.py") == 1
    assert "PASS: mode=backend" in result.stdout
    # A run that took the slot without waiting must say nothing about queueing:
    # moving the queued line out of the "could not take it" branch would print
    # the timeout warning on every healthy run and train readers to ignore it.
    assert "queued:" not in result.stdout


def test_backend_dry_run_reports_selection_without_executing(tmp_path: Path) -> None:
    root = _fake_root(tmp_path)

    result, calls = _run(root, "backend", "--test", "tests/test_health.py", "--dry-run")

    assert result.returncode == 0, result.stderr
    assert calls == []
    assert "backend_scope=targeted" in result.stdout
    assert "backend_tests=tests/test_health.py" in result.stdout
    assert "backend_architecture_gates=once" in result.stdout


def test_first_failure_exit_code_is_preserved_and_pass_is_not_printed(tmp_path: Path) -> None:
    root = _fake_root(tmp_path)

    result, calls = _run(root, "backend", "--test", "tests/test_health.py", backend_exit=7)

    assert result.returncode == 7
    assert calls[:len(_backend_lint(root)) + 3] == [*_backend_lint(root), "-m", "pytest", ARCH_GATES[0]]
    assert "FAIL: backend targeted + architecture gates (exit 7)" in result.stderr
    assert "PASS: mode=backend" not in result.stdout


def test_lint_failure_stops_before_pytest(tmp_path: Path) -> None:
    root = _fake_root(tmp_path)

    result, calls = _run(root, "backend", "--test", "tests/test_health.py", lint_exit=1)

    assert result.returncode == 1
    assert calls == _ruff_check(root)
    assert "PASS: mode=backend" not in result.stdout


def test_missing_target_is_usage_error_not_green_run(tmp_path: Path) -> None:
    root = _fake_root(tmp_path)

    result, calls = _run(root, "backend")

    assert result.returncode == 2
    assert calls == []
    assert "needs at least one --test" in result.stderr


def test_backend_python_wrapper_imports_active_worktree(tmp_path: Path) -> None:
    result = subprocess.run(
        [
            "bash",
            str(REPO_ROOT / "scripts" / "backend-python.sh"),
            "-c",
            "import app; print(app.__file__)",
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    imported = Path(result.stdout.strip().splitlines()[-1]).resolve()
    assert imported.is_relative_to((REPO_ROOT / "backend").resolve())


def test_backend_full_defaults_to_eight_loadfile_workers(tmp_path: Path) -> None:
    """A 16-core dev box runs the full suite faster with 8; CI pins 4 itself."""

    root = _fake_root(tmp_path)

    result, calls = _run(root, "backend", "--full")

    assert result.returncode == 0, result.stderr
    assert calls == [*_backend_lint(root), "-m", "pytest", "--durations=25", "-n", "8", "--dist", "loadfile"]


def test_backend_jobs_sets_the_worker_count(tmp_path: Path) -> None:
    root = _fake_root(tmp_path)

    result, calls = _run(root, "backend", "--full", backend_jobs="8")

    assert result.returncode == 0, result.stderr
    assert calls == [*_backend_lint(root), "-m", "pytest", "--durations=25", "-n", "8", "--dist", "loadfile"]


def test_backend_jobs_one_restores_the_serial_command(tmp_path: Path) -> None:
    root = _fake_root(tmp_path)

    result, calls = _run(root, "backend", "--full", backend_jobs="1")

    assert result.returncode == 0, result.stderr
    assert calls == [*_backend_lint(root), "-m", "pytest", "--durations=25"]


def test_a_non_numeric_backend_jobs_is_a_usage_error(tmp_path: Path) -> None:
    root = _fake_root(tmp_path)

    result, calls = _run(root, "backend", "--full", backend_jobs="auto")

    assert result.returncode == 2
    assert calls == []
    assert "BACKEND_JOBS must be a positive integer" in result.stderr


def _tracked_root(tmp_path: Path) -> Path:
    root = _fake_root(tmp_path)
    shutil.copy2(EVIDENCE_TOOL, root / "scripts" / EVIDENCE_TOOL.name)
    (root / ".gitignore").write_text(".logs/\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", root], check=True)
    subprocess.run(["git", "-C", root, "add", "."], check=True)
    subprocess.run(
        ["git", "-C", root, "-c", "user.name=Test", "-c", "user.email=test@example.test",
         "-c", "commit.gpgsign=false", "commit", "-qm", "fixture"],
        check=True,
    )
    return root


def test_local_reuse_skips_only_the_same_clean_full_stage(tmp_path: Path) -> None:
    root = _tracked_root(tmp_path)
    first, calls = _run(root, "backend", "--full")
    assert first.returncode == 0
    exact, repeated = _run(root, "--reuse-local", "backend", "--full")
    assert exact.returncode == 0
    assert repeated == calls
    assert "reused PASS:" in exact.stdout

    different_workers, changed_calls = _run(root, "--reuse-local", "backend", "--full", backend_jobs="1")
    assert different_workers.returncode == 0
    assert changed_calls == [*calls, *_backend_lint(root), "-m", "pytest", "--durations=25"]
    assert "reused PASS:" not in different_workers.stdout

    dirty_path = root / "backend" / "tests" / "test_health.py"
    dirty_path.write_text("def test_changed():\n    assert True\n", encoding="utf-8")
    dirty, new_calls = _run(root, "--reuse-local", "backend", "--full")
    assert dirty.returncode == 0
    assert new_calls == [*changed_calls, *calls]
    assert "reused PASS:" not in dirty.stdout


def test_local_reuse_requires_real_stage_receipts_and_honors_a_newer_failure(tmp_path: Path) -> None:
    root = _tracked_root(tmp_path)
    log_dir = root / ".logs" / "verify"
    log_dir.mkdir()
    (log_dir / "legacy.log").write_text("== backend full suite\n   -> exit 0\n", encoding="utf-8")
    first, calls = _run(root, "--reuse-local", "backend", "--full")
    assert first.returncode == 0
    assert calls
    assert "reused PASS:" not in first.stdout

    failed, fail_calls = _run(root, "backend", "--full", backend_exit=7)
    assert failed.returncode == 7
    assert fail_calls == calls * 2
    retried, retry_calls = _run(root, "--reuse-local", "backend", "--full")
    assert retried.returncode == 0
    assert retry_calls == calls * 3
    assert "reused PASS:" not in retried.stdout


def test_integrate_flag_belongs_to_changed_mode_only(tmp_path: Path) -> None:
    """The trunk integration plan is a selection mode, not a global switch."""
    root = _fake_root(tmp_path)

    result, calls = _run(root, "backend", "--test", "tests/test_health.py", "--integrate")

    assert result.returncode == 2
    assert "--integrate" in result.stderr
    assert calls == []


def test_a_nested_run_reuses_the_slot_its_parent_already_holds(tmp_path: Path) -> None:
    """verify.sh calling verify.sh must not queue behind its own parent.

    #558 分池后，父 run 持有唯一槽位，内部测试再调 verify.sh 时会等同一个槽位，
    #565 因此死锁。修复是父 run 把已持有的池写进 ZF_HEAVY_SLOT_HELD，嵌套 run 直接
    复用。这里真的把本地池的唯一锁拿住，然后跑一次嵌套 run：

    * 带继承变量时必须放行（复用父槽位）；
    * 不带时必须等满 SLOT_WAIT 并失败，这一半证明锁是真的被拿住的，
      否则前半就变成了空断言。
    """
    root = _fake_root(tmp_path)
    slot_dir = tmp_path / "slots"
    slot_dir.mkdir()
    # The local pool is one verify slot: try_pool opens ``<pool>-<i>.lock`` for
    # i in [0, count), so the only local slot file is ``verify-0.lock``.
    slot_file = slot_dir / "verify-0.lock"
    holder = subprocess.Popen(
        ["flock", "-x", str(slot_file), "sleep", "120"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        # Give flock a moment to take the lock; a false pass here would make the
        # negative case below meaningless, so it asserts too.
        for _ in range(50):
            probe = subprocess.run(
                ["flock", "-n", str(slot_file), "true"],
                capture_output=True,
                check=False,
            )
            if probe.returncode != 0:
                break
            time.sleep(0.1)
        else:
            pytest.fail("could not take the verify slot lock for the fixture")

        inherited, _ = _run(
            root,
            "backend",
            "--test",
            "tests/test_health.py",
            extra_env={
                "ZF_HEAVY_SLOT_DIR": str(slot_dir),
                # Pin the pool to one slot. CI runs two (ZF_HEAVY_VERIFY_SLOTS=2),
                # and holding verify-0 there would leave verify-1 free, so the
                # negative case below would start the run instead of waiting.
                "ZF_HEAVY_VERIFY_SLOTS": "1",
                "ZF_HEAVY_SLOT_HELD": "verify",
                "ZF_HEAVY_SLOT_WAIT": "5",
            },
        )
        assert inherited.returncode == 0, inherited.stderr
        log = (root / ".logs" / "verify").glob("*")
        output = "\n".join(p.read_text(encoding="utf-8") for p in log)
        assert "reused from the enclosing run" in output, output[-2000:]

        blocked, _ = _run(
            root,
            "backend",
            "--test",
            "tests/test_health.py",
            extra_env={
                "ZF_HEAVY_SLOT_DIR": str(slot_dir),
                "ZF_HEAVY_VERIFY_SLOTS": "1",
                # Cleared explicitly: when this suite runs inside verify.sh the
                # parent exports its own pool, and inheriting it here would reuse
                # the slot instead of waiting on it.
                "ZF_HEAVY_SLOT_HELD": "",
                "ZF_HEAVY_SLOT_WAIT": "5",
            },
        )
        assert blocked.returncode != 0, "a run without the inherited pool should have waited"
        assert "waited 5s for a verify slot" in blocked.stderr + blocked.stdout
    finally:
        holder.terminate()
        holder.wait(timeout=10)


def test_a_slot_reservation_records_its_owner_and_removes_it_on_exit(tmp_path: Path) -> None:
    """A held slot says who holds it, and a finished run leaves no record behind.

    #596: while a run owned the slot, only a zero-byte lock file existed, so a
    second run that had queued for 40 minutes could not name the process it was
    waiting for. The record is written when the pool is taken and deleted when
    the run exits, so a leftover record means the process really is gone.
    """
    root = _fake_root(tmp_path)
    slot_dir = tmp_path / "slots"
    slot_dir.mkdir()
    record = slot_dir / "verify-0.owner"
    holder = _spawn(
        root,
        "backend",
        "--test",
        "tests/test_health.py",
        extra_env=_private_slot_env(slot_dir, VERIFY_SLEEP="4"),
    )
    try:
        assert _wait_until(record.exists), "the run never recorded an owner for the slot it took"
        fields = record.read_text(encoding="utf-8").splitlines()
        assert f"pid={holder.pid}" in fields
        assert "pool=verify" in fields
        assert "mode=backend" in fields
        assert "kind=heavy verification" in fields
        assert f"root={root}" in fields
    finally:
        holder.wait(timeout=60)

    assert holder.returncode == 0
    assert not record.exists(), "the owner record outlived the run that wrote it"


def test_slot_status_reports_the_live_holder_of_a_held_slot(tmp_path: Path) -> None:
    """The status command answers "who is holding the heavy slot right now"."""
    root = _fake_root(tmp_path)
    slot_dir = tmp_path / "slots"
    slot_dir.mkdir()
    holder = _spawn(
        root,
        "backend",
        "--test",
        "tests/test_health.py",
        extra_env=_private_slot_env(slot_dir, VERIFY_SLEEP="30"),
    )
    try:
        assert _wait_until((slot_dir / "verify-0.owner").exists)
        status = subprocess.run(
            ["bash", str(root / "scripts" / "verify.sh"), "--slot-status"],
            cwd=root,
            env=_env(root, extra_env=_private_slot_env(slot_dir)),
            capture_output=True,
            text=True,
        )
        assert status.returncode == 0, status.stderr
        assert "verify 1/1 HELD" in status.stdout
        assert f"pid={holder.pid}" in status.stdout
        assert "mode=backend" in status.stdout
        assert "desktop" in status.stdout
        assert "free (never used)" in status.stdout
        assert "order=verify desktop" in status.stdout
    finally:
        _stop(holder)


def test_a_queued_run_names_the_holder_and_its_own_wait(tmp_path: Path) -> None:
    """A queued run reports progress instead of looking like a hung test.

    The runs killed by an external timeout in the #596 diagnosis were waiting on
    a slot, not testing, and nothing in their output said so.
    """
    root = _fake_root(tmp_path)
    slot_dir = tmp_path / "slots"
    slot_dir.mkdir()
    holder = _spawn(
        root,
        "backend",
        "--test",
        "tests/test_health.py",
        extra_env=_private_slot_env(slot_dir, VERIFY_SLEEP="30"),
    )
    try:
        assert _wait_until((slot_dir / "verify-0.owner").exists)
        queued, _ = _run(
            root,
            "backend",
            "--test",
            "tests/test_health.py",
            extra_env=_private_slot_env(
                slot_dir,
                ZF_HEAVY_SLOT_PROGRESS="1",
                ZF_HEAVY_SLOT_WAIT="5",
            ),
        )
        output = queued.stdout + queued.stderr
        assert queued.returncode != 0
        # The trap being prevented: an outer `timeout` around a run that is only
        # queueing. The run must say that before it waits, not after it dies.
        assert "queued: no free verify slot" in output
        assert "An outer `timeout` shorter than that budget kills a run that is waiting, not failing" in output
        assert "waiting" in output and "verify slot" in output
        # "before it waits" is the whole point: the queued line has to come out
        # ahead of the periodic progress lines, not after the wait is over.
        assert output.index("queued:") < output.index("-> waiting ")
        assert f"pid={holder.pid}" in output
        assert "waited 5s for a verify slot" in output
    finally:
        _stop(holder)


def test_slot_status_marks_a_record_whose_process_is_gone(tmp_path: Path) -> None:
    """A stale record is reported, and never turns a free slot into a held one."""
    root = _fake_root(tmp_path)
    slot_dir = tmp_path / "slots"
    slot_dir.mkdir()
    reaped = subprocess.Popen(["true"])
    reaped.wait(timeout=10)
    (slot_dir / "verify-0.owner").write_text(
        f"pid={reaped.pid}\npool=verify\nindex=0\nstarted=1\n", encoding="utf-8"
    )

    status = subprocess.run(
        ["bash", str(root / "scripts" / "verify.sh"), "--slot-status"],
        cwd=root,
        env=_env(root, extra_env=_private_slot_env(slot_dir)),
        capture_output=True,
        text=True,
    )

    assert status.returncode == 0, status.stderr
    assert f"verify 1/1 free, stale owner record pid={reaped.pid}" in status.stdout
    assert "HELD" not in status.stdout


def test_ci_backend_job_checkout_can_resolve_origin_main() -> None:
    """The backend job's comment check needs origin/main in its own checkout."""

    workflow = (
        REPO_ROOT / ".github" / "workflows" / "architecture-gate.yml"
    ).read_text(encoding="utf-8")
    backend_start = workflow.index("\n  backend:\n")
    frontend_start = workflow.index("\n  frontend:\n", backend_start)
    backend = workflow[backend_start:frontend_start]
    checkout = backend.index("uses: actions/checkout@v4")
    next_step = backend.find("\n      - ", checkout)
    checkout_step = backend[checkout:] if next_step == -1 else backend[checkout:next_step]

    assert "fetch-depth: 0" in checkout_step
    assert "bash scripts/verify.sh backend" in backend


def test_heavy_pools_are_requested_in_the_documented_order() -> None:
    """verify then desktop is the deadlock invariant; only the call sites hold it.

    ``assert_slot_order`` refuses the reverse order at runtime, but nothing in
    the script can reach it today: both call sites are already ordered. Reading
    the call sites keeps a future edit from making the guard unreachable in the
    broken direction.
    """
    script = VERIFY.read_text(encoding="utf-8")
    calls = [line.split()[1] for line in script.splitlines() if line.strip().startswith("acquire_slot ")]

    assert calls == ["verify", "desktop"], calls
    assert "heavy pools are acquired in the order" in script
