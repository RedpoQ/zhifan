# Version Management

`VERSION.json` is the single human-maintained source for the code version.
Language and toolchain manifests are mirrors required by their respective tools;
they are not independent version authorities. Git tags record release results and
are not part of the code's version state.

The current maintenance-line candidate is:

- `version`: `0.2.0-alpha.1`
- `displayVersion`: `v0.2-alpha.1`
- `channel`: `alpha`

`version` is the SemVer machine version consumed by package managers and build
tools; `displayVersion` is the product label used by the UI, `/health`, and
artifact names. Neither is derived from the other; both are maintained
explicitly in `VERSION.json`.

The backend loads this manifest at runtime. A missing file, invalid JSON, or a
missing required field is a startup error; the backend does not silently fall
back to a hard-coded version.

This candidate version has not been declared as published by this document.
Public release status is determined by the public repository's release event,
tag, artifacts, and checksums.

The consistency check is:

```powershell
python scripts/check_version_consistency.py
```

It validates the root manifest and its SemVer machine version, the npm, Cargo,
Tauri, and backend Python package mirrors, the Vite build-time injection, and removal of legacy UI
version labels. The frontend does not fetch `VERSION.json` at runtime; changing
the version requires rebuilding the frontend. Lockfiles remain tool-generated
mirrors and must not be edited as independent version sources.

## Portable build modes

The Windows portable packaging script reads the root `VERSION.json` and runs the
version consistency check before any frontend or desktop build. Its existing
`-Version` argument remains supported, but an explicitly supplied value must
exactly equal `displayVersion`. The script copies `VERSION.json` into the
portable root so a fresh extract does not depend on the source checkout.

Candidate mode is the default:

```powershell
.\scripts\package_windows_portable.ps1 `
    -ReleaseRoot <candidate-output-directory>
```

Candidate directory, ZIP, and checksum names include both `candidate` and the
current short commit SHA. Candidate packaging requires a clean worktree and the
log explicitly states that the artifact is not a public release. Candidate
names can never collide with formal release attachment names.

Formal release mode is explicit:

```powershell
.\scripts\package_windows_portable.ps1 -Release `
    -ReleaseRoot <release-output-directory>
```

Before building, formal mode requires a clean worktree, a resolved branch and
commit, and exactly one tag on the current HEAD. That tag must exactly equal
`VERSION.json.displayVersion` and must peel to the current commit. A same-named
tag elsewhere in the repository does not satisfy this gate.

`displayVersion` is a product label, not proof that the current commit has been
released. Existing release tags are immutable and must never be moved to make a
gate pass. A formal GitHub release still requires publishing the intended
artifact to the public repository and independently verifying its SHA256; the
packaging script does not create tags, push, or create a GitHub Release.
