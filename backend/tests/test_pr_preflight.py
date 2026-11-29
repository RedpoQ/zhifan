"""Exercise local and CI preflight with real Git ancestry and a stale tracking ref."""

import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "pr-preflight.sh"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _commit(repo: Path, message: str) -> None:
    _git(repo, "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "--allow-empty", "-qm", message)


def _preflight(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(SCRIPT), *args], cwd=repo, capture_output=True, text=True
    )


def test_preflight_rejects_stale_local_and_real_pr_heads(tmp_path: Path) -> None:
    origin = tmp_path / "origin"
    _git(tmp_path, "init", "-qb", "main", str(origin))
    _commit(origin, "base")
    candidate = tmp_path / "candidate"
    _git(tmp_path, "clone", "-q", str(origin), str(candidate))
    _git(candidate, "switch", "-qc", "feature")
    _commit(candidate, "feature")
    pr_head = _git(candidate, "rev-parse", "HEAD")
    _commit(origin, "fix DSH loader")
    missing = _git(origin, "rev-parse", "--short", "HEAD")

    local = _preflight(candidate)
    assert local.returncode == 1
    assert "分支落后 main 1 个提交，先 git merge origin/main" in local.stderr
    assert f"{missing} fix DSH loader" in local.stderr

    # Model the GitHub checkout: HEAD contains main, the source branch does not.
    _git(candidate, "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "merge", "--no-edit", "origin/main")
    assert _preflight(candidate).returncode == 0
    ci = _preflight(candidate, "--head", pr_head)
    assert ci.returncode == 1
    assert ci.stderr == local.stderr
    assert _preflight(candidate, "--head", _git(candidate, "rev-parse", "HEAD")).returncode == 0
