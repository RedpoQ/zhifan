# Development Environment

This document records the current local development and release-validation
responsibilities. It complements Git conventions in
[`GIT_WORKFLOW.md`](GIT_WORKFLOW.md), and validation gates in
[`TEST_GATE.md`](TEST_GATE.md).

## Primary Development

### Omarchy Linux

Omarchy Linux is the primary development environment for:

- daily coding;
- backend development;
- frontend development;
- tests; and
- Tauri Linux development validation.

### Current Verified Linux Baseline

| Item | Verified baseline |
| --- | --- |
| OS | Omarchy `4.0.3-1` |
| Python | `3.12.14` via mise |
| Node | `24.21.0` via mise |
| Rust | `1.98.1` stable via rustup |

The corresponding toolchain ranges are Python `3.12.x`, Node `24.x`, and Rust
`stable`. npm checks the supported Node major on install. The frontend wrapper
also checks the minimum version pinned in [`.node-version`](../.node-version).

Validation provenance:

- Validation date: `2026-09-15`;
- commit SHA: `0247be7a3f4560a6a8cb8eeea746ff9311916cca`.

The validation summary is:

- backend: `472 passed`;
- frontend: `68 passed`;
- Rust: `10 passed`;
- lint: `PASS`;
- build: `PASS`;
- Tauri Linux build: `PASS`.

These results are the current verified Linux baseline. For a new change, use
the applicable gates in [`TEST_GATE.md`](TEST_GATE.md) and report the checks
actually run.

## Release Validation

### Windows

Windows is used for release validation of:

- Windows Desktop;
- the Tauri Windows build with the MSVC toolchain; and
- portable release artifact verification.

This role does not make Windows the primary backend or frontend development
environment.

## Repository Workflow

GitHub is the repository source of truth.

The normal development flow is:

```text
Linux: clone → develop → test → commit/push
Windows: release validation
```

Omarchy owns the authoritative development checkout, implementation, normal
build/test execution, and repository Agent configuration. Windows provides Codex
Desktop/general interaction and Windows-specific verification when needed; it
does not maintain a persistent Zhifan development checkout or require checkout
synchronization with Omarchy. Windows verification uses the relevant task's source
or artifacts.

The canonical backend development environment is `backend/.venv`, using the exact
version in `backend/.python-version`. Setup is in
[`backend/README.md`](../backend/README.md#linux-development-environment); tests use
`bash scripts/backend-python.sh -m pytest` as defined in
[`TEST_GATE.md`](TEST_GATE.md#canonical-backend-interpreter). The dated Linux
baseline above is historical validation provenance, not current test evidence.

## Scope and Non-Claims

This document describes local development and validation responsibilities only.
It does not claim a CI/CD pipeline, production deployment, or general
cross-platform release support.
