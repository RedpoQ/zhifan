# Phase 3 / Slice 3D — AI learning task candidate

This contract describes the uncommitted candidate on `feat/phase3d-ai-tasks`, based
on `63bd8280d97955679c7e926a7a46520e09e96401`. Independent review is pending.
Product semantics remain [PRD](PRD.md), [Learning Model](LEARNING_MODEL_V1.md),
[reading](READING_API_CONTRACT.md) and [source-bound recall](NO_KEY_RECALL_CONTRACT.md).
Engineering validation does not establish real model quality or Phase 4 acceptance.

## Explicit generation and shared learning records

Reading and the workbench expose **基础主动回忆 / AI 学习任务**. The AI entry uses
`/recall/{document}/{unit}?mode=ai` in the existing Browser/Desktop route factory.
It requires an explicit generate action; reading and basic recall remain keyless.
The response offers up to three validated open tasks; each has an independent
submission key and Attempt. No new schema, migration, agent or scoring framework.

`grounded_ai_learning_v1` uses existing Question, v2 Instrument Snapshot,
AnswerAttempt, ObservationContext, four-level append-only self-assessment,
read-only document history and voluntary ReviewTask. Existing rule/old AI paths
retain their generation identity and historical scores. This slice does not
rewrite their historical instruments or replace legacy workbench training.

## API and failure states

All paths below use the `/api` prefix.

| Operation | Behavior |
| --- | --- |
| POST `/documents/{doc}/learning-units/{unit}/ai-tasks` | Current unit/revision only. `{status: generated|reused, questions: [...safe deliveries], rejectedCount?}`. Existing 3D instruments are reused before checking current provider credentials. |
| GET `/recall/questions/{question}` | Read-only safe frozen delivery of either basic recall or 3D AI. |
| POST `/recall/questions/{question}/answer` | Existing raw text / explicit skip, retry key and optional review identity; commit before revealing reference. |
| History, self-check and manual review endpoints | Existing 3C contracts, extended to admit frozen 3D instruments. |

Errors use `{detail: {code, message}}`; no model error body, credentials or guessed
reference is returned. `AI_DISABLED`, `API_KEY_MISSING`, `PROVIDER_NOT_CONFIGURED`
and `NO_RELIABLE_TASK` are 422; provider failures are classified by the single owner
`backend/app/services/agent/provider_failures.py`: a refused key is 401
`AUTH_INVALID`, a model unavailable to the key is 403 `MODEL_NOT_ENTITLED`, a model
request over budget is 502 `PROVIDER_TIMEOUT`, other 4xx rejections are 502
`PROVIDER_REQUEST_FAILED`, and 5xx/network/unclassified failures are 502
`PROVIDER_UNAVAILABLE`; invalid model response is 502 `INVALID_MODEL_RESPONSE`; all
rejected/empty candidates are 422 `CANDIDATES_REJECTED`. A concurrent revision
change returns 409 `CONTENT_REVISION_SUPERSEDED`. No rule fallback is called by
this AI API. The UI renders generating, saved, historical reuse and actual failure
messages.

## Provider and provenance

A saved Settings configuration is authoritative, including disabled and missing
key states. It is read directly rather than relying on potentially stale process
environment variables. When no saved file exists, the existing environment
configuration and LLM factory are used; its provider label identifies the
OpenAI-compatible environment adapter, without guessing a custom endpoint's
operator. Existing connection-test behavior is unchanged and is not a quality gate.

Reuse DeepSeekClient's OpenAI-compatible transport for the existing DeepSeek/MiMo
settings. Capture selected provider/adapter, sanitized base URL (no userinfo,
query or fragment), requested model ID, response model ID if provided, explicit
`model_version` if provided, prompt and generator versions, measured latency,
generation time/batch ID, document/unit/revision, and provider-returned nonnegative
integer token counts. Unavailable model version, usage and cost remain null;
response model ID is not presented as proof of a model version. No cost estimate.
API keys are never copied into snapshots or responses.

Provenance is captured once at INSERT. Changing provider/key/model cannot relabel
stored tasks. Saved reference answer and explanation retain accepted model text.
Automatic tests and browser harnesses use controlled Mock models only. Real paid
requests, Phase 4's 12-task human review and Windows E2E are **NOT_RUN**.

## Material and candidate admission

Resolve the LearningUnit's persisted SourceRef allowlist against current document
chunks, then require actual revision reading (`RESOLVED` or `PAGE_SCOPE`). Any
unresolved ref, missing sidecar, revision mismatch or database/original discrepancy
fails before a model request. Summaries/key points are not used as model content.

Markdown/DOCX context equals the complete selected source blocks, with verified
original quote/range identities. For PDF/PPTX, match the entire chunk exactly and
uniquely in the reading pages after the existing deterministic line normalization,
then map that selected span back into retained text. Preserve internal whitespace
and first-line indentation; never supply another chunk's text to resolve ambiguity.
Unlocatable or ambiguous spans are refused. This is page/slide extraction scope,
not verified original-byte/character coordinates. Reading feedback retains the
existing page-superset and extraction limitations. No OCR or layout reconstruction.

Model data is untrusted. Reuse strict candidate construction and learner text
contract validation; apply the narrower 3D contract before construction:

- JSON object with a questions list; strict primitive field types.
- Exact echoed document, LearningUnit and content revision identity.
- Only concept_recall/understanding open text tasks, empty options, one nonempty
  reference answer and a string explanation (may be empty).
- Real allowlisted chunk/page identity and unique literal source excerpt, at least
  eight characters. No preview/truncation aliases, fuzzy repair or substituted IDs.
- Self-contained nonempty stem; no literal full-answer leakage; no contradictory
  legacy answer field or explicit unavailable-answer placeholder.

Invalid candidates are refused individually; only the first three requested
candidates are considered. All rejected/empty candidates fail without a Question.
The immediate save transaction checks the original revision again, reuses any
concurrently saved 3D batch, and saves/freeze-captures the accepted batch atomically.
No reference, source or answer is invented to repair a model candidate.

These checks prove identity, scope, structure and literal citation existence.
They do **not** prove semantic entailment, factual completeness, or absence of all
contradictions. Phase 4 must actually generate and human-review 12 tasks across
four real formats. Synthetic tests deliberately make no semantic quality PASS claim.

## Delivery, unknown, history and review

Pre-submit delivery allowlists IDs, revision/snapshot, generation path and safe
provenance, stem and text input mode. Reference answer, explanation, citation
excerpts, source feedback and criterion are absent. Ordinary question list/next
APIs also retain safe delivery. Reading and previously submitted history remain
accessible, so no claim of closed-book or independent work.

After submission, show the frozen model reference, explanation, cited original
excerpt, complete retained reading and logical/page/slide positions. Save exact
raw whitespace and the immutable Question/Snapshot/revision relationship.

Both shared recall and ordinary answer APIs bypass the old text scorer for new
3D tasks: `result=unknown`, `scorerRan=false`, null scorer, no performance result,
no competence contribution or WeaknessItem. Skip remains deliberate non-answer.
Self-assessment never changes system evaluation, mastery or Formal Verification.
The old scorer remains compatible for old task paths; no historic answer is regraded.

History GETs remain SQLite `mode=ro`, with no snapshot repair, generation or writes.
Manual reattempt uses the same original Question/Snapshot and a new Attempt, even
when document content has been reprocessed. Basic recall is still created/reused
independently and never reuses an AI task. Older paths keep their original gates.

## Scope and practical limits

Synchronous generation, at most three tasks, no automatic retry/regeneration or
cross-refresh draft resume. Existing provider timeout/token behavior applies;
oversized context is never silently truncated and can fail at the Provider.
A retained revision can be reviewed through its frozen task even when its current
source files become unlocatable. No automatic AI grading, scheduler, Goal-first /
Today-first work, parser replacement, new desktop IPC or packaging behavior.
Validation commands/results and candidate identity are in
[implementation report](reports/PHASE_3D_AI_TASKS_REPORT.md).
