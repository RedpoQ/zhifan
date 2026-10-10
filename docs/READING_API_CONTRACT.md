# Revision-scoped text reading — Phase 3 / Slice 3B candidate

This is a candidate engineering contract, not a release or Phase 4 acceptance claim.

## Existing implementation reused

- `documents.file_path` locates the retained document directory; `learning_units.content_revision_id` selects the revision. No new database table, migration, or stored learning semantics.
- Ingestion already retains `metadata.json`, `chunks.jsonl`, `pages.jsonl` and revision directories. DOCX/Markdown also retain immutable original bytes and source segments from Slice 3A.
- The internal `get_chunk_sources()` resolver checks original byte fingerprints, original positions, quotes, and displayed ranges. Reading calls this resolver, not text search.
- React Router's `createAppRoutes()` is used by both browser routing and `DesktopPage.useRoutes()`. The text reader reuses SourceCard/SourcePanel and existing styling; no rendering dependency added.

## GET `/api/documents/{documentId}/learning-units/{learningUnitId}/reading`

No request body, API Key, generation, reprocessing, rescoring, history repair, migration, or write. The service opens SQLite in `mode=ro`. Unknown document/unit or mismatched membership returns 404 `LEARNING_UNIT_NOT_FOUND`.

Response:

```typescript
{
  documentId: string;
  learningUnitId: string;
  contentRevisionId: string | null;
  documentTitle: string; // exact sidecar metadata, not substituted current title
  unitTitle: string;
  status: 'RESOLVED' | 'PAGE_SCOPE' | 'UNLOCATABLE';
  limitations: string[];
  blocks: Array<{
    id: string;
    text: string; // full persisted effective text, not summary/excerpt
    section: string | null;
    chunkIds: string[];
    locationType: 'logical' | 'page' | 'slide';
    number?: number | null;
    sources: object[]; // existing resolver source segments, not upgraded snapshots
  }>;
}
```

### `RESOLVED`

For DOCX/Markdown, every referenced chunk must resolve against that exact revision's original evidence. Source atoms are reconstructed from persisted chunk ranges. Identity-based deduplication uses `blockId` plus matching text and exact locators/quote hashes: identical text at different positions is retained. Tables retain the stored cell separators and rows. Only the chunker's inter-block newline and parser-declared DOCX table cell/row/paragraph separators are permitted unattributed separators. Table atom order and block/chunk ranges are checked; unexpected gaps/tails, altered separators or missing atoms fail closed. Atomic oversized code blocks remain complete.

`source.locator` uses Markdown UTF-8/character/line ranges or DOCX OOXML body/row/cell/paragraph ordinals. Logical containers are never physical pages. Original source quotes are available alongside effective display text; Markdown display transformations are not labeled literal originals.

### `PAGE_SCOPE`

For PDF/PPTX, existing chunks lack exact character source ranges. Return the full persisted pages/slides covered by those chunks, in stored order, once per number. This is intentionally a superset of the unit's text and may include adjacent-unit material. It is **not** a verified original-byte quote. Missing/duplicate covered pages fail closed, rather than guessing alignment or overlap.

PDF numbers are physical pages; PPTX numbers are slides. PDF extraction keeps the existing parser baseline (including no-text failure). It does not promise complex multi-column reading order, visual reconstruction or OCR. PPTX preserves literal spaces, tabs, paragraph breaks and normalized soft breaks in persisted page text, but does not infer indentation from geometry or bullet level. Basic tables use ` | ` between cells and newlines between rows.

The pre-existing PDF/PPTX chunk normalizer still normalizes whitespace for learning derivations; the reader deliberately uses persisted page text instead. Existing historical chunks, questions, scoring rules and snapshots are not rewritten.

### `UNLOCATABLE`

Missing revision identity, sidecars, chunks, evidence or inconsistent ranges return an empty `blocks` array and a limitation. An old unit never uses current chunks/pages. A missing old revision title is not silently replaced with the current title. Legacy DOCX/Markdown without Slice 3A source sidecars cannot be reliably rebuilt.

## Frontend navigation

- Learning-map detail: `阅读完整正文` → `/read/{documentId}/{unitId}`.
- Workbench: full-body reading link; feedback's `查看原文依据` and per-source links target the question's unit and `?chunkId=...`.
- Reader: first relevant block anchor for the exact chunk; unrelated chunk IDs show an explicit warning, not a fuzzy match.
- Exact chunk anchors reserve space for the fixed navigation header so the target remains visible.
- Reader → map or workbench with the same unit identity in router state. The reader does not persist answer drafts or resume a particular question/session.
- SourceCard shows literal quotes and accurate logical positions. Page-scoped material explicitly says that it is not a verified precise citation.

## Browser integration check

`cd frontend && node scripts/check-reading-browser.mjs` uses installed Chromium and Node's built-in WebSocket/DevTools client. It starts the canonical Python test server with the same four-format synthetic fixtures, an isolated temporary database, a temporary browser profile, and Vite on the existing allowed CORS origin `127.0.0.1:5173` (strict port; never stops a user's server). It compares DOM body text with the real reading API, checks location labels and exact chunk targets, navigates map → reader → workbench → persisted question evidence → reader, and exercises the desktop routing branch. No dependency download or real AI call. This is a headless browser/dev-route check, not native Tauri IPC/startup, packaging or Windows E2E.

## Deliberate limitations

Plain-text paragraphs/headings and text tables only; no general document layout engine, PDF.js, HTML execution, OCR, slide image/chart/group/notes extraction, AI reconstruction, annotations, bookmarks or editing. Existing PPTX parsing omits empty slides; if this leaves a gap inside a covered stored page range, reading returns UNLOCATABLE rather than silently omitting it. Re-import/reprocess is not performed by reads. No AI semantics, Slice 3C/3D or new learning model.
