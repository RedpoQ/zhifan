# Development Environment

This document records the current local development and release-validation
responsibilities. It complements the development process in
[`DEVELOPMENT_LOOP.md`](DEVELOPMENT_LOOP.md), Git conventions in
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
`stable`.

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

The Linux environment owns day-to-day implementation and test execution. The
Windows environment validates the Desktop, MSVC, Tauri Windows, and portable
artifact path after the development changes are pushed.

## Scope and Non-Claims

This document describes local development and validation responsibilities only.
It does not claim a CI/CD pipeline, production deployment, or general
cross-platform release support.
