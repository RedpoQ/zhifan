#!/usr/bin/env bash
set -euo pipefail

if [[ $# == 0 ]]; then
  echo '用法：scripts/task-brief.sh [--issue <number>] [path...]' >&2
  exit 2
fi

exec python3 - "$@" <<'PY'
import argparse
from fnmatch import fnmatchcase
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys


BASELINE = Path("backend/tests/architecture_baseline_g11.json")
CONTRACT = Path("docs/ARCHITECTURE_CONTRACT.md")
TEST_PATTERNS = ("test_*.py", "*_test.py", "*.test.*", "*.spec.*", "*_test.go", "*_test.rs")


def git(*args):
    return subprocess.check_output(
        ["git", "--no-optional-locks", "--no-lazy-fetch", *args], text=True,
    ).removesuffix("\n")


def ownership_paths(contract):
    section = re.search(r"^## 2\. .*?\n(.*?)(?=^## |\Z)", contract, re.M | re.S)
    if not section:
        return
    for line in section[1].splitlines():
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if cells[0] in {"模块", "边界", "---"} or len(cells) not in {4, 5}:
            continue
        path_cell = re.sub(r"（[^）]*）", "", cells[-1])
        parent = None
        for token in re.findall(r"`([^`]+)`", path_cell):
            if token.startswith("app/"):
                token = f"backend/{token}"
            elif token.startswith("src/"):
                token = f"frontend/{token}"
            if "/" in token:
                parent = PurePosixPath(token).parent
            elif parent is not None and PurePosixPath(token).suffix:
                token = str(parent / token)
            else:
                continue
            yield cells[0], token


def declared_owners(relative, declarations):
    # Specific file declarations take precedence over their broader module directories.
    matches = []
    for owner, pattern in declarations:
        if relative == pattern:
            matches.append((2, len(pattern), owner))
        elif (pattern.endswith("/") and relative.startswith(pattern)) or (
            "*" in pattern and PurePosixPath(relative).parent == PurePosixPath(pattern).parent
            and fnmatchcase(relative, pattern)
        ):
            matches.append((1, len(pattern.rstrip("/*")), owner))
    if not matches:
        return "未声明"
    specificity = max(match[:2] for match in matches)
    return "、".join(dict.fromkeys(owner for rank, length, owner in matches if (rank, length) == specificity))


def issue_facts(root, issue, paths):
    refs = git("-C", root, "for-each-ref", "--format=%(refname)%09%(objectname)",
               "refs/heads", "refs/remotes").splitlines()
    tips = dict(ref.split("\t", 1) for ref in refs)
    base = tips.get("refs/remotes/origin/main") or tips.get("refs/heads/main")
    print(f"## Issue #{issue} 的既有提交与候选\n")
    if base is None:
        print("本地缺少 origin/main 和 main，无法计算候选差异。\n")
        return

    merged = git("-C", root, "log", "-8", "--no-merges", "--format=%h %s",
                 "--extended-regexp", f"--grep=#{issue}([^[:digit:]]|$)", base)
    if merged:
        print(f"主线已有提交（基线 `{base[:12]}`）")
        for line in merged.splitlines():
            print(f"- {line}")
        print()

    issue_token = re.compile(rf"(?:^|[-/_]){issue}(?:[-/_]|$)")
    candidates = {}
    for ref, sha in tips.items():
        name = ref.removeprefix("refs/heads/").removeprefix("refs/remotes/")
        if issue_token.search(name):
            candidates.setdefault(sha, []).append(name)
    found = False
    for sha, names in candidates.items():
        behind, ahead = git("-C", root, "rev-list", "--left-right", "--count", f"{base}...{sha}").split()
        if ahead == "0":
            continue
        found = True
        files = git("-C", root, "diff", "--name-only", "-z", f"{base}...{sha}").split("\0")
        overlap = sorted(set(files) & set(paths)) if paths else [path for path in files if path]
        print(f"- 未合入候选 `{', '.join(names)}` @ `{sha[:12]}`，独有 {ahead} 提交，落后主线 {behind} 提交")
        print("  - " + ("与拟改范围重叠" if paths else "候选改动") + "：" +
              ("、".join(f"`{path}`" for path in overlap) or "无文件重叠"))
    if not found:
        print("本地 refs 中未发现按 Issue 编号命名的未合入候选。")
    print()


parser = argparse.ArgumentParser(prog="scripts/task-brief.sh")
parser.add_argument("--issue", type=int)
parser.add_argument("paths", nargs="*")
args = parser.parse_args()
if (args.issue is not None and args.issue < 1) or not (args.issue or args.paths):
    parser.error("提供有效的 --issue 或至少一个文件")

try:
    root = Path(git("rev-parse", "--show-toplevel"))
    g11 = json.loads((root / BASELINE).read_text(encoding="utf-8"))
    declarations = list(ownership_paths((root / CONTRACT).read_text(encoding="utf-8")))
    cards = []
    paths = []
    for argument in args.paths:
        path = Path(argument).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            sys.exit(f"错误：不是当前工作树内的文件（{argument}）")
        relative = path.relative_to(root).as_posix()
        paths.append(relative)
        with path.open("rb") as source:
            lines = sum(1 for _ in source)
        history = git("-C", root, "--literal-pathspecs", "log", "--no-show-signature", "--follow",
                      "--since-as-filter=90.days", "--format=%H", "--", relative)
        baseline = g11.get(relative.removeprefix("backend/")) if relative.startswith("backend/") else None
        registered = f"已登记（基线 {baseline} 行）" if baseline is not None else "未登记"
        tests = sorted(
            sibling.relative_to(root).as_posix() for sibling in path.parent.iterdir()
            if sibling.is_file() and any(fnmatchcase(sibling.name, pattern) for pattern in TEST_PATTERNS)
        )
        cards.append("\n".join([
            f"- `{relative}`",
            f"  - 物理行数：{lines} 行。近 90 天改动：{len(history.splitlines())} 次（`git log --follow`）",
            f"  - G11：{registered}（`{BASELINE}`）",
            "  - 同目录测试：" + ("、".join(f"`{test}`" for test in tests) or "无"),
            f"  - 所有者：{declared_owners(relative, declarations)}（`{CONTRACT}` §2）",
        ]))
    if args.issue:
        issue_facts(root, args.issue, paths)
except (OSError, ValueError, subprocess.CalledProcessError) as error:
    sys.exit(f"错误：无法读取背景事实（{error}）")

if cards:
    print("## 背景事实（已测，别重做）\n")
    print("\n\n".join(cards))
PY
