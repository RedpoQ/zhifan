"""Behavior checks for the read-only worktree ownership audit."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Iterator
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
AUDIT_SCRIPT = REPO_ROOT / "scripts" / "worktree-audit.sh"


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


@pytest.fixture
def audit_repo(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)

    logs_dir = REPO_ROOT / ".logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="worktree-audit-", dir=logs_dir) as directory:
        repo = Path(directory) / "repo"
        repo.mkdir()
        _git(repo, "init", "-q", "-b", "main")
        _git(repo, "config", "user.name", "Worktree Audit Test")
        _git(repo, "config", "user.email", "audit@example.invalid")
        (repo / "shared.txt").write_text("base\n", encoding="utf-8")
        _git(repo, "add", "shared.txt")
        _git(repo, "commit", "-qm", "base")
        yield repo


def _worktree(repo: Path, directory: Path, branch: str) -> Path:
    _git(repo, "worktree", "add", "-q", "-b", branch, str(directory), "main")
    return directory


def _audit(repo: Path) -> str:
    result = subprocess.run(
        ["bash", str(AUDIT_SCRIPT)],
        cwd=repo,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def _overlap_section(output: str) -> str:
    assert "文件所有权重叠" in output
    return output.split("文件所有权重叠", 1)[1].split("\n\n", 1)[0]


def test_reports_same_path_across_committed_and_uncommitted_worktrees(
    audit_repo: Path,
) -> None:
    first = _worktree(audit_repo, audit_repo.parent / "wt-a", "task/a")
    second = _worktree(audit_repo, audit_repo.parent / "wt-b", "task/b")

    (first / "shared.txt").write_text("from a\n", encoding="utf-8")
    _git(first, "add", "shared.txt")
    _git(first, "commit", "-qm", "change shared file")
    (second / "shared.txt").write_text("from b\n", encoding="utf-8")
    _git(second, "add", "shared.txt")

    output = _audit(audit_repo)
    section = _overlap_section(output)
    assert "PATH: shared.txt" in section
    assert "[task/a]" in section
    assert "[task/b]" in section
    assert "这会让合并互相覆盖" in section

    header = next(line for line in output.splitlines() if line.startswith("PATH "))
    assert header.split() == [
        "PATH", "BRANCH", "HEAD", "BASE", "DIRTY", "MERGED", "SAFE"
    ]


def test_reports_no_overlap_for_distinct_paths(audit_repo: Path) -> None:
    first = _worktree(audit_repo, audit_repo.parent / "wt-a", "task/a")
    second = _worktree(audit_repo, audit_repo.parent / "wt-b", "task/b")

    (first / "alpha.txt").write_text("alpha\n", encoding="utf-8")
    _git(first, "add", "alpha.txt")
    _git(first, "commit", "-qm", "add alpha")
    (second / "beta.txt").write_text("beta\n", encoding="utf-8")

    section = _overlap_section(_audit(audit_repo))
    assert "无重叠" in section
    assert "alpha.txt" not in section
    assert "beta.txt" not in section
    assert "这会让合并互相覆盖" not in section


def test_reports_same_untracked_path(audit_repo: Path) -> None:
    first = _worktree(audit_repo, audit_repo.parent / "wt-a", "task/a")
    second = _worktree(audit_repo, audit_repo.parent / "wt-b", "task/b")

    (first / "new.txt").write_text("from a\n", encoding="utf-8")
    (second / "new.txt").write_text("from b\n", encoding="utf-8")

    section = _overlap_section(_audit(audit_repo))
    assert "PATH: new.txt" in section
    assert "[task/a]" in section
    assert "[task/b]" in section


def test_excludes_merged_commits_but_keeps_uncommitted_changes(
    audit_repo: Path,
) -> None:
    first = _worktree(audit_repo, audit_repo.parent / "wt-a", "task/a")
    second = _worktree(audit_repo, audit_repo.parent / "wt-b", "task/b")

    (first / "shared.txt").write_text("from a\n", encoding="utf-8")
    _git(first, "add", "shared.txt")
    _git(first, "commit", "-qm", "change shared file")
    _git(audit_repo, "merge", "--ff-only", "task/a")
    (second / "shared.txt").write_text("from b\n", encoding="utf-8")

    section = _overlap_section(_audit(audit_repo))
    assert "无重叠" in section
    assert "[task/a]" not in section
    assert "[task/b]" not in section

    (first / "shared.txt").write_text("new uncommitted work\n", encoding="utf-8")
    section = _overlap_section(_audit(audit_repo))
    assert "PATH: shared.txt" in section
    assert "[task/a]" in section
    assert "[task/b]" in section
