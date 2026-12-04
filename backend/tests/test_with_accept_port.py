"""Behavior checks for the acceptance port serializer."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Iterator
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
LOCK_SCRIPT = REPO_ROOT / "scripts" / "with-accept-port.sh"


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


@pytest.fixture
def repo(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    logs_dir = REPO_ROOT / ".logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="accept-port-", dir=logs_dir) as directory:
        root = Path(directory) / "repo"
        root.mkdir()
        _git(root, "init", "-q", "-b", "main")
        _git(root, "config", "user.name", "Accept Port Test")
        _git(root, "config", "user.email", "accept@example.invalid")
        (root / "shared.txt").write_text("base\n", encoding="utf-8")
        _git(root, "add", "shared.txt")
        _git(root, "commit", "-qm", "base")
        yield root


def _run(cwd: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    merged = {**os.environ, **(env or {})}
    return subprocess.run(
        ["bash", str(LOCK_SCRIPT), *args],
        cwd=cwd,
        check=False,
        capture_output=True,
        text=True,
        env=merged,
        timeout=60,
    )


def test_runs_the_command_and_returns_its_exit_code(repo: Path) -> None:
    ok = _run(repo, "bash", "-c", "exit 0")
    assert ok.returncode == 0, ok.stderr
    assert "released" in ok.stderr

    failing = _run(repo, "bash", "-c", "exit 7")
    assert failing.returncode == 7
    assert "command exit 7" in failing.stderr


def test_usage_error_without_a_command(repo: Path) -> None:
    result = _run(repo)
    assert result.returncode == 2
    assert "USAGE" in result.stderr


def test_a_held_lock_blocks_instead_of_running_a_second_run(repo: Path) -> None:
    lock = _git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir") + "/zf-accept-pair.lock"
    Path(lock).mkdir()
    (Path(lock) / "pid").write_text(f"{os.getpid()}\n", encoding="utf-8")
    marker = repo / "second-run-ran"
    result = _run(
        repo,
        "bash",
        "-c",
        f"echo ran > {marker}",
        env={"ZF_ACCEPT_LOCK_WAIT_SECS": "0", "ZF_ACCEPT_LOCK_POLL_SECS": "1"},
    )
    assert result.returncode == 75
    assert "BLOCKED" in result.stderr
    assert "4173 3187" in result.stderr
    assert not marker.exists()


def test_worktrees_share_one_lock(repo: Path) -> None:
    other = repo.parent / "wt-other"
    _git(repo, "worktree", "add", "-q", "-b", "task/other", str(other), "main")

    lock = _git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir") + "/zf-accept-pair.lock"
    Path(lock).mkdir()
    (Path(lock) / "pid").write_text(f"{os.getpid()}\n", encoding="utf-8")

    result = _run(
        other,
        "bash",
        "-c",
        "exit 0",
        env={"ZF_ACCEPT_LOCK_WAIT_SECS": "0", "ZF_ACCEPT_LOCK_POLL_SECS": "1"},
    )
    assert result.returncode == 75, result.stdout + result.stderr
    assert "BLOCKED" in result.stderr


def test_reclaims_a_lock_whose_owner_is_gone(repo: Path) -> None:
    lock = _git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir") + "/zf-accept-pair.lock"
    Path(lock).mkdir()
    dead = subprocess.Popen(["bash", "-c", "true"])
    dead.wait()
    (Path(lock) / "pid").write_text(f"{dead.pid}\n", encoding="utf-8")

    result = _run(
        repo,
        "bash",
        "-c",
        "echo ran > ran.txt",
        env={"ZF_ACCEPT_LOCK_WAIT_SECS": "0", "ZF_ACCEPT_LOCK_POLL_SECS": "1"},
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "reclaiming stale lock" in result.stderr
    assert (repo / "ran.txt").exists()
    assert not Path(lock).exists()


def test_releases_the_lock_after_a_failing_command(repo: Path) -> None:
    first = _run(repo, "bash", "-c", "exit 3")
    assert first.returncode == 3
    second = _run(repo, "bash", "-c", "exit 0", env={"ZF_ACCEPT_LOCK_WAIT_SECS": "0"})
    assert second.returncode == 0, second.stderr
