"""Behavior tests for the runner cleanup script's package cache hygiene.

A cached artifact body is served without asking the index again, so a bad body
keeps failing every job on the host until the entry is gone. These tests pin the
two paths that clear it: age-based pruning and an explicit purge.
"""
from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CLEANUP = REPO_ROOT / "scripts" / "ci" / "cleanup-workspaces.sh"
# A name that owns no processes keeps the orphan sweep empty, so the test never
# signals a live process.
IDLE_USER = "zhifan-cleanup-test-user"
OLD_DAYS = 40


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(CLEANUP), *args],
        capture_output=True,
        text=True,
        timeout=30,
    )


def _tree(tmp_path: Path) -> tuple[Path, Path, Path, Path]:
    work = tmp_path / "work"
    checkout = work / "repo" / "checkout"
    checkout.mkdir(parents=True)
    cache = tmp_path / "pip-cache"
    entries = cache / "http-v2" / "ab"
    entries.mkdir(parents=True)
    stale = entries / "stale.body"
    stale.write_text("stale\n", encoding="utf-8")
    old = time.time() - OLD_DAYS * 86400
    os.utime(stale, (old, old))
    fresh = entries / "fresh.body"
    fresh.write_text("fresh\n", encoding="utf-8")
    return work, cache, stale, fresh


def _arguments(work: Path, cache: Path, *extra: str) -> tuple[str, ...]:
    return ("--work-dir", str(work), "--user", IDLE_USER, "--pip-cache", str(cache), *extra)


def test_stale_entries_are_pruned_and_fresh_ones_survive(tmp_path: Path) -> None:
    work, cache, stale, fresh = _tree(tmp_path)

    result = _run(*_arguments(work, cache))

    assert result.returncode == 0, result.stderr
    assert not stale.exists()
    assert fresh.exists()
    assert "pruned 1 pip cache file(s)" in result.stdout


def test_dry_run_reports_without_deleting(tmp_path: Path) -> None:
    work, cache, stale, fresh = _tree(tmp_path)

    result = _run(*_arguments(work, cache, "--dry-run"))

    assert result.returncode == 0, result.stderr
    assert "would remove" in result.stdout
    assert stale.exists()
    assert fresh.exists()


def test_purge_removes_the_whole_cache_directory(tmp_path: Path) -> None:
    work, cache, _, _ = _tree(tmp_path)

    result = _run(*_arguments(work, cache, "--purge-pip-cache"))

    assert result.returncode == 0, result.stderr
    assert not cache.exists()


def test_absent_cache_directory_is_not_an_error(tmp_path: Path) -> None:
    work, cache, _, _ = _tree(tmp_path)
    cache = tmp_path / "missing-cache"

    result = _run(*_arguments(work, cache))

    assert result.returncode == 0, result.stderr
    assert "nothing to prune" in result.stdout


def test_cache_age_must_be_an_integer(tmp_path: Path) -> None:
    work, cache, _, _ = _tree(tmp_path)

    result = _run(*_arguments(work, cache, "--cache-max-age", "soon"))

    assert result.returncode == 2
    assert "cache max age must be an integer" in result.stdout
