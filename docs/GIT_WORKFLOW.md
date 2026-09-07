# Git Workflow

## Purpose

This document defines lightweight Git conventions for a solo developer working with AI coding agents. Development review policy remains canonical in [`DEVELOPMENT_LOOP.md`](DEVELOPMENT_LOOP.md), and validation requirements remain canonical in [`TEST_GATE.md`](TEST_GATE.md).

## Main

- `main` is the canonical integration branch and the default merge target.
- Keep its canonical worktree clean, stable, and synchronized with the intended remote.
- Do not leave unfinished experiments, temporary diagnosis, or unverified changes on `main`.

## Branches

Recommended names are:

- `feat/<short-name>` for a bounded product feature;
- `fix/<short-name>` for a confirmed, reproducible defect.

Temporary diagnosis or experiment branches may be used when they provide useful isolation or reproducible evidence. They should have a clear purpose and should not become permanent clutter.

## Worktrees

The default operating model is one canonical `main` worktree plus one active feature worktree when implementation needs isolation. One additional temporary review or diagnosis worktree may be used when independence or safe investigation requires it.

This is an operating default, not a hard technical limit. Additional worktrees require a clear task-level reason.

- Do not create a worktree when the current authorized workspace can safely perform the task.
- Do not keep completed or abandoned task worktrees indefinitely.
- Before removing a worktree, inspect tracked, untracked, and ignored state and determine whether anything valuable needs preservation.
- Worktree creation, removal, and cleanup require explicit task authorization.

## Branch Lifecycle

```text
Goal
→ branch
→ implementation
→ verification
→ review according to risk
→ merge
→ cleanup
```

Keep each branch centered on one coherent goal. After merge or confirmed abandonment, verify the resulting repository state before removing temporary branch or worktree state.

## Merge Strategy

The default strategy is a normal merge commit.

Squash and rebase merge are not the default. Use another merge strategy only when the user explicitly chooses it for the current delivery. Never rewrite existing history merely to make it look cleaner.

## Archive

Valuable historical experiments or unique commits that should no longer remain active branches may be preserved with a verified `archive/<name>` tag before the local development branch is deleted.

Do not archive every trivial merged branch. Archive only when the history has continuing evidence or reference value, and do not treat archive creation as automatic deletion authorization.

## Generated Files

Do not commit generated or runtime clutter, including:

- `node_modules`;
- Rust or Tauri `target` directories;
- `dist` or other build output;
- portable runtime trees;
- generated executables or binaries;
- transient caches, logs, and temporary files.

Generated release artifacts require an explicit release workflow and must not be mixed into an ordinary source change.

## Destructive Operations

Before force-deleting a branch, removing a worktree that may contain valuable state, performing a destructive reset, or deleting history:

1. verify the exact target;
2. record its current SHA and relevant state;
3. inspect tracked, untracked, ignored, and unique content as applicable;
4. determine whether backup or an archive tag is required;
5. stop when preservation or ownership is uncertain.

Use the narrowest explicitly authorized operation. Destructive permission for one named target does not authorize adjacent cleanup.

## Review and Testing

Do not duplicate review or test policy here:

- choose review depth from [`DEVELOPMENT_LOOP.md`](DEVELOPMENT_LOOP.md);
- choose validation from [`TEST_GATE.md`](TEST_GATE.md) based on the actual change surface and risk.
