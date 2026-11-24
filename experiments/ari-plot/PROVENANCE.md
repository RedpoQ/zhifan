# Provenance

## Upstream

| Field | Value |
| --- | --- |
| Package | `ari-plot` 0.1.0 (`packages/plot` in `nichochar/ari`) |
| Upstream checkout | `67afa0eaff511150b25faca5e9260e3856ec46ad` |
| Read-only source path used here | `/home/redpoq/code/fusion-external-src/ari/packages/plot/` (via `ARI_PLOT_SRC`) |
| License | MIT, `Copyright (c) 2026 ARI contributors` (`reference/LICENSE`) |
| Files copied | 10 TypeScript modules plus the license; see `reference/SHA256SUMS` |

The snapshot is **byte-identical** to upstream, including upstream's
extensionless relative imports and TypeScript parameter properties. Nothing was
rewritten. `scripts/sync-reference.sh` re-verifies every hash (and can re-copy
with `--write`). `scripts/ts-resolve.mjs` is a Node resolve hook that appends
`.ts` to extensionless relative specifiers, so the untouched files load.

## Why these files

| File | Why it is needed |
| --- | --- |
| `language/{types,tokenize,expression,parse}.ts` | the AST, grammar and document model the interpreter walks |
| `compile/{types,scope,js,inline,derivative}.ts` | the behaviour under test (`toJs`, `inlineFunctions` depth rules, `scopeOf`, derivative ASTs) |
| `compile/glsl.ts` | the numeric contract the implicit field interpreter reproduces |
| `LICENSE` | MIT notice |

Nothing else from upstream is vendored. The scene/UI layers need three.js and a
browser, and this experiment deliberately stays out of both.

## What is not copied or derived

- No upstream file was modified, so the upstream test suite remains a valid
  oracle for the vendored snapshot.
- The experiment does not add dependencies, does not import three.js, and does
  not touch the product (`frontend/`, `backend/`, Artifact interfaces, CSP,
  ports). It is not wired into any product code path.

## Third-party notices

`reference/` is MIT-licensed code from `nichochar/ari`. Its license text is kept
in `reference/LICENSE`; the copy must retain it if this directory is ever
redistributed.
