# v0.1-alpha.2 Candidate Release Notes

## Status

- Candidate: `v0.1-alpha.2`
- Channel: `alpha`
- Status: release candidate.
- Publication date: not set.

This is a source and metadata candidate, not a publication announcement. Its
metadata is not proof of a tag, artifact, or GitHub Release publication. The
public downloadable release remains `v0.1-alpha`.

## What changed

- Added an executable, actionable `ReviewTask` flow driven by real weakness and
  review state, with persistence and recovery where implemented.
- Added post-review revalidation based on actual `AnswerAttempt` evidence:
  success can enter `validated`, while non-success returns to or remains
  `pending`.
- Made Learning Map state come from persisted facts: unavailable is not falsely
  shown as zero, and validated is not shown as pending.
- Reprocessing preserves the persisted document title and original filename
  instead of replacing them with parser identity.
- Removed the `TopNav` fake search/internal P1 surface, and use real route
  labels and `APP_DISPLAY_VERSION`; Desktop launcher-return behavior and
  `StudyWorkbench` behavior are retained.
- Centralized version consistency and release governance through `VERSION.json`,
  with candidate and formal portable packaging gates.

## Explicit non-claims

This candidate does not claim D1 or D2 completion, a fully productized readable
`LearningUnit`, or completed no-key Desktop productization. It also does not
claim tag, artifact, or GitHub Release publication.

## Existing capabilities

These capabilities predate or are secondary to the alpha.2 changes:

- Local-first Windows Desktop
- FastAPI + SQLite
- PDF / DOCX / Markdown / PPTX support
- Chunk and LearningUnit persistence
- Multiple exercise types
- `AnswerAttempt`
- `WeaknessItem`
- Evidence and source references
- Optional OpenAI-compatible LLM
- Rule fallback without an API Key

## Qualification evidence

The following are source-candidate qualification results:

- Backend: `454 passed`
- Frontend: `37/37 passed`
- Frontend lint: `PASS`
- Frontend build: `PASS`
- Windows MSVC Rust tests: `11/11 passed`
- Windows MSVC Tauri no-bundle build: `PASS`
- Version consistency: `PASS`
- Hygiene: `PASS`

These results qualify the source candidate only and do not establish a public
release.

## Known limitations

- Local single-user only
- No cloud sync, accounts, team, or member system
- No OCR or scanned-PDF support
- Old `.ppt` is unsupported
- The multi-document main path is unsupported
- Complex PDF/PPTX layout quality is not guaranteed
- No mature FSRS or scheduler
- The no-key Desktop path is not fully productized
- LearningUnit readability and productization remain planned
- Not production-grade privacy, permission, or key management

These limitations do not authorize new implementation.
