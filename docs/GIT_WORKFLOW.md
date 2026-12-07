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

Backlog or Ready does not grant execution authority. The user's authorized goal and risk boundaries do. The Issue records that scope. Issue comments do not hold live execution status, and Herdr does not replace code or acceptance evidence.

## Task authorization

Within the user's authorized goal and risk boundaries:

- Root may split tasks, assign Owners, coordinate dependencies, resolve ordinary blockers, integrate technical work, and prepare PRs without asking the user to approve each subtask.
- Owner may investigate, design, choose technical options, implement, verify, fix, and deliver the assigned PR without asking the user to choose a technical solution.
- Ordinary technical choices and blockers do not use `needs-decision` and do not require renewed authorization.
- Use `needs-decision` only for a product or preference decision that existing evidence or a minimal experiment cannot settle.
- Operations restricted in [Authority and enforcement](#authority-and-enforcement) still require their stated approval.

## Issue lifecycle

Use the existing `state:可开工`、`state:定义待裁决`、`ready`、`in-progress`、`needs-decision` and `ready-for-uat` labels. `state:定义待裁决` describes the Issue's definition state. `needs-decision` follows [Task authorization](#task-authorization). Do not add a second status field or ledger.

### Claim

Only Root or the user assigns the Owner. An Owner does not self-claim. Claim only when all of these are true:

1. The Issue has a goal, scope, acceptance criteria, dependencies, Owner, authorization and budget.
2. The Issue is inside the user's authorized goal and risk boundaries.
3. The Issue has no assignee and no `in-progress` label.
4. Root has confirmed the base SHA, task branch, worktree, shared resources and applicable [`TEST_GATE.md`](TEST_GATE.md) row.

Root sets the assignee, adds `in-progress`, and records the real terminal or agent and worktree on the Herdr task board. The Issue does not copy live execution status.

### Ownership and handoff

The Issue assignee is the durable Owner. The Herdr board `agent` field identifies the current execution instance. The Owner may change only authorized paths and commit only in the assigned worktree and branch.

Only Root hands off a task:

1. The current Owner has stopped or is unavailable, and Root has stopped its terminals and child agents.
2. Root records the current SHA, tree, worktree, uncommitted work and validation evidence.
3. Root clears the assignee and removes `in-progress`, then leaves one handoff comment on the Issue.
4. A new Owner must satisfy the claim conditions before Root assigns the Issue and restores `in-progress`.

### Blocked and recovery

Record the blocker in two places with different jobs:

- The Issue comment is the durable record: blocker class, evidence, attempted actions, recovery condition and who must act.
- The Herdr step is `blocked`: its note contains a short summary and the Issue comment link.

Apply [Task authorization](#task-authorization) before adding `needs-decision`. Do not create a blocked document or ledger.

Recovery requires:

1. The recorded condition is resolved. Root confirms in the Issue comment that recovery stays inside the authorized goal and risk boundaries. Renewed user authorization is required only if the recovery changes that scope.
2. Root removes `needs-decision` when a recorded user decision has been resolved.
3. The Herdr step returns to `working`.
4. The Owner resumes the same branch and worktree, or Root rechecks the base and assigns a new worktree if the tree or environment is no longer valid.
5. Only changed, failed, untraceable or unexecuted required checks are rerun. Valid same-tree evidence is reused.

### Close

Only Root or the user closes an Issue. Close only when:

1. Every acceptance condition is complete. Anything not run remains `NOT RUN` or `BLOCKED` and prevents closure.
2. The candidate PR is merged and the merge commit is the accepted object.
3. PR CI and post-merge main CI pass for the required scope.
4. Failure logs, approvals, blockers and recovery records are traceable.
5. No unresolved safety, data, contract or release blocker remains.
6. `in-progress` is removed. Remove `ready-for-uat` after acceptance when it was used.

The closing comment links the Issue, PR, merge commit and CI result. Do not write a handoff.

## Task ownership and parallel dispatch

Root owns the task board and the repository; a single task may be handled by Root directly.
Each independently deliverable task has one Owner for implementation, targeted validation and delivery.

The Issue is the task contract. Use `.github/ISSUE_TEMPLATE/task.md` and do not repeat its fields in a second task document.
The dispatch message only adds the live execution details the Issue cannot hold:

1. task id, absolute worktree path, task branch and base SHA;
2. writable path scope, by reference to the Issue where possible;
3. delivery operations authorized by the goal, including push and PR creation; merge remains explicitly authorized separately;
4. shared resources, applicable [`TEST_GATE.md`](TEST_GATE.md) row, and report location.

**Owner boundaries.**

- Commit only inside the assigned worktree and on the assigned branch. Never touch `main`, another worktree, or another task's files.
- Extending the writable scope, crossing into a second domain, or delegating a sub-task needs Root's agreement first.
- Return the delivered SHA and tree, commands actually run with their results, log paths, and blockers.
- Record execution status in the Herdr task board. Do not create a handoff or task ledger.
- Wait with the Herdr Core that owns the terminal, never with `sleep` or a
  polling loop. Each wait ends on a real event, so it reports when the thing
  actually happened instead of when a timer expired:
  - child agents: `hc wait --children any` (`hc.exe wait --children any` from a
    Windows shell). It returns on the next news from any child — a turn ended, it
    blocked, it errored, or it exited — so it replaces a loop over children.
    `--children all` waits until none of them is still working.
  - a terminal on the other machine: address it by the machine-prefixed name
    `hc ls --all` prints, e.g. `hc.exe wait wsl/t1yy --timeout 180`. `--on`
    belongs to `run`, `exec` and `file` only; `hc wait --on wsl` is a usage
    error on both spellings.
  - CI: `gh pr checks <n> --watch`, which exits when the checks finish.
  - a person or a worker replying: a message typed into this terminal also ends
    `hc wait`, so noticing an answer needs no timer either.
  A wait that reports a timeout is a checkpoint, not proof of failure; report it
  and keep waiting. Measured on this host: `hc wait --children any` returned in
  6.0 s against a child that ran 6 s; `hc.exe wait wsl/t1yy --timeout 1` checked
  in after 1 s with `reason:"timeout"`; `gh pr checks <n> --watch` returned when
  its checks finished (34 s and 245 s on two real runs) rather than after a fixed
  sleep.

**Shared resources — one repository, many worktrees.**

- Create task worktrees with `bash scripts/worktree-new.sh <branch> <worktree-dir>`.
  It fetches `origin/main` and starts a new local task branch at the reported
  commit SHA. It leaves the local `main` checkout alone and sets no upstream for
  the task branch. An existing branch or target path is rejected. If the fetch
  fails, including offline, it stops before creating either.
  It installs a local `backend/.venv` and `frontend/node_modules` using private
  copies of the shared uv and npm download caches. To retry setup in the new
  worktree, run `bash /path/to/scripts/worktree-install.sh .` using the same
  checkout of the scripts that created it. The installer refuses legacy symlinked
  dependency directories.
- Use `scripts/backend-python.sh` and `scripts/frontend-node.sh` for local checks.
  Do not replace them with direct interpreter or Node version probes.
- 8010 / 5173 / 3199 are reserved for acceptance; 18xxx is for manual runs. Run
  one instance of each at a time. A check that needs a port another task holds
  runs later, not concurrently.
- Test data, temporary and build output must be per task. Never write into the
  shared checkout's `data/`. Logs go to the assigned worktree's `.logs/`
  (git-ignored), never `/tmp`.
- Close a task worktree with `scripts/worktree-audit.sh --remove-merged`: it
  removes only worktrees whose branch is already an ancestor of the base branch
  and whose tree has no changes, then deletes the branch. The base branch is
  `origin/main` when it exists, else `main`; when the two diverge, the one that
  contains the other wins. A merge lands on the remote first, so reading a stale
  local `main` would call a merged branch unmerged and its files a live overlap.
  The same report names any path two open worktrees both change, which would
  otherwise be overwritten at merge time.
- Serialize an acceptance run that needs the fixed browser port pair with
  `scripts/with-accept-port.sh`; the lock lives in the git common dir, so every
  worktree of the repository waits on the same one: `bash
  scripts/with-accept-port.sh env VERIFY_BROWSER=1 bash
  scripts/verify-backend-flow.sh`.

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

## Worktree and gate cost

A new task normally needs a new branch, not a new checkout. `scripts/worktree-new.sh` also installs its own
dependencies, so every extra tree costs a `node_modules` + Python venv (about 460 MB) and a slow first test run.

Reuse a finished tree instead, with `scripts/worktree-switch.sh <branch> <path>`:

- it refuses a tree with uncommitted work, a path git does not know as a worktree, the main checkout, and — the one
  that matters with parallel agents — a tree where a live process is working, so two owners can never share one tree;
- it fetches `origin/main` and puts the tree on a fresh branch at the same base `worktree-new.sh` would have used;
- it reports whether the installed dependencies are still usable, so "reuse" never turns into a mysterious import error.

Delete a finished tree (`scripts/worktree-cleanup.sh --apply` or `git worktree remove`) once its PR is merged; ten finished
trees held about 5 GB here. Copy out any gitignored evidence you still need first — removing a tree deletes it.

**Local gate vs CI.** A pull request's CI run is accepted evidence for that head tree, so running the same full scope
locally first only duplicates the cost (about 240 s of a saturated machine plus the CI wait). Run
`scripts/verify.sh changed --base origin/main` locally when the change touches the blast radius that a red CI would
report slowly and vaguely — storage and database access, migrations, the gate scripts themselves, workflow files — and
otherwise let CI prove it and put the run link in the PR body. Never claim a merge on a run whose `head_tree` does not
match the merged tree.

## Evidence reuse

Root verifies the delivered diff scope, SHA/tree and evidence provenance. Reuse an Owner's valid evidence when it covers the same tree and environment and its logs are traceable.
Do not rerun the same checks only to reproduce a summary. Keep failed logs for diagnosis.

Rerun when the candidate tree changes, the evidence failed or its provenance is unclear, or a required acceptance step was not executed. Select the rerun with `scripts/verify.sh changed` as defined in [`TEST_GATE.md`](TEST_GATE.md).
Root still verifies the merge candidate and reads the post-merge CI result.

## Authority and enforcement

Within an explicitly authorized task, the Owner may read the assigned repository and records, create the task branch and worktree, change authorized paths, run existing verification wrappers, commit on the task branch, and perform the delivery operations the goal authorizes. The Owner chooses technical means inside that scope. Operations outside it default to no.

Approval is task-scoped. A Ready label, a tool being available, or a repository role does not grant permission.

| Operation | Default | Current enforcement | Boundary |
| --- | --- | --- | --- |
| Read authorized source, docs, logs and GitHub state | Allow | Pi and OS read permissions | Behavioral scope, checked by Root |
| Create task branch/worktree, edit authorized paths, run `verify.sh`, commit task branch | Allow | Git and Pi have no task path whitelist | Behavioral scope plus diff check |
| Push task branch or create PR | Allow when the authorized goal includes PR delivery | GitHub repository role; branch protection unavailable | Authorized scope plus diff check |
| Merge, close Issue, publish, delete branch/worktree | Explicit approval | GitHub role; no task-level restriction | Manual approval |
| Start real backend, browser, or desktop with isolated data | Allow within authorized validation scope | No task-level port lock | Serial use; no formal data |
| Read, print, commit or send credentials, tokens, `.env` or auth files | Prohibited | No DLP or credential isolation; Magpie extension contains embedded credential material | Behavioral rule, high risk |
| Call a real paid model | Prohibited unless task and budget are approved | Magpie has no approval or budget gate | Manual or external provider limit |
| Read, change, export or delete user data or the formal database | Prohibited unless an isolated copy is approved | Pi runs with OS user permissions | Manual approval, high risk |
| `reset`, `clean`, `stash`, `rebase`, `amend`, force-push or destructive filesystem cleanup | Prohibited unless the exact target is approved | Git has no approval gate | Manual approval |
| Install, upgrade or remove dependencies | Prohibited unless approved | No package-manager task gate | Manual approval |
| Spawn child agents | Root approval | pstack depth limit; `readonly` excludes only edit/write | Depth enforced, commands and paths are not |
| Independent review or architecture audit | Read-only profile when dispatched | Command in `.claude/skills/independent-review/SKILL.md` | Tool-enforced; Root supplies test output |
| Write Herdr task board | Coordinator only | Herdr terminal and session ownership check | Enforced |
| Record Tier 1 check evidence | Existing checks only | Fixed command, timeout and before/after fingerprint | Enforced freshness, not a policy gate |
| CI token | Read-only contents | Workflow `permissions: contents: read` | Enforced for this workflow |

Do not describe a behavioral rule as a security control. In particular, pstack `readonly` is not a sandbox and still permits `bash`.

## Stop and escalate

- Preserve the failing command or `verify.sh` log before retrying.
- Do not repeat the same failed attempt. After the same error occurs twice, or the same CI cause remains after one fix-forward, Root records the blocker and investigates a new hypothesis. Escalate to the user only when [Task authorization](#task-authorization) requires a human decision.
- A denied permission or any need for credentials, paid models, user data or destructive operations stops the task immediately. Do not retry around the approval.
- Stop a stuck child with pstack `stop_agent` or the appropriate Herdr interrupt/kill command. If stopping the child makes no progress, Root reassigns or investigates the cause.
- For a Herdr worker use `hc wait --timeout 180`, or `hc.exe wait --timeout 180` from Windows, addressing a terminal on the other machine as `wsl/<id>`. Several workers at once: `--children any` for the first report, `--children all` for the last. For pstack background agents use completion notices, `list_agents`, and `stop_agent`; do not sleep or poll.

## Runtime boundaries

- Pi executes tools. Startup flags can narrow the tool list, but project trust is not a security boundary. The read-only review command is defined in `.claude/skills/independent-review/SKILL.md`.
- Herdr owns live terminals, task-board status and check freshness. It does not enforce command or path policy.
- pstack owns short-lived child context, worktree placement, depth and stop behavior. It does not own task state and must not wrap a Herdr worker in a second orchestration layer.
- GitHub owns durable Issue and PR facts and CI evidence. Branch protection and rulesets are unavailable on the current repository plan.
- Magpie is provider transport, not an approval or budget authority. Its embedded credential and zero-cost provider metadata are not safety controls.
- XAIN is not currently available and has no assigned enforcement role.

## PR and merge policy

- Prefer pull requests for code and governance changes. State actual scope,
  validation run, known limitations, and blocked checks.
- After pushing the task branch, open the PR from its worktree with
  `bash scripts/worktree-open-pr.sh <title> <body-file>`. The script runs
  `worktree-audit.sh --check-overlap` before invoking `gh pr create`. It blocks
  when the current worktree and another active worktree change the same path.
  The audit counts unmerged commits and uncommitted changes. If affected owners
  explicitly agree to sequence the work, add a `Worktree overlap waiver: <reason>`
  line to the PR body with both worktrees, the affected paths, and the agreed
  delivery order. The script submits that same body. Pass `--check-only` to
  run the preflight without opening a PR. The audit sees registered worktrees
  in this repository on the current host.
- Before merging, run `bash scripts/pr-health.sh <pr-number>` on the candidate. It
  blocks a PR that is not open, is `CONFLICTING`, has no check records, or has an
  **empty body**. (#572 merged with an empty body on 2026-12-06; the body states
  why the change exists and how it was verified, so it is part of the candidate,
  not decoration.)
- The body and the review record must name the revision they describe. Evidence
  gathered on an earlier head does not cover a rebase or a later commit; re-run
  the affected checks or prove the tree is equivalent.
- Use a regular merge commit unless the user chooses another strategy.
- Do not merge, publish, or advance the product phase when the user has reserved
  that decision.
- The merge candidate must be the intended change covered by current validation
  from [`TEST_GATE.md`](TEST_GATE.md); confirm the intended target branch and
  that the validation still applies to the candidate.
- Unresolved confirmed correctness, safety, security, data-loss, contract, or
  release blockers prevent merge. Advisory style or cleanup suggestions do not
  block by themselves.
- Merge evidence binds to the PR's current head, and one script decides it. Post
  the review as one PR comment whose body carries the record:

  ```text
  <!-- zhifan-review-record: {"reviewed_sha":"<40-hex>","verdict":"PASS"} -->
  ```

  The record cannot live in the branch: writing it is itself a commit, so it
  would change the head it claims to describe. `bash scripts/pr-merge-gate.sh
  <n>` reads that comment, the PR's own commits and the newest `pull_request`
  CI run, and blocks while naming every condition that fails until all of them
  hold: the newest record's `reviewed_sha` is `headRefOid`; its `verdict` is
  `PASS`, with a later `FAIL` for the same sha overriding it; the run's
  `head_sha` is `headRefOid` and its conclusion is `success`; the reviewed
  commit is still among the PR's commits; and the PR is open and unmerged. A
  review followed by a new commit has expired: review the new head and post a
  new record.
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
