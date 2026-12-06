"""Exercise local and CI preflight with real Git ancestry and a stale tracking ref."""

import subprocess
from pathlib import Path

import pytest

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


@pytest.mark.parametrize("base", ["stack-base", "feat/stack-base"])
def test_preflight_checks_the_stacked_pr_base(tmp_path: Path, base: str) -> None:
    origin = tmp_path / "origin"
    _git(tmp_path, "init", "-qb", "main", str(origin))
    _commit(origin, "common ancestor")
    _git(origin, "switch", "-qc", base)
    _commit(origin, "base branch work")
    _git(origin, "switch", "-q", "main")
    _commit(origin, "main-only work")
    candidate = tmp_path / "candidate"
    _git(tmp_path, "clone", "-q", "-b", base, str(origin), str(candidate))
    _git(candidate, "switch", "-qc", "stack-head")
    _commit(candidate, "dependent work")
    pr_head = _git(candidate, "rev-parse", "HEAD")

    default = _preflight(candidate)
    assert default.returncode == 1
    assert "分支落后 main 1 个提交，先 git merge origin/main" in default.stderr

    stacked = _preflight(candidate, "--head", pr_head, "--base", base)
    assert stacked.returncode == 0, stacked.stderr
    assert f"PASS: 候选提交 {pr_head} 已包含最新 origin/{base}" in stacked.stdout

    _git(origin, "switch", "-q", base)
    _commit(origin, "first base fix")
    first_missing = _git(origin, "rev-parse", "--short", "HEAD")
    _commit(origin, "second base fix")
    second_missing = _git(origin, "rev-parse", "--short", "HEAD")

    behind = _preflight(candidate, "--base", base, "--head", pr_head)
    assert behind.returncode == 1
    assert f"BLOCKED: 分支落后 {base} 2 个提交，先 git merge origin/{base}" in behind.stderr
    assert f"  {first_missing} first base fix" in behind.stderr.splitlines()
    assert f"  {second_missing} second base fix" in behind.stderr.splitlines()
    assert "main-only work" not in behind.stderr


@pytest.mark.parametrize(
    "args", [(), ("",), ("-main",), ("stack base",), ("main:other",), (r"stack\base",)]
)
def test_preflight_rejects_invalid_base(tmp_path: Path, args: tuple[str, ...]) -> None:
    result = _preflight(tmp_path, "--base", *args)
    assert result.returncode == 1
    assert result.stderr.startswith("BLOCKED:")
    assert "--base" in result.stderr


def test_preflight_rejects_a_branch_that_merged_an_unmerged_pr(tmp_path: Path) -> None:
    """#535 merged three unmerged branches; its diff covered other people's work."""
    origin = tmp_path / "origin"
    _git(tmp_path, "init", "-qb", "main", str(origin))
    _commit(origin, "base")
    candidate = tmp_path / "candidate"
    _git(tmp_path, "clone", "-q", str(origin), str(candidate))

    _git(candidate, "switch", "-qc", "someone-else")
    _commit(candidate, "their unmerged work")
    foreign = _git(candidate, "rev-parse", "--short", "HEAD")

    _git(candidate, "switch", "-qc", "feature", "origin/main")
    _commit(candidate, "my work")
    _git(
        candidate,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "merge",
        "--no-edit",
        "-q",
        "someone-else",
    )

    result = _preflight(candidate)

    assert result.returncode == 1
    assert "分支含外来合并提交" in result.stderr
    assert foreign in result.stderr
    assert "git rebase origin/main" in result.stderr


def test_preflight_allows_merging_the_base_itself(tmp_path: Path) -> None:
    """Bringing main into the branch is normal and must stay allowed."""
    origin = tmp_path / "origin"
    _git(tmp_path, "init", "-qb", "main", str(origin))
    _commit(origin, "base")
    candidate = tmp_path / "candidate"
    _git(tmp_path, "clone", "-q", str(origin), str(candidate))
    _git(candidate, "switch", "-qc", "feature")
    _commit(candidate, "my work")
    _commit(origin, "main moves")
    _git(candidate, "fetch", "-q", "origin", "main")
    _git(
        candidate,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "merge",
        "--no-edit",
        "-q",
        "origin/main",
    )

    assert _preflight(candidate).returncode == 0
