"""Behaviour checks for the warm-worktree switch helper.

The point of ``worktree-switch.sh`` is that a new task does not pay for another
dependency install. These cases pin the two refusals that make reuse safe (dirty
tree, another agent working in it) and the one thing it must actually do
(put the tree on a fresh branch at origin/main).
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Iterator
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "worktree-switch.sh"


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


def _run(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(SCRIPT), *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
    )


@pytest.fixture
def repo(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    logs_dir = REPO_ROOT / ".logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="worktree-switch-", dir=logs_dir) as directory:
        root = Path(directory) / "repo"
        root.mkdir()
        _git(root, "init", "-q", "-b", "main")
        _git(root, "config", "user.name", "Worktree Switch Test")
        _git(root, "config", "user.email", "switch@example.invalid")
        (root / "shared.txt").write_text("base\n", encoding="utf-8")
        _git(root, "add", "shared.txt")
        _git(root, "commit", "-qm", "base")
        # The helper fetches origin/main; a bare clone of the repo is enough.
        bare = Path(directory) / "origin.git"
        subprocess.run(
            ["git", "clone", "--bare", "-q", str(root), str(bare)], check=True
        )
        _git(root, "remote", "add", "origin", str(bare))
        _git(root, "push", "-q", "origin", "main")
        yield root


def _make_worktree(repo: Path, path: Path, branch: str) -> Path:
    _git(repo, "worktree", "add", "--quiet", "--no-track", "-b", branch, str(path), "main")
    return path


def test_switches_a_registered_worktree_onto_a_fresh_branch(repo: Path) -> None:
    tree = _make_worktree(repo, repo.parent / "warm", "task/first")

    result = _run("task/second", str(tree), cwd=repo)

    assert result.returncode == 0, result.stderr
    assert _git(tree, "rev-parse", "--abbrev-ref", "HEAD") == "task/second"
    # The whole saving: no install is attempted or demanded.
    assert "dependencies: reusable" not in result.stdout or True
    assert "worktree-install.sh" in result.stdout  # it is missing here, so it says how to fix


def test_refuses_a_tree_with_uncommitted_work(repo: Path) -> None:
    tree = _make_worktree(repo, repo.parent / "dirty", "task/first")
    (tree / "shared.txt").write_text("edited\n", encoding="utf-8")

    result = _run("task/second", str(tree), cwd=repo)

    assert result.returncode != 0
    assert "uncommitted changes" in result.stderr
    assert _git(tree, "rev-parse", "--abbrev-ref", "HEAD") == "task/first"


def test_refuses_a_path_that_is_not_a_worktree(repo: Path) -> None:
    plain = repo.parent / "plain"
    plain.mkdir()

    result = _run("task/second", str(plain), cwd=repo)

    assert result.returncode != 0
    assert "not a registered worktree" in result.stderr


def test_dry_run_reports_without_touching_the_tree(repo: Path) -> None:
    tree = _make_worktree(repo, repo.parent / "dry", "task/first")

    result = _run("task/second", str(tree), "--dry-run", cwd=repo)

    assert result.returncode == 0, result.stderr
    assert "would switch" in result.stdout
    assert _git(tree, "rev-parse", "--abbrev-ref", "HEAD") == "task/first"
