# Git Workflow

## Branches

- `main` is the canonical integration branch and default merge target; keep its
  canonical worktree clean and stable.
- All changes must be made on a task branch.
  Recommended names are `feat/<short-name>` and `fix/<short-name>`.
- Preserve unrelated or unknown user work, including tracked, untracked, and
  ignored content.

## Sources of truth

Each fact has one owner. Do not copy it into handoffs or local ledgers.

| Fact | Owner |
| --- | --- |
| 目标、范围、验收、依赖、Owner、授权与预算 | GitHub Issue |
| 代码、提交、tree、分支与 worktree 状态 | Git |
| 当前执行状态、终端、阻塞与下一步 | Herdr task board |
| 候选 diff、审查、精确 SHA/tree 的验证证据与合并决定 | PR 与 CI |

Backlog 或 Ready 不等于执行授权。Issue 不记录实时终端状态，Herdr 不替代代码或验收证据。

## Task ownership and parallel dispatch

Root owns the task board and the repository; a single task may be handled by Root directly.
Each independently deliverable task has one Owner for implementation, targeted validation and delivery.

The Issue is the task contract. Use `.github/ISSUE_TEMPLATE/task.md` and do not repeat its fields in a second task document.
The dispatch message only adds the live execution details the Issue cannot hold:

1. task id, absolute worktree path, task branch and base SHA;
2. writable path scope, by reference to the Issue where possible;
3. explicit push and merge authorization for this task, default no;
4. shared resources, applicable [`TEST_GATE.md`](TEST_GATE.md) row, and report location.

**Owner boundaries.**

- Commit only inside the assigned worktree and on the assigned branch. Never touch `main`, another worktree, or another task's files.
- Extending the writable scope, crossing into a second domain, or delegating a sub-task needs Root's agreement first.
- Return the delivered SHA and tree, commands actually run with their results, log paths, and blockers.
- Record execution status in the Herdr task board. Do not create a handoff or task ledger.
- Wait with the Herdr Core command for the current shell: `hc wait` on Windows, `hc.exe --on wsl wait` on WSL. Do not create a polling script.

**Shared resources — one repository, many worktrees.**

- `backend/.venv` and `frontend/node_modules` are shared. Installing, upgrading
  or removing them breaks concurrent sessions: report `BLOCKED` instead.
- Use `scripts/backend-python.sh` and `scripts/frontend-node.sh` for local checks.
  Do not replace them with direct interpreter or Node version probes.
- 8010 / 5173 / 3199 are reserved for acceptance; 18xxx is for manual runs. Run
  one instance of each at a time. A check that needs a port another task holds
  runs later, not concurrently.
- Test data, temporary and build output must be per task. Never write into the
  shared checkout's `data/`. Logs go to the assigned worktree's `.logs/`
  (git-ignored), never `/tmp`.

### Stacked branches and integration order

A branch that contains another unmerged task's commit is a stack. Deliver the
base first.

- Merge stacks with merge commits. Do **not** squash the base commit of a stack:
  a squash-merged base reappears as a fresh patch in every branch built on it,
  and the second integration conflicts on files nobody edited.
- After merging a base, re-check that the dependent branch still applies and that
  its tests target the merged result, not the pre-merge base.
- Before integrating a delegated commit, confirm the delivered range is inside
  the scope that was assigned. Set `base` / `head` to the assigned base and the
  delivered SHA, and add one literal exclusion per allowed path:

```bash
git merge-base --is-ancestor "$base" "$head" &&
  git diff --exit-code --name-only --no-renames "$base" "$head" -- . \
    ':(top,exclude,literal)frontend/src/components/Example.tsx'
```

  A nonzero result means the range leaves the agreed scope or is not based on the
  assigned base: check before merging.

## Evidence reuse

Root verifies the delivered diff scope, SHA/tree and evidence provenance. Reuse an Owner's valid evidence when it covers the same tree and environment and its logs are traceable.
Do not rerun the same checks only to reproduce a summary. Keep failed logs for diagnosis.

Rerun when the candidate tree changes, the evidence failed or its provenance is unclear, or a required acceptance step was not executed. Select the rerun with `scripts/verify.sh changed` as defined in [`TEST_GATE.md`](TEST_GATE.md).
Root still verifies the merge candidate and reads the post-merge CI result.

## PR and merge policy

- Prefer pull requests for code and governance changes. State actual scope,
  validation run, known limitations, and blocked checks.
- Use a regular merge commit unless the user chooses another strategy.
- Do not merge, publish, or advance the product phase when the user has reserved
  that decision.
- The merge candidate must be the intended change covered by current validation
  from [`TEST_GATE.md`](TEST_GATE.md); confirm the intended target branch and
  that the validation still applies to the candidate.
- Unresolved confirmed correctness, safety, security, data-loss, contract, or
  release blockers prevent merge. Advisory style or cleanup suggestions do not
  block by themselves.
- Use `gh pr view` and `gh pr checks --watch` for PR and CI state. Do not maintain
  a local PR status ledger.

## Destructive operations and cleanup

`reset`, `clean`, `stash`, `rebase`, `commit --amend`, force push, and other
history-rewriting/destructive operations require explicit task authorization.
This includes force-deleting branches and removing task worktrees.

Before authorized deletion, reset, or destructive cleanup:

1. Confirm the exact target and its current SHA/state where applicable.
2. Inspect tracked, untracked, ignored, and unique content that may be lost.
3. Preserve valuable work with a backup or verified archive when needed.
4. Stop if preservation or ownership is uncertain.

Authorization for one target does not authorize adjacent cleanup. Valuable
historical experiments or unique commits may be preserved with a verified
`archive/<name>` tag; archiving is not deletion authorization.

## Repository hygiene

Do not commit credentials, access material, personal/private information,
machine-specific paths, sensitive screenshots, subscription/usage details, or
temporary execution state. Keep machine-specific development instructions out
of public documentation.

Do not commit ordinary generated/runtime clutter: `node_modules`, Rust/Tauri
`target`, `dist`, portable runtime trees, executables/binaries, caches, logs, or
temporary files. Generated release artifacts belong to an explicit release
workflow rather than an ordinary source change.
