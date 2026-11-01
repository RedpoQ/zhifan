# AGENTS.md

## Product

知返 is a local-first personal active-learning workspace: 组织 → 理解 → 训练 → 复习.
AI is an optional enhancement. Do not expand into generic RAG chat, cloud collaboration, or an agent platform without an explicit product decision.

## Canonical sources

Read only what the current task needs.

| Need | Source |
| --- | --- |
| Product identity | `docs/PRODUCT_CHARTER.md` |
| Learning semantics (Evidence / Interpretation / Verification / Policy) | `docs/LEARNING_MODEL_V1.md` |
| Requirements and flows | `docs/PRD.md` |
| Implemented scope and known gaps | `docs/CURRENT_PRODUCT_SCOPE.md` |
| Decisions | `docs/DECISIONS.md` |
| Current phase and authorization | `docs/ACTIVE_DEVELOPMENT_ROADMAP.md` |
| Validation | `docs/TEST_GATE.md` |
| Git and merge policy | `docs/GIT_WORKFLOW.md` |

## Layout

`backend/` Python (`app/`, `tests/`) · `frontend/` React/Vite · `frontend/src-tauri/` Tauri shell · `scripts/` · `docs/` · `data/`, `design/` local assets.

## Validate

Which rows apply: `docs/TEST_GATE.md`.

```bash
bash scripts/backend-python.sh -m pytest [tests/<file>.py]
(cd frontend && npm test && npm run lint && npm run build)
(cd frontend/src-tauri && cargo test)
```

Use only `backend/.venv`; do not fall back to system Python. In your own worktree you may set up `backend/.venv` as described in `backend/README.md` and run `npm ci` in `frontend/`; never add, upgrade, or remove dependencies. If the environment is still unusable, report `BLOCKED`.

## Review

The main agent implements and tests. One read-only `reviewer` subagent (`.claude/agents/reviewer.md`) takes an independent pass over the finished diff.

- Dispatch it only after the change is complete and its checks have run, so it reviews the real diff rather than the plan.
- Each finding carries `file:line` and a triggering condition; the reviewer never edits files.
- Treat the report as input, not fact: confirm or refute every blocking finding before acting on it.
- The reviewer does not commit, push, merge, or publish.
- Reports are in Chinese and cite the commands actually run, with their real output.
- Skip the pass for a one- or two-line change, a wording fix, or a diff you have read line by line yourself — you still own the result.

## Rules

- Report only validation that was actually run. Distinguish planned behavior from implemented fact.
- Work on a task branch in its own worktree; never on `main`.
- Do not merge, publish, or start the next phase unless the user reserved it for you.
- No `git push --force`, `git reset --hard`, `git branch -D`, or `rm -rf` on repo/worktree directories.
- Do not read, print, or commit credentials, tokens, `.env`, or auth/backup files.
- Use only the 31xx/32xx ports assigned in the task contract; never 18xxx (manual acceptance environment).
- Logs and scratch output go to `.logs/` inside the worktree (git-ignored), never `/tmp`.
- Do not overwrite unrelated changes. Stay inside the files named in the task contract.
