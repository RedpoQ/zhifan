"""The read-only auxiliary projection a workbench fills in after first paint (#1226).

Opening a study thread must first paint from the smallest read that can answer
its first screen. Everything else - the practice pack, source recovery, the
source reading, the sealed Objective, the shell's thread list, the layout
snapshot, the transcript and the coach preview - is still wanted, but none of it
is on the first screen, so it is answered by this second read instead of making
the first one wait.

This module owns no data and no rule. It composes the reads that already have
owners, writes nothing and calls no model. It is split by *when* a reader needs
the facts, not by who answers them.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict
from pathlib import Path
from typing import Any

from app.services import (
    document_reading,
    evidence_aggregation_service,
    evidence_interpretation_service,
    goal_objective_service,
    interactive_explainer_service as explainer_service,
    model_access,
    release_projection_service,
    study_thread_challenge_projection as challenge_projection,
    study_thread_practice_pack as practice_pack_service,
    study_thread_service as thread_service,
    study_thread_source_recovery as source_recovery_service,
    workspace_snapshot_service,
)
from app.services.agent import (
    learning_context as agent_learning_context,
    wiring as agent_wiring,
)
from app.services.agent.conversation_service import MAX_MESSAGE_PAGE
from app.services.agent.run_service import AgentError
from app.services.study_thread_coach_recommendation import attach_recommendations
from app.services.study_thread_common import (
    StudyThreadError,
    load_json,
    readable_thread_connection,
    require_id,
    require_thread,
)
from app.services.study_thread_scope import source_status

DEFAULT_SHELL_THREAD_LIMIT = 20
WORKSPACE_ALIAS = "workspace_local"


def _source_ref(source_state: Mapping[str, Any]) -> Mapping[str, Any] | None:
    source = source_state.get("source")
    return source if isinstance(source, Mapping) else None


def _read_source_reading(
    source_state: Mapping[str, Any], *, db_path: Path | str
) -> dict[str, Any] | None:
    if source_state.get("status") != "ready":
        return None
    source = _source_ref(source_state)
    if source is None:
        return None
    document_id = source.get("documentId")
    unit_id = source.get("learningUnitId")
    if not (
        isinstance(document_id, str)
        and document_id.strip()
        and isinstance(unit_id, str)
        and unit_id.strip()
    ):
        return None
    try:
        reading = document_reading.read_learning_unit(
            document_id, unit_id, db_path=db_path
        )
    except LookupError:
        return None
    blocks = reading.get("blocks")
    if not isinstance(blocks, list):
        return reading
    return {
        **reading,
        "blocks": [
            block if "number" in block else {**block, "number": None}
            for block in blocks
            if isinstance(block, Mapping)
        ],
    }


def _read_release(
    source_state: Mapping[str, Any], *, db_path: Path | str
) -> dict[str, Any] | None:
    source = _source_ref(source_state)
    if source is None:
        return None
    unit_id = source.get("learningUnitId")
    if not isinstance(unit_id, str) or not unit_id.strip():
        return None
    projection = release_projection_service.read_unit_release(
        unit_id, db_path=db_path
    )
    if projection is None:
        return None
    return asdict(projection)


def _read_objective(
    objective_version_id: object, *, db_path: Path | str
) -> dict[str, Any] | None:
    if not isinstance(objective_version_id, str) or not objective_version_id.strip():
        return None
    version = goal_objective_service.read_objective_version(
        db_path=db_path, version_id=objective_version_id
    )
    if version is None:
        return None
    records = evidence_interpretation_service.read_evidence_ledger(
        db_path=db_path, objective_version_id=objective_version_id
    )
    claim_profile = evidence_aggregation_service.read_claim_profile(
        db_path=db_path, objective_version_id=objective_version_id
    )
    return {
        "versionId": objective_version_id,
        "version": version,
        "evidence": {
            "objectiveVersionId": objective_version_id,
            "records": records,
        },
        "claimProfile": claim_profile,
    }


def _read_shell_threads(*, db_path: Path | str, limit: int) -> dict[str, Any]:
    """The bounded thread list the shell shows, read through its owner."""
    return thread_service.list_threads(db_path=db_path, limit=limit)


def _read_workspace_snapshot(*, db_path: Path | str) -> dict[str, Any] | None:
    try:
        return workspace_snapshot_service.get_snapshot(
            WORKSPACE_ALIAS, db_path=db_path
        )
    except workspace_snapshot_service.WorkspaceError as exc:
        if exc.code == "RESOURCE_NOT_FOUND":
            return None
        raise


def _read_conversation(
    conversation_id: object, *, db_path: Path | str
) -> dict[str, Any] | None:
    """The thread's transcript and its card refs, read through their owner.

    A thread without a conversation, or one whose conversation is gone, has no
    transcript to restore; that is a `null`, not an error, because the rest of
    the workbench is still readable.
    """
    if not isinstance(conversation_id, str) or not conversation_id.strip():
        return None
    services = agent_wiring.peek_services()
    if services is None:
        return None
    try:
        page = services.conversations.list_messages(
            conversation_id, after_seq=0, limit=MAX_MESSAGE_PAGE
        )
    except AgentError:
        return None
    messages = page.to_wire()["messages"]
    try:
        messages = attach_recommendations(
            messages, db_path=db_path
        )
    except StudyThreadError:
        messages = page.to_wire()["messages"]
    try:
        refs = services.conversations.list_artifact_refs(conversation_id)
    except AgentError:
        refs = ()
    return {
        "conversationId": conversation_id,
        "messages": messages,
        "nextCursor": page.next_cursor,
        "hasMore": page.has_more,
        "artifacts": [dict(ref) for ref in refs],
    }


def _read_learning_context(
    thread_id: str, *, db_path: Path | str
) -> dict[str, Any]:
    """The coach preview for this thread, or the reason it is unavailable.

    Reading the preview must never make the workbench unreadable, so a domain
    refusal is reported in place of the preview instead of being raised.
    """
    try:
        context = agent_learning_context.resolve_learning_context(
            db_path=db_path, study_thread_id=thread_id
        )
    except AgentError as exc:
        return {
            "status": "unavailable",
            "error": {"code": exc.code, "message": str(exc)},
        }
    return {"status": "ready", "context": context.to_wire()}


def _thread_scope(
    thread_id: str, *, db_path: Path | str
) -> tuple[dict[str, Any], object, object]:
    """The thread row's own pointer facts, resolved by their owners.

    This is the one read the auxiliary projection needs before it can ask the
    domain owners anything: which source the thread is bound to, and which
    Objective / conversation it points at. ``source_status`` stays the owner of
    what a stored pointer means, so no reader re-derives it here.
    """
    with readable_thread_connection(db_path) as conn:
        row = require_thread(conn, thread_id)
        source = load_json(row["source_json"], None)
        status, detail = source_status(conn, source)
        return (
            {"status": status, "source": source, "detail": detail},
            row["objective_version_id"],
            row["conversation_id"],
        )


def _read_explainer(thread_id: str, *, db_path: Path | str) -> dict[str, Any]:
    try:
        response = explainer_service.get_unit_explanation(
            study_thread_id=thread_id,
            check_model=True,
            db_path=db_path,
        )
    except model_access.ModelUnavailable as exc:
        return {
            "status": "model_unavailable",
            "modelAvailable": False,
            "error": exc.body(),
        }
    except explainer_service.ExplainerError as exc:
        if exc.code == "RESOURCE_NOT_FOUND":
            return {"status": "missing", "modelAvailable": True}
        return {
            "status": "error",
            "modelAvailable": True,
            "error": {"code": exc.code, "message": str(exc)},
        }
    return {"status": "ready", "response": response}


def read_study_thread_entry_extras(
    thread_id: str,
    *,
    db_path: Path | str,
    thread_limit: int = DEFAULT_SHELL_THREAD_LIMIT,
) -> dict[str, Any]:
    """Read the facts a workbench needs after its first screen is readable."""
    identifier = require_id(thread_id, what="学习线程标识")
    source_state, objective_version_id, conversation_id = _thread_scope(
        identifier, db_path=db_path
    )
    return {
        "threadId": identifier,
        "sourceRecovery": source_recovery_service.read_source_recovery(
            identifier, db_path=db_path
        ),
        "practicePack": practice_pack_service.get_practice_pack(
            identifier, db_path=db_path
        ),
        "practiceQuestions": challenge_projection.list_practice_questions(
            identifier, db_path=db_path
        ),
        "sourceReading": _read_source_reading(source_state, db_path=db_path),
        "release": _read_release(source_state, db_path=db_path),
        "explainer": _read_explainer(identifier, db_path=db_path),
        "objective": _read_objective(objective_version_id, db_path=db_path),
        "threads": _read_shell_threads(db_path=db_path, limit=thread_limit),
        "workspaceSnapshot": _read_workspace_snapshot(db_path=db_path),
        "conversation": _read_conversation(conversation_id, db_path=db_path),
        "learningContext": _read_learning_context(identifier, db_path=db_path),
    }
