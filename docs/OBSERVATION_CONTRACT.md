# Observation Contract — Slice 0B

This contract describes persisted observation facts, not learner capability or
verification claims. Activity ≠ Evidence ≠ Verified Progress; unknown ≠ failed.

## Storage

`answer_attempts.observation_context_json` format version 2 carries:

- `observationKind`: `performance`, `skip`, `unknown_declared`, `self_report`, or
  `unknown`;
- `instrumentSnapshotId`, the existing immutable instrument identity;
- `rawSubmission`: original API answer, payload, and explicit action;
- `deliveredInstrument`, existing bounded delivery facts;
- `criterionApplicable`, `scorerRan`: booleans for current submissions, nullable
  when historical facts cannot establish them;
- `performanceResult`: `correct`, `partial`, or `wrong`, otherwise null;
- existing scorer identity/version and internal evaluation criterion;
- `provenance`, reconstruction flags, and explicit limitations.

The existing non-null `result` column and API result vocabulary remain compatible.
`unknown` is a compatibility sentinel when no performance result exists; consumers
must consult observation metadata before treating a record as a measurement.
No new table, column, foreign key, or learner-state model is introduced.

## Inputs and projections

Both answer and review-validation APIs accept additive `action`, default `answer`.
The submit actions name the three honest learner outcomes: `answer` (answered, the
only one that can carry a performance), `unknown_declared` (the learner states
they do not know this yet) and `skip` (the learner moves past the item).
`unknown_declared` and `skip` are distinct persisted facts (`observationKind`
`unknown_declared` / `skip`) with distinct learner copy; a reader must not
collapse one into the other, and neither is a failure or a mastery claim.

| Event | Kind | Scorer runs | Performance result | Error-type Weakness |
| --- | --- | --- | --- | --- |
| Nonblank text with judgeable criterion | performance | yes | correct / partial / wrong | wrong / partial only |
| Explicit `action: skip` | skip | no | null | no creation or update |
| Explicit `action: unknown_declared` | unknown_declared | no | null | no creation or update |
| Empty / whitespace effective text | rejected (422) | no | absent | no creation or update |
| Free text such as “我不会” | same as other text | yes | depends on actual criterion | wrong / partial only |
| Correct answer that used a hint (`hintUsed=true`) | performance | yes | unchanged (correct / partial / wrong / unknown) | **hint dependency** only |
| Nonblank text, scorer cannot judge | unknown | yes | null | no creation or update |
| Insufficient historical provenance | unknown | unknown, or recorded execution fact | null | no new projection |
| Structured self-report | reserved kind; no current input route | no current route | null | no current route |

`answerPayload.text`, when present as a string, remains the effective response;
empty text does not fall back to another transport field. A declared action carries
no response: `skip` and `unknown_declared` reject simultaneous nonblank answers or
nonempty payloads. No keyword classification is used. The ordinary UI's existing
skip button sends the structured action and displays stored skip metadata. There is
no self-report UX and no new answer affordance.

A declared action never rates an FSRS card: it adds no `fsrs_review_history` row,
does not move `due_at`, and does not consume the daily review quota, so a
declaration can never be read back as a scheduled review or as progress.

Skip and unknown_declared records have empty evaluation, missing points, and error
reason. They do not create or refresh a WeaknessItem or reopen its ReviewTask. An
existing WeaknessItem remains a remediation projection of its original evidence.
The evidence interpreter excludes both declarative kinds with their own reason code
(`non_performance_skip`, `non_performance_unknown_declared`), so neither counts as
negative evidence, as a passed observation, or as mastery.

A used hint is its own weakness evidence class, not a performance result: an
interactive card that reports `hintUsed=true` writes a WeaknessItem whose
`missing_point` says the point was not recalled independently, while the
Attempt's `result` keeps whatever the criterion produced (including `correct`).
A failed criterion is the stronger statement and is **never overwritten** by the
hint class: when the question already has a failure WeaknessItem, its
`missing_point` / `error_reason` / `attempt_id` stay exactly as they were and only
`review_status` returns to `pending`. Nothing in this path maps an option key
back to a stored answer.

A submission with no comparable text (a choice card that sent only an option
index) cannot be judged, and still must not drop a used hint. The answer service
records it through `record_hint_only_evidence`, which writes an Attempt with
`result="unknown"` and an explicit `limitations=["hint_evidence_only", ...]`,
`criterionApplicable=false`, `scorerRan=false` - the record states that nothing
was measured - plus the hint-dependency WeaknessItem. `hint_used` participates in
the submission fingerprint, so a hint-assisted submission never replays as the
same submission as an independent one.

Review submissions retain transactional Attempt/history writes and content-bound
idempotency. New skip/unknown submissions record a submission count and timestamp,
but leave the task `awaiting_validation` and preserve its source/error evidence.
The existing validation count/time fields describe submitted rounds; they do not
certify successful performance. Correct and wrong/partial transitions are unchanged.
Committed historical replay stays read-only, preserves its original transition,
and does not reactivate a superseded task. A skip action participates in the
fingerprint; ordinary answer fingerprints remain compatible with prior versions.

Practice progress counts persisted interactions, including skip, not competence.
After unseen questions, an unknown/non-performance latest record can be selected
with `retry_unobserved`; only known wrong/partial performance uses `retry_wrong`.
No new selection algorithm is introduced.

## Legacy reconstruction

Missing contexts retain the 0A conservative reconstruction with unknown semantics.
Version 1 `answer_submission` establishes old pipeline provenance and scorer
execution, but cannot establish performance intent: the old UI also submitted its
skip button through that same text pipeline. Version 1 records therefore receive
unknown semantics, `previousObservationKind`, `semanticsReconstruction`, and the
`historical_submission_intent_unknown` limitation. Original context capture flags,
raw submission, criterion/scorer details, and all existing Attempt columns are
preserved. No classification uses result, answer text, weakness, or task state.
Version 2 contexts are left unchanged on repeated initialization.
Historical erroneous projections are not deleted or repaired by this migration.

## Learner serialization and limits

Response observation metadata is an explicit allowlist of kind, instrument identity,
criterion applicability, scorer execution, nullable performance result, provenance,
and original context reconstruction flag. It excludes raw submission, internal
criterion, hidden snapshot fields, and evaluator secrets. Ordinary answer evaluation
serialization exposes only interaction mode and match ratio; standard-answer lists
and rubric remain persisted internally. Existing post-submit explanation/source
feedback remains available; pre-submit learner delivery remains unchanged.

Assistance, source access, answer exposure, delay, transfer, and historical intent
remain unknown unless actually captured. Same-instrument prior performance supports
only the existing familiarity fact. Text matching is not competence certification.
Self-report is reserved for a future explicit structured contract, not inferred.
