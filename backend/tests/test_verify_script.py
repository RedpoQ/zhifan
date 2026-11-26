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
ARCH_GATES = [
    "tests/test_architecture_gate_imports.py",
    "tests/test_architecture_gate_sqlite.py",
    "tests/test_architecture_gate_review_sql.py",
    "tests/test_architecture_gate_frontend.py",
]


def _fake_root(tmp_path: Path, *, backend_exit: int = 0) -> Path:
    root = tmp_path / "repo"
    scripts = root / "scripts"
    scripts.mkdir(parents=True)
    shutil.copy2(VERIFY, scripts / "verify.sh")

    for name in [*ARCH_GATES, "tests/test_health.py"]:
        path = root / "backend" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("def test_placeholder():\n    pass\n", encoding="utf-8")

    wrapper = scripts / "backend-python.sh"
    wrapper.write_text(
        "#!/usr/bin/env bash\n"
        "printf '%s\\n' \"$@\" >> \"$VERIFY_CALL_LOG\"\n"
        "exit \"${VERIFY_BACKEND_EXIT:-0}\"\n",
        encoding="utf-8",
    )
    wrapper.chmod(0o755)
    (root / ".logs").mkdir()
    (root / ".logs" / "backend-exit").write_text(str(backend_exit), encoding="utf-8")
    return root


def _run(root: Path, *args: str, backend_exit: int = 0) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    log = root / ".logs" / "calls.txt"
    env = os.environ.copy()
    env["VERIFY_CALL_LOG"] = str(log)
    env["VERIFY_BACKEND_EXIT"] = str(backend_exit)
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
        "tests/test_health.py",
    )

    assert result.returncode == 0, result.stderr
    assert calls == [
        "-m",
        "pytest",
        *ARCH_GATES,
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
    assert calls[:3] == ["-m", "pytest", ARCH_GATES[0]]
    assert "FAIL: backend targeted + architecture gates (exit 7)" in result.stderr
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


def test_backend_python_wrapper_uses_worktree_temporary_root() -> None:
    result = subprocess.run(
        [
            "bash",
            str(REPO_ROOT / "scripts" / "backend-python.sh"),
            "-c",
            "import tempfile; print(tempfile.gettempdir())",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    temporary_root = Path(result.stdout.strip().splitlines()[-1]).resolve()
    assert temporary_root.is_relative_to((REPO_ROOT / ".logs" / "tmp").resolve())
    assert temporary_root.is_dir()
