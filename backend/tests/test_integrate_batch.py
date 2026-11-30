from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest


SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "integrate-batch.sh"


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()


def commit(repo: Path, path: str, contents: str) -> str:
    file = repo / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(contents, encoding="utf-8")
    git(repo, "add", "--", path)
    git(repo, "commit", "-m", f"Change {path}")
    return git(repo, "rev-parse", "HEAD")


class BatchRepo:
    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root = tmp_path / "work"
        self.origin = tmp_path / "origin.git"
        self.prs: dict[str, dict] = {}
        self.checks: dict[str, list[dict]] = {}
        self.api = tmp_path / "api.json"
        monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
        monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
        monkeypatch.setenv("BATCH_TEST_API", str(self.api))

        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        gh = bin_dir / "gh"
        gh.write_text(
            """#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

assert sys.argv[1:4] == ['api', '--method', 'GET'], sys.argv
api = json.loads(Path(os.environ['BATCH_TEST_API']).read_text(encoding='utf-8'))
endpoint = sys.argv[-1].split('?', 1)[0].split('/')
if endpoint[-2] == 'pulls':
    result = api['prs'][endpoint[-1]]
elif endpoint[-1] == 'check-runs':
    result = [{'check_runs': api['checks'][endpoint[-2]]}]
elif endpoint[-1] == 'status':
    result = [{'statuses': []}]
else:
    raise AssertionError(sys.argv)
print(json.dumps(result))
""",
            encoding="utf-8",
        )
        gh.chmod(0o755)
        monkeypatch.setenv("PATH", os.pathsep.join((str(bin_dir), os.environ["PATH"])))

        self.root.mkdir()
        self.origin.mkdir()
        git(self.origin, "init", "--bare", "-b", "main")
        git(self.root, "init", "-b", "main")
        git(self.root, "config", "user.name", "Batch Test")
        git(self.root, "config", "user.email", "batch@example.test")
        commit(self.root, ".gitignore", ".logs/\n")
        commit(
            self.root,
            "scripts/verify.sh",
            'set -eu\n'
            'test "$*" = full\n'
            'echo "$*" >> .logs/gate-calls\n'
            'echo "PASS: mode=full"\n',
        )
        self.base = commit(self.root, "shared.md", "base\n")
        git(self.root, "remote", "add", "origin", str(self.origin))
        git(self.root, "push", "origin", "main")
        git(self.root, "switch", "-c", "task")

    def pr(self, number: int, files: dict[str, str], conclusion: str = "success") -> str:
        git(self.root, "switch", "--detach", self.base)
        for path, contents in files.items():
            head = commit(self.root, path, contents)
        git(self.root, "push", "origin", f"{head}:refs/pull/{number}/head")
        git(self.root, "switch", "task")
        self.prs[str(number)] = {
            "state": "open", "draft": False, "base": {"ref": "main"},
            "head": {"sha": head}, "user": {"login": f"owner-{number}"},
        }
        self.checks[head] = [{"name": "backend", "status": "completed", "conclusion": conclusion}]
        return head

    def run(self, *args: str) -> subprocess.CompletedProcess[str]:
        self.api.write_text(json.dumps({"prs": self.prs, "checks": self.checks}), encoding="utf-8")
        result = subprocess.run(
            ["bash", str(SCRIPT), *args], cwd=self.root, check=False,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=30,
        )
        print(result.stdout, end="")
        return result

    def branch(self) -> str:
        return git(self.root, "branch", "--show-current")

    def integration_branches(self) -> str:
        return git(self.root, "for-each-ref", "--format=%(refname:short)", "refs/heads/integration/")


@pytest.fixture
def batch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> BatchRepo:
    return BatchRepo(tmp_path, monkeypatch)


def test_merges_green_prs_in_number_order_and_runs_full_once(batch: BatchRepo) -> None:
    first = batch.pr(2, {"alpha.md": "alpha\n"})
    second = batch.pr(10, {"beta.md": "beta\n", "gamma.md": "gamma\n"}, "skipped")
    third = batch.pr(11, {"delta.md": "delta\n"})

    dry_run = batch.run("--dry-run", "11", "10", "2")
    assert dry_run.returncode == 0
    assert "DRY-RUN PASS：预检通过，PR 合并顺序 2 10 11" in dry_run.stdout
    assert batch.integration_branches() == ""
    assert batch.branch() == "task"

    result = batch.run("11", "10", "2")
    assert result.returncode == 0
    branch = batch.branch()
    verified = git(batch.root, "rev-parse", "HEAD")
    assert branch.startswith("integration/")
    assert git(batch.root, "log", "--first-parent", "--format=%s", f"{batch.base}..HEAD").splitlines() == [
        "Merge pull request #11", "Merge pull request #10", "Merge pull request #2",
    ]
    for commit_sha in (first, second, third):
        git(batch.root, "merge-base", "--is-ancestor", commit_sha, verified)
    assert (batch.root / ".logs/gate-calls").read_text(encoding="utf-8") == "full\n"
    assert "已合并 PR：#2 (1 个提交) #10 (2 个提交) #11 (1 个提交)" in result.stdout
    assert f"集成候选：{verified}" in result.stdout
    assert f"验证基线：{batch.base}" in result.stdout
    assert "通过 GitHub PR 交付集成候选" in result.stdout
    assert git(batch.origin, "rev-parse", "main") == batch.base
    assert git(batch.root, "rev-parse", "main") == batch.base

    assert batch.run("--clean", "main", "--abandon").returncode != 0
    assert batch.run("--clean", branch, "--abandon").returncode != 0
    git(batch.root, "switch", "task")
    assert batch.run("--clean", branch).returncode != 0
    git(batch.root, "push", "origin", f"{verified}:refs/heads/main")
    assert batch.run("--clean", branch).returncode == 0
    assert batch.integration_branches() == ""
    assert batch.branch() == "task"
    assert git(batch.root, "rev-parse", "main") == batch.base


def test_overlapping_prs_reject_the_entire_batch(batch: BatchRepo) -> None:
    batch.pr(1, {"shared.md": "first\n"})
    batch.pr(2, {"shared.md": "second\n"})
    batch.pr(3, {"independent.md": "third\n"})

    result = batch.run("3", "1", "2")
    assert result.returncode != 0
    assert "PR #1 与 PR #2 改动文件重叠：shared.md" in result.stdout
    assert "整批停止，未创建集成分支" in result.stdout
    assert batch.integration_branches() == ""
    assert batch.branch() == "task"
    assert not (batch.root / ".logs/gate-calls").exists()


def test_conflict_between_disjoint_paths_stops_on_integration_branch(batch: BatchRepo) -> None:
    first = batch.pr(1, {"topic": "file\n"})
    second = batch.pr(2, {"topic/note.md": "directory\n"})
    third = batch.pr(3, {"independent.md": "third\n"})
    assert batch.run("--dry-run", "1", "2", "3").returncode == 0

    result = batch.run("3", "2", "1")
    assert result.returncode != 0
    assert batch.branch().startswith("integration/")
    assert git(batch.root, "rev-parse", "HEAD^2") == first
    assert git(batch.root, "rev-parse", "MERGE_HEAD") == second
    assert not (batch.root / "independent.md").exists()
    assert not (batch.root / ".logs/gate-calls").exists()
    assert any(
        "冲突文件 topic~" in line and "@owner-1" in line and "@owner-2" in line
        for line in result.stdout.splitlines()
    )
    assert "集成停止：PR #2 合并失败" in result.stdout
    assert "门禁耗时：未执行" in result.stdout
    assert git(batch.root, "diff", "--name-only", "--diff-filter=U").startswith("topic~")
    assert git(batch.origin, "rev-parse", "main") == batch.base

    branch = batch.branch()
    git(batch.root, "merge", "--abort")
    git(batch.root, "switch", "task")
    assert batch.run("--clean", branch, "--abandon").returncode == 0
    assert batch.integration_branches() == ""
    assert git(batch.root, "rev-parse", "main") == batch.base


def test_rejects_non_green_ci_and_conflicts_with_current_remote_main(batch: BatchRepo) -> None:
    unverified = batch.pr(1, {"alpha.md": "alpha\n"}, "failure")
    batch.pr(2, {"shared.md": "PR edit\n"})
    unchecked = batch.pr(3, {"no-checks.md": "no checks\n"})
    batch.checks[unchecked] = []
    git(batch.root, "switch", "--detach", batch.base)
    remote_main = commit(batch.root, "shared.md", "new main edit\n")
    git(batch.root, "push", "origin", f"{remote_main}:refs/heads/main")
    git(batch.root, "switch", "task")

    result = batch.run("1", "2", "3")
    assert result.returncode != 0
    assert "拒绝 PR #1：CI 未全绿" in result.stdout
    assert "backend: failure" in result.stdout
    assert "拒绝 PR #2：与 origin/main 合并失败" in result.stdout
    assert "shared.md" in result.stdout
    assert "拒绝 PR #3：CI 未全绿" in result.stdout
    assert "没有 CI 检查记录" in result.stdout
    assert unverified != remote_main
    assert git(batch.root, "rev-parse", "main") == batch.base
    assert batch.integration_branches() == ""


def test_gate_failure_keeps_branch_and_names_check_and_log(batch: BatchRepo) -> None:
    batch.pr(1, {"scripts/verify.sh": 'echo "FAIL: backend suite"\nexit 7\n'})

    result = batch.run("1")
    assert result.returncode == 7
    branch = batch.branch()
    assert branch.startswith("integration/")
    log = batch.root / ".logs/verify" / f"{branch.split('/')[1]}-batch.log"
    assert str(log) in result.stdout
    assert "FAIL: backend suite" in log.read_text(encoding="utf-8")
    assert "git push origin" not in result.stdout
    assert git(batch.origin, "rev-parse", "main") == batch.base
