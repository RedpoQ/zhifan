# Version Management

`VERSION.json` is the single human-maintained source for the code version.
Language and toolchain manifests are mirrors required by their respective tools;
they are not independent version authorities. Git tags record release results and
are not part of the code's version state.

The current maintenance-line candidate is:

- `version`: `0.1.1`
- `displayVersion`: `v0.1-alpha.1`
- `channel`: `alpha`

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
and Tauri mirrors, the Vite build-time injection, and removal of legacy UI
version labels. The frontend does not fetch `VERSION.json` at runtime; changing
the version requires rebuilding the frontend. Lockfiles remain tool-generated
mirrors and must not be edited as independent version sources.
