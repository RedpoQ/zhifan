# Decision / Action Trace — Slice 3A

Slice 3A records caller decisions and subsequent activity. It does not choose an
action. These are bounded engineering contracts, not effectiveness or mastery
criteria. The feature branch implements this slice; `CURRENT` in the roadmap
does not declare a shipped capability.

## Decision basis and stale writes

`prepare_decision_basis` reads an existing initialized database in one SQLite
`mode=ro` transaction. `zhifan_decision_basis_v1` contains:

- One explicit sealed GoalVersion, including its stable outcome, mode, deadline,
  scope and version identity. There is no latest-version lookup.
- Every exact ObjectiveVersion in that GoalVersion's frozen binding set, sorted
  lexically by ObjectiveVersion ID, with Objective identity and its complete
  Slice 2B Warranted Claim Profile. This order expresses no preference.
- A separate runtime context: `formatVersion=1`, nullable explicit
  `currentObjectiveVersionId`, and an opaque JSON-object `constraints` payload.
  Any current focus must belong to the exact GoalVersion. Context never updates
  GoalVersion or supplies evidence about competence.

Canonical data uses only JSON types, string object keys, recursively sorted keys,
compact separators and UTF-8 with `ensure_ascii=False` and `allow_nan=False`.
Arrays retain their defined order. SHA-256 of these canonical bytes is the basis
fingerprint. There is no preparation timestamp, Python repr or query-row-order
input. This is the v1 application encoding, not a claim of RFC 8785 compliance;
JSON numeric representations such as `1` and `1.0` remain distinct.

`record_decision` accepts the exact GoalVersion ID, runtime context, expected
fingerprint, caller candidates, selected candidate ID, reason codes and producer
provenance. In its own `BEGIN IMMEDIATE` transaction it re-reads that exact sealed
GoalVersion, bindings and all current profiles. A mismatch raises
`StaleDecisionBasisError`, rolls back, and requires preparation again. Only the
freshly re-read matching basis is stored; callers cannot submit a fabricated
Claim snapshot. Competing Attempt writers serialize with this reservation, so a
relevant Attempt committed first rejects the old basis; an Attempt committed
after the decision cannot retroactively change it. Even excluded/unjudgeable
Attempts change profile provenance. Evidence for versions outside this Goal's
binding set does not stale its basis.

`supporting` and `counter` can coexist. `relevantUnobserved=true`, `false` and
`null` are preserved exactly; unknown never becomes failure. Stored profiles are
decision provenance, not cached current learner state. Current profiles continue
to derive exclusively through Slice 2A/2B. Later Attempts, later Goal/Objective
versions and document reprocessing do not rewrite this snapshot. Reprocessing
alone does not invalidate the historical exact-version profile.

## Caller candidates and immutable traces

Each candidate has exactly `id`, `allocation`, `targetObjectiveVersionId`,
`fromObjectiveVersionId`, `intervention` and `actionSpec`. IDs must be distinct
nonempty strings. All non-null Objective references must belong to the exact
GoalVersion, including unselected alternatives. The selected ID must exist.
Candidates are stored in lexical ID order, without ranking or choosing one.

| Allocation | Target | From/current | Intervention | ActionSpec |
| --- | --- | --- | --- | --- |
| SELECT | Required | Absent | Required | Required |
| SWITCH | Required | Explicit current focus; differs from target | Required | Required |
| DEFER | Required | Absent | Absent | Absent |
| STOP | Absent | Absent | Absent | Absent |

Interventions are `BUILD`, `DIAGNOSE`, `VERIFY` and `MAINTAIN`. These are recorded
labels, not generated interventions or proof that their intended effect occurred.
`actionSpec` is only `{formatVersion: 1, kind: <nonempty string>, payload: <object>}`.
Kind and payload are caller-owned descriptions; 3A neither executes them nor
introduces an ontology for their meaning. `VERIFY` does not implement Formal
Verification.

`zhifan_decision_trace_v1` stores the basis/fingerprint, full candidate snapshot,
selected ID and allocation/target/from/intervention/action projection, explicit
reason codes, producer provenance and creation time. Reasons are sorted unique
caller strings; they are never inferred from Claim status or producer kind.

Producer provenance is `{formatVersion: 1, kind, producer, version}`, with
nonempty producer/version strings and kind `manual`, `test`, `policy` or
`user_override`. A future producer can identify itself without 3A implementing
it. Override does not imply Policy or learner failure.

## Append-only action events

Each trace selecting an action (`SELECT`/`SWITCH`) identifies one activity. There
is no separately mutable action status or separate action table.
`append_action_event` records `zhifan_action_event_v1` with trace ID, type,
optional explicit produced Attempt IDs, reason codes, provenance and creation
time. Its own immediate transaction supports:

1. One `started` event, with no produced Attempts.
2. At most one `completed` or `abandoned` event, requiring the prior start.

Duplicate starts, terminal-without-start, duplicate terminals and completion /
abandonment conflicts reject atomically. `DEFER`/`STOP` have no action lifecycle.
A new activity or retry requires a new caller decision, not recycling an old
trace. Events read in durable insertion order, not timestamp or ID order.

A terminal event can have zero Attempts. Nonempty references must be distinct,
existing AnswerAttempt IDs; their lexical order is only canonical provenance.
They are explicit caller attribution, not a verified causal link. They may name
supporting, counter, unjudgeable or excluded ordinary Attempts. No contribution
is inferred at append time, no new Attempt is created, and no Question, Evidence,
ReviewTask, WeaknessItem or Claim is updated. `completed` means an activity
occurred, not supported, improved, mastered, verified or effective.

## Persistence, reads and limits

The two added business tables are `decision_traces` and `action_events`.
Existing `init_database` schema application creates these on both fresh and
older databases; repeated initialization preserves their history. A composite
unique index on the existing Goal binding table supports exact membership FKs.
Trace goal/target/from and event trace FKs use `RESTRICT`. CHECKs, candidate/basis
insert guards, immutable update/delete guards, collision guards (including
`INSERT OR REPLACE`) and event uniqueness protect structural history invariants.
Produced Attempt IDs live in event JSON to avoid a third business table. Insert
and reference triggers validate existence and restrict deletion, ID changes and
replacement of referenced Attempts. This does not redefine existing Evidence
write contracts; 3A itself never rewrites Evidence.

The service is the write boundary for canonical encoding, runtime/provenance
validation and the transactional stale-basis calculation. SQLite guards protect
structure and immutability; SQLite does not independently recompute the Python
Claim Profile or SHA-256 for arbitrary raw SQL inserts. Changing schemas or
removing guards manually is outside this contract.

`get_decision_trace`, `read_decision_history` (explicit GoalVersion) and
`read_action_events` (explicit trace) use read-only transactions. They read stored
facts and never rederive historical snapshots, backfill or repair history.
Missing identities return `None` or an empty history. Callers initialize storage
through the existing entrypoint before using writers.

Limits: one activity per decision, no retry/idempotency key, no global current
focus inferred from history, no action executor, and no automatic producer or
reason selection. JSON Attempt-reference guards scan event history; this small
local slice does not add an indexing/normalization subsystem. A future
interpretation, profile or basis version needs an explicit new contract; old
trace snapshots retain their original versions.

No Policy selection, candidate utility/ranking, Exam/Mastery heuristic,
mastery/confidence/priority score, MES, Formal Verification, effectiveness
inference, scheduler, frontend or public API is introduced.

## Verification

`tests/test_decision_trace.py` covers all exact-bound profiles and tri-state
coverage, caller allocations/interventions, candidate rejection, version
isolation, deterministic canonical bytes, stale writes in both real writer
orders, immutable/replacement guards, action lifecycle conflicts and zero-Attempt
completion, ordinary contribution references, reprocess/reopen stability and
pre-3A/fresh initialization. Existing legacy storage/Goal/Instrument/Evidence
regressions remain part of the full canonical backend gate in `TEST_GATE.md`.
