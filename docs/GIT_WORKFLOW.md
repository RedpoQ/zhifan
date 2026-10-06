# Git Workflow

## Branches

- `main` is the canonical integration branch and default merge target; keep its
  canonical worktree clean and stable.
- Work on a task branch unless the user explicitly authorizes otherwise.
  Recommended names are `feat/<short-name>` and `fix/<short-name>`.
- Preserve unrelated or unknown user work, including tracked, untracked, and
  ignored content.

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
