# TEST GATE

This is the canonical validation contract. Apply every row that matches the change.

## Changed surface → minimum required validation

| Changed surface | Minimum required validation |
| --- | --- |
| Documentation/comments only; no executable behavior, configuration, dependency, or release metadata changes | `git diff --check` for unstaged changes and `git diff --cached --check` for staged changes; check changed claims, canonical links, and private information against current facts. No application build required. |
| Repository governance/tool configuration without application behavior changes | Applicable syntax checks, active-reference checks, and diff whitespace checks. No application suite required. |
| Localized backend behavior or tests | Relevant pytest files through the canonical backend interpreter below. |
| Architecture gate tests (`backend/tests/test_architecture_gate_*.py`), a new gate rule, or the gate baseline | The gate's own pytest files (the copy-paste command and the file list are in `ARCHITECTURE_GATE.md`) and the full backend suite; every new rule must include a negative test that fails on an injected violation. |
| Shared backend behavior, persistence, migrations/upgrades, core learning semantics/state transitions, shared API contracts, or multiple backend areas | Full backend suite through the canonical interpreter, including regression coverage for affected persisted-data integrity, API behavior, and source traceability. |
| Frontend behavior, tests, application configuration, or dependency metadata | Frontend tests, lint, and build below. |
| Rust/Tauri code or configuration | Rust tests below and checks covering the changed desktop behavior. |
| Desktop startup, packaging, or desktop release behavior/metadata | Rust tests, Tauri build below, and startup/package validation on the affected platform. Check process handling and independence from an unintended development server. On Windows, desktop acceptance follows the `windows-tauri-acceptance` skill — see [Desktop acceptance](#desktop-acceptance-windows). |
| Cross-frontend/backend contracts, persisted-state semantics, or a complete learning flow | Applicable backend and frontend gates, plus integration/regression checks covering the changed flow and both sides of the contract. |
| Dependency manifests or lockfiles | Manifest/lockfile agreement where a lockfile exists, affected component gates, and the clean/reproducible setup path when practical. Dependency setup is separate from validation. |
| Release metadata or a release candidate for user testing/distribution | Full release gate below. |

## Desktop acceptance (Windows)

Desktop acceptance drives the real `zhifan-desktop.exe` and a real WebView2 instance; nothing in the desktop path is stubbed. The procedure is defined by the `windows-tauri-acceptance` skill, which lives outside this repository — candidate identity, process isolation, the backend scenario set and the evidence format all come from there. This repository does not ship an acceptance harness, so a desktop pass is only as good as the skill version it was run under; record that.

Three constraints that have bitten this project before, worth checking before a run is accepted:

- The executable must be newer than `frontend/src-tauri/src/`. A stale binary lets every check pass against old code.
- The debug build is a console-subsystem binary — `windows_subsystem = "windows"` applies only to release — so launching it directly opens a console window. Hide the auxiliary processes; do not close a window that carries the `devUrl` server.
- A page showing `ERR_CONNECTION_REFUSED` with a `localhost` origin means the debug path was launched without its `devUrl` server. Record the page URL, the launch command, the EXE path and the build provenance before concluding anything about the backend, keys or network.

One run at a time: 8010, 5173 and 3199 are fixed ports, and a packaged `frontendDist` build is a different path from the `devUrl` one.

Rust checks on Windows: the default `x86_64-pc-windows-gnu` toolchain fails to link this crate (`ld.exe: error: export ordinal too large`). Run the Rust gate through the wrapper, which always selects the installed MSVC toolchain:

```powershell
.\scripts\cargo-windows-msvc.ps1 test
```

Passing `rustup run stable-x86_64-pc-windows-msvc cargo ...` by hand is equivalent, but a bare `cargo` is not: it uses whatever `rustup default` points at. There is deliberately no `rust-toolchain.toml` pin — it would force the Windows host triple onto the Linux development machines, which build this crate natively.

Verified on this repository: `24 passed; 0 failed; finished in 2.11s`. `cargo test` does not rebuild `target/debug/zhifan-desktop.exe`, so an existing acceptance binary stays valid across a test run.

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

A task worktree does not get its own `backend/.venv`. Symlinking it to the main
checkout's venv is acceptable (the dependency set is identical, and installing
per worktree is not allowed), but that venv has the main checkout
editably installed: running `python <script.py>` or plain `pytest` from the wrong
cwd can import `app` from the **main** checkout and silently validate the wrong
tree. Run through `scripts/backend-python.sh` (it runs from `backend`) and, when
in doubt, confirm `python -c "import app; print(app.__file__)"` points at the
worktree you meant to test.

For Windows-specific verification, use `backend/.venv/Scripts/python.exe` and
report its executable/version against the same pin. Windows environment setup
and execution require their own verification.

Two platform facts this suite depends on, both enforced by the repository rather
than by assertions:

- `backend/tests/fixtures/**` is marked `-text` in the root `.gitattributes`.
  The source-fidelity tests assert the exact fixture bytes and the hashes in
  `SHA256.json`, so a checkout must not translate line endings. A checkout that
  predates that rule keeps CRLF files until the path is re-checked-out:
  `git rm -r --cached backend/tests/fixtures && git checkout HEAD -- backend/tests/fixtures`,
  then confirm `git check-attr text -- backend/tests/fixtures/source-fidelity/SR-ZF-B02-MD-001/input.md`
  reports `text: unset` and `git ls-files --eol backend/tests/fixtures` settles
  on `w/lf`.
- `backend/tests/test_agent_dsh_runtime.py` launches its fake runtime as
  `<interpreter> fake_dsh_runtime.py`, not through a shebang launcher, because a
  Windows `CreateProcess` cannot execute a script. No POSIX shell is involved,
  so the same spawn/handshake/cancel assertions run on both platforms.

Test code must not depend on the platform's default text encoding or newline
sequence. The gate is also run on a Chinese Windows checkout, where the default
encoding is cp936 and the default write newline is CRLF, so a test that writes
Chinese source text or compares text/bytes must pass `encoding="utf-8"` and,
wherever the written bytes are later read back, hashed or parsed as evidence,
`newline="\n"`. Product code already opens user files and sidecars with an
explicit `encoding="utf-8"`; nothing in `backend/app` reads a user file with the
locale default.

## Frontend gate

From `frontend`:

```bash
npm test
npm run lint
npm run build
```

### Node version

The gate is verified green on **Node 24.21.0 and Node 26.13.0**; `.node-version`
records the intended pin. Do not report "the whole suite is red" as a code
defect before checking the interpreter: from Node ≥ 25 the built-in Web Storage
global (`localStorage`) exists but is unusable unless `--localstorage-file` is
passed, and it shadows the one jsdom installs. Every test then fails in
`afterEach` with `Cannot read properties of undefined (reading 'clear')`.
`src/test/setup.ts` installs an in-memory `localStorage` when jsdom's is
missing, so this no longer depends on the Node version — keep that guard in
place rather than pinning the interpreter alone.

Two machine facts worth knowing before blaming the repo:

- Omarchy's mise config (`/etc/mise/conf.d/omarchy-tools.toml`) sets
  `locked_scopes = ["project", "global"]`, so a repository `.node-version` is
  **ignored** on that machine; `mise exec node@24.21.0 -- npm test` is the
  explicit escape hatch.
- `NODE_OPTIONS=--no-experimental-webstorage` also neutralises the Node global
  if you need a one-off run without touching the setup file.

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
