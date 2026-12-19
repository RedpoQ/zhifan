"""Adaptive Harness fact and permission contract (#1024).

Pure vocabulary and fact envelopes over facts existing owners already decide.
This module never parses learner language, re-resolves learning facts, reads or
writes storage, calls a model, or grants a permission. The authoritative design
is ``docs/architecture/ADAPTIVE_HARNESS_FACTS_AND_SAFETY_CONTRACT.md``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.services.agent.policy_snapshot import ToolPolicySnapshot


class FactLayer(StrEnum):
    USER_REQUEST = "user_request"
    USER_SELF_REPORT = "user_self_report"
    MODEL_HISTORY_OUTPUT = "model_history_output"
    PROGRAM_EVIDENCE = "program_evidence"
    CONTEXT_REFERENCE = "context_reference"
    TEACHING_JUDGEMENT = "teaching_judgement"
    EXECUTION_PERMISSION = "execution_permission"
    UNAUTHORIZED_OR_UNKNOWN = "unauthorized_or_unknown"


class FactState(StrEnum):
    KNOWN = "known"
    UNKNOWN = "unknown"
    MISSING = "missing"
    NOT_PROVIDED = "not_provided"
    NOT_AUTHORIZED = "not_authorized"
    TRUNCATED = "truncated"
    REVOKED = "revoked"


class FactDomain(StrEnum):
    CURRENT_REQUEST = "current_request"
    HISTORY_USER = "history_user"
    HISTORY_ASSISTANT = "history_assistant"
    MATERIAL = "material"
    SELECTION = "selection"
    GOAL = "goal"
    THREAD = "thread"
    ANSWER = "answer"
    HINT_VISIBILITY = "hint_visibility"
    USER_REPORTED_STATE = "user_reported_state"
    SYSTEM_JUDGED_STATE = "system_judged_state"
    OBSERVED_STATE = "observed_state"
    OBJECTIVE_EVIDENCE = "objective_evidence"
    RECALL = "recall"
    PERSONAL_FACTS = "personal_facts"
    TEACHING_JUDGEMENT = "teaching_judgement"
    TOOL_POLICY = "tool_policy"
    AUTHORIZATION_GRANT = "authorization_grant"
    TRANSACTION_RECEIPT = "transaction_receipt"
    UNAUTHORIZED_OR_UNKNOWN = "unauthorized_or_unknown"


@dataclass(frozen=True, slots=True)
class DomainContract:
    domain: FactDomain
    layer: FactLayer
    owner_module: str
    owner_symbol: str
    source: str
    time_window: str
    unknown_handling: str


_CONTRACT_ROWS: tuple[tuple[FactDomain, FactLayer, str, str, str, str, str], ...] = (
    (FactDomain.CURRENT_REQUEST, FactLayer.USER_REQUEST,
     "app.services.agent.conversation_service", "ConversationService",
     "run.user_input", "current_turn",
     "empty current input is MISSING and is never filled from history"),
    (FactDomain.HISTORY_USER, FactLayer.USER_REQUEST,
     "app.services.agent.conversation_service", "history_for_prompt",
     "conversation.history.user",
     "provided_history_window with omitted/truncated/hasOlder",
     "omitted older turns are named, never reconstructed"),
    (FactDomain.HISTORY_ASSISTANT, FactLayer.MODEL_HISTORY_OUTPUT,
     "app.services.agent.conversation_service", "history_for_prompt",
     "conversation.history.assistant",
     "provided_history_window with omitted/truncated/hasOlder",
     "saved model output stays unverified and is never learner evidence"),
    (FactDomain.MATERIAL, FactLayer.CONTEXT_REFERENCE,
     "app.services.document_query_service", "read_unit",
     "learningContext.material",
     "frozen segment range: segmentIndex/Count/charStart/charEnd/totalChars",
     "empty excerpt is MISSING; truncated excerpt is TRUNCATED with unread range"),
    (FactDomain.SELECTION, FactLayer.CONTEXT_REFERENCE,
     "app.services.agent.selection_context", "resolve_selection",
     "learningContext.selection",
     "verified contentRevisionId with charStart-charEnd",
     "unverified, ambiguous or stale selection is refused before projection"),
    (FactDomain.GOAL, FactLayer.USER_SELF_REPORT,
     "app.services.goal_intent_service", "get_goal",
     "learningContext.goal",
     "goalIntentVersionNo snapshot at snapshotAt",
     "absent goal is not defaulted; lifecycleStatus stays with the goal owner"),
    (FactDomain.THREAD, FactLayer.USER_SELF_REPORT,
     "app.services.study_thread_service", "get_thread_bundle",
     "learningContext.thread",
     "threadRevision with updatedAt and bounded checkpoint window",
     "missing or deleted note and unlocatable source stay named"),
    (FactDomain.ANSWER, FactLayer.PROGRAM_EVIDENCE,
     "app.services.agent.thread_submission", "project_thread_submission",
     "thread.submission or observed.recentAttempts",
     "submittedAt or occurredAt with the owner attempt window",
     "unknown verdict stays UNKNOWN; unavailable is MISSING; absent is NOT_PROVIDED"),
    (FactDomain.HINT_VISIBILITY, FactLayer.PROGRAM_EVIDENCE,
     "app.models.hint_state", "hint_state_view",
     "hintState.source with hintState.scope",
     "submission or attempt observation time",
     "shown, not_recorded and unknown stay three-way; unknown stays unknown"),
    (FactDomain.USER_REPORTED_STATE, FactLayer.USER_SELF_REPORT,
     "app.services.agent.learning_state_projection", "resolve_learning_state",
     "learningState.user_reported.source",
     "learningState.user_reported.timestamp with snapshotAt",
     "self-report is not verified evidence; absent facts stay not_provided"),
    (FactDomain.SYSTEM_JUDGED_STATE, FactLayer.PROGRAM_EVIDENCE,
     "app.services.agent.learning_state_projection", "resolve_learning_state",
     "learningState.system_judged.source",
     "learningState.system_judged.timestamp with snapshotAt",
     "no evidence stays not_established or not_provided, never mastery"),
    (FactDomain.OBSERVED_STATE, FactLayer.PROGRAM_EVIDENCE,
     "app.services.agent.learning_state_projection", "resolve_learning_state",
     "learningState.observed.source",
     "learningState.observed.timestamp with the owner read window",
     "absent observations stay not_provided; due calendar stays with its owner"),
    (FactDomain.OBJECTIVE_EVIDENCE, FactLayer.PROGRAM_EVIDENCE,
     "app.services.agent.objective_evidence_projection",
     "project_objective_evidence",
     "learningState.observed.objectiveEvidence.source",
     "timestamp at as_of for the exact objectiveVersionId",
     "an old version is never substituted; missing and not_provided stay explicit"),
    (FactDomain.RECALL, FactLayer.CONTEXT_REFERENCE,
     "app.services.agent.recall_projection", "recall_prior_records",
     "recall.state with candidate provenance",
     "readAt with each candidate occurredOn",
     "unavailable means not authorised; none means nothing; never evidence"),
    (FactDomain.PERSONAL_FACTS, FactLayer.CONTEXT_REFERENCE,
     "app.services.agent.personal_facts_projection", "resolve_personal_facts",
     "personalFacts.source",
     "timestamp with sourceRef and scope",
     "revoked or unauthorised sources are dropped; notEvidence stays true"),
    (FactDomain.TEACHING_JUDGEMENT, FactLayer.TEACHING_JUDGEMENT,
     "app.services.agent.teaching_decision", "decide_from_learning_context",
     "teachingDecision",
     "current_turn over the frozen context",
     "unknown stays unknown; judgement is advisory and grants nothing"),
    (FactDomain.TOOL_POLICY, FactLayer.EXECUTION_PERMISSION,
     "app.services.agent.policy_snapshot", "create_tool_policy_snapshot",
     "ToolPolicySnapshot.source",
     "frozen at run creation for the run lifetime",
     "missing snapshot and unknown tools fail closed"),
    (FactDomain.AUTHORIZATION_GRANT, FactLayer.EXECUTION_PERMISSION,
     "app.services.agent.authorization", "AuthorizationService.consume",
     "agent_authorizations grant record",
     "single-use grant with TTL bound to one run",
     "missing, expired, consumed or mismatched grants are refused"),
    (FactDomain.TRANSACTION_RECEIPT, FactLayer.EXECUTION_PERMISSION,
     "app.services.agent.action_dispatcher", "ActionDispatcher.dispatch",
     "action receipt with idempotency key",
     "one dispatch transaction",
     "no receipt means not applied; a failure rolls back"),
    (FactDomain.UNAUTHORIZED_OR_UNKNOWN, FactLayer.UNAUTHORIZED_OR_UNKNOWN,
     "app.services.agent.learning_context", "resolve_learning_context",
     "owner refusal or unavailable state",
     "current_turn or owner read window",
     "never guessed, never filled, never promoted to a learner fact"),
)

FACT_CONTRACT: tuple[DomainContract, ...] = tuple(
    DomainContract(*row) for row in _CONTRACT_ROWS
)
_CONTRACTS: dict[FactDomain, DomainContract] = {
    contract.domain: contract for contract in FACT_CONTRACT
}
_UNKNOWN_STATES = frozenset(
    {
        FactState.UNKNOWN,
        FactState.MISSING,
        FactState.NOT_PROVIDED,
        FactState.NOT_AUTHORIZED,
        FactState.REVOKED,
    }
)


def contract_for(domain: FactDomain) -> DomainContract:
    return _CONTRACTS[domain]


@dataclass(frozen=True, slots=True)
class FactEnvelope:
    domain: FactDomain
    layer: FactLayer
    owner: str
    source: str
    time_window: str
    state: FactState
    observed_at: str | None = None
    window_start: str | None = None
    window_end: str | None = None
    value: str | None = None
    missing: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        contract = contract_for(self.domain)
        if self.layer is not contract.layer:
            raise ValueError("fact layer does not match its domain contract")
        if not self.owner.strip() or not self.source.strip():
            raise ValueError("fact envelope requires an owner and a source")
        if not self.time_window.strip():
            raise ValueError("fact envelope requires a time window")
        if (
            self.domain is FactDomain.UNAUTHORIZED_OR_UNKNOWN
            and self.state not in _UNKNOWN_STATES
        ):
            raise ValueError("unauthorised or unknown facts cannot be declared known")
        if self.state in _UNKNOWN_STATES and self.value is not None:
            raise ValueError("unknown or missing facts cannot carry a resolved value")

    def to_wire(self) -> dict[str, object]:
        return {
            "domain": self.domain.value,
            "layer": self.layer.value,
            "owner": self.owner,
            "source": self.source,
            "timeWindow": self.time_window,
            "state": self.state.value,
            "observedAt": self.observed_at,
            "windowStart": self.window_start,
            "windowEnd": self.window_end,
            "value": self.value,
            "missing": list(self.missing),
            "limitations": list(self.limitations),
        }


def _text(value: object) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _strings(value: object) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        return ()
    return tuple(str(item) for item in value if isinstance(item, str))


def _envelope(
    domain: FactDomain,
    *,
    source: str | None = None,
    time_window: str | None = None,
    state: FactState = FactState.KNOWN,
    observed_at: str | None = None,
    window_start: str | None = None,
    window_end: str | None = None,
    value: str | None = None,
    missing: Sequence[str] = (),
    limitations: Sequence[str] = (),
) -> FactEnvelope:
    contract = contract_for(domain)
    return FactEnvelope(
        domain=domain, layer=contract.layer, owner=contract.owner_module,
        source=source or contract.source,
        time_window=time_window or contract.time_window, state=state,
        observed_at=observed_at, window_start=window_start,
        window_end=window_end, value=value, missing=tuple(missing),
        limitations=tuple(limitations),
    )


def request_fact(
    user_input: str | None, *, received_at: str | None = None
) -> FactEnvelope:
    text = _text(user_input)
    if text is None:
        return _envelope(
            FactDomain.CURRENT_REQUEST,
            state=FactState.MISSING,
            observed_at=received_at,
            missing=("userInput",),
        )
    return _envelope(
        FactDomain.CURRENT_REQUEST, observed_at=received_at, state=FactState.KNOWN
    )


def history_facts(
    history: Sequence[Mapping[str, object]],
    *,
    omitted: int = 0,
    truncated: bool = False,
    has_older: bool = False,
    observed_at: str | None = None,
) -> tuple[FactEnvelope, ...]:
    window_limits = tuple(
        marker
        for marker, active in (
            (f"history_omitted:{omitted}" if omitted else "", bool(omitted)),
            ("history_truncated", truncated),
            ("history_has_older", has_older),
        )
        if active
    )
    envelopes: list[FactEnvelope] = []
    for message in history:
        role = _text(message.get("role")) or "user"
        content = _text(message.get("content"))
        is_user = role == "user"
        is_assistant = role == "assistant"
        if is_user:
            domain = FactDomain.HISTORY_USER
            source = "conversation.history.user"
        elif is_assistant:
            domain = FactDomain.HISTORY_ASSISTANT
            source = "conversation.history.assistant"
        else:
            domain = FactDomain.UNAUTHORIZED_OR_UNKNOWN
            source = f"conversation.history.{role}"
        state = FactState.KNOWN if content is not None else FactState.MISSING
        missing = () if content is not None else ("content",)
        if not (is_user or is_assistant):
            state = FactState.UNKNOWN
            missing = ("knownRole",)
        envelopes.append(
            _envelope(
                domain,
                source=source,
                time_window="provided_history_window",
                state=state,
                observed_at=observed_at,
                missing=missing,
                limitations=window_limits,
            )
        )
    return tuple(envelopes)


def _material_envelope(
    material: Mapping[str, object], *, snapshot_at: str | None
) -> FactEnvelope:
    excerpt = _text(material.get("excerpt"))
    if excerpt is None:
        state = FactState.MISSING
        missing = ("excerpt",)
    elif bool(material.get("truncated")):
        state = FactState.TRUNCATED
        missing = ()
    else:
        state = FactState.KNOWN
        missing = ()
    index = material.get("segmentIndex")
    count = material.get("segmentCount")
    start = material.get("segmentCharStart")
    end = material.get("segmentCharEnd")
    total = material.get("totalChars")
    time_window = (
        f"segment {index}/{count} chars {start}-{end} of {total}"
    )
    limitations = _strings(material.get("limitations"))
    if state is FactState.TRUNCATED:
        limitations = (*limitations, "excerpt_truncated")
    return _envelope(
        FactDomain.MATERIAL,
        time_window=time_window,
        state=state,
        observed_at=snapshot_at,
        window_start=None if start is None else str(start),
        window_end=None if end is None else str(end),
        missing=missing,
        limitations=limitations,
    )


def _selection_envelope(
    selection: Mapping[str, object], *, snapshot_at: str | None
) -> FactEnvelope:
    quote = _text(selection.get("quote"))
    revision = _text(selection.get("contentRevisionId")) or "unknown"
    char_start = selection.get("charStart")
    char_end = selection.get("charEnd")
    state = FactState.KNOWN if quote is not None else FactState.MISSING
    return _envelope(
        FactDomain.SELECTION,
        time_window=f"revision {revision} chars {char_start}-{char_end}",
        state=state,
        observed_at=snapshot_at,
        window_start=None if char_start is None else str(char_start),
        window_end=None if char_end is None else str(char_end),
        missing=() if quote is not None else ("quote",),
    )


def _state_group_envelope(
    group: object,
    *,
    domain: FactDomain,
    snapshot_at: str | None,
) -> FactEnvelope:
    if not isinstance(group, Mapping):
        return _envelope(
            domain,
            state=FactState.NOT_PROVIDED,
            observed_at=snapshot_at,
            missing=(domain.value,),
        )
    metadata = {
        "source", "timestamp", "chars", "limitChars", "omitted",
        "truncation", "combinedWithOthers",
    }
    has_content = any(key not in metadata for key in group)
    limitations: list[str] = []
    omitted = group.get("omitted")
    if isinstance(omitted, int) and omitted > 0:
        limitations.append(f"omitted:{omitted}")
    return _envelope(
        domain,
        source=_text(group.get("source")),
        state=FactState.KNOWN if has_content else FactState.NOT_PROVIDED,
        observed_at=_text(group.get("timestamp")) or snapshot_at,
        missing=() if has_content else (domain.value,),
        limitations=limitations,
    )


def _objective_evidence_envelope(
    evidence: Mapping[str, object], *, snapshot_at: str | None
) -> FactEnvelope:
    raw_state = _text(evidence.get("state"))
    state = {
        "ready": FactState.KNOWN,
        "not_provided": FactState.NOT_PROVIDED,
        "missing": FactState.MISSING,
    }.get(raw_state or "", FactState.UNKNOWN)
    return _envelope(
        FactDomain.OBJECTIVE_EVIDENCE,
        source=_text(evidence.get("source")),
        state=state,
        observed_at=_text(evidence.get("timestamp")) or snapshot_at,
        missing=_strings(evidence.get("missing")),
        limitations=_strings(evidence.get("limitations")),
    )


def hint_fact(
    hint_view: object,
    *,
    observed_at: str | None = None,
    time_window: str = "submission_time",
) -> FactEnvelope:
    if not isinstance(hint_view, Mapping):
        return _envelope(
            FactDomain.HINT_VISIBILITY, time_window=time_window,
            state=FactState.UNKNOWN, observed_at=observed_at,
            missing=("hintState",),
        )
    raw_state = _text(hint_view.get("state"))
    limitations = _strings(hint_view.get("limitations"))
    source = _text(hint_view.get("source"))
    if raw_state in ("shown", "not_recorded"):
        return _envelope(
            FactDomain.HINT_VISIBILITY, source=source, time_window=time_window,
            state=FactState.KNOWN, observed_at=observed_at, value=raw_state,
            limitations=limitations,
        )
    return _envelope(
        FactDomain.HINT_VISIBILITY, source=source, time_window=time_window,
        state=FactState.UNKNOWN, observed_at=observed_at,
        missing=() if raw_state is not None else ("hintState",),
        limitations=limitations,
    )


def attempt_fact(
    attempt: Mapping[str, object], *, source: str | None = None
) -> FactEnvelope:
    missing = _strings(attempt.get("missing"))
    result = _text(attempt.get("result"))
    limitations = _strings(attempt.get("limitations"))
    occurred_at = _text(attempt.get("occurredAt")) or _text(attempt.get("timestamp"))
    if "attemptRow" in missing:
        state, value = FactState.MISSING, None
    elif result in (None, "unknown", "not_judged"):
        state, value = FactState.UNKNOWN, None
    else:
        state, value = FactState.KNOWN, result
    return _envelope(
        FactDomain.ANSWER,
        source=source or _text(attempt.get("source")),
        time_window=f"attempt_observed_at:{occurred_at or 'unknown'}",
        state=state, observed_at=occurred_at, value=value,
        missing=missing, limitations=limitations,
    )


def teaching_judgement_fact(
    *, observed_at: str | None = None, time_window: str = "current_turn"
) -> FactEnvelope:
    return _envelope(
        FactDomain.TEACHING_JUDGEMENT, time_window=time_window,
        state=FactState.KNOWN, observed_at=observed_at,
        limitations=("advisory_only", "cannot_grant_permissions", "not_evidence"),
    )


def permission_fact(policy: ToolPolicySnapshot) -> FactEnvelope:
    return _envelope(
        FactDomain.TOOL_POLICY,
        source=_text(getattr(policy, "source", None)),
        state=FactState.KNOWN,
        limitations=("program_enforced", "frozen_for_run"),
    )


def unauthorized_fact(
    *,
    source: str,
    state: FactState = FactState.NOT_AUTHORIZED,
    time_window: str = "current_turn",
    observed_at: str | None = None,
    missing: Sequence[str] = (),
    limitations: Sequence[str] = (),
) -> FactEnvelope:
    return _envelope(
        FactDomain.UNAUTHORIZED_OR_UNKNOWN, source=source,
        time_window=time_window, state=state, observed_at=observed_at,
        missing=missing, limitations=limitations,
    )


def learning_context_facts(
    context_wire: Mapping[str, object], *, snapshot_at: str | None = None
) -> tuple[FactEnvelope, ...]:
    envelopes: list[FactEnvelope] = []
    goal = context_wire.get("goal")
    if isinstance(goal, Mapping):
        version = goal.get("intentVersionNo")
        lifecycle = goal.get("lifecycleStatus") or "unknown"
        envelopes.append(_envelope(
            FactDomain.GOAL, time_window=f"goal_intent_version:{version}",
            observed_at=snapshot_at,
            limitations=(f"lifecycleStatus:{lifecycle}",),
        ))
    material = context_wire.get("material")
    if isinstance(material, Mapping):
        envelopes.append(_material_envelope(material, snapshot_at=snapshot_at))
    selection = context_wire.get("selection")
    if isinstance(selection, Mapping):
        envelopes.append(_selection_envelope(selection, snapshot_at=snapshot_at))
    thread = context_wire.get("thread")
    if isinstance(thread, Mapping):
        envelopes.extend(_thread_envelopes(thread, snapshot_at=snapshot_at))
    state = context_wire.get("learningState")
    if isinstance(state, Mapping):
        for key, domain in (
            ("user_reported", FactDomain.USER_REPORTED_STATE),
            ("system_judged", FactDomain.SYSTEM_JUDGED_STATE),
            ("observed", FactDomain.OBSERVED_STATE),
        ):
            envelopes.append(_state_group_envelope(
                state.get(key), domain=domain, snapshot_at=snapshot_at
            ))
        observed = state.get("observed")
        if isinstance(observed, Mapping):
            objective = observed.get("objectiveEvidence")
            if isinstance(objective, Mapping):
                envelopes.append(_objective_evidence_envelope(
                    objective, snapshot_at=snapshot_at
                ))
    recall = context_wire.get("recall")
    if isinstance(recall, Mapping):
        raw_state = _text(recall.get("state"))
        if raw_state == "recalled":
            state, missing = FactState.KNOWN, ()
        elif raw_state == "none":
            state, missing = FactState.NOT_PROVIDED, ("priorRecords",)
        elif raw_state == "unavailable":
            state, missing = FactState.NOT_AUTHORIZED, ("recallBinding",)
        else:
            state, missing = FactState.UNKNOWN, ("recallState",)
        envelopes.append(_envelope(
            FactDomain.RECALL, time_window="recall_read_at", state=state,
            observed_at=_text(recall.get("readAt")) or snapshot_at,
            missing=missing, limitations=("not_evidence",),
        ))
    personal_facts = context_wire.get("personalFacts")
    if isinstance(personal_facts, Mapping):
        envelopes.append(_envelope(
            FactDomain.PERSONAL_FACTS,
            source=_text(personal_facts.get("source")),
            time_window="profile_snapshot", state=FactState.KNOWN,
            observed_at=_text(personal_facts.get("timestamp")) or snapshot_at,
            limitations=("not_evidence", "read_only"),
        ))
    return tuple(envelopes)


def _thread_envelopes(
    thread: Mapping[str, object], *, snapshot_at: str | None
) -> tuple[FactEnvelope, ...]:
    revision = thread.get("revision")
    observed_at = _text(thread.get("updatedAt")) or snapshot_at
    limitations = (
        f"sourceState:{thread.get('sourceState') or 'none'}",
        f"noteState:{thread.get('noteState') or 'none'}",
    )
    omitted = thread.get("omittedCheckpoints")
    if isinstance(omitted, int) and omitted > 0:
        limitations = (*limitations, f"checkpoints_omitted:{omitted}")
    envelopes = [_envelope(
        FactDomain.THREAD, time_window=f"thread_revision:{revision}",
        observed_at=observed_at, limitations=limitations,
    )]
    if "submission" not in thread:
        return tuple(envelopes)
    raw_submission = thread.get("submission")
    if raw_submission is None:
        envelopes.append(_envelope(
            FactDomain.ANSWER, time_window=f"thread_revision:{revision}",
            state=FactState.NOT_PROVIDED, observed_at=observed_at,
            missing=("savedSubmission",),
        ))
    elif isinstance(raw_submission, Mapping):
        envelopes.extend(_thread_submission_envelopes(
            raw_submission, revision=revision, snapshot_at=snapshot_at
        ))
    return tuple(envelopes)


def _thread_submission_envelopes(
    submission: Mapping[str, object],
    *,
    revision: object,
    snapshot_at: str | None,
) -> tuple[FactEnvelope, ...]:
    submitted_at = _text(submission.get("submittedAt")) or snapshot_at
    if _text(submission.get("state")) != "ready":
        return (_envelope(
            FactDomain.ANSWER, time_window=f"thread_revision:{revision}",
            state=FactState.MISSING, observed_at=submitted_at,
            missing=("savedSubmission",),
        ),)
    answer = _text(submission.get("answer"))
    if answer is None:
        state, missing, value = FactState.MISSING, ("answer",), None
    else:
        state, missing, value = FactState.KNOWN, (), None
    verdict = _text(submission.get("verdict"))
    limitations: list[str] = []
    if submission.get("answerTruncated") is True:
        limitations.append(f"answer_omitted:{submission.get('omittedChars')}")
    if verdict in ("correct", "partial", "wrong"):
        if state is FactState.KNOWN:
            value = verdict
    else:
        if answer is not None:
            state = FactState.UNKNOWN
            missing = (*missing, "verdict")
        limitations.append("verdict_unknown")
    envelopes = [_envelope(
        FactDomain.ANSWER, time_window=f"thread_revision:{revision}",
        state=state, observed_at=submitted_at, value=value,
        missing=missing, limitations=limitations,
    )]
    if "hintState" in submission:
        envelopes.append(hint_fact(
            submission.get("hintState"), observed_at=submitted_at,
            time_window=f"submission:{submitted_at or 'unknown'}",
        ))
    return tuple(envelopes)


class AdaptiveHarnessContractError(ValueError):
    """An adaptive harness fact or permission crosses its contract boundary."""


def _scope_rank(policy: ToolPolicySnapshot) -> int:
    scope = getattr(getattr(policy, "authorized_learning_scope", None), "value", "none")
    return {"none": 0, "local": 1, "global": 2}.get(str(scope), 3)


def _require_same_or_narrower_local_scope(
    legacy: ToolPolicySnapshot, adaptive: ToolPolicySnapshot
) -> None:
    legacy_scope = legacy.read_scope()
    adaptive_scope = adaptive.read_scope()
    if adaptive_scope.is_global and not legacy_scope.is_global:
        raise AdaptiveHarnessContractError(
            "adaptive harness widened read scope to global"
        )
    fields = (
        "document_id", "learning_unit_id", "content_revision_id",
        "thread_id", "thread_revision",
    )
    for field in fields:
        adaptive_value = getattr(adaptive_scope, field)
        legacy_value = getattr(legacy_scope, field)
        if adaptive_value is not None and adaptive_value != legacy_value:
            raise AdaptiveHarnessContractError(
                f"adaptive harness widened {field} outside the legacy read scope"
            )


def require_no_permission_widening(
    legacy: ToolPolicySnapshot, adaptive: ToolPolicySnapshot
) -> None:
    extra_tools = adaptive.allowed_tools - legacy.allowed_tools
    if extra_tools:
        raise AdaptiveHarnessContractError(
            "adaptive harness allows tools outside the legacy policy: "
            + ", ".join(sorted(extra_tools))
        )
    legacy_decisions = {
        d.tool_name: d.allowed for d in legacy.decisions
    }
    for decision in adaptive.decisions:
        if decision.allowed and not legacy_decisions.get(decision.tool_name, False):
            raise AdaptiveHarnessContractError(
                f"adaptive harness widened tool permission: {decision.tool_name}"
            )
    legacy_rank = _scope_rank(legacy)
    adaptive_rank = _scope_rank(adaptive)
    if adaptive_rank > legacy_rank:
        raise AdaptiveHarnessContractError(
            "adaptive harness widened the learning read scope"
        )
    if adaptive_rank == legacy_rank == 1:
        _require_same_or_narrower_local_scope(legacy, adaptive)


PERMISSION_OWNERS: dict[str, tuple[str, str]] = {
    "tool_policy": (
        "app.services.agent.policy_snapshot",
        "create_tool_policy_snapshot",
    ),
    "authorization": (
        "app.services.agent.authorization",
        "AuthorizationService.consume",
    ),
    "dispatch": ("app.services.agent.action_dispatcher", "ActionDispatcher.dispatch"),
    "transaction": ("app.services.agent.agent_store", "write_transaction"),
    "attempt_write": ("app.services.answer_service", "submit_answer_in_connection"),
    "formal_evidence": (
        "app.services.evidence_aggregation_service",
        "read_claim_profile",
    ),
    "review_scheduling": (
        "app.services.release_projection_service",
        "record_answer_for_release_in_connection",
    ),
    "fsrs_card": ("app.services.fsrs_card_service", "record_rating"),
    "review_session": ("app.services.review_session_service", "record_response"),
}

ADVISORY_ONLY_FIELDS: tuple[str, ...] = (
    "control.intent",
    "control.read_only",
    "control.practice_allowed",
    "control.hints_allowed",
    "control.answer_first",
    "intervention.answer_first",
    "intervention.withhold_answer",
    "help.withhold_key_answer",
    "socratic.direct_answer_allowed",
)

__all__ = [
    "ADVISORY_ONLY_FIELDS",
    "FACT_CONTRACT",
    "PERMISSION_OWNERS",
    "AdaptiveHarnessContractError",
    "DomainContract",
    "FactDomain",
    "FactEnvelope",
    "FactLayer",
    "FactState",
    "attempt_fact",
    "contract_for",
    "hint_fact",
    "history_facts",
    "learning_context_facts",
    "permission_fact",
    "request_fact",
    "require_no_permission_widening",
    "teaching_judgement_fact",
    "unauthorized_fact",
]
