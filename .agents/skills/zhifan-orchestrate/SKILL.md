---
name: zhifan-orchestrate
description: Choose minimal bounded delegation for zhifan-learning implementation, missing repository evidence, or material-risk review. Handle simple tasks directly.
---

# Project orchestration

Preserve AGENTS.md and its canonical rules. Model and effort defaults, concurrency,
delegation tool settings, and sandbox intent belong to `.codex/config.toml` and
`.codex/agents/*.toml`; do not maintain another routing table here.

## Choose a bounded need

Delegate only when it adds clear quality, context, or cost value. Complexity alone
does not justify a child. Root normally handles external research and simple work.
Choose roles independently; there is no fixed Explorer -> Worker -> Reviewer pipeline.

- Explorer gathers missing facts needed for Root's current decision: repository
  exploration, ownership and execution-path tracing, source-of-truth identification,
  and bounded evidence gathering. Use it only when the question is independently
  bounded, the result can be concise, and it avoids substantially expanding Root's
  context. Simple grep/read work stays with Root. Explorer does not implement code.
- Worker executes an already defined, bounded implementation with explicit file
  ownership and targeted verification. Root supplies the goal, contract, acceptance
  criteria, scope, and expected evidence. Unclear contracts, unresolved architecture,
  ownership conflicts, or required scope expansion return to Root before work continues.
- Reviewer independently checks schema, auth/authorization, concurrency, persistence
  invariants, shared contracts, the core learning model, broad behavioral changes,
  merge-critical changes, or an unresolved correctness concern held by Root. Preserve
  required independent review in `docs/DEVELOPMENT_LOOP.md`. Ordinary docs, small UI
  changes, clear bug fixes, and simple type changes use Root self-review plus relevant
  tests unless one of those risks applies.

## Effort escalation

Keep configured defaults for normal coding, debugging, and implementation. Root may
explicitly escalate from high to xhigh for genuinely high uncertainty, high blast
radius, and low reversibility: architecture, core data models, difficult concurrency,
major contract redesign, or difficult root-cause analysis. Do not make xhigh/max a
normal default or infer escalation from file count.

Explorer or Worker may use max only when an unusually difficult bounded assignment
demonstrably needs it. Reviewer may use high for genuinely high-risk review. Select
an exception only through a supported runtime control and verify its effective
metadata. Custom role defaults can take precedence over spawn overrides; report an
ignored override instead of changing defaults or adding a router/workaround.

## Fresh Reviewer context

When review is warranted, select the named `reviewer` role with `fork_turns="none"`.
Do not inherit the implementation conversation. Send a compact packet containing only:

`TASK`, `EXPECTED_BEHAVIOR`, `RELEVANT_INVARIANTS`, `FILES_CHANGED / DIFF`,
`TEST_EVIDENCE`, and `KNOWN_UNVERIFIED`.

Identify the repository and exact base/HEAD or working diff within those fields.
Supply paths and actual test results, not Root's implementation reasoning. Reviewer
independently reads the relevant diff, contracts, and necessary repository docs.
No separate packet file is required. Reviewer reports findings and review limits;
Root resolves findings and makes the acceptance decision.

## Execution and lifecycle

Start the fewest useful children; parallel work needs independent inputs and disjoint
file ownership. Respect the configured child ceiling. Only Root delegates; leaf
agents do not spawn or delegate further work. Do not repeatedly poll child status.
Wait only when Root has no useful independent work. Summarize completed child output
back into Root's context, including evidence, verification, and remaining limitations.

Explorer and Reviewer must not modify files or mutate external services even when
runtime permissions permit it. Use repository reads, git diff/status, and supplied
test evidence for their assignments. Worker uses local workspace tools required by
its scope; delegation does not expand external service permissions or authorization
to commit, publish, or merge.

Parent live sandbox/approval overrides can supersede custom-agent defaults; these
behavioral restrictions do not establish mechanical read-only isolation. Do not claim
per-role MCP/tool filtering without runtime evidence. Do not add cleanup hooks,
watchdogs, reapers, process killers, or periodic lifecycle polling.
