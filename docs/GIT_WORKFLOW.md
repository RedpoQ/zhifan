# Git Workflow

## Branches

- `main` is the canonical integration branch and default merge target; keep its
  canonical worktree clean and stable.
- All changes must be made on a task branch.
  Recommended names are `feat/<short-name>` and `fix/<short-name>`.
- Preserve unrelated or unknown user work, including tracked, untracked, and
  ignored content.

## Task ownership and parallel dispatch

How one task gets split across several workers. This section does **not** change
the authorisation in "PR and merge policy": pushing, merging and publishing
still need an explicit decision for that task.

**Roles.** Root owns the task board and the repository; a single task may be
handled by Root directly. Each independently deliverable task has one Owner for
implementation, targeted validation and delivery — frontend and backend
included when the change spans both.

**The dispatch must state**, because the Owner cannot check any of it otherwise:

1. task id and the assigned worktree, as an absolute path (not "the repo");
2. base SHA and task branch;
3. writable path scope — files or directories the Owner may change;
4. whether pushing this task branch is authorised (**default: no**);
5. which shared resources may be used: which ports, and whether a real backend,
   browser or desktop may be started;
6. the [`TEST_GATE.md`](TEST_GATE.md) rows that apply, and where the report goes.

**Owner boundaries.**

- Commit only inside the assigned worktree and on the assigned branch. Never
  touch `main`, another worktree, or another task's files.
- Extending the writable scope, crossing into a second domain, or delegating a
  sub-task needs Root's agreement first.
- Return the delivered SHA, the commands actually run with their results, and any
  blockers. "Done" without a SHA and without check output is not a result.

**Shared resources — one repository, many worktrees.**

- `backend/.venv` and `frontend/node_modules` are shared. Installing, upgrading
  or removing them breaks concurrent sessions: report `BLOCKED` instead.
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
