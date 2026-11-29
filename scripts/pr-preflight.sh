#!/usr/bin/env bash
# Run before pushing or opening a PR. CI passes the real PR head explicitly.
set -euo pipefail

candidate=HEAD
if [[ $# -eq 2 && "$1" == --head ]]; then
  candidate="$2"
elif [[ $# -ne 0 ]]; then
  echo "USAGE: bash scripts/pr-preflight.sh [--head <commit>]" >&2
  exit 2
fi

if ! head="$(git rev-parse --verify --quiet --end-of-options "${candidate}^{commit}")"; then
  echo "BLOCKED: 无法读取候选提交 $candidate。请在任务 worktree 内检查提交是否存在。" >&2
  exit 1
fi

if ! git fetch --quiet --no-tags origin refs/heads/main:refs/remotes/origin/main; then
  echo "BLOCKED: 无法刷新 origin/main。请检查远端连接后重试。" >&2
  exit 1
fi

if git merge-base --is-ancestor origin/main "$head"; then
  echo "PASS: 候选提交 $head 已包含最新 origin/main。"
  exit 0
else
  ancestor_status=$?
fi

if [[ "$ancestor_status" -ne 1 || "$(git rev-parse --is-shallow-repository)" == true ]]; then
  echo "BLOCKED: 无法核对完整的提交历史。若为浅克隆，请先执行 git fetch --unshallow origin。" >&2
  exit 1
fi

behind="$(git rev-list --count "$head..origin/main")"
{
  echo "BLOCKED: 分支落后 main $behind 个提交，先 git merge origin/main。"
  echo "候选提交 $head 缺少以下提交："
  git log --format='  %h %s' "$head..origin/main"
} >&2
exit 1
