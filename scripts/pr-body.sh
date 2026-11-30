#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 2 || ! $1 =~ ^(feat|fix|refactor|chore|test|docs)$ || ! $2 =~ ^[1-9][0-9]*$ ]]; then
  echo '用法：scripts/pr-body.sh <feat|fix|refactor|chore|test|docs> <issue-number>' >&2
  exit 2
fi

exec python3 - "$@" <<'PY'
import os
from pathlib import PurePosixPath
import subprocess
import sys


def git(*args):
    return subprocess.check_output(["git", "--no-optional-locks", "--no-lazy-fetch", *args])


def diff_stats(records):
    files = added = deleted = binary = 0
    directories = set()
    fields = iter(records.split(b"\0")[:-1])
    for field in fields:
        insertions, deletions, path = field.split(b"\t", 2)
        # With -z, a rename has an empty path field followed by both paths.
        paths = (path,) if path else (next(fields), next(fields))
        directories.update(str(PurePosixPath(os.fsdecode(name)).parent) for name in paths)
        files += 1
        if insertions == b"-":
            binary += 1
        else:
            added += int(insertions)
            deleted += int(deletions)
    return files, added, deleted, binary, sorted(directories)


change_type, issue = sys.argv[1:]
try:
    head = git("rev-parse", "--verify", "HEAD").decode().strip()
    base = git("merge-base", "refs/heads/main", head).decode().strip()
    commits = git("log", "--no-show-signature", "--format=%h %s", f"{base}..{head}").decode(
        errors="replace",
    ).splitlines()
    files, added, deleted, binary, directories = diff_stats(
        git("diff", "--no-ext-diff", "--no-textconv", "--find-renames", "--numstat", "-z", base, head),
    )
except (OSError, subprocess.CalledProcessError) as error:
    sys.exit(f"错误：无法读取本地 main 与 HEAD 的候选差异（{error}）")

print(f"关联 Issue #{issue}（{change_type}）")
print("\n## 改动范围\n")
print(f"- 候选范围 `{base}..{head}`")
print(f"- Diff 统计：{files} 个文件，新增 {added} 行，删除 {deleted} 行" +
      (f"（含 {binary} 个二进制文件）" if binary else ""))
print("- 涉及目录：" + ("、".join(f"`{directory}`" for directory in directories) or "无"))
print(f"\n## 提交列表（{len(commits)}）\n")
for commit in commits or ["无提交"]:
    print(f"- {commit}")
print("""
## 验证证据

- <贴实际命令、选中的 job 或用例、用例数（通过、失败、跳过）、耗时、退出码与日志路径>
- <未执行或被阻塞时标 `NOT RUN` 或 `BLOCKED` 并写原因>

## 已知缺口

- <未验证项或残留风险。没有就写「无」>

## 需要主代理决策的事

- <写出待决事项。没有就写「无」>""")
PY
