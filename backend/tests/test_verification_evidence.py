"""Behavior tests for the shared stage receipts in scripts/verification-evidence.py.

The receipt is what lets a local run skip a full stage that CI already passed for
the same tree. It had two faults, both found by measuring instead of reading:

* #604: the key carried the worker counts, so a CI pass recorded with
  ``BACKEND_JOBS=4`` could never match a local run defaulting to 8.
* the key also asked every stage for `frontend/node_modules`, which the CI
  backend job never installs, so **no backend receipt was ever recorded** -- the
  cache held 42 `frontend_full` and 4 `desktop_checks` receipts and zero backend.

These cases pin the key to the tree, the stage and the tracked pins that stage
consumes, and pin the things the skip must not do: cross trees, launder a dirty
worktree, or turn a local pass into shared evidence.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = REPO_ROOT / "scripts" / "verification-evidence.py"

FAKE_PYTHON = "#!/bin/sh\nprintf '%s\\n' 'Python 3.12.14'\n"


def _evidence_root(
    tmp_path: Path, *, with_backend_install: bool = True, with_node_install: bool = True
) -> Path:
    """A clean git tree with the tracked pins, plus the installs a caller wants.

    The installs (`backend/.venv`, `frontend/node_modules`) are what a CI job has
    only when it needs them: the backend job runs no `npm ci`, and a targeted
    frontend job installs no Python. Passing them separately is what lets a test
    prove a receipt does not depend on the other side's artifacts.
    """
    root = tmp_path / "repo"
    (root / "backend").mkdir(parents=True)
    (root / "backend" / ".python-version").write_text("3.12.14\n", encoding="utf-8")
    (root / ".node-version").write_text("24.21.0\n", encoding="utf-8")
    if with_backend_install:
        (root / "backend" / ".venv" / "bin").mkdir(parents=True)
        (root / "backend" / ".venv" / "pyvenv.cfg").write_text(
            "home = /usr/bin\nversion = 3.12.14\n", encoding="utf-8"
        )
        fake_python = root / "backend" / ".venv" / "bin" / "python"
        fake_python.write_text(FAKE_PYTHON, encoding="utf-8")
        fake_python.chmod(0o755)
    if with_node_install:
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


def _run(
    root: Path, *args: str, home: Path, ci: bool = True, jobs: str = "4"
) -> subprocess.CompletedProcess[str]:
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


def _receipts(home: Path, stage: str) -> list[Path]:
    return list((home / ".cache" / "zf" / "verify-shared").glob(f"*/{stage}.pass"))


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


def test_a_backend_receipt_does_not_need_the_frontend_toolchain(tmp_path: Path) -> None:
    """The CI backend job runs no `npm ci`; requiring node_modules lost every receipt."""
    root = _evidence_root(tmp_path, with_node_install=False)
    home = tmp_path / "home"

    recorded = _run(root, "shared-record", str(root), "backend_full", "4", home=home)
    assert recorded.returncode == 0, recorded.stderr
    assert len(_receipts(home, "backend_full")) == 1, "a backend pass recorded no receipt"

    reused = _run(root, "shared-last-pass", str(root), "backend_full", "8", home=home)
    assert reused.stdout.strip(), "a backend receipt was recorded but could not be reused"


def test_a_frontend_receipt_does_not_need_the_python_toolchain(tmp_path: Path) -> None:
    root = _evidence_root(tmp_path, with_backend_install=False)
    home = tmp_path / "home"

    recorded = _run(root, "shared-record", str(root), "frontend_full", "4", home=home)
    assert recorded.returncode == 0, recorded.stderr
    assert len(_receipts(home, "frontend_full")) == 1

    reused = _run(root, "shared-last-pass", str(root), "frontend_full", "8", home=home)
    assert reused.stdout.strip()


def test_the_receipt_records_what_the_run_used(tmp_path: Path) -> None:
    root = _evidence_root(tmp_path)
    home = tmp_path / "home"

    recorded = _run(root, "shared-record", str(root), "backend_full", "4", home=home, jobs="4")
    assert recorded.returncode == 0, recorded.stderr

    body = json.loads(_receipts(home, "backend_full")[0].read_text(encoding="utf-8"))
    assert body["origin"] == "ci"
    assert body["backend_jobs"] == "4"
    assert body["vitest_max_workers"] == "4"
    assert body["installed"]["python"] == "Python 3.12.14"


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


def test_changing_a_pinned_toolchain_invalidates_the_receipt(tmp_path: Path) -> None:
    """The pin participates in the key on its own, not through the tree object.

    Committing the change would move the tree and prove nothing: a key that had
    dropped the pins entirely would still mismatch. `assume-unchanged` edits the
    file while the tree object and `git status` stay identical, so this can only
    pass when the pin is really part of the key.
    """
    root = _evidence_root(tmp_path)
    home = tmp_path / "home"
    pin = root / "backend" / ".python-version"
    recorded = _run(root, "shared-record", str(root), "backend_full", "4", home=home)
    assert recorded.returncode == 0, recorded.stderr

    hidden = subprocess.run(
        ["git", "-C", str(root), "update-index", "--assume-unchanged", "backend/.python-version"],
        capture_output=True, text=True,
    )
    assert hidden.returncode == 0, hidden.stderr
    try:
        pin.write_text("3.13.0\n", encoding="utf-8")
        status = subprocess.run(
            ["git", "-C", str(root), "status", "--porcelain=v1", "--untracked-files=all"],
            capture_output=True, text=True, check=True,
        )
        assert status.stdout.strip() == "", "the fixture failed to keep the tree object unchanged"
        tree_before = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD^{tree}"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
        assert tree_before

        reused = _run(root, "shared-last-pass", str(root), "backend_full", "8", home=home)
        assert reused.stdout.strip() == "", "a different pinned toolchain must not reuse the receipt"
    finally:
        subprocess.run(
            ["git", "-C", str(root), "update-index", "--no-assume-unchanged", "backend/.python-version"],
            capture_output=True, text=True,
        )


def test_the_two_stage_lists_agree() -> None:
    """`STAGE_TOOLCHAINS` and `SHARED_STAGES` are one rule in two files.

    Adding a stage to `verify.sh` without adding it to the Python side makes
    `tree_signature` return None, so the receipt silently stops existing --
    exactly the #604 failure, moved one file over. Neither file can see the other
    at runtime, so this reads both.
    """
    import importlib.util as _importlib

    spec = _importlib.spec_from_file_location("verification_evidence", EVIDENCE)
    module = _importlib.module_from_spec(spec)
    spec.loader.exec_module(module)

    script = (REPO_ROOT / "scripts" / "verify.sh").read_text(encoding="utf-8")
    line = next(line for line in script.splitlines() if line.startswith("SHARED_STAGES="))
    shared = set(line.split("=", 1)[1].strip().strip('"').split())

    assert shared == set(module.STAGE_TOOLCHAINS), (
        "scripts/verify.sh SHARED_STAGES and STAGE_TOOLCHAINS disagree: "
        f"only in verify.sh {sorted(shared - set(module.STAGE_TOOLCHAINS))}, "
        f"only in python {sorted(set(module.STAGE_TOOLCHAINS) - shared)}"
    )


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


def test_a_stage_outside_the_shared_list_keeps_no_receipt(tmp_path: Path) -> None:
    """Targeted stages run inside CI too; they are not shareable evidence."""
    root = _evidence_root(tmp_path)
    home = tmp_path / "home"

    recorded = _run(root, "shared-record", str(root), "backend_targeted", "4", home=home)
    assert recorded.returncode == 0, recorded.stderr
    assert recorded.stdout.strip() == ""
    assert _receipts(home, "backend_targeted") == []
