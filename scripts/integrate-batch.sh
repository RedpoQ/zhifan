#!/usr/bin/env bash
set -euo pipefail

usage() {
  echo 'Usage: bash scripts/integrate-batch.sh [--dry-run] <pr-number...>' >&2
  echo '       bash scripts/integrate-batch.sh --clean <integration-branch> [--abandon]' >&2
  exit 2
}

fail() {
  printf 'BLOCKED: %s\n' "$*" >&2
  exit 1
}

fetch_commit() {
  git cat-file -e "$1^{commit}" 2>/dev/null && return
  git fetch --no-tags --no-write-fetch-head --no-auto-maintenance --refmap= origin "$1" &&
    git cat-file -e "$1^{commit}"
}

clean() {
  [[ $# == 1 || ( $# == 2 && $2 == --abandon ) ]] || usage
  local branch=$1 ref="refs/heads/$1" tip checkout main
  [[ $branch =~ ^integration/[0-9]{8}T[0-9]{6}Z-[0-9]+$ ]] ||
    fail "清理目标必须是脚本生成的集成分支名：$branch"
  if git symbolic-ref -q "$ref" >/dev/null; then
    fail "清理目标是符号引用：$branch"
  fi
  tip=$(git show-ref --hash --verify "$ref") || fail "集成分支不存在：$branch"
  checkout=$(git for-each-ref --format='%(worktreepath)' "$ref")
  [[ -z $checkout ]] || fail "集成分支仍在 worktree 中使用：$checkout。请先结束合并并切回原分支。"
  if [[ $# == 1 ]]; then
    main=$(git ls-remote --exit-code --refs origin refs/heads/main) || fail '无法核对远端 main'
    main=${main%%$'\t'*}
    fetch_commit "$main" || fail '无法读取远端 main 提交'
    git merge-base --is-ancestor "$tip" "$main" ||
      fail "$branch ($tip) 尚未进入 origin/main。明确放弃时加 --abandon。"
  fi
  git update-ref --no-deref -d "$ref" "$tip"
  printf '已清理 %s (%s)\n' "$branch" "$tip"
}

ci_problems() {
  local commit_endpoint="$api/commits/$1" checks statuses
  checks=$(gh api --method GET --paginate --slurp "$commit_endpoint/check-runs?filter=latest&per_page=100") || return 1
  statuses=$(gh api --method GET --paginate --slurp "$commit_endpoint/status?per_page=100") || return 1
  jq -rn --argjson checks "$checks" --argjson statuses "$statuses" '
    ([$checks[].check_runs[] | {
      name, result: (if .status == "completed" then .conclusion else .status end)
    }] + [$statuses[].statuses[] | {name: .context, result: .state}]) as $all
    | if ($all | length) == 0 then "没有 CI 检查记录"
      else $all[] | select(.result != "success" and .result != "skipped")
      | "\(.name): \(.result // "unknown")"
      end'
}

# Git quotes unusual paths consistently in both name-only lists. Disable rename
# detection so that both sides of a rename participate in the overlap check.
changed_paths() {
  git -c core.quotePath=true diff --name-only --no-renames "$@"
}

conflict_owners() {
  local path=$1 pr=$2 owned other last owners="PR #$pr (@${authors[$pr]})"
  local original=${path%~*}
  for owned in "${!path_pr[@]}"; do
    other=${path_pr[$owned]}
    [[ ${merged_pr[$other]+yes} ]] || continue
    # Directory/file conflicts can move the file to <path>~<side>.
    if [[ $path == "$owned" || $path == "$owned/"* || $owned == "$path/"* ||
          $original == "$owned" || $owned == "$original/"* ]]; then
      owners+=", PR #$other (@${authors[$other]})"
      break
    fi
  done
  if [[ $owners != *,* ]]; then
    last=$(git log -1 --format='%an' "$base" -- ":(literal)$path")
    [[ -z $last ]] || owners+=", main 上次修改者 $last"
  fi
  printf '冲突文件 %s | 建议由 %s 处理\n' "$path" "$owners" >&2
}

summary() {
  printf '已合并 PR：%s\n集成分支：%s\n门禁耗时：%s\n' "${merged[*]:-无}" "$branch" "$gate_time"
}

[[ $# -gt 0 ]] || usage
cd -- "$(git rev-parse --show-toplevel)"
if [[ $1 == --clean ]]; then
  shift
  clean "$@"
  exit
fi

dry_run=false
if [[ $1 == --dry-run ]]; then
  dry_run=true
  shift
fi
[[ $# -gt 0 ]] || usage

declare -A requested=() refs=() heads=() authors=() counts=() path_pr=() merged_pr=()
for pr in "$@"; do
  [[ $pr =~ ^[1-9][0-9]*$ ]] || usage
  [[ ! ${requested[$pr]+yes} ]] || fail "重复的 PR 编号：#$pr"
  requested[$pr]=1
done
mapfile -t prs < <(printf '%s\n' "$@" | sort -n)
command -v gh >/dev/null || fail '需要 GitHub CLI (gh)'
command -v jq >/dev/null || fail '需要 jq'
api='repos/{owner}/{repo}'

if ! $dry_run; then
  current=$(git symbolic-ref --quiet --short HEAD) || fail '请从任务分支启动集成'
  [[ $current != main && $current != integration/* ]] || fail '请从任务分支启动集成'
  worktree_status=$(git status --porcelain) || fail '无法核对工作区状态'
  [[ -z $worktree_status ]] || fail '集成需要干净的工作区'
fi

ref_names=(refs/heads/main)
for pr in "${prs[@]}"; do ref_names+=("refs/pull/$pr/head"); done
remote_refs=$(git ls-remote --exit-code --refs origin "${ref_names[@]}") || fail '无法读取 origin 引用'
while IFS=$'\t' read -r sha ref; do refs[$ref]=$sha; done <<< "$remote_refs"
base=${refs[refs/heads/main]:-}
[[ -n $base ]] && fetch_commit "$base" || fail '无法读取 origin/main 提交'
printf 'origin/main %s\n' "$base"

rejected=0
reject() {
  printf '拒绝 %s\n' "$*" >&2
  rejected=1
}

for pr in "${prs[@]}"; do
  head=${refs[refs/pull/$pr/head]:-}
  if ! metadata=$(gh api --method GET "$api/pulls/$pr") ||
     ! fields=$(jq -er '[.state, .draft, .base.ref, .head.sha, .user.login] | @tsv' <<< "$metadata"); then
    reject "PR #$pr：无法读取 GitHub PR 状态。"
    continue
  fi
  IFS=$'\t' read -r state draft target api_head author <<< "$fields"
  if [[ $state != open || $draft != false || $target != main ]]; then
    reject "PR #$pr：仅接受目标为 main 的开放非草稿 PR（状态 $state，草稿 $draft，目标 $target）。"
    continue
  fi
  if [[ -z $head || $api_head != "$head" || -z $author ]]; then
    reject "PR #$pr：无法确认 origin head 与 GitHub PR 的同一提交。"
    continue
  fi
  heads[$pr]=$head
  authors[$pr]=$author

  if ! problems=$(ci_problems "$head"); then
    reject "PR #$pr：无法核实 $head 的 CI。"
  elif [[ -n $problems ]]; then
    reject "PR #$pr：CI 未全绿。"$'\n'"$problems"
  else
    printf 'PR #%s CI 全绿 (%s)\n' "$pr" "$head"
  fi

  if ! fetch_commit "$head"; then
    reject "PR #$pr：无法读取提交 $head。"
    continue
  fi
  counts[$pr]=$(git rev-list --count "$base..$head")
  if [[ ${counts[$pr]} == 0 ]]; then
    reject "PR #$pr：提交已包含在 origin/main 中。"
    continue
  fi
  if ! merge_result=$(git merge-tree --write-tree --name-only "$base" "$head"); then
    reject "PR #$pr：与 origin/main 合并失败。"$'\n'"$merge_result"
  fi
  if ! paths=$(changed_paths "$base...$head"); then
    reject "PR #$pr：无法计算改动文件集合。"
    continue
  fi
  while IFS= read -r path; do
    [[ -n $path ]] || continue
    if [[ ${path_pr[$path]+yes} ]]; then
      reject "PR #${path_pr[$path]} 与 PR #$pr 改动文件重叠：$path"
    else
      path_pr[$path]=$pr
    fi
  done <<< "$paths"
  printf 'PR #%s %s 个提交\n' "$pr" "${counts[$pr]}"
done
(( rejected == 0 )) || fail '整批停止，未创建集成分支。'

if $dry_run; then
  printf 'DRY-RUN PASS：预检通过，PR 合并顺序 %s\n' "${prs[*]}"
  exit
fi

branch="integration/$(date -u +%Y%m%dT%H%M%SZ)-$$"
git -c core.hooksPath=/dev/null switch --no-overwrite-ignore -c "$branch" "$base"
merged=()
gate_time='未执行'
trap summary EXIT

for pr in "${prs[@]}"; do
  if git -c core.hooksPath=/dev/null -c rerere.enabled=false merge \
    --no-ff --no-edit --no-gpg-sign --no-autostash --no-overwrite-ignore \
    -m "Merge pull request #$pr" "${heads[$pr]}"; then
    merged_pr[$pr]=1
    merged+=("#$pr (${counts[$pr]} 个提交)")
  else
    printf '集成停止：PR #%s 合并失败，保留 %s。\n' "$pr" "$branch" >&2
    conflicts=$(changed_paths --diff-filter=U)
    while IFS= read -r path; do
      [[ -z $path ]] || conflict_owners "$path" "$pr"
    done <<< "$conflicts"
    exit 1
  fi
done

verified=$(git rev-parse HEAD)
log="$PWD/.logs/verify/${branch#integration/}-batch.log"
mkdir -p -- "${log%/*}"
start=$SECONDS
gate_status=0
bash scripts/verify.sh full 2>&1 | tee "$log" || gate_status=$?
gate_time="$((SECONDS - start)) 秒"
if (( gate_status != 0 )); then
  printf '全量门禁失败（退出码 %s），保留 %s。失败项与日志 %s\n' "$gate_status" "$branch" "$log" >&2
  awk '/^(FAIL:|BLOCKED:|USAGE:)/ {print; found=1} END {if (!found) print "verify.sh full"}' "$log" >&2
  exit "$gate_status"
fi
worktree_status=$(git status --porcelain) || fail '无法核对验证后的集成工作区。'
[[ $(git rev-parse HEAD) == "$verified" && -z $worktree_status ]] ||
  fail '门禁运行期间集成提交或工作区发生变化。'
printf '集成候选：%s\n验证基线：%s\n全量门禁日志：%s\n' "$verified" "$base" "$log"
printf '复核基线和各 PR 的 head 后，通过 GitHub PR 交付集成候选。\n'
