@AGENTS.md

# Claude Code Compatibility

`AGENTS.md` is the repository-wide instruction entry point. This file only adds Claude Code-specific compatibility guidance and must not duplicate repository governance.

## Read order

1. Read `AGENTS.md`.
2. Read only the canonical documents relevant to the current task.
3. For frontend work, consult `docs/FRONTEND_SPEC.md` and `docs/DESIGN.md` when they are relevant.
4. For product decisions, consult `docs/PRD.md` and `docs/DECISIONS.md`.
5. For development workflow and validation, consult `docs/DEVELOPMENT_LOOP.md` and `docs/TEST_GATE.md`.

## Working rules

- Do not assume a machine-specific absolute repository path.
- Before writing, confirm the current repository/worktree, branch, `git status -sb`, and `HEAD` as required by `AGENTS.md`.
- Do not redirect work to another worktree or directory merely because it was used historically.
- Do not maintain `docs/AI_WORKLOG.md` as a mandatory per-change task log. Git commits, pull requests, test output, and task reports are the primary execution evidence.
- Keep Claude-specific instructions here minimal. Stable repository rules belong in `AGENTS.md`; detailed domain rules belong in their canonical documents.
