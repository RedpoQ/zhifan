import json
import os
from pathlib import Path
import subprocess

import pytest


SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


def git(repo, *args, env=None):
    return subprocess.check_output(["git", *args], cwd=repo, text=True, env=env).strip()


def run_script(repo, script, *args, env=None):
    return subprocess.run(
        ["bash", str(SCRIPTS / script), *args],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )


@pytest.fixture
def repo(tmp_path):
    repo = tmp_path / "working tree"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.name", "Dev Loop Test")
    git(repo, "config", "user.email", "dev-loop@example.invalid")
    git(repo, "config", "commit.gpgsign", "false")
    git(repo, "config", "core.hooksPath", "/dev/null")
    (repo / ".gitignore").write_text(".logs/\n", encoding="utf-8")
    (repo / "before").mkdir()
    (repo / "before" / "move.txt").write_text("keep this line\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "initial")
    git(repo, "switch", "-qc", "chore/dev-loop-test")
    return repo


@pytest.fixture
def herdr_env(tmp_path, repo):
    # Only Herdr is stubbed. The scripts see a real repo, index, and commit history.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    hc = bin_dir / "hc"
    hc.write_text(
        "#!/usr/bin/env bash\n"
        '[[ "$1 $2 $3" == "get --json --" ]] || exit 2\n'
        'if [[ "$4" == t-test ]]; then\n'
        '  printf "%s\\n" "$DEV_LOOP_TERMINAL"\n'
        "else\n"
        "  echo '{\"error\":{\"kind\":\"not_found\"}}' >&2\n"
        "  exit 1\n"
        "fi\n",
        encoding="utf-8",
    )
    hc.chmod(0o755)
    return {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "DEV_LOOP_TERMINAL": json.dumps({
            "address": "t-test", "state": "live", "status": {"state": "done"},
            "cwd": str(repo / "before"),
        }),
    }


def test_handoff_reports_delivery_and_latest_log(repo, herdr_env):
    git(repo, "commit", "--allow-empty", "-qm", "deliver work")
    logs = repo / ".logs" / "verify"
    logs.mkdir(parents=True)
    newer = logs / "a-newer.log"
    newer.write_text("".join(f"run line {i:02d}\n" for i in range(1, 21)), encoding="utf-8")
    older = logs / "z-older.log"
    older.write_text("previous attempt\n", encoding="utf-8")
    os.utime(older, (1, 1))
    index = repo / ".git" / "index"
    before = (index.read_bytes(), index.stat().st_mtime_ns)

    result = run_script(repo, "agent-handoff.sh", "t-test", env=herdr_env)

    assert result.returncode == 0, result.stderr
    assert "state=live status=done" in result.stdout
    assert f"worktree：{repo}" in result.stdout
    assert "分支：chore/dev-loop-test" in result.stdout
    assert "相对 main 的提交（1）" in result.stdout
    assert "deliver work" in result.stdout
    assert "脏文件（0，" in result.stdout
    assert str(newer) in result.stdout
    assert "run line 05" not in result.stdout
    assert "run line 06" in result.stdout
    assert "run line 20" in result.stdout
    assert result.stdout.splitlines()[-1] == "结论：可以收"
    assert (index.read_bytes(), index.stat().st_mtime_ns) == before


def test_handoff_reports_no_commits_and_caps_dirty_list(repo, herdr_env):
    clean = run_script(repo, "agent-handoff.sh", "t-test", env=herdr_env)
    assert clean.returncode == 0, clean.stderr
    assert "最近验证日志：无" in clean.stdout
    assert clean.stdout.splitlines()[-1] == "结论：没有提交不能收"

    for number in range(21):
        (repo / f"dirty-{number:02d}").touch()
    dirty = run_script(repo, "agent-handoff.sh", "t-test", env=herdr_env)
    assert dirty.returncode == 0, dirty.stderr
    assert "脏文件（21，" in dirty.stdout
    assert "?? dirty-19" in dirty.stdout
    assert "dirty-20" not in dirty.stdout
    assert dirty.stdout.splitlines()[-1] == "结论：有脏文件不能收"


def test_handoff_fails_for_unknown_terminal(repo, herdr_env):
    result = run_script(repo, "agent-handoff.sh", "t-missing", env=herdr_env)
    assert result.returncode != 0
    assert "终端不存在（t-missing）" in result.stderr


def test_pr_body_reports_committed_diff_from_the_merge_base(repo):
    (repo / "after space").mkdir()
    git(repo, "mv", "before/move.txt", "after space/move.txt")
    (repo / "root.txt").write_text("first\nsecond\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "move file and add two lines")
    git(repo, "switch", "-q", "main")
    (repo / "main-only.txt").write_text("main moved\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "main moved")
    git(repo, "switch", "-q", "chore/dev-loop-test")
    (repo / "root.txt").write_text("still editing\n", encoding="utf-8")

    result = run_script(repo, "pr-body.sh", "chore", "261")

    assert result.returncode == 0, result.stderr
    assert "Issue #261（chore）" in result.stdout
    assert "2 个文件，新增 2 行，删除 0 行" in result.stdout
    assert "涉及目录：`.`、`after space`、`before`" in result.stdout
    assert "提交列表（1）" in result.stdout
    assert "move file and add two lines" in result.stdout
    assert "main moved" not in result.stdout
    for text in ("## 验证证据", "用例数", "耗时", "退出码", "## 已知缺口", "## 需要主代理决策的事"):
        assert text in result.stdout


def test_pr_body_handles_empty_diff_and_rejects_bad_arguments(repo):
    for change_type in ("feat", "fix", "refactor", "chore", "test", "docs"):
        result = run_script(repo, "pr-body.sh", change_type, "261")
        assert result.returncode == 0, result.stderr
        assert "0 个文件，新增 0 行，删除 0 行" in result.stdout
        assert "提交列表（0）" in result.stdout
    assert run_script(repo, "pr-body.sh", "unknown", "261").returncode == 2
    assert run_script(repo, "pr-body.sh", "chore", "#261").returncode == 2


def test_task_brief_reads_current_file_history_baseline_tests_and_owner(repo):
    app = repo / "backend" / "app"
    app.mkdir(parents=True)
    tracked = app / "owned.py"
    tracked.write_text("first\n", encoding="utf-8")
    git(repo, "add", ".")
    old_date = "2000-01-01T00:00:00Z"
    git(repo, "commit", f"--date={old_date}", "-qm", "outside the 90-day window",
        env={**os.environ, "GIT_COMMITTER_DATE": old_date})
    tracked.write_text("first\nrecent edit\n", encoding="utf-8")
    git(repo, "commit", "-qam", "within the 90-day window")
    tracked.write_text("first\n\nlast without newline", encoding="utf-8")
    (app / "test_owned.py").touch()
    (app / "unknown.py").touch()
    baseline_dir = repo / "backend" / "tests"
    baseline_dir.mkdir()
    (baseline_dir / "architecture_baseline_g11.json").write_text('{"app/owned.py": 900}', encoding="utf-8")
    docs = repo / "docs"
    docs.mkdir()
    (docs / "ARCHITECTURE_CONTRACT.md").write_text(
        "## 2. 模块所有权表\n\n### 2.1 后端\n\n"
        "| 模块 | 职责 | 拥有的状态 | 公共接口 | 路径 |\n"
        "| 已声明的域 | 实现 | 状态 | 函数 | `app/other.py`、`owned.py` |\n"
        "## 3. 依赖方向\n",
        encoding="utf-8",
    )

    result = run_script(repo, "task-brief.sh", str(tracked), "backend/app/unknown.py")

    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith("## 背景事实（已测，别重做）\n")
    assert "`backend/app/owned.py`" in result.stdout
    assert "物理行数：3 行。近 90 天改动：1 次" in result.stdout
    assert "G11：已登记（基线 900 行）" in result.stdout
    assert "同目录测试：`backend/app/test_owned.py`" in result.stdout
    assert "所有者：已声明的域" in result.stdout
    assert "`backend/app/unknown.py`" in result.stdout
    assert "G11：未登记" in result.stdout
    assert "所有者：未声明" in result.stdout
    assert run_script(repo, "task-brief.sh", "missing.py").returncode != 0
