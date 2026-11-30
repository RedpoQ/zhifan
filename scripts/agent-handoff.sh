#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 1 || -z $1 ]]; then
  echo '用法：scripts/agent-handoff.sh <terminal>' >&2
  exit 2
fi

if [[ $1 == wsl/* ]]; then
  hc_cmd=hc.exe
elif command -v hc >/dev/null; then
  hc_cmd=hc
elif [[ -n ${HOME:-} && -x $HOME/.local/bin/hc ]]; then
  hc_cmd=$HOME/.local/bin/hc
else
  hc_cmd=hc.exe
fi

exec python3 - "$hc_cmd" "$1" <<'PY'
from collections import deque
import json
from pathlib import Path
import subprocess
import sys


def git(cwd, *args):
    return subprocess.check_output(
        ["git", "--no-optional-locks", "--no-lazy-fetch", "-C", cwd, *args],
        text=True, errors="replace",
    ).removesuffix("\n")


hc, address = sys.argv[1:]
try:
    result = subprocess.run(
        [hc, "get", "--json", "--", address], capture_output=True, text=True, check=False,
    )
    if result.returncode:
        error = json.loads(result.stderr or result.stdout).get("error", {})
        if error.get("kind") == "not_found":
            sys.exit(f"错误：终端不存在（{address}）")
        sys.exit(f"错误：无法读取终端 {address}（{error.get('message', result.returncode)}）")
    terminal = json.loads(result.stdout)
    cwd = terminal.get("cwd")
    if not cwd or not Path(cwd).is_absolute() or not Path(cwd).is_dir():
        sys.exit(f"错误：终端 {address} 的 cwd 在本机不可访问（{cwd}）")

    root = Path(git(cwd, "rev-parse", "--show-toplevel"))
    branch = git(root, "rev-parse", "--abbrev-ref", "HEAD")
    sha, tree = git(root, "rev-parse", "HEAD", "HEAD^{tree}").splitlines()
    base = git(root, "rev-parse", "--verify", "refs/heads/main")
    commits = git(root, "log", "--no-show-signature", "--oneline", f"{base}..{sha}").splitlines()
    dirty = git(
        root, "-c", "core.fsmonitor=false", "status", "--porcelain=v1", "--untracked-files=all",
    )
    entries = dirty.split("\n") if dirty else []

    status = terminal.get("status") or {}
    print(f"终端：{terminal.get('address', address)} state={terminal.get('state', '未知')} "
          f"status={status.get('state', '未报告')}")
    print(f"worktree：{root}")
    print(f"分支：{branch}\nHEAD：{sha}\ntree：{tree}\nmain：{base}")
    print(f"相对 main 的提交（{len(commits)}）")
    for commit in commits:
        print(f"  {commit}")
    print(f"脏文件（{len(entries)}，最多显示 20 条）")
    for entry in entries[:20]:
        print(f"  {entry}")

    logs = (log for log in (root / ".logs/verify").glob("*.log") if log.is_file())
    latest = max(logs, key=lambda log: (log.stat().st_mtime_ns, log.name), default=None)
    if latest:
        print(f"最近验证日志：{latest}（末 15 行）")
        with latest.open(errors="replace") as log:
            for line in deque(log, maxlen=15):
                print("  " + line.rstrip("\n"))
    else:
        print("最近验证日志：无 .logs/verify/*.log")

    if entries:
        verdict = "有脏文件不能收"
    elif not commits:
        verdict = "没有提交不能收"
    else:
        verdict = "可以收"
    print(f"结论：{verdict}")
except (OSError, ValueError, subprocess.CalledProcessError) as error:
    sys.exit(f"错误：无法读取终端 {address} 的交付事实（{error}）")
PY
