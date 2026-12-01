# Evidence Aggregation — Slice 2B

`zhifan_warranted_claim_profile_v1` aggregates
`zhifan_evidence_interpretation_v1` results for one explicit, exact sealed
ObjectiveVersion. Interpretation owns each Attempt's eligibility, conditions,
criterion and contribution; aggregation neither reruns the legacy scorer nor
changes that interpretation version. These are engineering semantics for bounded
text retrieval, not a psychological measurement or certification criterion.

## Read model and identity

`read_claim_profile` reads an existing database using SQLite `mode=ro`, in one
consistent transaction. It reads the exact frozen ObjectiveVersion and calls the
Slice 2A Evidence Ledger. Its connection helper performs SELECTs only. The pure
`aggregate_evidence` helper accepts that frozen version and trusted Slice 2A
results, ignoring results targeting other versions, including other versions of
the same Objective. Missing/unsealed version IDs are errors; there is no latest
version lookup, repair, cache, backfill or historical rewrite.

AnswerAttempt `id` (the persisted primary key) is the contribution identity.
Identical semantic projections deduplicate by that ID, including review replay.
Different Attempts with identical answer text remain distinct. A conflicting
projection for the same ID raises an error in either input order; it never chooses
a winner. Unsupported interpretation versions, missing IDs, unknown categories,
or judgeable contributions outside the bounded profile scope also raise errors.
The helper expects service-produced interpretations, not untrusted raw responses.

IDs, audit records, reason codes and limitations use lexical sorted order with
duplicates removed. Timestamps, row/query order and replay order do not determine
strength. Historical scorer audit is deliberately absent from the profile and
duplicate projection; it remains available in the Slice 2A ledger.

## Support and contestation

- `supported` is true iff at least one unique Attempt contributes `supporting`.
- `contested` is true iff at least one unique Attempt contributes `counter`.
- Both can be true. Counter means a bounded criterion was not met under the
  interpreted conditions, not that the learner is incapable.
- `unjudgeableRecords` and `excludedRecords` retain Attempt ID, contribution,
  claimScope, reason codes and limitations for audit. Neither category supplies
  support, contestation or a valid observed dimension.

There is no last-attempt-wins, majority vote, recency/decay/confidence weighting,
mastery percentage, or erasure of earlier contributions.

## Bounded scope and Relevant Unobserved

The executable coverage model has one dimension per Instrument family, and a
profile declares exactly the one dimension its Instrument really executes:

| Instrument family | Task scope | Coverage dimension |
| --- | --- | --- |
| `whole_contract` (v2 snapshot) | `whole_grounded_text_single_lu` | `whole_contract` |
| `criterion_text_v1` (v3 snapshot) | `frozen_criterion_text` | `criterion_text_contract` |
| `material_set_v1` (compiled, no snapshot yet) | `whole_grounded_text_material_set` | `material_set_contract` |

`claimScope.taskScope` is the single source of that mapping; `requiredDimensions`
and `unobservedDimensions` must name the exact matching dimension. A profile never
borrows another dimension's coverage or action, and there is no cross-dimension
fallback.

`whole_contract` means the whole frozen grounded text of one LU, with the
single-element `retrieval_text_set_v1` criterion and executable retrieval action.
`criterion_text_contract` means the frozen `retrieval_text_set_v1` text of a
material-free Objective: the Instrument claims no Document, LearningUnit, chunk
or revision identity, so no material freshness is part of that claim.
`material_set_contract` means one bounded material set over several LearningUnits,
with every source keeping its own Document, revision and chunk identity in
`materialScope`. The set is bounded by `MAX_GROUNDING_TEXT_CHARS`; an oversized
contract is rejected, never truncated. Representability is checked by the
existing `retrieval_task` compiler solely from frozen Objective facts. The
condition must be a nonempty set of the existing supported app delivery
predicates with their supported values. The generator requires both predicates;
the interpreter also supports subsets, so the profile retains the exact declared
condition rather than strengthening it.

`claimScope` retains the exact ObjectiveVersion ID, task scope, condition,
criterion type and `current_instrument_delivery` observation scope. It never
claims true closed-book independence, absence of external assistance, absence of
other app surfaces/prior exposure, delay, novelty or transfer. Those unknowns
remain explicit limitations even without Attempts. The per-Attempt-only ledger
limitation is replaced by `<dimension>_observation_only` in this aggregate.

Either a valid supporting **or counter** contribution observes the declared
dimension. For a representable contract:

- no judgeable contribution: `coverageStatus=unobserved`,
  `relevantUnobserved=true`, `unobservedDimensions=[<dimension>]`;
- any judgeable contribution: `coverageStatus=observed`,
  `relevantUnobserved=false`, `unobservedDimensions=[]`.

An excluded/skip, empty response, unknown/mismatched condition, or unproven
Instrument coverage does not observe the dimension. A counter response does.
Observed means validly observed, not satisfied, mastered or verified.

A `material_set_contract` profile is the one dimension that can become stale: it
names a content revision per source, so if any source's Document revision has
moved, `coverageStatus=unknown` with `material_set_source_revision_stale`,
`requiredDimensions`, `unobservedDimensions` and `relevantUnobserved` null, and
the frozen `claimScope` and historical Attempt IDs retained. Old evidence is never
reused for a new conclusion, and nothing is rewritten or deleted. The other two
dimensions never consult current Chunks, current Document revision or current LU
freshness.

Unsupported criteria/actions/families, independently attributable multi-element
contracts, partial-text contracts and material-free Objectives without a frozen
`retrieval_text_set_v1` criterion cannot be enumerated by this bounded model.
`claimScope`, `requiredDimensions`, `unobservedDimensions`, and
`relevantUnobserved` are null; `coverageStatus=unknown` with
`no_executable_instrument` (no Instrument at all), or
`frozen_retrieval_contract_unrepresentable` / `condition_contract_unsupported`
and the `required_dimensions_unknown` limitation. Per-record abstention reasons
remain available. Null never becomes failed, counter or a guessed dimension.
`requiredDimensions` names one dimension only when the contract is representable;
there is no independent element/partial coverage claim.

## Pressure-tested invariants and boundaries

No Attempts, only excluded, and only unjudgeable produce neither support nor
contestation. One supporting record supplies support; one counter supplies
contestation and valid coverage. Supporting + counter retains both. Supporting +
later skip retains support. Counter + later supporting retains contestation.
Duplicate replay and arbitrary input ordering leave the same profile. Reprocess
cannot move or rewrite historical exact-version evidence: apart from the
`material_set_contract` staleness check above, this read path never consults
current Chunks, current document revision or current LU freshness.
O1v1 never supports or contests O1v2 automatically.

Goal, mode, deadline, priority, study session, WeaknessItem and ReviewTask
queue/validated state are not aggregation inputs. A new review Attempt is
ordinary historical evidence; workflow status is not evidence. The legacy scorer,
score/matchRatio and correctness heuristic remain history only.

Scope: derived backend service, no frontend; zero tables, columns, migrations,
persisted Claim caches or backfills. #288 P2 exposes read-only
`GET /api/objectives/{objectiveVersionId}/claim-profile`; reading still creates
nothing and the profile shape here is unchanged. Non-goals: Policy, scheduling,
recommended action, MES, Verification, Verified/Stable/Transfer Verified,
mastery/confidence scalars and Slice 3 decisions. Slice 2B remains CURRENT on its
feature branch; implementation and local validation do not mean shipped.
