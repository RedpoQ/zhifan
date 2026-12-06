"""Behavior tests for scripts/verify.sh using a fake execution boundary.

The fake Python wrapper records the exact pytest argv. This proves duplicate
architecture-gate removal at the public script boundary without running the
product suite.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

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
RUFF_CHECK = ["-m", "ruff", "check", "app"]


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
        "if [[ $2 == ruff ]]; then exit \"$VERIFY_LINT_EXIT\"; fi\n"
        "exit \"${VERIFY_BACKEND_EXIT:-0}\"\n",
        encoding="utf-8",
    )
    wrapper.chmod(0o755)
    (root / ".logs").mkdir()
    (root / ".logs" / "backend-exit").write_text(str(backend_exit), encoding="utf-8")
    return root


def _run(
    root: Path,
    *args: str,
    backend_exit: int = 0,
    lint_exit: int = 0,
    backend_jobs: str | None = None,
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    log = root / ".logs" / "calls.txt"
    env = os.environ.copy()
    for key in tuple(env):
        if key in {"CI", "PYTHONPATH", "PYTEST_ADDOPTS", "NODE_OPTIONS"} or key.startswith(("ZHIFAN_", "VITE_", "TAURI_")):
            env.pop(key)
    env["VERIFY_CALL_LOG"] = str(log)
    env["VERIFY_BACKEND_EXIT"] = str(backend_exit)
    env["VERIFY_LINT_EXIT"] = str(lint_exit)
    # Hermetic: the caller's BACKEND_JOBS must not decide these assertions.
    env.pop("BACKEND_JOBS", None)
    if backend_jobs is not None:
        env["BACKEND_JOBS"] = backend_jobs
    result = subprocess.run(
        ["bash", str(root / "scripts" / "verify.sh"), *args],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
    )
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return result, calls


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
        *RUFF_CHECK,
        "-m",
        "pytest",
        *ARCH_GATES,
        DSH_LOADER_SMOKE,
        "tests/test_health.py",
    ]
    assert calls.count("tests/test_architecture_gate_imports.py") == 1
    assert "PASS: mode=backend" in result.stdout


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
    assert calls[:len(RUFF_CHECK) + 3] == [*RUFF_CHECK, "-m", "pytest", ARCH_GATES[0]]
    assert "FAIL: backend targeted + architecture gates (exit 7)" in result.stderr
    assert "PASS: mode=backend" not in result.stdout


def test_lint_failure_stops_before_pytest(tmp_path: Path) -> None:
    root = _fake_root(tmp_path)

    result, calls = _run(root, "backend", "--test", "tests/test_health.py", lint_exit=1)

    assert result.returncode == 1
    assert calls == RUFF_CHECK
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
    assert calls == [*RUFF_CHECK, "-m", "pytest", "--durations=25", "-n", "8", "--dist", "loadfile"]


def test_backend_jobs_sets_the_worker_count(tmp_path: Path) -> None:
    root = _fake_root(tmp_path)

    result, calls = _run(root, "backend", "--full", backend_jobs="8")

    assert result.returncode == 0, result.stderr
    assert calls == [*RUFF_CHECK, "-m", "pytest", "--durations=25", "-n", "8", "--dist", "loadfile"]


def test_backend_jobs_one_restores_the_serial_command(tmp_path: Path) -> None:
    root = _fake_root(tmp_path)

    result, calls = _run(root, "backend", "--full", backend_jobs="1")

    assert result.returncode == 0, result.stderr
    assert calls == [*RUFF_CHECK, "-m", "pytest", "--durations=25"]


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
    assert changed_calls == [*calls, *RUFF_CHECK, "-m", "pytest", "--durations=25"]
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
