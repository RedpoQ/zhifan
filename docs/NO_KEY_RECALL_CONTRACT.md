# Phase 3 / Slice 3C — source-bound recall candidate

> **产品表述变更（2026-11-30，`DEF-07` / ADR-ai-native-single-track）：** 本文件现在只记录**确定性事实**——来源绑定复述、
> 冻结参考、自评、历史只读与手动复习的接口与不变量。它不再是「无模型学习模式」的产品合同：产品只维护一条
> AI 原生主线，不承诺无可用模型时完成完整学习闭环。入口、页面文案与模式分支的保留/合并/退役按
> [PRODUCT_DEFINITION](PRODUCT_DEFINITION.md) `DEF-07` 与 `#278` 处理，不在本文件裁定。

Candidate contract; not a release, independent review or Phase 4 acceptance claim.
Product semantics remain [PRD P0-04/05/07/08/09](PRD.md),
[Learning Model](LEARNING_MODEL_V1.md), and [reading contract](READING_API_CONTRACT.md).

## Reuse and narrow isolation

- Reading service admits actual persisted revision material, not LU summaries or
  generated key points. One generic self-retelling prompt avoids inferred concepts,
  fabricated relationships, cases and transfer claims. No model client is called.
- `Question`, v2 Instrument Snapshot, `AnswerAttempt`, ObservationContext,
  `ReviewTask`, and `review_validation_attempts` retain their existing identities.
- Existing rule-generator and keyword scorer behavior is **not** fixed globally.
  New `source_bound_recall_v1` instruments bypass that scorer, including submissions
  through the ordinary answer API. Old snapshots/evaluations are not regraded.
- A new source-bound question has no Objective target. Unknown observations and
  subjective self-checks do not contribute supporting/counter competence evidence,
  create WeaknessItems, validate mastery, or invoke Policy.

## Source and snapshot

Creation requires `RESOLVED` or `PAGE_SCOPE` reading with nonempty persisted text.
`UNLOCATABLE`, empty material and mismatched membership are refused. The write
transaction rechecks current revision; concurrent creation reuses one instrument.
The task's full reference is stored **at INSERT**, inside the immutable snapshot's
`evaluationCriterion.referenceReading`. No later snapshot update is needed.

`generation.path` and `generation.version` are `source_bound_recall_v1`.
The criterion explicitly records `semanticEvaluation=unavailable`. `answer` is
verbatim joined persisted reading blocks, not an invented correct answer. The
prompt honestly describes source-bound self-retelling, not domain understanding.

Markdown/DOCX retain verified original quotes and logical locators. PDF/PPTX
remain PAGE_SCOPE, with page/slide numbers and the reader's superset/extraction
limitations. They never become exact character or original-byte citations.

Pre-submit responses are allowlisted task identity, generic stem, revision,
Snapshot identity, path and text interaction only. No reference, answer, excerpt,
explanation, criterion or options. Historical reference remains available for an
already submitted record; this is not proof of independent/closed-book work.

## APIs

Paths below are prefixed `/api`.

| Method/path | Contract |
| --- | --- |
| POST `/documents/{doc}/learning-units/{unit}/recall` | Explicit creation/reuse; safe delivery only; 422 `NO_RELIABLE_TASK` on failed grounding; 409 on superseded creation scope |
| GET `/recall/questions/{question}` | Read-only frozen safe delivery, including retained revision |
| GET `/recall/reviews/{review}` | Read-only manual review status and safe task; saved Attempt identity enables honest reopening after submission |
| POST `/recall/questions/{question}/answer` | `{answer, action: answer\|skip, idempotencyKey, reviewTaskId?}`; atomically save Attempt, retry identity and optional review binding before returning record/reference |
| GET `/documents/{doc}/history` | All saved document Attempts, including old revision and old question paths; summary only, newest timestamp then insertion order |
| GET `/documents/{doc}/history/{attempt}` | Historical task, raw answer/payload, time, snapshot/revision, evaluation, reference, self-check revisions and review identity |
| POST `/documents/{doc}/history/{attempt}/self-check` | `{selfAssessment, idempotencyKey}`; append subjective fact; retry same request is readback, changed request under same key is 409 |
| POST `/documents/{doc}/history/{attempt}/review` | `{idempotencyKey}`; explicit user action creates/reuses a manual ReviewTask and delivers original frozen task |

Key requests require a nonempty string, maximum 200 characters. Missing identities
or wrong document membership return 404; wrong review association/status returns
409. Empty answers are 422, not implicit skips. Skip forbids answer text, records
an empty raw submission, and means deliberate non-answer, not incorrectness.

## Persisted facts and separation

- `AnswerAttempt.user_answer` stores exact raw text on the new path (including
  whitespace); context retains exact `rawSubmission`. `created_at` is submission
  time. Snapshot/revision/path/source identities resolve through the immutable
  Question and retained LearningUnit. No timing/dwell/typing metrics.
- `activity` in the detail response reflects the actual captured action when
  available. `observationKind` independently retains the observation boundary.
- System result is always `unknown`, `scorerRan=false`, scorer identity/version
  null, `performanceResult=null`, criterion not applicable. No text comparison
  runs, even for exact matches, C01 negation or synonyms.
- `attempt_self_assessments`: integer append order, Attempt FK, one of
  `MATCHES_REFERENCE / PARTIALLY_MATCHES / DOES_NOT_MATCH / UNSURE`, check timestamp,
  retry key. UPDATE/DELETE/replacement guards preserve previous facts. Each
  committed revision remains visible; none modifies Attempt or Snapshot.
- `recall_submissions`: Question + key, exact request fingerprint, Attempt FK,
  optional ReviewTask FK. An immediate transaction serializes duplicate submits;
  conflicting retries fail, and exceptions roll back the entire write.

Only behavior event timestamps are stored. Self-check completion is not system
correctness and never changes mastery/verified/formal evidence.

## Minimal ReviewTask migration

The old schema requires a unique NOT NULL WeaknessItem, which cannot represent
voluntary review honestly. That FK becomes **nullable**; existing rows and E2
validation history are preserved. Existing weakness-backed review APIs retain
old semantics and inner joins, so manual null-weakness tasks are not accidentally
fed into the old validation path.

For manual review, `action_type=review_learning_unit`, `in_progress` at explicit
start, then `awaiting_validation` with an independent unknown Attempt bound via
`review_validation_attempts`. Existing `validated_at` records submission event
as in E2; status never becomes `validated` based on self-report. Self-checks do
not transition this task. No new status, automatic scheduling or failure signal.
Each explicit review action has its own task, source Attempt and retry identity.

Migration rebuilds the known review table transactionally with foreign keys
re-enabled and integrity checked; startup is the only migration path, not GET.
New tables use CREATE IF NOT EXISTS. Upgrade regression checks repeated startup
and preservation of old Question/Attempt/Review data.

Only source-bound instruments with consistent frozen references may execute
against retained revisions. All other old Question paths retain their current-only
execution gate. Neither path edits old task content or scores old answers again.

## Read-only history

History/delivery GETs use SQLite URI `mode=ro` and a read transaction. They do not
call init/migrate, lazy review listing, ensure_snapshot, parsers, current chunks,
generators, scorers or state transitions. Legacy missing capture is labeled
incomplete; only preserved snapshot reference/source declarations are shown.
No current material is substituted. Reader links target the original LU revision
and can honestly report UNLOCATABLE while the frozen task reference remains usable.

## UI and deliberate limitations

Shared Browser/Desktop router:
`/read/{doc}/{unit}` → `/recall/{doc}/{unit}` → submit/skip → frozen reference →
four-level self-check → `/history/{doc}` → record → explicit review again.
The existing workbench also links to recall and document history.

The new path is visibly no-Key, not AI. The UI says no Key is required, not that
it has inspected the user's current AI configuration. Failed submissions reveal
no reference; exact payload/key is retained for retry within the mounted view.
Submitted manual review routes reopen their persisted Attempt through read-only
GETs. Unsaved draft/resume synchronization across refreshes, tabs or crashes is
not provided.
Legacy template training remains a separate compatibility surface; its semantic
risks are not claimed fixed by this slice. Only the new explicit source-bound path
is the reliable no-Key contract.

No automatic scheduler, semantic scoring, timers, percent dashboards or new
learning inference. Full real-provider AI acceptance and Windows/native Tauri E2E
remain NOT_RUN; synthetic regressions do not replace fixed real accident assets.
