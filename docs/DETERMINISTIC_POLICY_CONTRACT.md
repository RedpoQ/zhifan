# Deterministic Policy — Slice 3B

`zhifan_deterministic_policy_v1` is a pure, bounded runtime Policy for the
currently executable `retrieval_access` vertical. `evaluate_policy(basis)`
consumes `zhifan_decision_basis_v1` and returns a deterministic Candidate Set,
selected candidate ID, reason codes and Policy provenance. It chooses a
description of an action; it does not execute the action.

All selection rules here are **Engineering heuristics** for the current
validation slice, not research laws or a scientific learner model. The broader
[learning model](LEARNING_MODEL_V1.md) remains a design boundary; this slice does
not implement its future capabilities. Feature-branch implementation and local
validation do not mean shipped or stabilized.

**Scope freeze.** Preserve this bounded formal lane and its existing consumers; do not extend it or wire it into ordinary coaching in this phase. `STOP` or `DEFER` in this contract does not block a learner from continuing teaching, asking for an explanation or changing course. Its eventual retention or retirement depends on actual consumers and product value and requires a separate decision. This freeze does not change parameters, Evidence, scheduling or existing formal execution.

## Input and Claim boundary

The input is the trusted, service-produced `basis` returned by Slice 3A's
`prepare_decision_basis`, with its exact sealed GoalVersion snapshot, complete
bound ObjectiveVersion set, each exact
[`zhifan_warranted_claim_profile_v1`](EVIDENCE_AGGREGATION_CONTRACT.md), and v1
runtime context. The Policy validates the exact envelope, identities, versions
and selection fields. Malformed/unsupported basis versions or profiles,
duplicate bindings, mismatched profile identities and an out-of-set current focus
raise `ValueError`; there is no latest-version lookup or guessed contract.

Only bounded Claim facts and `runtimeContext.currentObjectiveVersionId` determine
selection. Goal mode (`exam`/`mastery`), deadline, timestamps and opaque
`runtimeContext.constraints` remain in the original Decision Basis and are not
selection-active. Action History is not an input. The basis is never expanded or
mutated. Policy never inspects Attempts, scorer correctness or evidence counts to
choose a winner, reruns Interpretation, or changes `supported`/`contested`.

## Claim → candidate rules

There is exactly one Objective candidate per exact binding, plus one STOP
candidate. Classification uses the current Profile's bounded coverage projection
and its one declared dimension. Known coverage must retain the task scope and
criterion type of that dimension, `current_instrument_delivery`, a nonempty
declared condition, and `requiredDimensions` naming exactly that one dimension.
Its observed/unobserved projection must be consistent with the supplied Claim
flags. Inconsistent or otherwise unsupported bounded projections abstain without
repairing the Claim. Audit records remain opaque; this validation is not a second
Evidence evaluator.

Policy v1's only executable vertical is `whole_contract`, so a recognized
dimension it cannot execute abstains by name rather than borrowing that
dimension's action:

| Declared dimension | Objective candidate | Reason code |
| --- | --- | --- |
| `criterion_text_contract` | DEFER / abstention | `criterion_text_contract_not_actionable_under_policy_v1` |
| `material_set_contract` | DEFER / abstention | `material_set_contract_not_actionable_under_policy_v1` |
| Unknown or mismatched dimension | DEFER / abstention | `claim_not_classifiable_under_policy_v1` |

The dimension is read from `claimScope.taskScope`; a profile that names a
different dimension in `requiredDimensions` is unclassifiable, never upgraded.

| Supplied Claim facts | Objective candidate | Action kind | Candidate reason code |
| --- | --- | --- | --- |
| `supported=false`, `contested=false`, `relevantUnobserved=true`, known unobserved coverage | DIAGNOSE | `retrieval_probe` | `relevant_unobserved_requires_probe` |
| `supported=false`, `contested=true`, known observed coverage | BUILD | `review_grounded_material` | `bounded_counter_without_support` |
| `supported=true`, `contested=false`, known observed coverage | DEFER | None | `bounded_support_requires_no_active_action_under_policy_v1` |
| `supported=true`, `contested=true`, known observed coverage | DEFER / abstention | None | `contested_state_not_resolvable_by_policy_v1` |
| `relevantUnobserved=null` or `coverageStatus=unknown` | DEFER / abstention | None | `coverage_unknown_under_policy_v1` |
| Other unclassifiable bounded coverage projection | DEFER / abstention | None | `claim_not_classifiable_under_policy_v1` |

Unknown coverage takes precedence over Claim flags. It never means failure,
weakness, incapability or BUILD. A valid bounded counter has already observed the
criterion and not met it, so v1 chooses grounded review without another identical
measurement. For a relevant unobserved capability, one minimal probe can
distinguish BUILD from no immediate remediation. This is the only narrow
DIAGNOSE rule; there is no general MES framework or probe budget.

Supported means bounded support, not mastered or verified. Cumulative support
plus counter remains ambiguous even after additional supporting Attempts;
another identical probe need not resolve it. Policy neither erases historical
counter nor uses latest-attempt-wins or majority vote. Automatic outputs are only
BUILD and DIAGNOSE. VERIFY and MAINTAIN remain architectural intervention labels
accepted by 3A, with no Policy v1 outputs or implementation here.

## Allocation and concrete actions

Each candidate has exactly the existing
[Slice 3A fields](DECISION_ACTION_TRACE_CONTRACT.md): `id`, `allocation`,
`targetObjectiveVersionId`, `fromObjectiveVersionId`, `intervention`, `actionSpec`.

- Active target with no current focus, or target equal to explicit current focus:
  SELECT target, no from reference.
- Active target different from explicit current focus: SWITCH from current to
  target.
- Deferred Objective: DEFER target, no from, intervention or ActionSpec.
- Global no-action alternative: STOP, no target, from, intervention or ActionSpec.

BUILD uses `{formatVersion: 1, kind: "review_grounded_material", payload:
{objectiveVersionId: <exact version>}}`. DIAGNOSE uses the same minimal structure
with `kind: "retrieval_probe"`. These are descriptions compatible with 3A, not a
generic action ontology or executable workflow.

## Deterministic selection

Candidate generation order expresses no preference. Selection is explicit:

1. Preserve the current Objective if it has an active BUILD or DIAGNOSE candidate.
   Add `current_actionable_focus_preserved`. This **Engineering heuristic** avoids
   unsupported switching; it makes no claim about cognitive switching costs.
2. Otherwise consider all active candidates. BUILD precedes DIAGNOSE. When both
   families occur, add `build_before_additional_measurement`. This **Engineering
   heuristic** treats known bounded counter evidence as a more direct actionable
   basis than an unobserved capability, without numeric utility.
3. Among equally eligible candidates, choose the lexically smallest exact
   ObjectiveVersion ID. Add `deterministic_tiebreak` only when multiple candidates
   survive the preceding rules. This **Engineering heuristic** supplies stable
   ordering, not Objective importance.
4. If none is active, select STOP with
   `no_defensible_active_action_under_policy_v1`. Include the deferred Objectives'
   reason codes in the selected STOP reasons so 3A preserves the abstention
   explanations too.

STOP means **no defensible active action under Policy v1**. It does not mean Goal
complete, mastered, verified or all learning finished. DEFER candidates explain
why individual Objectives are not currently actionable; Policy never selects an
individual DEFER as a substitute for global STOP.

Candidates have deterministic local identities `objective:<exact version ID>`
and `stop`; they are scoped to a decision, not globally unique activity IDs.
Candidate arrays and candidate-reason maps are sorted lexically by candidate ID;
reason codes are sorted unique strings. Reversing bound Objective order or
dictionary insertion order produces identical semantic output (and identical
serialized output). No database row ordering, timestamp, random UUID, wall clock
or caller-supplied candidate ordering controls selection.

## Output and unchanged recording boundary

Output contains `policyVersion`, `goalVersionId`, `candidates`,
`selectedCandidateId`, `reasonCodes`, `candidateReasonCodes` and `provenance`.
Each candidate has its own reason-code list keyed by its deterministic ID.
Selected active reasons combine its Claim rule with the actual selection rules.
Provenance is `{formatVersion: 1, kind: "policy", producer:
"zhifan_deterministic_policy", version: "zhifan_deterministic_policy_v1"}`.

The selected ID always names a generated candidate. Exact GoalVersion identity
and all target/from ObjectiveVersion references are retained. The caller records
the output directly through the existing boundary:

```python
prepared = prepare_decision_basis(
    db_path=path, goal_version_id=exact_goal_version_id, runtime_context=context,
)
decision = evaluate_policy(prepared["basis"])
trace = record_decision(
    db_path=path,
    goal_version_id=decision["goalVersionId"],
    runtime_context=prepared["basis"]["runtimeContext"],
    expected_basis_fingerprint=prepared["fingerprint"],
    candidates=decision["candidates"],
    selected_candidate_id=decision["selectedCandidateId"],
    reason_codes=decision["reasonCodes"],
    provenance=decision["provenance"],
)
```

Policy does not fingerprint, persist or validate freshness itself. 3A re-reads
the complete exact basis inside its write transaction and rejects stale writes.
No recording logic or stale gate is duplicated or weakened. The existing trace
preserves the basis, candidate set, selection, selected reason codes and versioned
provenance. The transient per-candidate reasons are explainable from that frozen
basis and Policy version; no new persisted Policy state is added. No Claim
Profile, Evidence Interpretation, Decision Basis or DecisionTrace version changes.

## Validation and limits

`tests/test_deterministic_policy.py` covers single-Objective classification,
action shapes, explicit SELECT/SWITCH allocation, current actionable focus,
BUILD-before-DIAGNOSE, both lexical tie-breaks, Objective/dictionary permutations,
unknown/inconsistent abstention, cumulative counter preservation, inactive mode /
deadline / constraints / timestamps, exact identities, malformed input rejection,
empty/all-deferred STOP, direct 3A recording, stale alternative evidence, immutable
historical selection, unchanged learner facts and activity-history neutrality.
`tests/test_instrument_verification_contract.py` covers the non-`whole_contract`
dimensions and the no-Instrument abstention.
Claim Profile and DecisionTrace regressions plus the full canonical backend suite
are required by [TEST_GATE](TEST_GATE.md).

Scope: one pure backend service, focused tests and documentation. Zero business
tables, columns, migrations, persisted caches, public API, frontend or LLM calls.
No action execution, scheduler, Verification, MAINTAIN/FSRS, mastery/confidence /
priority scores, numeric utility, prerequisite graph, Exam weighting, deadline
optimization, causal intervention-effectiveness inference, generic planner or
Agent framework. Future differentiation or repeated intervention non-response
requires a new Policy version and explicit supporting contracts; activity history
alone supplies no evidence of effectiveness.
