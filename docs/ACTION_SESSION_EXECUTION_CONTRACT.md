# Action Session Execution — Slice 4B1

`zhifan_action_session_execution_v1` executes one currently active
[Policy v1](DETERMINISTIC_POLICY_CONTRACT.md) action using the existing
[3A DecisionTrace and ActionEvents](DECISION_ACTION_TRACE_CONTRACT.md).
It is an internal backend service, without a public API or frontend. Local
implementation and validation do not establish shipped or released behavior.

## Start and freshness

`start_action_session(db_path, goal_version_id, runtime_context,
expected_basis_fingerprint)` accepts an explicit sealed GoalVersion, the existing
3A v1 runtime context, and a fingerprint obtained through
`prepare_decision_basis()`. It accepts no 4A projection, selected action or caller
Question. A projection grants no execution authority.

In one `BEGIN IMMEDIATE` transaction, the executor prepares the current exact
Decision Basis, evaluates Policy v1, and records its full candidate set, selection,
reasons and original Policy provenance through the reusable 3A writer. That writer
re-reads the basis and checks the expected fingerprint using the unchanged
`StaleDecisionBasisError` gate. Relevant intervening Attempts, including excluded
Attempts or evidence for an unselected bound Objective, reject the whole start.
Competing writers serialize with this transaction. Every exact GoalVersion,
target ObjectiveVersion and SWITCH source identity is preserved.

Only SELECT / SWITCH with `retrieval_probe` or `review_grounded_material` is
executable. STOP, unsupported action contracts, generation/admission errors and
stale material needed for a new Instrument roll back the entire transaction.
No rejected start leaves a DecisionTrace, Question, snapshot or ActionEvent.
The successful transaction stores the trace, prepares its execution content and
appends the single `started` event with executor provenance.

## Identity, delivery and reopening

The session ID is `decisionTraceId`; there is no ActionSession table, column,
migration or separately mutable status. State derives from durable ActionEvents:
`started` followed by at most one `completed` or `abandoned`. 3A's database
lifecycle guards remain in force. Retrying an action means creating a new
DecisionTrace; replaying a terminal operation is an error, without new writes.
There is no global exclusive-session or idempotency-key contract.

For retrieval, the one immutable Question ID is
`question_action_<DecisionTrace ID>`. This reserved executor naming convention
links the existing Question to the trace without adding persistence fields or
putting answer/source material into events. The existing Question immutability
and snapshot guards protect that identity and its exact Objective target.

`read_action_session(db_path, decision_trace_id)` reopens stored execution facts
in one SQLite `mode=ro` transaction. It never reevaluates Policy, repairs history,
creates a new Question or substitutes newer definitions. A supported Policy trace
and an executor-produced started event are required; ordinary caller traces are
not automatically executable sessions.

The response includes `sessionVersion`, `decisionTraceId`, `goalVersionId`,
`objectiveVersionId`, `allocation`, `fromObjectiveVersionId`, `kind`, `state`, and
the last event's `attemptIds`. A started response also supplies the corresponding
delivery below. Terminal responses contain no delivery or next-action projection.

## Retrieval probe

The executor reuses Objective-aware deterministic generation and batch admission
in the same transaction, saving exactly one Question and its normal immutable v2
Instrument snapshot. The existing bounded whole-grounded-text, single-LU
`retrieval_text_set_v1` contract controls generation; there is no LLM call or
generic fallback. Creation retains the existing all-source current/ready gate.

Started delivery and reopening expose only `questionId`, `stem` and
`interactionMode` under `question`. An explicit field allowlist excludes the
answer, criterion, explanation, evaluation, snapshot, sources and material.
Existing retrieval prompt validation rejects prompts exposing the accepted
response or frozen source text. These delivery facts describe this Instrument;
they do not prove closed-book, independence or absence of external assistance.

`submit_retrieval_answer(db_path, decision_trace_id, user_answer)` resolves the
session's own saved Question, requires an unfinished retrieval session, and
uses `submit_answer_in_connection()` with `action_session_execution` provenance.
The normal AnswerAttempt, historical scorer, ObservationContext, immutable
Instrument attribution and ordinary weakness synchronization are preserved.
There is no caller-supplied Attempt or Question ID to misattribute. Blank answers
reject under the normal answer contract; this bounded submission has no skip or
self-report completion path.

In the same immediate transaction, the executor appends `completed` with exactly
the new Attempt ID. Any failure rolls back the Attempt, weakness updates and
event together; the original started session remains available for retry or
abandonment. The immediate response also includes the normal `AnswerResult` as
`answerResult`; a reopened terminal session reads its persisted event attribution.
Correct, wrong and partial scorer outcomes do not control action completion.
Evidence eligibility and contribution continue to derive solely through 2A/2B.

After creation, submission uses the Question's ordinary revision gate; it does
not reapply Objective creation admission, require all other sources still current,
or reject because newer Evidence has changed Policy selection.

## Grounded material review

Started delivery contains only `material`: the exact frozen `sources` of the
target sealed ObjectiveVersion grounding snapshot, including their historical
text and source locators. It adds no LU summary, current chunks, neighboring
material, latest-version lookup or generated explanation. Historical review
continues to work after current material changes or becomes unavailable.

`complete_grounded_review(db_path, decision_trace_id)` requires an unfinished
review session and records only `completed` with an empty Attempt list. It
creates no Question, AnswerAttempt, competence Evidence, WeaknessItem or
ReviewTask and changes no Claim. Completion records reported behavior, not a
claim that the material was understood or retained.

## Abandonment and semantic limits

`abandon_action_session(db_path, decision_trace_id)` ends either unfinished kind
with `abandoned` and no Attempts. Prepared Questions remain immutable historical
Instruments. Unknown sessions, unstarted caller traces, wrong completion methods,
duplicate terminals and completion/abandonment conflicts reject without writes.

An ActionEvent never asserts learned, mastered, verified, supported, successful
or effective. Retrieval may independently produce bounded support or counter
through ordinary Evidence interpretation; review and abandonment never produce
competence Evidence. 4B1 ends the action and does not evaluate or hard-code what
happens next. In particular, completing BUILD does not transition to a probe;
later explicit Policy evaluation retains Policy v1's existing rules.

No Policy v2 / 4B2, Goal compiler, learner-state semantics, scheduler, schema
changes, public API or frontend is introduced. Reusable in-connection helpers
in the existing 3A, Instrument and Question services leave transaction ownership
with the executor and preserve standalone service entrypoints.

## Validation

`tests/test_action_session.py` covers fresh SELECT/SWITCH starts, stale target and
alternative Evidence (including excluded skip provenance), safe retrieval
delivery, exact frozen review after reprocessing metadata changes, ordinary
Attempt attribution, scorer-independent completion, no-Evidence review,
abandonment, invalid lifecycle, exact historical versions, failed start and
completion rollback, revision gates, and competing writers/terminal operations.
Affected 1B/2A/2B/3A/3B/4A regressions and the full canonical backend suite are
required by [TEST_GATE](TEST_GATE.md), along with diff whitespace validation.

Current task-branch validation (2026-10-07), using the canonical `backend/.venv`
interpreter, Python 3.12.14, from the repository root:

```bash
bash scripts/backend-python.sh -m pytest tests/test_action_session.py tests/test_instrument_objective.py tests/test_instrument_binding_storage.py tests/test_evidence_interpretation.py tests/test_evidence_aggregation.py tests/test_decision_trace.py tests/test_deterministic_policy.py tests/test_learning_loop_projection.py tests/test_question_service.py
# PASS: 459 passed, 3 existing deprecation warnings
bash scripts/backend-python.sh -m pytest
# PASS: 1032 passed, 3 existing deprecation warnings
git diff --check
git diff --cached --check
# PASS: both clean; no staged changes
```

This is backend-only execution with no changed frontend or cross-surface public
contract; frontend, Rust, desktop packaging and release gates do not apply to
this task. No commit, push, PR, merge or release has been performed.
