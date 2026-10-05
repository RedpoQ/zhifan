# DEVELOPMENT LOOP

## Purpose

Use a lightweight, evidence-based development loop. The process should reduce mistakes without turning every change into a heavyweight ceremony.

The default loop is:

```text
Understand
→ Baseline
→ Plan
→ Implement
→ Verify
→ Review
→ PR / Merge
```

The amount of process scales with risk. Product scope and acceptance criteria still come from the canonical product documents.

## 1. Understand

Establish facts before proposing changes.

- Read the relevant implementation, tests, and canonical documents.
- Use `rg` and `rg --files` for repository search and discovery.
- Search definitions, references, contracts, and tests before changing existing behavior.
- Separate current implementation truth from plans, historical notes, and assumptions.

For a trivial change, this step may be brief. For a cross-cutting or behavior-changing task, explicitly identify the affected source of truth and likely blast radius.

## 2. Baseline

Before writing:

```powershell
git status -sb
git branch --show-current
git rev-parse HEAD
```

Confirm that the current repository/worktree and branch are intended for the task.

Additional remote checks are required when the operation depends on the base or remote state, including PR creation, synchronization, merge preparation, or work explicitly tied to a known base SHA.

Do not overwrite unrelated local changes. If the existing working state conflicts with the requested task, stop that write path and report the conflict.

## 3. Plan

Use the smallest planning artifact appropriate to the task.

For small, localized changes, a short implementation plan is enough.

For non-trivial changes, capture:

```text
Goal
Scope
Non-goals
Acceptance criteria
Verification
Primary risks
```

A plan does not authorize unrelated refactors or adjacent features.

## 4. Implement

Make the smallest coherent change that satisfies the goal.

Rules:

- Keep the task centered on one coherent outcome.
- Modify adjacent code only when it is necessary for correctness, consistency, or acceptance of that outcome.
- Avoid opportunistic cleanup that increases review surface without improving the requested result.
- Preserve persisted-data, API, and UI truthfulness. User-visible success must correspond to a real completed operation or stored fact.
- Never fabricate verification, review, browser behavior, release state, or merge state.

## 5. Verify

Choose validation from `docs/TEST_GATE.md` according to the files and behavior changed.

Principles:

```text
targeted validation first
→ affected regression
→ full validation only when justified by risk or release scope
```

Record the exact commands actually run and their results.

Use these result labels when useful:

- `PASS`: executed successfully.
- `FAIL`: executed and produced a failing result.
- `BLOCKED`: required validation could not be executed because of an environment or dependency problem.
- `NOT RUN`: validation was not required or intentionally not run; state why when that distinction matters.

Historical results are context, not current evidence.

## 6. Review

Review depth scales with risk.

### Low risk

Examples: typo fixes, comments, narrow documentation corrections, formatting-only changes.

Required:

- self-review of the diff;
- relevant lightweight validation.

Independent review is optional unless the change affects product truth or release-facing claims.

### Normal risk

Examples: ordinary frontend/backend bug fixes, localized feature work, non-destructive configuration changes.

Required:

- relevant targeted tests and affected regression;
- main-agent self-review is normally sufficient for an ordinary local bug fix;
- independent review is required when the change affects a shared contract,
  schema, authentication, concurrency, a large behavioral surface, merge-critical
  correctness, or leaves high uncertainty. Reviewers are not a fixed step for
  every task.

If fixes are made after review, re-review the changed/fixed area and any newly affected code. A completely new reviewer is not required unless independence would otherwise be compromised.

### High risk

Examples: migrations, destructive operations, persistence semantics, authentication/security, sensitive data handling, shared contracts, release configuration, core learning-state transitions.

Required:

- broader validation from `docs/TEST_GATE.md`;
- independent review of the latest relevant diff before merge;
- confirmation that blocking findings are resolved.

A new commit invalidates review only for the code or assumptions it changes. Re-review must cover the new diff and any affected earlier conclusions; it does not automatically require a full restart of unrelated review work.

## Findings and merge blocking

Use severity to communicate impact, but do not require artificial all-zero counts.

- `P0`: critical safety, security, corruption, or catastrophic correctness issue. Blocks merge.
- `P1`: major correctness, data-loss, contract, or release issue. Blocks merge.
- `P2`: normal correctness or reliability issue. Blocks merge when confirmed and relevant to the change.
- `P3`: advisory maintainability, naming, cleanup, or style suggestion. Does not block by itself.

The merge condition is:

```text
no unresolved blocking findings
+ required validation satisfied
+ reviewed change matches the intended scope
```

## 7. PR / Merge

Prefer a pull request for code and governance changes.

A PR should state:

- goal and scope;
- important implementation decisions;
- validation actually run;
- known limitations or blocked checks;
- relevant non-goals when scope could be ambiguous.

Draft status is useful while implementation or required validation is incomplete, but it is not mandatory for every trivial change.

Use a normal merge commit unless the user explicitly chooses another strategy. Do not automatically merge, publish, or advance the product roadmap when the user has reserved that decision.

Before merge, confirm:

- the intended latest branch state is what was reviewed;
- required validation is still applicable and satisfied;
- no unresolved blocking findings remain;
- the target branch is correct.

## Evidence standard

Every factual conclusion about current code quality, tests, builds, PR state, or release readiness must be traceable to current evidence.

Do not substitute process artifacts for correctness. The purpose of this loop is to make the change understandable, verifiable, and reviewable with the least process needed for its actual risk.
