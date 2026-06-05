@AGENTS.md

# Claude Code Specific Instructions

## 1. Operating Mode

Claude Code must follow the repository rules in `AGENTS.md`.

Before making changes, inspect only the files needed for the current task.

Do not scan the whole repository unless the task explicitly requires a full audit.

## 2. Current Priority

The current priority is:

前端静态骨架开发。

Do not start backend, PDF parsing, SQLite, DeepSeek API integration, or Electron packaging.

## 3. Before Editing

Before editing files:

1. Run `git status`
2. Read the relevant docs:
   - `docs/DESIGN.md`
   - `docs/FRONTEND_SPEC.md`
   - `docs/DEV_PLAN.md`
3. Check whether the task belongs to the current phase.

If the task conflicts with current phase boundaries, report the conflict instead of implementing it.

## 4. Output Requirement

After any code change, output:

1. Changed files
2. Added files
3. Deleted files
4. Commands run
5. Validation result
6. Remaining risks
7. What was intentionally not implemented

## 5. Safety Rules

Never commit or expose:

- API keys
- `.env`
- real user PDFs
- local databases
- personal data
- generated dependency folders

Never run destructive commands unless explicitly requested.

Forbidden commands unless explicitly approved:

```bash
rm -rf
git reset --hard
git clean -fd
git push --force
```
