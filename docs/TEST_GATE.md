# TEST GATE

This is the canonical validation contract. Validation uses **two tiers** so daily vertical slices get sub-10s feedback while pre-merge/release checks retain full coverage.

## Tier 1 — Daily Slice Fast Gate (默认日常门禁，秒级反馈)

| Changed surface | Fast validation command |
| --- | --- |
| Docs / governance / skills only | `git diff --check` and `git diff --cached --check` |
| Backend slice | Targeted `pytest` + the 4 architecture gates via `backend/.venv`: `bash scripts/backend-python.sh -m pytest tests/test_architecture_gate_imports.py tests/test_architecture_gate_sqlite.py tests/test_architecture_gate_review_sql.py tests/test_architecture_gate_frontend.py tests/<changed_test>.py` |
| Frontend slice | From `frontend/`: `npx vitest run <changed_test>`, `npm run lint`, `npm run build` |
| Cross frontend/backend slice | Run both targeted backend and targeted frontend commands above |

## Tier 2 — Pre-Merge / Release Gate (合并主干或发版前按需执行)

Run only when merging to `main`, tagging a release, touching `frontend/src-tauri/`, or explicitly requested:

- Full backend suite:
  ```bash
  bash scripts/backend-python.sh -m pytest --durations=25
  ```
- Fast frontend full unit suite (excludes heavy subprocess `*.integration.test.tsx`):
  ```bash
  cd frontend && npm test
  ```
- Frontend subprocess integration suite (starts real uvicorn + PDF worker):
  ```bash
  cd frontend && npm run test:integration
  ```
- Rust / Tauri gate (when `frontend/src-tauri/` changes):
  ```bash
  cd frontend/src-tauri && cargo test
  ```
  On Windows MSVC hosts, use `.\scripts\cargo-windows-msvc.ps1 test`.
  For no-bundle desktop build check: `cd frontend && npm run tauri build -- --no-bundle`.

## Environment & Platform Notes

- **Canonical backend interpreter**: `backend/.venv` (exact version in `backend/.python-version`). Always invoke via `bash scripts/backend-python.sh` on Linux or `backend/.venv/Scripts/python.exe` on Windows so imports resolve against the active worktree. Do not install or upgrade dependencies silently.
- **Ports**: 8010 / 5173 / 3199 are reserved for manual/acceptance runs; run only one instance at a time.
- **Line endings on fixtures**: `backend/tests/fixtures/**` is marked `-text` in `.gitattributes` because source-fidelity tests verify exact bytes and SHA-256 hashes; write binary/UTF-8 test fixtures with `encoding="utf-8"` and `newline="\n"`.
- **Node / localStorage**: `frontend/src/test/setup.ts` provides an in-memory `localStorage` fallback when Node >= 25 WebStorage shadows jsdom.

## Reporting Rules

Report exact executed commands and observed status (`PASS` / `FAIL` / `BLOCKED` / `NOT RUN`). Never mark unexecuted checks as `PASS`.
