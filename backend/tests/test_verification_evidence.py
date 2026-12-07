"""Behavior tests for the shared stage receipts in scripts/verification-evidence.py.

The receipt is what lets a local run skip a full stage that CI already passed for
the same tree. #604: the key carried the worker counts, so a CI pass recorded
with ``BACKEND_JOBS=4`` could never match a local run defaulting to 8 and the
skip never happened. These cases pin the key to tree plus toolchain, and pin the
two things the skip must not do: cross trees, or launder a dirty worktree.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = REPO_ROOT / "scripts" / "verification-evidence.py"

FAKE_PYTHON = "#!/bin/sh\nprintf '%s\\n' 'Python 3.12.14'\n"


def _evidence_root(tmp_path: Path) -> Path:
    """A clean git tree that has the two toolchain files the key reads."""
    root = tmp_path / "repo"
    (root / "backend" / ".venv" / "bin").mkdir(parents=True)
    (root / "backend" / ".venv" / "pyvenv.cfg").write_text(
        "home = /usr/bin\nversion = 3.12.14\n", encoding="utf-8"
    )
    fake_python = root / "backend" / ".venv" / "bin" / "python"
    fake_python.write_text(FAKE_PYTHON, encoding="utf-8")
    fake_python.chmod(0o755)
    (root / "frontend" / "node_modules").mkdir(parents=True)
    (root / "frontend" / "node_modules" / ".package-lock.json").write_text(
        '{"lockfileVersion": 3}\n', encoding="utf-8"
    )
    (root / "module.py").write_text("VALUE = 1\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    _commit(root, "fixture")
    return root


def _commit(root: Path, message: str) -> None:
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    subprocess.run(
        [
            "git", "-C", str(root),
            "-c", "user.name=Test", "-c", "user.email=test@example.test",
            "-c", "commit.gpgsign=false",
            "commit", "-qm", message,
        ],
        check=True,
    )


def _run(root: Path, *args: str, home: Path, ci: bool = True, jobs: str = "4") -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    for key in tuple(env):
        if key in {"CI", "PYTHONPATH", "PYTEST_ADDOPTS", "NODE_OPTIONS"}:
            env.pop(key)
        elif key.startswith(("ZHIFAN_", "VITE_", "TAURI_")):
            env.pop(key)
    # The receipt root is Path.home()/.cache/..., so a private HOME keeps this
    # test out of the real cache the developer relies on.
    env["HOME"] = str(home)
    env["BACKEND_JOBS"] = jobs
    env["VITEST_MAX_WORKERS"] = jobs
    if ci:
        env["CI"] = "true"
    return subprocess.run(
        [sys.executable, str(EVIDENCE), *args],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
    )


def test_a_ci_pass_is_reused_whatever_worker_count_the_local_run_uses(tmp_path: Path) -> None:
    root = _evidence_root(tmp_path)
    home = tmp_path / "home"

    recorded = _run(root, "shared-record", str(root), "backend_full", "4", home=home, jobs="4")
    assert recorded.returncode == 0, recorded.stderr

    for jobs in ("4", "8", "1"):
        reused = _run(root, "shared-last-pass", str(root), "backend_full", jobs, home=home, jobs=jobs)
        assert reused.returncode == 0, reused.stderr
        assert reused.stdout.strip(), f"worker count {jobs} did not match the CI receipt"
        # The counts are still reported, so a reader can see what CI actually ran.
        assert "backend_jobs=4" in reused.stdout


def test_the_receipt_records_the_worker_counts_it_was_produced_with(tmp_path: Path) -> None:
    root = _evidence_root(tmp_path)
    home = tmp_path / "home"

    recorded = _run(root, "shared-record", str(root), "backend_full", "4", home=home, jobs="4")
    assert recorded.returncode == 0, recorded.stderr

    receipts = list((home / ".cache" / "zf" / "verify-shared").glob("*/backend_full.pass"))
    assert len(receipts) == 1, receipts
    body = receipts[0].read_text(encoding="utf-8")

    assert '"backend_jobs": "4"' in body
    assert '"vitest_max_workers": "4"' in body
    assert '"origin": "ci"' in body


def test_a_receipt_never_crosses_trees(tmp_path: Path) -> None:
    root = _evidence_root(tmp_path)
    home = tmp_path / "home"
    recorded = _run(root, "shared-record", str(root), "backend_full", "4", home=home)
    assert recorded.returncode == 0, recorded.stderr

    (root / "module.py").write_text("VALUE = 2\n", encoding="utf-8")
    _commit(root, "second tree")

    reused = _run(root, "shared-last-pass", str(root), "backend_full", "8", home=home)
    assert reused.returncode == 0, reused.stderr
    assert reused.stdout.strip() == "", "a receipt from another tree must never match"


def test_a_dirty_worktree_neither_records_nor_reuses(tmp_path: Path) -> None:
    root = _evidence_root(tmp_path)
    home = tmp_path / "home"
    clean = _run(root, "shared-record", str(root), "backend_full", "4", home=home)
    assert clean.returncode == 0, clean.stderr

    (root / "untracked.py").write_text("VALUE = 3\n", encoding="utf-8")

    dirty_record = _run(root, "shared-record", str(root), "backend_full", "4", home=home)
    assert dirty_record.returncode == 0, dirty_record.stderr
    assert dirty_record.stdout.strip() == "", "a dirty tree must not write a receipt"

    dirty_reuse = _run(root, "shared-last-pass", str(root), "backend_full", "4", home=home)
    assert dirty_reuse.returncode == 0, dirty_reuse.stderr
    assert dirty_reuse.stdout.strip() == ""


def test_only_a_ci_pass_is_shared(tmp_path: Path) -> None:
    """A local pass is not merge evidence, so it never becomes a shared receipt."""
    root = _evidence_root(tmp_path)
    home = tmp_path / "home"

    recorded = _run(root, "shared-record", str(root), "backend_full", "4", home=home, ci=False)
    assert recorded.returncode == 0, recorded.stderr

    reused = _run(root, "shared-last-pass", str(root), "backend_full", "8", home=home)
    assert reused.returncode == 0, reused.stderr
    assert reused.stdout.strip() == "", "a local run's pass must not be reused as shared evidence"
