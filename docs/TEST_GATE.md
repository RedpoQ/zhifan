# TEST GATE

## Purpose

Choose validation from the actual change surface and risk. This file defines reusable test gates; feature-specific historical acceptance checklists do not belong here.

General order:

```text
targeted checks
→ affected regression
→ full checks when shared behavior, persistence, contracts, desktop packaging, or release scope justify them
```

Always report the commands actually run and their results. A required check that cannot run is `BLOCKED`, not `PASS`.

## Baseline hygiene

Before validating a change, inspect:

```powershell
git status -sb
git diff --check
```

Use `rg` for repository search and audit work. Respect normal `.gitignore` filtering unless ignored files are explicitly relevant.

## Documentation-only changes

Trigger: only documentation or comments changed and no executable behavior, configuration, dependency, or release metadata changed.

Minimum:

```powershell
git diff --check
git diff --stat
```

Review changed documentation for:

- claims that contradict current implementation;
- stale source-of-truth links;
- machine-specific paths or private information;
- planned features described as implemented.

No application build is required unless the documentation change also modifies generated/configured behavior.

## Backend changes

Trigger: backend application code, backend tests, persistence logic, API contracts, or backend dependency metadata changed.

### Canonical backend interpreter

The canonical development environment is `backend/.venv`, created with the exact
Python version in `backend/.python-version`. Setup is defined in
[`backend/README.md`](../backend/README.md#linux-development-environment).
The project uses standard Python venv and its existing `pyproject.toml` dev extra;
there is no project uv/mise environment or dependency lockfile.

From the repository root on Linux, use:

```bash
bash scripts/backend-python.sh -m pytest tests/<relevant-test-file>.py
```

This entrypoint locates `backend/.venv/bin/python` relative to the script, checks
its version against `backend/.python-version`, reports `sys.executable` and the
Python version, then runs from `backend`. It does not depend on the caller's cwd,
activation, PATH Python, or `ZHIFAN_BACKEND_PYTHON`. Missing environment, version
mismatch, or missing dependencies means `BLOCKED`; verification never installs
packages or falls back to a temporary/system interpreter.

For Windows-specific verification, use `backend/.venv/Scripts/python.exe` and
report its executable/version against the same pin. That platform's environment
setup and execution need their own verification.

Start with the narrowest relevant test selection.

Run the full backend suite when the change affects shared application behavior, persistence, migrations/upgrades, core learning-state transitions, shared API contracts, or multiple backend areas:

```bash
# From the repository root:
bash scripts/backend-python.sh -m pytest
```

Blocking conditions include confirmed regressions in persisted-data integrity, API contract behavior, source traceability, or the learning loop objects affected by the change.

## Frontend changes

Trigger: `frontend/src/**`, frontend tests, frontend configuration, or frontend dependency metadata changed.

Start with relevant Vitest coverage where a narrow test target exists. For normal frontend behavior changes, run:

```powershell
cd frontend
npm test
npm run lint
npm run build
```

Do not run `npm install` on every frontend task.

Use dependency installation only when needed:

- `node_modules` is absent or unusable;
- dependency metadata changed;
- lockfile validation is part of the task;
- the environment is intentionally clean.

Prefer `npm ci` when reproducing the committed lockfile in a clean environment.

Blocking conditions include failing required tests/lint/build or a confirmed regression in the user flow affected by the change.

## Desktop / Tauri changes

Trigger: `frontend/src-tauri/**`, Tauri configuration, Rust code, desktop startup behavior, packaging, or desktop-specific release metadata changed.

Run the relevant Rust checks and desktop build required by the task. Typical validation is:

```powershell
cd frontend/src-tauri
cargo test
```

and, when packaging/startup behavior or release readiness is affected:

```powershell
cd frontend
npm run tauri build -- --no-bundle
```

A release-facing desktop change is blocked by a failed required Rust/Tauri check, reliance on an unintended development server, unsafe process handling, or startup behavior that contradicts the documented desktop contract.

## Cross-cutting changes

Trigger: a change spans frontend and backend behavior, modifies shared contracts, changes persisted state semantics, or affects a complete learning flow.

Run the relevant backend and frontend gates together. Add focused integration/regression checks for the end-to-end behavior changed.

For persistence or contract changes, verify both sides of the contract rather than relying only on unit tests from one layer.

## Dependency changes

Trigger: `package.json`, lockfiles, `pyproject.toml`, Cargo manifests/lockfiles, or equivalent dependency metadata changed.

Verify:

- the lockfile and manifest agree;
- the clean/reproducible install path works when practical;
- normal tests/builds for the affected component still pass;
- no unrelated heavy dependency was introduced without a task-level reason.

## Security and repository hygiene

When the task touches configuration, release packaging, credentials handling, repository hygiene, or before a public release, inspect tracked files and changed content for accidental secrets or generated artifacts.

Useful commands include:

```powershell
git ls-files | rg -i "(^|/)(\.env|.*\.log|.*cache.*|target|gen|xwin)(/|$)"
rg -n -i "api[_-]?key|secret|token|password|authorization|bearer|sk-" -g "!*.lock"
```

Interpret matches; a text match is evidence to inspect, not automatic proof of a secret.

Release is blocked by committed real credentials/access material, unintended logs/caches/build artifacts, or private machine-specific information.

## Release gate

Trigger: version/release metadata changes or a release candidate is being declared ready for user testing/distribution.

At minimum, run the complete relevant component checks:

Run the full backend suite through the canonical entrypoint above. Then, from the
repository root:

```powershell
cd frontend
npm test
npm run lint
npm run build

cd src-tauri
cargo test
```

Also run the required Tauri release build from the repository's supported build path and perform:

- version consistency verification;
- repository hygiene / secret scan;
- release-note truthfulness review;
- desktop startup/package validation relevant to the release.

A release is `BLOCKED` if any required release check cannot run or fails.

## Risk escalation

Broaden validation when any of the following is true:

- persisted data can be created, migrated, deleted, or reinterpreted;
- a shared API/schema/contract changes;
- a core learning-state transition changes;
- destructive filesystem/process behavior changes;
- security or sensitive-data handling changes;
- the change is release-facing;
- a targeted test reveals a regression outside the initially assumed scope.

Do not preserve old phase-specific checklists in this general gate. If a feature has durable invariants, encode them in tests and the appropriate contract/design document. Historical acceptance criteria remain available in Git history rather than accumulating indefinitely in this file.
