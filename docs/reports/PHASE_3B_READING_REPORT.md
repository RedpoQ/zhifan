# Phase 3 / Slice 3B — reliable reading candidate report

## Delivery status

```text
TASK=PHASE_3_SLICE_3B
BRANCH=feat/phase3b-reading
BASE_SHA=5a65d5e5b28727e369fa4ea6d4a4a7f6aca92039
FILES_CHANGED=21 (listed below)

PPTX_INDENT_FIDELITY=PASS (literal indentation, tabs, soft breaks, paragraphs, bullet levels, basic tables)
PDF_BASELINE=PASS (two-page text/order/page-number and no-text failure regressions)
FULL_READING_API=PASS (RESOLVED / PAGE_SCOPE / UNLOCATABLE, read-only)
FRONTEND_READER=PASS (React, four-format real-backend integration and headless Chromium; native GUI NOT_RUN)
SOURCE_NAVIGATION=PASS (map/workbench/review links, exact chunk anchor, return route)
REVISION_CONSISTENCY=PASS (retained old references in all four formats)
HISTORY_COMPATIBILITY=PASS (existing history regression suite and read-only hash assertions)

BACKEND_FOCUSED_TESTS=PASS (108 passed, 3 existing deprecation warnings)
BACKEND_FULL_TESTS=PASS (1085 passed, 3 existing deprecation warnings)
FRONTEND_TESTS=PASS (135 passed, 10 files)
FRONTEND_LINT=PASS
FRONTEND_BUILD=PASS (TypeScript + Vite)
WINDOWS_E2E=NOT_RUN

ORIGINAL_WORKTREE_PRESERVED=YES (no writes or Git operations changing the original worktree)
REVIEW_FINDINGS=Self-review fixed unchecked DOCX table separators/missing atoms, malformed metadata failure handling and fixed-header chunk anchor spacing; independent review not performed
STATUS=PARTIAL (engineering and headless browser gates passed; native desktop and Windows validation not performed)
PR_MERGED=NO
```

No commit, push, PR creation, merge or release. No Slice 3C/3D or Phase 4 implementation/acceptance. These engineering results are **not** product-business acceptance.

## Implemented and visible

1. PPTX no longer strips literal paragraph indentation/tabs/trailing spaces. Soft breaks become newlines; paragraph boundaries remain. Tables retain rows/cells with basic textual separators. Geometry and bullet nesting do not invent source characters.
2. A read-only, revision-scoped full-body endpoint reuses existing Pages/Chunks/sidecars and the Slice 3A resolver. DOCX/Markdown source-block identity deduplication avoids overlap duplication without removing identical text at distinct positions. Unexpected unattributed tails/gaps, altered table separators, missing table atoms and malformed metadata fail closed.
3. Learning-map details expose `阅读完整正文`. Workbench feedback, per-source excerpts and review-result references link to the reader. The reader shows document/unit/revision, effective body, original quotes, logical DOCX/Markdown positions or physical PDF pages/PPTX slides. It links back to map/workbench with the unit identity.
4. Literal React text rendering preserves code/paragraph whitespace and basic table text without executing embedded HTML. No large dependency, PDF engine or AI reconstruction introduced.
5. Old units read retained old sidecars, never current body. Missing/unverifiable source data is UNLOCATABLE. Existing frozen question/snapshot/attempt/review semantics and revision gates are unchanged.

The detailed API/status/navigation contract is [READING_API_CONTRACT.md](../READING_API_CONTRACT.md).

## Changed files (complete manifest)

| File | Change |
| --- | --- |
| `backend/app/api/documents.py` | Typed reading response and GET endpoint |
| `backend/app/services/document_parsers.py` | PPTX literal whitespace/soft breaks/basic table extraction |
| `backend/app/services/document_reading.py` | Read-only exact-revision reconstruction and limitation states |
| `backend/tests/reading_server.py` | Temporary-data loopback server for frontend integration |
| `backend/tests/test_document_reading.py` | Fixed synthetic four-format API/fidelity/read-only/failure/old-revision regressions |
| `backend/tests/test_source_fidelity.py` | Existing DOCX/Markdown history test extended to reading API |
| `frontend/src/components/source/SourceCard.tsx` | Accurate optional location label, literal quote whitespace, hide redundant open action |
| `frontend/src/components/source/SourcePanel.tsx` | Reusable reader-specific source content slot |
| `frontend/src/lib/api-types.ts` | Reading contract |
| `frontend/src/lib/api.ts` | Reading GET client |
| `frontend/src/lib/utils.ts` | Format-aware physical page / slide / logical source labels |
| `frontend/src/lib/utils.source.test.ts` | Source-label regression tests |
| `frontend/src/pages/AnalysisPage.tsx` | Full-body reading entry and format-aware source preview |
| `frontend/src/pages/StudyWorkbenchPage.tsx` | Full-body, question-source and review-source links |
| `frontend/src/pages/ReadingPage.tsx` | Text reader, original-source panel, chunk anchor, return navigation and failure UI |
| `frontend/src/pages/ReadingPage.test.tsx` | Literal body/source/anchor/error/page-scope/return-route tests |
| `frontend/src/pages/ReadingPage.integration.test.tsx` | Real isolated backend + React/map/workbench/browser/desktop route integration |
| `frontend/src/routes/index.tsx` | Reader in the shared browser/desktop route tree |
| `frontend/scripts/check-reading-browser.mjs` | Installed Chromium + isolated four-format real API/browser navigation check, no extra dependency |
| `docs/READING_API_CONTRACT.md` | Status and fidelity boundaries |
| `docs/reports/PHASE_3B_READING_REPORT.md` | This candidate report |

A complete patch, including new-file contents, is supplied separately with delivery. No database tables, schema, learning model, scoring, dependency manifests, lockfiles or native Rust/config files changed.

## Validation actually executed

Current validation used the existing repository-local `backend/.venv` (canonical entrypoint verified Python 3.12.14) and frontend dependencies. No dependencies were installed in this validation session and no system/temporary Python substitution was used. The initial worktree already contained a Slice 3B candidate; its previous report results were not treated as current evidence.

| Command | Current final result |
| --- | --- |
| `bash scripts/backend-python.sh -m pytest tests/test_document_reading.py tests/test_source_fidelity.py tests/test_document_parsers.py tests/test_pdf_parser.py` | PASS — 108 passed, 3 warnings |
| `bash scripts/backend-python.sh -m pytest` | PASS — 1085 passed, 3 warnings |
| `cd frontend && npm test` | PASS — 135 passed / 10 files |
| `cd frontend && npm run lint` | PASS |
| `cd frontend && npm run build` | PASS — TypeScript and Vite production build |
| `cd frontend/src-tauri && cargo test` | PASS — 10 Rust tests; main/doc tests have 0 tests |
| `git diff --check` and `git diff --cached --check` | PASS |
| `cd frontend && node --check scripts/check-reading-browser.mjs` | PASS — JavaScript syntax check |
| `cd frontend && node scripts/check-reading-browser.mjs` | PASS — four-format DOM/API equality, source labels/chunk targets, map/workbench/evidence navigation and desktop router branch in Chromium 152.0.7977.82 / Node 24.21.0 |
| Native Linux Tauri startup / manual GUI validation | NOT_RUN — desktop router branch is covered, not native IPC or a native window |
| Tauri packaging / Windows installation, packaging, native E2E | NOT_RUN — no packaging/startup changes; no Windows execution environment |

The three backend warnings concern existing FastAPI/Starlette deprecations. The first headless browser run failed because an arbitrary Vite port was outside existing allowed CORS origins; the check now uses the existing allowed origin with strict port, without changing production CORS. Final engineering/browser gates passed.

### Evidence scope

- New inputs are deterministic **SYNTHETIC_REGRESSION**, not historical incident assets or Phase 4 samples: DOCX headings/code/tables and identical text at distinct positions; Markdown multi-paragraph/long code/repeated headings/overlap; two-page text PDF/order/page numbers and blank-PDF 422; two-slide PPTX/literal spaces/tabs/breaks/real bullet XML/visual level/table structure.
- Existing Slice 3A frozen source-fidelity fixtures and fingerprint assertions are reused.
- The frontend integration launches the canonical backend against a TemporaryDirectory, uses the same fixed four-format fixtures plus uploaded Markdown, uses real generation/list/reading/answer HTTP contracts, renders complete code/table text, navigates map → reader → existing workbench and persisted question evidence → reader, and checks both browser and DesktopPage shared routes. The installed Chromium check independently exercises full DOM text, labels/anchors and these navigations, including the actual desktop router branch (not native IPC). Desktop mode/config loading is disabled in the temporary test server. No real AI call or user database.
- Retained old PDF/PPTX bodies remain identical after reprocessing replacement sources. Existing DOCX/Markdown tests compare old LearningUnits, Questions (including Instrument Snapshot JSON), Attempts and ReviewTasks before/after reprocessing and now verify identical old reading responses, database hashes and tampered-source failure.
- Original dirty main was accessed only with read-only Git inspection. It still reports 25 status entries. A pre-implementation byte snapshot was not captured; no claim of a separately verified whole-tree before/after backup comparison is made.

## Remaining limitations and review readiness

- PDF/PPTX are **PAGE_SCOPE**, not verified original-byte citations. Existing storage lacks exact chunk-character positions, so full covered pages/slides are shown explicitly; neighboring-unit text may be included. No guessed overlap merge, OCR or page-layout restoration.
- PDF complex-column ordering remains the existing extraction limitation. PPTX geometry, inherited bullet glyphs, graphics/images/charts/grouped objects/notes/animations are not reconstructed. Reader limitations state this explicitly.
- Legacy PPTX omits empty slides; a missing covered slide/page makes reading UNLOCATABLE instead of silently skipping it. Legacy DOCX/Markdown without source sidecars also fails closed. No read-triggered repair/reprocess.
- Historical PDF/PPTX display is retained extracted page text, not a recovered original binary. Existing learning chunks may have normalized whitespace; the reader uses persisted page text and does not rewrite those chunks or old tasks.
- Basic text tables/headings only, no rich document rendering. Reader navigation does not save answer drafts or restore a particular question/session; historical units remain subject to the existing workbench revision gate.
- Native GUI/manual acceptance, Windows packaging/E2E, real provider/model quality, and Phase 4 user-business acceptance have not been performed and must not be inferred from test results.

**Ready for independent code/API/UI review: YES.** No independent review, merge or product acceptance has occurred. The reviewer should pay particular attention to source-range completeness, PAGE_SCOPE messaging, retained revision paths, and source links carrying historical unit identity.
