"""One read-only bootstrap for opening a study thread (#1226).

This module composes the reads that already have owners. It writes nothing,
calls no model, and decides no learning rule of its own. Opening a thread costs
these reads, and each one is answered by the service that owns it:

* the thread bundle, source recovery, practice pack, practice questions,
  explainer cache, source reading, release projection and sealed Objective -
  all in the thread's own domain;
* the workspace projection's identity (revision + stamp), which is what a reader
  needs to tell whether its layout snapshot still describes the same workspace;
* the shape a first session needs from the shell: the bounded thread list, the
  workspace snapshot, and - when the thread has a conversation - its transcript
  and its card refs;
* the coach's learning-context preview for this thread, so the panel and the run
  agree on one text.

Two reads are deliberately not here because they belong to other slices: the
Agent capability / desktop config status pair (#1227) and explainer generation
(#1228). Read order never matters: the payload is a snapshot, and the thread's
revision is checked again before returning.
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
    learning_workspace_projection as workspace_projection,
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
    DEFAULT_CHECKPOINT_LIMIT,
    StudyThreadError,
    readable_thread_connection,
    require_id,
    require_thread,
)

DEFAULT_SHELL_THREAD_LIMIT = 20
WORKSPACE_ALIAS = "workspace_local"
PROJECTION_CONFLICT_CODE = "WORKSPACE_PROJECTION_CONFLICT"
PROJECTION_CONFLICT_MESSAGE = "工作区在读取过程中发生了变更，请重新读取后再试。"


def _projection_conflict() -> StudyThreadError:
    return StudyThreadError(
        PROJECTION_CONFLICT_CODE, PROJECTION_CONFLICT_MESSAGE, 409
    )


def _assert_revision(
    thread_id: str, expected_revision: int, *, db_path: Path | str
) -> None:
    with readable_thread_connection(db_path) as conn:
        row = require_thread(conn, thread_id)
        if int(row["revision"]) != expected_revision:
            raise _projection_conflict()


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


def read_study_thread_bootstrap(
    thread_id: str,
    *,
    db_path: Path | str,
    checkpoint_limit: int = DEFAULT_CHECKPOINT_LIMIT,
    thread_limit: int = DEFAULT_SHELL_THREAD_LIMIT,
    now: str | None = None,
) -> dict[str, Any]:
    """Read every fact the workbench needs in one read-only composition."""
    identifier = require_id(thread_id, what="学习线程标识")
    bundle = thread_service.get_thread_bundle(
        identifier,
        db_path=db_path,
        checkpoint_limit=checkpoint_limit,
        now=now,
    )
    revision = int(bundle["thread"]["revision"])
    projection = workspace_projection.read_learning_workspace_projection(
        identifier, db_path=db_path
    )
    projection_revision = projection.get("revision")
    if (
        isinstance(projection_revision, bool)
        or not isinstance(projection_revision, int)
        or projection_revision != revision
    ):
        raise _projection_conflict()
    source_state = bundle["sourceState"]
    source_recovery = source_recovery_service.read_source_recovery(
        identifier, db_path=db_path
    )
    practice_pack = practice_pack_service.get_practice_pack(
        identifier, db_path=db_path
    )
    practice_questions = challenge_projection.list_practice_questions(
        identifier, db_path=db_path
    )
    explainer = _read_explainer(identifier, db_path=db_path)
    source_reading = _read_source_reading(source_state, db_path=db_path)
    release = _read_release(source_state, db_path=db_path)
    objective = _read_objective(
        bundle["thread"].get("objectiveVersionId"), db_path=db_path
    )
    threads = _read_shell_threads(db_path=db_path, limit=thread_limit)
    snapshot = _read_workspace_snapshot(db_path=db_path)
    conversation = _read_conversation(
        bundle["thread"].get("conversationId"), db_path=db_path
    )
    learning_context = _read_learning_context(identifier, db_path=db_path)
    _assert_revision(identifier, revision, db_path=db_path)
    return {
        "threadId": identifier,
        "threadRevision": revision,
        "projectionVersion": projection.get("projectionVersion"),
        "workspaceRevision": projection_revision,
        "workspaceStamp": projection.get("stamp"),
        "bundle": bundle,
        "sourceRecovery": source_recovery,
        "practicePack": practice_pack,
        "practiceQuestions": practice_questions,
        "explainer": explainer,
        "sourceReading": source_reading,
        "release": release,
        "objective": objective,
        "threads": threads,
        "workspaceSnapshot": snapshot,
        "conversation": conversation,
        "learningContext": learning_context,
    }
