# Codex Development Workflow

## Purpose

This is a lightweight task entry point for a solo developer working with Codex. It summarizes a practical delivery loop without replacing the risk-based review policy in [`DEVELOPMENT_LOOP.md`](DEVELOPMENT_LOOP.md), the change-based validation policy in [`TEST_GATE.md`](TEST_GATE.md), or the Git lifecycle in [`GIT_WORKFLOW.md`](GIT_WORKFLOW.md).

## Development Loop

```text
Goal
→ Scope
→ Implementation
→ Verification
→ Review
→ Merge
→ Cleanup
```

### Goal

State the outcome the task should produce and why it matters. Keep one task centered on one coherent result.

### Scope

Identify the files or components that may change, relevant non-goals, and anything that must remain untouched. Inspect the intended repository, worktree, branch, `HEAD`, status, and any base state the task depends on before writing.

### Implementation

Use the smallest coherent plan and change needed for the goal. Preserve the applicable source of truth, and do not mix in unrelated code, opportunistic refactors, or future work.

### Verification

Choose checks from [`TEST_GATE.md`](TEST_GATE.md) according to the actual files, behavior, and risk. Record commands and current results; keep facts, inferences, historical context, and unverified items distinct.

### Review

Choose review depth from [`DEVELOPMENT_LOOP.md`](DEVELOPMENT_LOOP.md). Review should scale with risk: do not impose heavyweight ceremony on a trivial change, and do not reduce independent review or broader evidence when the change is consequential.

### Merge

Merge only after the applicable validation and review conditions are satisfied and the user has made any decision they reserved. The default Git strategy is a normal merge commit; see [`GIT_WORKFLOW.md`](GIT_WORKFLOW.md).

### Cleanup

After merge or confirmed abandonment, verify branch and repository state before removing temporary branches or worktrees. Check for valuable tracked, untracked, and ignored data, and perform destructive cleanup only with explicit authorization.

## Recommended Task Definition

For a non-trivial task, use:

```text
Goal:
What outcome is needed.

Scope:
What files or components may change.

Non-goals:
What should remain untouched.

Verification:
How success will be demonstrated.

Completion:
What conditions mean the task is done.
```

For a small, local task, use a shorter equivalent that still makes the goal, boundary, and verification clear. Do not add ceremony solely for its own sake.

## Practical Rules

- Inspect relevant implementation and canonical documents before modifying them.
- Prefer bounded tasks and the smallest sufficient diff.
- Preserve source-of-truth ownership instead of duplicating detailed policy.
- Separate observed facts from inference and unverified assumptions.
- Do not open an additional worktree without a clear isolation, review, or diagnosis need.
- Do not modify unrelated code or overwrite unrelated user changes.
- Verify exact targets and preservation needs before destructive Git operations.
- After merge or abandonment, clean temporary branch and worktree state only after the required safety checks and authorization.
