"""Exercise runner cleanup against isolated work and cache directories."""
from __future__ import annotations

import os
import pwd
import subprocess
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
CLEANUP = REPO_ROOT / "scripts" / "ci" / "cleanup-workspaces.sh"
RUNNER_USER = pwd.getpwuid(os.geteuid()).pw_name

pytestmark = pytest.mark.skipif(os.geteuid() == 0, reason="requires an unprivileged runner user")


@pytest.fixture
def runner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    work = tmp_path / "work"
    (work / "repo" / "checkout").mkdir(parents=True)
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    _command(fake_bin / "pgrep", "exit 1\n")
    monkeypatch.setenv("PATH", str(fake_bin) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    return work


def _command(path: Path, body: str) -> None:
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    path.chmod(0o755)


def _run(work: Path, *args: str, user: str = RUNNER_USER) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(CLEANUP), "--work-dir", str(work), "--user", user, *args],
        capture_output=True,
        text=True,
        timeout=30,
    )


def _cache(work: Path) -> tuple[Path, Path]:
    entries = work.parent / ".cache" / "pip" / "http-v2" / "ab"
    entries.mkdir(parents=True)
    stale = entries / "stale.body"
    stale.write_text("stale\n", encoding="utf-8")
    old = time.time() - 40 * 86400
    os.utime(stale, (old, old))
    fresh = entries / "fresh.body"
    fresh.write_text("fresh\n", encoding="utf-8")
    return stale, fresh


def test_stale_entries_are_pruned_and_fresh_ones_survive(runner: Path) -> None:
    stale, fresh = _cache(runner)
    result = _run(runner, "--prune-pip-cache")

    assert result.returncode == 0, result.stderr
    assert not stale.exists()
    assert fresh.exists()
    assert "pruned 1 pip cache file(s)" in result.stdout


def test_dry_run_reports_without_deleting(runner: Path) -> None:
    stale, fresh = _cache(runner)
    result = _run(runner, "--prune-pip-cache", "--dry-run")

    assert result.returncode == 0, result.stderr
    assert "would remove" in result.stdout
    assert stale.exists()
    assert fresh.exists()


def test_active_job_prevents_cache_pruning(runner: Path) -> None:
    stale, fresh = _cache(runner)
    _command(runner.parent / "bin" / "pgrep", "printf '1234\\n'\n")
    result = _run(runner, "--prune-pip-cache")

    assert result.returncode == 0, result.stderr
    assert "a job is running" in result.stdout
    assert stale.exists()
    assert fresh.exists()


def test_unavailable_job_status_prevents_cache_pruning(runner: Path) -> None:
    stale, fresh = _cache(runner)
    _command(runner.parent / "bin" / "pgrep", "exit 2\n")
    result = _run(runner, "--prune-pip-cache")

    assert result.returncode == 2
    assert "cannot check for active runner jobs" in result.stdout
    assert stale.exists()
    assert fresh.exists()


def test_absent_cache_directory_is_not_an_error(runner: Path) -> None:
    result = _run(runner, "--prune-pip-cache")

    assert result.returncode == 0, result.stderr
    assert "nothing to prune" in result.stdout


def test_cache_age_must_be_an_integer(runner: Path) -> None:
    result = _run(runner, "--prune-pip-cache", "--cache-max-age", "soon")

    assert result.returncode == 2
    assert "cache max age must be an integer" in result.stdout


def test_account_mismatch_prevents_cache_pruning(runner: Path) -> None:
    stale, fresh = _cache(runner)
    result = _run(runner, "--prune-pip-cache", user="root")

    assert result.returncode == 2
    assert "run cleanup as the unprivileged runner user" in result.stdout
    assert stale.exists()
    assert fresh.exists()


def test_orphan_sweep_protects_runner_children(runner: Path) -> None:
    fake_bin = runner.parent / "bin"
    with (
        subprocess.Popen(["sleep", "30"]) as service,
        subprocess.Popen(["sleep", "30"]) as service_child,
        subprocess.Popen(["sleep", "30"]) as orphan,
    ):
        try:
            uid = os.geteuid()
            _command(fake_bin / "systemctl", f"printf '{service.pid}\\n'\n")
            _command(
                fake_bin / "ps",
                f"printf '%s\\n' '{service.pid} 1 {uid}' "
                f"'{service_child.pid} {service.pid} {uid}' '{orphan.pid} 1 {uid}'\n",
            )
            result = _run(runner, "--unit", "runner.service", "--dry-run")

            assert result.returncode == 0, result.stderr
            assert f"would kill {orphan.pid} " in result.stdout
            assert f"would kill {service.pid} " not in result.stdout
            assert f"would kill {service_child.pid} " not in result.stdout
        finally:
            for process in (service, service_child, orphan):
                process.terminate()
