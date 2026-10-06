# TEST GATE

This is the canonical validation contract. Apply every row that matches the change.

## Changed surface → minimum required validation

| Changed surface | Minimum required validation |
| --- | --- |
| Documentation/comments only; no executable behavior, configuration, dependency, or release metadata changes | `git diff --check` for unstaged changes and `git diff --cached --check` for staged changes; check changed claims, canonical links, and private information against current facts. No application build required. |
| Repository governance/tool configuration without application behavior changes | Applicable syntax checks, active-reference checks, and diff whitespace checks. No application suite required. |
| Localized backend behavior or tests | Relevant pytest files through the canonical backend interpreter below. |
| Shared backend behavior, persistence, migrations/upgrades, core learning semantics/state transitions, shared API contracts, or multiple backend areas | Full backend suite through the canonical interpreter, including regression coverage for affected persisted-data integrity, API behavior, and source traceability. |
| Frontend behavior, tests, application configuration, or dependency metadata | Frontend tests, lint, and build below. |
| Rust/Tauri code or configuration | Rust tests below and checks covering the changed desktop behavior. |
| Desktop startup, packaging, or desktop release behavior/metadata | Rust tests, Tauri build below, and startup/package validation on the affected platform. Check process handling and independence from an unintended development server. |
| Cross-frontend/backend contracts, persisted-state semantics, or a complete learning flow | Applicable backend and frontend gates, plus integration/regression checks covering the changed flow and both sides of the contract. |
| Dependency manifests or lockfiles | Manifest/lockfile agreement where a lockfile exists, affected component gates, and the clean/reproducible setup path when practical. Dependency setup is separate from validation. |
| Release metadata or a release candidate for user testing/distribution | Full release gate below. |

## Canonical backend interpreter

The canonical environment is `backend/.venv`, created with the exact Python
version in `backend/.python-version`. Setup is defined in
[`backend/README.md`](../backend/README.md#linux-development-environment).
The backend uses standard venv and the `pyproject.toml` dev extra; it has no
project uv/mise environment or dependency lockfile.

From the repository root on Linux:

```bash
bash scripts/backend-python.sh -m pytest tests/<relevant-test-file>.py
```

For the full backend suite:

```bash
bash scripts/backend-python.sh -m pytest
```

The entrypoint locates `backend/.venv/bin/python` relative to the script, checks
the exact pinned version, reports the executable/version, and runs from `backend`.
It does not rely on cwd, activation, PATH Python, or `ZHIFAN_BACKEND_PYTHON`.
Missing environment, dependencies, or a version mismatch means `BLOCKED`.
Validation must not silently install dependencies or switch to system/temporary
Python; backend verification uses the canonical environment.

For Windows-specific verification, use `backend/.venv/Scripts/python.exe` and
report its executable/version against the same pin. Windows environment setup
and execution require their own verification.

## Frontend gate

From `frontend`:

```bash
npm test
npm run lint
npm run build
```

## Rust / Tauri gate

From `frontend/src-tauri`:

```bash
cargo test
```

When desktop startup, packaging, or release readiness is affected, from `frontend`:

```bash
npm run tauri build -- --no-bundle
```

Validate the resulting desktop startup/package on the affected platform. Windows
portable packaging uses [`scripts/package_windows_portable.ps1`](../scripts/package_windows_portable.ps1).
A no-bundle build alone does not establish portable artifact readiness.

## Release gate

Required:

- Full backend suite through the canonical entrypoint.
- Frontend tests, lint, and build.
- Rust tests and the Tauri release build from the supported platform/build path.
- Version consistency across release metadata.
- Tracked-file and changed-content checks for real credentials/access material,
  private machine information, and unintended generated output/logs/caches.
- Release-note claims supported by current implementation and validation.
- Desktop startup and package/artifact validation relevant to the release.

Configuration, credentials handling, packaging, and repository-hygiene changes
also require the applicable private-information and generated-artifact checks.
A release cannot be declared ready while any required check fails or lacks
current execution evidence.

## Validation evidence

Report exact commands and current results:

- `PASS`: executed successfully.
- `FAIL`: executed and failed.
- `BLOCKED`: required validation could not execute, including environment,
  dependency, or version problems.
- `NOT RUN`: not executed; state why. An unexecuted required check never counts as `PASS`.

Historical results are context, not current evidence. A regression outside the
initial change surface requires the additional affected gate and regression checks.
