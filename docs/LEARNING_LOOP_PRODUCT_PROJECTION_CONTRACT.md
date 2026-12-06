# Learning Loop Product Projection — Slice 4A

`zhifan_learning_loop_projection_v1` is a transient, read-only backend product
view over the existing [Decision Basis](DECISION_ACTION_TRACE_CONTRACT.md) and
[deterministic Policy v1](DETERMINISTIC_POLICY_CONTRACT.md). It is an internal
service contract for future frontend work, with no public API or frontend in
this slice. Local implementation and validation do not imply shipped capability.

## Entry point and output

```python
read_learning_loop_projection(
    db_path=path,
    goal_version_id=exact_goal_version_id,
    current_objective_version_id=exact_current_version_id_or_none,
)
```

The service calls `prepare_decision_basis()` with v1 runtime context, the supplied
nullable focus and empty constraints, then calls `evaluate_policy()` on that
basis. Constraints have no selection semantics under Policy v1. It does not
interpret Evidence, classify Claims or rank alternatives itself.

| Field | Product contract |
| --- | --- |
| `projectionVersion` | `zhifan_learning_loop_projection_v1` |
| `policyVersion` | Original Policy output version; only `zhifan_deterministic_policy_v1` is supported. |
| `goalId`, `goalVersionId` | Exact Goal identity and sealed GoalVersion used for this read. |
| `state` | `policy_action`, `abstention` or `no_active_action`, according to the table below. |
| `reasonCodes` | Selected Policy reason codes, copied unchanged. |
| `objectives` | Complete exact GoalVersion membership, ordered by ObjectiveVersion ID. Each item contains `objectiveId`, `objectiveVersionId`, `actionText`, `contentText` and the original Objective candidate's `reasonCodes`. |
| `action` | Nullable selected action description: `allocation`, `kind`, `targetObjectiveVersionId`, `fromObjectiveVersionId`. |

Action `allocation` is SELECT or SWITCH. `kind` is copied from the selected
Policy ActionSpec: `review_grounded_material` for BUILD, `retrieval_probe` for
DIAGNOSE. Target and SWITCH source retain exact ObjectiveVersion IDs; SELECT has
null source. Non-active states have `action=null`. Action descriptions do not
execute anything and make no claim that an action has started or completed.

Objective display text comes only from `action_text` and `content_text` of that
exact sealed ObjectiveVersion, as separate fields so consumers need no label
parsing. No latest-version substitution, generated paraphrase or current material
lookup occurs. Label reads use a separate read-only connection: sealed definition
rows and membership are immutable, while all selection facts come from the
consistent snapshot prepared by 3A. Missing sealed labels raise an error.

## State mapping from existing Policy output

| Existing selection and reasons | Product state |
| --- | --- |
| Selected active SELECT or SWITCH | `policy_action` |
| STOP with any of the three abstention reason codes listed below | `abstention` |
| STOP with only the global STOP code and optionally bounded-support or not-actionable dimension codes | `no_active_action` |

The global STOP code is `no_defensible_active_action_under_policy_v1`.
The bounded-support code is
`bounded_support_requires_no_active_action_under_policy_v1`.
Policy also names the recognized dimensions it cannot execute
(`criterion_text_contract`, `material_set_contract`). Those codes are copied from
Policy's own not-actionable table rather than restated here; a STOP carrying one
means the dimension exists and no v1 action can serve it, so it projects as
`no_active_action` with the code preserved in `reasonCodes`.
The existing abstention codes are:

- `coverage_unknown_under_policy_v1`
- `claim_not_classifiable_under_policy_v1`
- `contested_state_not_resolvable_by_policy_v1`

Policy already aggregates deferred Objective reasons into its selected STOP
reasons. This makes STOP with unknown/unclassifiable/contested Objectives
distinguishable from empty membership or exclusively supported Objectives,
without consulting Claim flags. Mixed support and abstention under STOP projects
as `abstention`. A selected active action remains `policy_action` even when other
Objectives abstain; their candidate reasons remain in `objectives`.

Reason codes remain machine-stable and untranslated, with no invented product
reason codes. An unsupported Policy version, unrecognized STOP reason, missing
global STOP code or unsupported non-active allocation raises
`ProjectionContractError` rather than guessing a state. These contract changes
would block projection until explicitly supported. Missing exact GoalVersion or
an invalid/out-of-membership focus retains the existing service's `ValueError`;
missing/uninitialized storage is an error, never an abstention or failure state.

## Semantic and read-only limits

STOP and `no_active_action` mean no defensible active action under the current
bounded Policy. Neither means Goal completion or all learning finished.
Bounded support never means mastered or verified. Unknown, cumulative contestation
and abstention never mean failure or inability. An empty GoalVersion yields
`no_active_action`, with no completion assertion.

This view adds no learner-state semantics. It does not expose raw condition or
criterion JSON, grounding snapshots, Decision Basis, Claim Profiles, fingerprints,
internal construct/coverage details, candidate sets, provenance or ActionSpec
payloads. It contains no mastery, verification, confidence, priority or completion
fields. Existing machine reason codes are explanation identifiers, not new
learner-state facts.

All database connections are opened with SQLite `mode=ro`; reads neither create
storage nor initialize/upgrade it. No DecisionTrace or ActionEvent writes,
schema/migration, persisted projection, public API, frontend, action execution,
Goal → Objective creation, BUILD → probe orchestration or Slice 4B work is added.
Each invocation prepares fresh facts; the returned view can become outdated when
new Evidence arrives. It grants no execution authorization and does not replace
3A's stale-basis gate for any future recording path.

Validation follows [TEST_GATE](TEST_GATE.md): focused projection tests, affected
2B/3A/3B regressions, the full canonical backend suite and diff whitespace checks.
