---
name: zhifan-orchestrate
description: Choose minimal bounded delegation for zhifan-learning implementation, missing repository context, or material-risk review. Handle simple tasks directly.
---

# Project orchestration

Root owns scope, risk assessment, decomposition, architecture decisions, integration,
acceptance, and final merge readiness. Preserve AGENTS.md and its canonical rules.

1. Delegate only when it adds value. Complete simple work directly; complexity
   alone is not a reason to delegate. Root normally handles external research.
2. Choose a named role for the bounded need:

   | Role | Use | Model / effort |
   | --- | --- | --- |
   | worker | Defined implementation, relevant tests and targeted validation | gpt-6-luna / max |
   | explorer | Missing repository, ownership, dependency, call-chain or impact context | gpt-6-luna / max |
   | reviewer | Independent review after integration of material-risk changes | gpt-6.1-sol / medium |

3. Start the fewest useful agents, normally one at a time. Two concurrent subagents
   is a ceiling. Parallel work needs independent inputs and disjoint file ownership.
   Assign scope, context, acceptance criteria and expected evidence. Only Root
   delegates; children must not spawn agents (`max_depth = 1`).
4. Use Reviewer for material risk in security, authentication, concurrency,
   transactions, persistence, migrations, state ownership, trust boundaries, complex
   cross-layer contracts, large refactors or merge-critical correctness. Preserve
   independent review required before merge by `docs/DEVELOPMENT_LOOP.md`.
5. Root integrates, verifies actual commands/results, resolves findings and makes the
   final decision. Worker owns relevant tests; avoid fixed agent pipelines.

Needed discovery returns to Root before implementation. Material-risk work adds
Reviewer after Root integration, then Root accepts. Ordinary local bug fixes
normally use Root self-review and relevant tests; use the canonical review triggers
in `docs/DEVELOPMENT_LOOP.md`.

## Fresh Reviewer context

When a Reviewer is warranted, use `fork_turns="none"` with the named `reviewer`
role. Explicitly request `model="gpt-6.1-sol"` and `reasoning_effort="medium"` when
the native spawn API exposes them. Do not use `fork_turns="all"` by default: it
inherits the implementation conversation and can inherit Root's high effort.

Send a compact assignment containing only:

`TASK`, `EXPECTED_BEHAVIOR`, `RELEVANT_INVARIANTS`, `FILES_CHANGED / DIFF`,
`TEST_EVIDENCE`, and `KNOWN_UNVERIFIED`.

Identify the repository and exact base/HEAD or working diff. Give paths and test
results, not Root's implementation reasoning. The Reviewer independently reads
changed files, relevant contracts, and necessary repository docs; fresh context
must not remove access to the repository or diff. No separate packet file is
required.

Use high only when the task explicitly justifies it and the current platform
supports that override. Inspect actual child model/effort metadata; if platform
routing overrides the requested effort, report it rather than changing global
agent defaults or adding a workaround. The role file remains the default Sol
medium configuration.

Explorer and Reviewer must not modify files or mutate external services. Reviewer
reports findings only: no fixes, commits or pushes. Read-only intent is not enforced
when runtime permissions inherit Root's workspace-write; behavioral isolation is
accepted at this stage. Root runs `git status --short` and `git diff --check` before
and after review and compares the affected diff for writes. Delegation does not
expand authorization to commit, publish or merge.
