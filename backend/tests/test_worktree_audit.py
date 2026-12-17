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


def _run_audit(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(AUDIT_SCRIPT), *args],
        cwd=repo,
        check=False,
        capture_output=True,
        text=True,
    )


def _audit(repo: Path, *args: str) -> str:
    result = _run_audit(repo, *args)
    assert result.returncode == 0, result.stderr
    return result.stdout


def _deletable_block(output: str) -> str:
    lines = output.splitlines()
    start = next(
        index for index, line in enumerate(lines) if line.startswith("deletable:")
    )
    block = [lines[start]]
    for line in lines[start + 1 :]:
        if not line.startswith("  ") or line.startswith("  removal needs"):
            break
        block.append(line)
    return "\n".join(block)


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


def test_reports_dirty_worktree_as_incomplete_until_changes_are_committed(audit_repo: Path) -> None:
    worktree = _worktree(audit_repo, audit_repo.parent / "wt-task", "task/delivery")
    (worktree / "shared.txt").write_text("unfinished change\n", encoding="utf-8")
    (worktree / "new.txt").write_text("untracked change\n", encoding="utf-8")

    output = _audit(audit_repo)
    assert "[task/delivery]  有未提交改动，不能报完成。运行 git status --porcelain 并列出剩余文件。" in output

    _git(worktree, "add", "shared.txt", "new.txt")
    _git(worktree, "commit", "-qm", "finish delivery")
    assert "不能报完成" not in _audit(audit_repo)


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


def _advance_main(repo: Path, name: str) -> None:
    (repo / name).write_text(f"{name}\n", encoding="utf-8")
    _git(repo, "add", name)
    _git(repo, "commit", "-qm", f"advance main with {name}")


@pytest.fixture
def worktree_creation(audit_repo: Path) -> tuple[Path, Path, str]:
    remote = audit_repo.parent / "origin"
    _git(audit_repo.parent, "clone", "-q", str(audit_repo), str(remote))
    _git(remote, "config", "user.name", "Worktree Creation Test")
    _git(remote, "config", "user.email", "worktree@example.invalid")
    _git(audit_repo, "remote", "add", "origin", str(remote))
    _git(audit_repo, "fetch", "-q", "origin")
    _advance_main(remote, "remote-only.txt")

    # Run the real creation script with dependency setup isolated from Git.
    scripts = audit_repo.parent / "scripts"
    scripts.mkdir()
    creation = scripts / "worktree-new.sh"
    creation.write_bytes((REPO_ROOT / "scripts" / creation.name).read_bytes())
    (scripts / "worktree-install.sh").write_text("test -d \"$1\"\n", encoding="utf-8")
    return creation, audit_repo.parent / "new-task", _git(remote, "rev-parse", "HEAD")


def _run_creation(repo: Path, script: Path, directory: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(script), "task/new", str(directory)],
        cwd=repo, capture_output=True, text=True, timeout=15,
    )


def test_creation_fetches_remote_main_and_keeps_local_main_untouched(
    audit_repo: Path, worktree_creation: tuple[Path, Path, str],
) -> None:
    script, directory, remote_head = worktree_creation
    local_head = _git(audit_repo, "rev-parse", "main")
    assert _git(audit_repo, "rev-parse", "origin/main") == local_head != remote_head
    _git(audit_repo, "config", "branch.autoSetupMerge", "always")

    result = _run_creation(audit_repo, script, directory)

    assert result.returncode == 0, result.stderr
    assert f"base_sha={remote_head}" in result.stdout
    assert _git(directory, "rev-parse", "HEAD") == remote_head
    assert _git(audit_repo, "rev-parse", "main") == local_head
    assert _git(audit_repo, "for-each-ref", "--format=%(upstream)", "refs/heads/task/new") == ""
    _git(audit_repo, "remote", "set-url", "origin", str(audit_repo.parent / "offline"))
    repeated = _run_creation(audit_repo, script, directory)
    assert repeated.returncode == 1
    assert "branch 'task/new' already exists" in repeated.stderr
    assert _git(directory, "rev-parse", "HEAD") == remote_head


def test_creation_does_not_use_cached_main_when_fetch_fails(
    audit_repo: Path, worktree_creation: tuple[Path, Path, str],
) -> None:
    script, directory, _ = worktree_creation
    _git(audit_repo, "remote", "set-url", "origin", str(audit_repo.parent / "offline"))

    result = _run_creation(audit_repo, script, directory)

    assert result.returncode == 1, result.stdout
    assert "origin/main" in result.stderr
    assert not directory.exists()
    assert _git(audit_repo, "branch", "--list", "task/new") == ""


def _assert_remove_merged_spares(repo: Path, path: Path, branch: str) -> None:
    """--remove-merged must spare `path` whether or not this base has the flag."""
    result = _run_audit(repo, "--remove-merged")
    if result.returncode == 2:
        # No flag on this base: the script may only refuse, never act on a guess.
        assert "USAGE" in result.stderr
    else:
        assert result.returncode == 0, result.stdout + result.stderr
    assert path.exists(), result.stdout + result.stderr
    assert branch in _git(repo, "branch", "--list", branch)


def test_new_clean_worktree_is_not_deletable(audit_repo: Path) -> None:
    pristine = _worktree(audit_repo, audit_repo.parent / "wt-pristine", "task/pristine")

    output = _audit(audit_repo)
    assert "no: at main HEAD, no work yet" in output
    assert str(pristine) not in _deletable_block(output)

    # A worktree created from main and never committed in must stay protected
    # once main moves on: it is then merged by ancestry and clean, which used to
    # be enough to call it deletable.
    _advance_main(audit_repo, "later.txt")

    output = _audit(audit_repo)
    block = _deletable_block(output)
    assert "deletable: none" in block
    assert str(pristine) not in block
    assert "no: nothing of its own in main" in output

    _assert_remove_merged_spares(audit_repo, pristine, "task/pristine")


def test_fast_forwarded_work_is_judged_by_its_reflog(audit_repo: Path) -> None:
    work = _worktree(audit_repo, audit_repo.parent / "wt-ff", "task/ff")
    (work / "ff.txt").write_text("ff\n", encoding="utf-8")
    _git(work, "add", "ff.txt")
    _git(work, "commit", "-qm", "add ff")
    _git(audit_repo, "merge", "--ff-only", "task/ff")
    _advance_main(audit_repo, "later.txt")

    # Fast-forward left the commit on main's first-parent line, so only the
    # branch reflog still says the work was done here. It counts.
    block = _deletable_block(_audit(audit_repo))
    assert "deletable: 1 worktree" in block
    assert str(work) in block

    # Without that reflog the state is indistinguishable from a branch that never
    # committed, and the audit then has to stay conservative.
    (audit_repo / ".git" / "logs" / "refs" / "heads" / "task" / "ff").unlink()

    output = _audit(audit_repo)
    block = _deletable_block(output)
    assert "deletable: none" in block
    assert str(work) not in block
    assert "no: nothing of its own in main" in output
    _assert_remove_merged_spares(audit_repo, work, "task/ff")


def test_merge_committed_worktree_is_still_deletable(audit_repo: Path) -> None:
    merged = _worktree(audit_repo, audit_repo.parent / "wt-merged", "task/merged")
    (merged / "merged.txt").write_text("merged\n", encoding="utf-8")
    _git(merged, "add", "merged.txt")
    _git(merged, "commit", "-qm", "add merged")
    _git(audit_repo, "merge", "--no-ff", "-m", "merge task/merged", "task/merged")

    block = _deletable_block(_audit(audit_repo))
    assert "deletable: 1 worktree" in block
    assert str(merged) in block

def _run_audit(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(AUDIT_SCRIPT), *args],
        cwd=repo,
        check=False,
        capture_output=True,
        text=True,
    )


def test_remove_merged_keeps_dirty_and_unmerged_worktrees(audit_repo: Path) -> None:
    repo = audit_repo
    merged = _worktree(repo, repo.parent / "wt-merged", "chore/merged")
    dirty = _worktree(repo, repo.parent / "wt-dirty", "chore/dirty")
    unmerged = _worktree(repo, repo.parent / "wt-unmerged", "chore/unmerged")

    # Distinct files: each worktree owns its own path, so the merges cannot conflict.
    (merged / "merged.txt").write_text("merged\n", encoding="utf-8")
    _git(merged, "add", "merged.txt")
    _git(merged, "commit", "-qm", "merged change")
    _git(repo, "merge", "-q", "--no-ff", "-m", "merge", "chore/merged")

    (dirty / "dirty.txt").write_text("dirty\n", encoding="utf-8")
    _git(dirty, "add", "dirty.txt")
    _git(dirty, "commit", "-qm", "dirty change")
    _git(repo, "merge", "-q", "--no-ff", "-m", "merge", "chore/dirty")
    (dirty / "dirty.txt").write_text("uncommitted\n", encoding="utf-8")

    (unmerged / "unmerged.txt").write_text("unmerged\n", encoding="utf-8")
    _git(unmerged, "add", "unmerged.txt")
    _git(unmerged, "commit", "-qm", "unmerged change")

    result = _run_audit(repo, "--remove-merged")

    assert result.returncode == 0, result.stderr
    assert f"removed {merged}" in result.stdout
    assert not merged.exists()
    assert dirty.exists()
    assert unmerged.exists()
    assert "git branch -d" in result.stdout or "removed 1 worktree" in result.stdout
    branches = _git(repo, "branch", "--list", "chore/*")
    assert "chore/merged" not in branches
    assert "chore/dirty" in branches
    assert "chore/unmerged" in branches


def test_without_the_flag_nothing_is_removed(audit_repo: Path) -> None:
    repo = audit_repo
    merged = _worktree(repo, repo.parent / "wt-merged", "chore/merged")
    (merged / "merged.txt").write_text("merged\n", encoding="utf-8")
    _git(merged, "add", "merged.txt")
    _git(merged, "commit", "-qm", "merged change")
    _git(repo, "merge", "-q", "--no-ff", "-m", "merge", "chore/merged")

    result = _run_audit(repo)

    assert result.returncode == 0, result.stderr
    assert merged.exists()
    assert "removal needs explicit approval" in result.stdout


def test_pr_creation_blocks_overlap_unless_body_records_waiver(
    audit_repo: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = _worktree(audit_repo, audit_repo.parent / "wt-a", "task/a")
    second = _worktree(audit_repo, audit_repo.parent / "wt-b", "task/b")
    third = _worktree(audit_repo, audit_repo.parent / "wt-c", "task/c")
    (first / "shared.txt").write_text("from a\n", encoding="utf-8")
    _git(first, "add", "shared.txt")
    _git(first, "commit", "-qm", "change shared file")
    (second / "shared.txt").write_text("from b\n", encoding="utf-8")

    fake_bin = audit_repo.parent / "bin"
    fake_bin.mkdir()
    fake_gh = fake_bin / "gh"
    fake_gh.write_text(
        '#!/usr/bin/env bash\n'
        '[[ "$1 $2 $3 $4 $5 $6 $7 $8 $9" == "pr create --base main --head task/a --title Test --body-file" ]] || exit 5\n'
        'cp -- "${10}" "$PR_RECEIPT"\n',
        encoding="utf-8",
    )
    fake_gh.chmod(0o755)
    receipt = audit_repo.parent / "submitted-body.md"
    monkeypatch.setenv("PR_RECEIPT", str(receipt))
    monkeypatch.setenv("PATH", f"{fake_bin}{os.pathsep}{os.environ['PATH']}")
    body = audit_repo.parent / "body.md"
    body.write_text("PR description\n", encoding="utf-8")
    create = ["bash", str(AUDIT_SCRIPT.with_name("worktree-open-pr.sh")), "Test", str(body)]

    blocked = subprocess.run(create, cwd=first, capture_output=True, text=True, check=False)
    assert blocked.returncode == 3
    assert "PATH: shared.txt" in blocked.stdout
    assert f"/{first.name}  [task/a]" in blocked.stdout
    assert f"/{second.name}  [task/b]" in blocked.stdout
    assert not receipt.exists()

    unrelated = _run_audit(third, "--check-overlap")
    assert unrelated.returncode == 0, unrelated.stdout + unrelated.stderr

    body.write_text("PR description\n\nWorktree overlap waiver: task/a before task/b for shared.txt\n",
                    encoding="utf-8")
    waived = subprocess.run(create, cwd=first, capture_output=True, text=True, check=False)
    assert waived.returncode == 0, waived.stdout + waived.stderr
    assert receipt.read_bytes() == body.read_bytes()


def test_unknown_argument_is_a_usage_error(audit_repo: Path) -> None:
    result = _run_audit(audit_repo, "--force")

    assert result.returncode == 2
    assert "USAGE" in result.stderr


def _add_origin(repo: Path) -> None:
    origin = repo.parent / "origin.git"
    subprocess.run(
        ["git", "init", "-q", "--bare", str(origin)],
        check=True,
        capture_output=True,
    )
    _git(repo, "remote", "add", "origin", str(origin))
    _git(repo, "push", "-q", "origin", "main")
    _git(repo, "fetch", "-q", "origin")


def test_merge_landed_on_origin_main_counts_while_local_main_is_behind(
    audit_repo: Path,
) -> None:
    """A stale local main must not make a merged branch look unmerged.

    The merge lands on origin/main and nothing updates the local main checkout,
    which is what happens whenever a PR is merged without a later fetch+ff. Read
    against the stale ref, the branch looks unmerged, its files look like a live
    overlap with any other owner, and PR creation is blocked for no reason.
    """
    _add_origin(audit_repo)
    merged = _worktree(audit_repo, audit_repo.parent / "wt-merged", "task/merged")
    (merged / "shared.txt").write_text("from merged\n", encoding="utf-8")
    _git(merged, "add", "shared.txt")
    _git(merged, "commit", "-qm", "change shared file")

    _git(audit_repo, "push", "-q", "origin", "task/merged:refs/heads/main")
    # Later work lands on the remote from another worktree, so origin/main keeps
    # moving while the local main checkout stays exactly where it was.
    later = _worktree(audit_repo, audit_repo.parent / "wt-later", "task/later")
    _git(later, "pull", "-q", "--ff-only", "origin", "main")
    (later / "later.txt").write_text("later\n", encoding="utf-8")
    _git(later, "add", "later.txt")
    _git(later, "commit", "-qm", "later commit")
    _git(later, "push", "-q", "origin", "task/later:refs/heads/main")
    _git(audit_repo, "fetch", "-q", "origin")
    assert _git(audit_repo, "rev-parse", "main") != _git(
        audit_repo, "rev-parse", "origin/main"
    )

    output = _audit(audit_repo)
    assert "base:       origin/main" in output
    assert str(merged) in _deletable_block(output)
    assert "BASE" in output
    assert "无重叠" in _overlap_section(output)

    preflight = _run_audit(merged, "--check-overlap")
    assert preflight.returncode == 0, preflight.stdout + preflight.stderr
    assert "PASS" in preflight.stdout

    removal = _run_audit(audit_repo, "--remove-merged")
    assert removal.returncode == 0, removal.stdout + removal.stderr
    assert not merged.exists()
    assert "task/merged" not in _git(audit_repo, "branch", "--list", "task/merged")


def test_local_merge_that_was_never_pushed_is_still_the_base(audit_repo: Path) -> None:
    """The other direction: a merge only main has must not read as unmerged."""
    _add_origin(audit_repo)
    merged = _worktree(audit_repo, audit_repo.parent / "wt-local", "task/local")
    (merged / "local.txt").write_text("local\n", encoding="utf-8")
    _git(merged, "add", "local.txt")
    _git(merged, "commit", "-qm", "add local")
    _git(audit_repo, "merge", "--no-ff", "-m", "merge task/local", "task/local")

    output = _audit(audit_repo)
    assert "base:       main" in output
    assert str(merged) in _deletable_block(output)


def test_the_supported_worktree_install_enables_the_repo_hooks(audit_repo: Path) -> None:
    """The commit hook only fires when core.hooksPath points at .githooks.

    Six commits in December 2026 removed comments the policy rejects one commit
    later, because the hook was never enabled by the path that creates worktrees:
    every clone relied on a manual `git config core.hooksPath .githooks` line in
    docs/TEST_GATE.md. The installer now sets it for the whole clone, so this test
    runs the real installer with only the package managers stubbed.
    """
    scripts = audit_repo / "scripts"
    scripts.mkdir()
    for name in ("worktree-install.sh",):
        (scripts / name).write_bytes((REPO_ROOT / "scripts" / name).read_bytes())
    (scripts / "backend-python.sh").write_text("exit 0\n", encoding="utf-8")
    (scripts / "frontend-node.sh").write_text("printf '%s\\n' \"$(pwd)/.npm-cache\"\n", encoding="utf-8")
    (audit_repo / "backend").mkdir()
    (audit_repo / "backend" / ".python-version").write_text("3.12.0\n", encoding="utf-8")
    (audit_repo / "frontend").mkdir()

    bin_dir = audit_repo.parent / "bin"
    bin_dir.mkdir()
    uv = bin_dir / "uv"
    uv.write_text(
        "#!/usr/bin/env bash\n"
        "case \"$1\" in\n"
        "  python) printf '%s\\n' /usr/bin/python3 ;;\n"
        "  cache) printf '%s\\n' \"$(pwd)/.uv-cache\" ;;\n"
        "  venv) mkdir -p \"$4/bin\"; : > \"$4/bin/python\"; chmod +x \"$4/bin/python\" ;;\n"
        "  pip) exit 0 ;;\n"
        "esac\n",
        encoding="utf-8",
    )
    uv.chmod(0o755)

    result = subprocess.run(
        ["bash", str(scripts / "worktree-install.sh"), str(audit_repo)],
        cwd=audit_repo,
        check=False,
        capture_output=True,
        text=True,
        env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"},
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert _git(audit_repo, "config", "--get", "core.hooksPath") == ".githooks"
