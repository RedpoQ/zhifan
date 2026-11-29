#!/usr/bin/env bash
# Run before pushing or opening a PR. CI passes the PR head and base branch.
set -euo pipefail

usage() {
  echo "USAGE: bash scripts/pr-preflight.sh [--head <commit>] [--base <branch>]" >&2
  exit 2
}

candidate=HEAD
base=main
while [[ $# -gt 0 ]]; do
  case "$1" in
    --head)
      [[ $# -ge 2 ]] || usage
      candidate="$2"
      ;;
    --base)
      base="${2-}"
      if [[ -z "$base" || "$base" == -* || "$base" == */* ]] ||
        ! git check-ref-format "refs/heads/$base"; then
        echo "BLOCKED: --base 需要有效的分支名，不能以 - 开头或包含空格和路径分隔符。" >&2
        exit 1
      fi
      ;;
    *) usage ;;
  esac
  shift 2
done

if ! head="$(git rev-parse --verify --quiet --end-of-options "${candidate}^{commit}")"; then
  echo "BLOCKED: 无法读取候选提交 $candidate。请在任务 worktree 内检查提交是否存在。" >&2
  exit 1
fi

base_ref="refs/remotes/origin/$base"
if ! git fetch --quiet --no-tags origin "refs/heads/$base:$base_ref"; then
  echo "BLOCKED: 无法刷新 origin/$base。请检查远端连接后重试。" >&2
  exit 1
fi

if git merge-base --is-ancestor "$base_ref" "$head"; then
  echo "PASS: 候选提交 $head 已包含最新 origin/$base。"
  exit 0
else
  ancestor_status=$?
fi

if [[ "$ancestor_status" -ne 1 || "$(git rev-parse --is-shallow-repository)" == true ]]; then
  echo "BLOCKED: 无法核对完整的提交历史。若为浅克隆，请先执行 git fetch --unshallow origin。" >&2
  exit 1
fi

behind="$(git rev-list --count "$head..$base_ref")"
{
  echo "BLOCKED: 分支落后 $base $behind 个提交，先 git merge origin/$base。"
  echo "候选提交 $head 缺少以下提交："
  git log --format='  %h %s' "$head..$base_ref"
} >&2
exit 1
