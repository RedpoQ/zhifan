# AGENTS.md

## Purpose

This file is the stable entry point for AI-assisted development in this repository. Keep it short. Put detailed product, testing, roadmap, and historical rules in the canonical documents listed below instead of duplicating them here.

## Product identity

知返 is a local-first personal active-learning workspace. Its core loop is:

```text
组织 → 理解 → 训练 → 复习
```

AI is an optional enhancement, not a prerequisite for the basic learning flow. Do not turn the product into a generic RAG chat, cloud collaboration suite, or general-purpose agent platform without an explicit product decision.

## Source of truth map

Read only the documents needed for the current task.

| Need | Canonical source |
| --- | --- |
| Long-term product identity and principles | `docs/PRODUCT_CHARTER.md` |
| Learning decision semantics; Evidence / Interpretation / Verification / Policy boundaries | `docs/LEARNING_MODEL_V1.md` |
| Current product requirements and flows | `docs/PRD.md` |
| Implemented capabilities, release boundary, known gaps | `docs/CURRENT_PRODUCT_SCOPE.md` |
| Product and technical decisions | `docs/DECISIONS.md` |
| Current development phase and ordering | `docs/ACTIVE_DEVELOPMENT_ROADMAP.md` |
| Development workflow | `docs/DEVELOPMENT_LOOP.md` |
| Validation and test requirements | `docs/TEST_GATE.md` |
| Branch, worktree, merge, archive, and cleanup conventions | `docs/GIT_WORKFLOW.md` |
| Lightweight Solo + Codex task entry point | `docs/CODEX_DEVELOPMENT_WORKFLOW.md` |

When documents and implementation disagree, distinguish goals from facts. Reproducible implementation, persisted data, and current test results define implementation truth. Product intent comes from the product documents above. Do not describe planned work as implemented behavior.

## Repository search and discovery

Use `ripgrep` (`rg`) as the default repository search tool.

Preferred commands:

```powershell
rg "symbol-or-text"
rg -n "symbol-or-text"
rg -l "symbol-or-text"
rg --files
rg --files | rg "name-fragment"
```

Rules:

- Prefer `rg` for text search and `rg --files` for file discovery.
- Respect `.gitignore` and normal ripgrep filtering by default.
- Use `-g` filters when the likely file type or directory is known.
- Do not use `-u`, `-uu`, or `-uuu` unless ignored or hidden files are relevant to the task.
- Avoid broad `Get-ChildItem -Recurse`, `findstr`, or manual directory-by-directory scans for normal repository discovery when `rg` can answer the question directly.
- Before changing an existing symbol, route, persisted field, configuration value, or version string, search for its definition, relevant references, and tests. Search again after the change for stale references.
- If `rg` is unavailable, verify that first and then use an appropriate fallback. Do not install or repair tooling during an unrelated task unless environment changes are part of the task.

## Working rules

Before writing:

- Confirm the current repository/worktree and branch are the intended ones.
- Inspect `git status -sb` and current `HEAD`.
- Do not overwrite unrelated user changes.
- For base-sensitive work such as PR creation, merge preparation, or synchronization, also verify the relevant remote/base state.

During implementation:

- Keep one task centered on one coherent goal.
- Prefer the smallest coherent change that satisfies the goal; do not add unrelated refactors or convenience features.
- Read only the code, tests, and canonical documents needed to establish the relevant facts.
- User-visible state must come from persisted data or other verifiable facts. Do not introduce fake success states, demo data presented as real data, fake buttons, fake search, or UI-only success for operations that did not actually complete.
- Never claim a test, build, browser check, review, release, or merge was performed unless it was actually performed in the current task.

## Verification

Use `docs/TEST_GATE.md` to choose validation based on the files and behavior changed.

General rules:

- Run targeted validation first.
- Run broader regression when shared behavior, persistence, contracts, release behavior, or other high-impact areas are affected.
- Report the exact commands that were run and their results.
- Mark required validation that could not run as `BLOCKED`; do not replace missing evidence with historical results.

## Review by risk

Use the workflow in `docs/DEVELOPMENT_LOOP.md`.

- Low-risk changes may use self-review plus relevant validation.
- For normal code changes, use the review triggers in `docs/DEVELOPMENT_LOOP.md`; do not require a separate Reviewer for every local fix.
- High-risk changes require an independent review of the latest relevant diff plus the broader validation required by `docs/TEST_GATE.md`.
- Merge is blocked by unresolved correctness, safety, data-loss, security, contract, or release findings. Advisory style or cleanup suggestions do not block by themselves.

## Git safety

- Work on a task branch unless the user explicitly authorizes another workflow.
- Keep the canonical `main` worktree clean and synchronized. Normally use one active feature worktree and, only when useful, one temporary review or diagnosis worktree; see `docs/GIT_WORKFLOW.md`.
- Prefer pull requests for code and governance changes.
- The normal merge strategy is a regular merge commit.
- Do not use `reset`, `clean`, `stash`, `rebase`, `commit --amend`, force push, or other history-rewriting/destructive operations unless the current task explicitly authorizes them.
- Before destructive branch, worktree, or history operations, verify the exact target and current state, preserve valuable work when needed, and stop when the evidence is uncertain.
- Do not merge, publish, or start a new product phase automatically when the user has reserved that decision.

## Repository hygiene

Do not commit credentials, access material, personal data, machine-specific absolute paths, private recovery locations, logs, caches, generated build output, or sensitive screenshots.

Do not put internal model-routing details, subscription/usage information, temporary orchestration state, or machine-specific development instructions into public repository documentation.

## Multi-agent policy

- Root owns scope, architecture decisions, integration, acceptance, and final merge readiness.
- Handle simple tasks directly; do not delegate merely because a task is complex.
- Use Worker for bounded implementation and its relevant tests.
- Use Explorer only when Root lacks repository, ownership, call-chain, or impact context.
- Use Reviewer after material-risk changes involving security, concurrency, persistence, transactions, state ownership, trust boundaries, complex API contracts, or major refactors; preserve the review requirements above.
- Explorer and Reviewer must not modify files even if runtime permissions allow writes.
- Only Root delegates. Prefer serial work and the fewest useful agents; parallel work needs independent inputs and disjoint file ownership.
- Use `.agents/skills/zhifan-orchestrate/SKILL.md` for delegation guidance.
