# Evidence Interpretation — Slice 2A

`zhifan_evidence_interpretation_v1` owns raw-response selection, eligibility,
observable conditions, normalization, retrieval evaluation, and contribution.
It is an engineering contract for bounded text retrieval, not a psychological
measurement or verification criterion.

## Read model and eligibility

The Evidence Ledger is derived from existing AnswerAttempt PKs and immutable
Question snapshots, one record per Attempt in persisted insertion order. It
retains every Attempt; replay creates no second record and latest does not win.
The service reads an existing database in read-only mode, with a consistent
transaction. There are no new tables, columns, historical rewrites, repair helpers,
backfills, or persisted claims.

Inputs are the exact sealed bound ObjectiveVersion, v2 or v3 Instrument Snapshot,
Attempt raw facts, ObservationContext, and historical scorer/provenance. Generic
or unbound, v1, missing/malformed/inconsistent identities, skip, self-report,
unknown observation, or inconsistent raw facts are excluded with reason codes.
Unsupported adapters/criteria are unjudgeable, not invalid historical facts.

A v3 snapshot is the material-free Instrument family (`criterion_text_v1`): it
must declare `instrumentFamily`, and its `documentId`, `learningUnitId` and
`contentRevisionId` must all be null. Interpretation then skips the material
identity and material coverage checks but keeps every other check — frozen
criterion schema, declared condition, actual delivery, `observationKind`,
standard text answer and response equality. A missing material identity is never
by itself a reason to downgrade the contribution to `excluded`; only a criterion
that cannot be judged makes it `unjudgeable`. Such a result reports
`mappingStatus=exact_bound_v3`. A v2 snapshot over a material-free Objective stays
unjudgeable, exactly as before.

If rawSubmission.answerPayload.text is a string, use it, including empty text;
otherwise use rawSubmission.answer. Reproduce persisted `.strip()` normalization
and compare with persisted user_answer before criterion normalization. Conflicts
are excluded as `raw_submission_inconsistent`; no alternative answer is chosen.

## Observable delivery conditions

The executable condition is:

```json
{
  "appDeliverySourceExposure": "none_before_submission",
  "appDeliveryAssistance": "none"
}
```

These predicates describe **only the current Instrument's server delivery**:
its frozen prompt and empty visible options, with source/answer/hint fields omitted
from the pre-submit delivery representation. New typed retrieval submissions
capture versioned appDeliveryFacts describing that contract. Actual delivered
prompt/mode/options must equal the frozen Instrument delivery. Earlier Attempts
without captured facts remain unknown.

This does not measure external resources, other app surfaces, prior feedback,
independence, or true closed-book behavior. Those limits narrow claimScope and
are always emitted. Existing `sourceAccess: closed` cannot be satisfied from
unknown source access. Unsupported predicates are unknown. A known mismatch
wins over unknown; otherwise any unknown wins over matches.

## Executable text criterion and alignment

```json
{
  "type": "retrieval_text_set_v1",
  "responseMode": "text",
  "requiredElements": [{"id": "r1", "acceptedTexts": ["完整目标文本"]}],
  "completion": "all_required"
}
```

The schema is exact: no extra fields, nonempty elements, unique nonblank IDs,
and nonempty lists of nonblank strings. Normalization is Unicode NFC, CRLF/CR to
LF, and outer trim. Case and internal whitespace are preserved. Evaluation uses
full equality against accepted texts; no substring, ratio, fuzzy, embedding, or
LLM judgment. With one plain text response, multiple independent elements are
unjudgeable (`response_representation_unsupported`); no parser is invented.

The initial generator supports exact full-grounded-text retrieval for one LU,
with action 回忆 / 写出 / 回忆并写出 / 复述. The first accepted text must equal
the whole frozen selected material; additional accepted texts are explicit
Objective-author alternatives, never inferred semantic equivalents. The trusted
caller owns the exact target. Generation freezes a retrievalTask in the existing
evaluation payload and revalidates it under the write lock. Typed generation
rejects LLM generation, unsupported conditions, semantic actions, ambiguous
multi-element responses, multi-LU coverage, and prompts exposing a complete
accepted response or any complete selected source chunk. Generic generation is unchanged.
Earlier Slice 1B generators remain compatible; binding alone supplies no alignment.

Interpretation independently recompiles that task from frozen Objective grounding
and checks target, snapshot/context identities and fingerprint, full material
coverage, task marker, prompt, actual delivery, response mode, and standard answer.
Missing task alignment or partial/multi-LU coverage abstains. Current Chunks and
grounding freshness are never consulted for historical interpretation. Snapshot
standardTextAnswer is checked against the captured answer's `.strip()`, matching
the existing learner text contract before criterion normalization.

## Results and boundaries

Each result includes Attempt/version/snapshot IDs, interpretationVersion,
mappingStatus, observationStatus, adapterStatus, conditionStatus/details,
criterionResult, contribution, claimScope, reasonCodes, limitations, and a
historicalScorer audit projection. Historical result, evaluation/matchRatio,
missing points, error reason, performanceResult and scorer/provenance are retained;
they never determine the Objective criterion result.

Only eligible aligned performance with matched conditions contributes:
`satisfied → supporting`, `not_met → counter`. Unknown/mismatched conditions or
unsupported/unproven criterion/alignment/coverage give unjudgeable. An excluded
observation never supplies counter-evidence. Empty raw text never falls back and
does not provide negative performance evidence.

Reprocess does not change historical eligibility or move Evidence to a newer
ObjectiveVersion. Review Attempts use ordinary rules; validated workflow status
does not imply contribution. Goal mode/deadline and queue/workflow changes are
not interpretation inputs. No aggregation, learner scalar, Policy, MES, or
Verification is implemented here.
