"""Slice 4B1: one concrete execution per Policy DecisionTrace, no learner state."""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

from app.services import decision_trace_service as traces
from app.services.answer_service import submit_answer_in_connection
from app.services.deterministic_policy_service import evaluate_policy
from app.services.instrument_objective_service import generate_questions_for_objective_in_connection
from app.services.question_delivery import require_learner_text_contract
from app.services.question_service import save_questions_in_connection
from app.storage.database import get_connection
from app.storage.goal_objective_repository import get_objective_version, version_set_transaction

SESSION_VERSION = "zhifan_action_session_execution_v1"
PROVENANCE = {"formatVersion": 1, "kind": "policy",
              "producer": "zhifan_action_session_execution", "version": SESSION_VERSION}


class ActionSessionError(ValueError):
    """No executable Policy action, or an invalid session/lifecycle request."""


def _question_id(trace_id: str) -> str:
    # The Question's immutable identity joins it to this trace without a new
    # persistence field. Only this service creates Questions in this namespace.
    return f"question_action_{trace_id}"


def _action_kind(trace: dict) -> str:
    spec = trace["actionSpec"]
    if (trace["allocation"] not in {"SELECT", "SWITCH"}
            or trace["provenance"] != {"formatVersion": 1, "kind": "policy",
                "producer": "zhifan_deterministic_policy", "version": "zhifan_deterministic_policy_v1"}
            or spec not in [
                {"formatVersion": 1, "kind": kind,
                 "payload": {"objectiveVersionId": trace["target_objective_version_id"]}}
                for kind in ("retrieval_probe", "review_grounded_material")
            ]):
        raise ActionSessionError("trace has no supported Policy v1 action")
    return spec["kind"]


def _content(conn: sqlite3.Connection, trace: dict) -> dict:
    if _action_kind(trace) == "review_grounded_material":
        objective = get_objective_version(conn, trace["target_objective_version_id"])
        # Sealed historical text only: never re-resolve current chunks or LUs.
        grounding = json.loads(objective["grounding_snapshot_json"])
        return {"material": grounding["sources"]}
    question = conn.execute("SELECT * FROM questions WHERE id=?", (_question_id(trace["id"]),)).fetchone()
    if question is None or question["objective_version_id"] != trace["target_objective_version_id"]:
        raise ActionSessionError("session Instrument is missing or has a different exact target")
    contract = require_learner_text_contract(question)
    # Explicit allowlist: neither stored answer, criterion, sources nor feedback
    # enters the delivery, including when reopening an unfinished session.
    return {"question": {"questionId": question["id"], "stem": contract.stem,
                         "interactionMode": contract.interaction_mode}}


def _session(conn: sqlite3.Connection, trace: dict, events: list[dict]) -> dict:
    kind = _action_kind(trace)
    if not events or events[0]["event_type"] != "started" or events[0]["provenance"] != PROVENANCE:
        raise ActionSessionError("trace was not started by the 4B1 executor")
    state = events[-1]["event_type"]
    result = {"sessionVersion": SESSION_VERSION, "decisionTraceId": trace["id"],
              "goalVersionId": trace["goal_version_id"],
              "objectiveVersionId": trace["target_objective_version_id"],
              "allocation": trace["allocation"],
              "fromObjectiveVersionId": trace["from_objective_version_id"],
              "kind": kind, "state": state, "attemptIds": events[-1]["attemptIds"]}
    if state == "started":
        result.update(_content(conn, trace))
    return result


def _load(conn: sqlite3.Connection, trace_id: str) -> tuple[dict, list[dict]]:
    row = conn.execute("SELECT * FROM decision_traces WHERE id=?", (trace_id,)).fetchone()
    if row is None:
        raise ActionSessionError("exact DecisionTrace not found")
    trace = traces._decode_trace(row)
    events = [traces._decode_event(row) for row in conn.execute(
        "SELECT * FROM action_events WHERE decision_trace_id=? ORDER BY rowid", (trace_id,))]
    return trace, events


def start_action_session(
    *, db_path: Path | str, goal_version_id: str, runtime_context: dict,
    expected_basis_fingerprint: str,
) -> dict:
    """Recompute Policy, reserve fresh basis, and start one execution atomically.

    A 4A projection is never input. The caller supplies the 3A fingerprint for
    optimistic freshness; a relevant intervening Attempt rejects the whole start.
    """
    with closing(get_connection(db_path)) as conn, version_set_transaction(conn):
        prepared = traces.prepare_decision_basis_in_connection(
            conn, goal_version_id=goal_version_id, runtime_context=runtime_context)
        decision = evaluate_policy(prepared["basis"])
        trace = traces.record_decision_in_connection(
            conn, goal_version_id=goal_version_id, runtime_context=runtime_context,
            expected_basis_fingerprint=expected_basis_fingerprint,
            candidates=decision["candidates"], selected_candidate_id=decision["selectedCandidateId"],
            reason_codes=decision["reasonCodes"], provenance=decision["provenance"])
        kind = _action_kind(trace)
        if kind == "retrieval_probe":
            objective = get_objective_version(conn, trace["target_objective_version_id"])
            sources = json.loads(objective["grounding_snapshot_json"])["sources"]
            # Policy v1's executable vertical proves whole-contract single-LU
            # coverage. Existing Instrument generation rejects unsupported scope.
            questions = generate_questions_for_objective_in_connection(
                conn, objective["id"], sources[0]["learningUnitId"], max_questions=1)
            if len(questions) != 1:
                raise ActionSessionError("retrieval action requires exactly one Instrument")
            questions[0].id = _question_id(trace["id"])
            save_questions_in_connection(conn, questions)
        event = traces.append_action_event_in_connection(
            conn, decision_trace_id=trace["id"], event_type="started",
            attempt_ids=[], reason_codes=[], provenance=PROVENANCE)
        return _session(conn, trace, [event])


def read_action_session(*, db_path: Path | str, decision_trace_id: str) -> dict:
    """Reopen persisted execution facts without reevaluating Policy or writing."""
    with closing(traces._read_connection(db_path)) as conn:
        trace, events = _load(conn, decision_trace_id)
        return _session(conn, trace, events)


def _finish(
    *, db_path: Path | str, decision_trace_id: str, event_type: str,
    required_kind: str | None = None, user_answer: str = "",
) -> dict:
    with closing(get_connection(db_path)) as conn, version_set_transaction(conn):
        trace, events = _load(conn, decision_trace_id)
        session = _session(conn, trace, events)
        if session["state"] != "started":
            raise ActionSessionError("action session already ended")
        if required_kind is not None and session["kind"] != required_kind:
            raise ActionSessionError("completion method does not match action kind")
        attempts = []
        answer = None
        if required_kind == "retrieval_probe":
            answer = submit_answer_in_connection(
                conn, _question_id(trace["id"]), user_answer,
                provenance="action_session_execution")
            if answer is None:
                raise ActionSessionError("session Instrument not found")
            # New evidence reaches an existing review task inside this same
            # transaction; the Review domain decides whether it reopens.
            from app.services import review_task_service

            review_task_service.sync_review_task_evidence_in_connection(
                conn,
                weakness_item_id=answer.weakness_item_id,
                attempt_id=answer.attempt_id,
                observed_result=answer.result,
            )
            attempts = [answer.attempt_id]
        event = traces.append_action_event_in_connection(
            conn, decision_trace_id=trace["id"], event_type=event_type,
            attempt_ids=attempts, reason_codes=[], provenance=PROVENANCE)
        result = _session(conn, trace, [*events, event])
        if answer is not None:
            result["answerResult"] = answer
        return result


def submit_retrieval_answer(
    *, db_path: Path | str, decision_trace_id: str, user_answer: str,
) -> dict:
    """Create the normal Attempt and attribute it to completion in one transaction."""
    return _finish(db_path=db_path, decision_trace_id=decision_trace_id,
                   event_type="completed", required_kind="retrieval_probe", user_answer=user_answer)


def complete_grounded_review(*, db_path: Path | str, decision_trace_id: str) -> dict:
    """Record behavior only: no Attempt, competence Evidence or next-action rule."""
    return _finish(db_path=db_path, decision_trace_id=decision_trace_id,
                   event_type="completed", required_kind="review_grounded_material")


def abandon_action_session(*, db_path: Path | str, decision_trace_id: str) -> dict:
    return _finish(db_path=db_path, decision_trace_id=decision_trace_id, event_type="abandoned")
