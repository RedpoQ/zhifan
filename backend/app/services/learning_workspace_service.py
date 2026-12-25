"""Learning Workspace candidate reads and explicit entry confirmation.

Candidate reads use the study-thread read-only connection and the pure
deterministic matcher. They write nothing. Confirmation delegates creation to
the existing study-thread command owner and entering an existing space to the
existing bundle read, so identity, notes, conversations and command receipts
keep one owner and no second fact store is introduced.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

from app.services import (
    activity_service,
    concept_candidate_projection as candidates,
    concept_overlay_projection as overlays,
    goal_objective_service as objectives,
    learning_workspace_matching as matching,
    note_service,
    study_thread_service as thread_service,
)
from app.services.study_thread_common import (
    REUSED,
    StudyThreadError,
    load_json,
    optional_text,
    readable_thread_connection,
    require_id,
    require_text,
    require_thread,
    thread_dict,
)
from app.services.study_thread_scope import (
    SOURCE_KIND_DOCUMENT,
    require_source,
    source_kind,
)
from app.storage.activity_repository import (
    list_activity_ids_for_scope,
    list_recent_observations,
)
from app.storage.repositories import get_document, get_learning_unit
from app.storage.study_thread_repository import list_checkpoints, list_live_threads

MAX_CANDIDATE_LIMIT = 50
DEFAULT_CANDIDATE_LIMIT = 20
OVERLAY_OBSERVATION_LIMIT = 200
DECISION_CREATE = "create"
DECISION_ENTER = "enter"


def find_workspace_candidates(
    *,
    problem_statement: str,
    db_path: Path | str,
    title: str | None = None,
    source: Mapping[str, Any] | None = None,
    limit: int = DEFAULT_CANDIDATE_LIMIT,
) -> dict[str, Any]:
    """Read live threads and return deterministic candidates for this intent."""
    statement = require_text(
        problem_statement,
        code="INVALID_STUDY_THREAD_INPUT",
        message="课题不能为空。",
        max_length=thread_service.MAX_PROBLEM_LENGTH,
    )
    clean_title = optional_text(
        title,
        code="INVALID_STUDY_THREAD_INPUT",
        message="标题不能为空。",
        max_length=thread_service.MAX_TITLE_LENGTH,
    )
    normalized_source = require_source(source)
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise StudyThreadError("INVALID_STUDY_THREAD_INPUT", "候选数量必须是正整数。")
    bounded = min(limit, MAX_CANDIDATE_LIMIT)
    with readable_thread_connection(db_path) as conn:
        candidates = [thread_dict(row) for row in list_live_threads(conn)]
    result = matching.match_workspace_candidates(
        title=clean_title,
        problem_statement=statement,
        source=normalized_source,
        candidates=candidates,
        limit=bounded,
    )
    result["intent"] = {
        "title": clean_title,
        "problemStatement": statement,
        "sourceRef": normalized_source,
    }
    return result


def confirm_workspace_entry(
    *,
    db_path: Path | str,
    confirmed: bool,
    decision: Literal["create", "enter"],
    idempotency_key: str | None = None,
    thread_id: str | None = None,
    problem_statement: str | None = None,
    title: str | None = None,
    source: Mapping[str, Any] | None = None,
    note_id: str | None = None,
) -> dict[str, Any]:
    """Apply an explicit choice: create through the owner or enter an existing id."""
    if confirmed is not True:
        raise StudyThreadError(
            "CONFIRMATION_REQUIRED", "进入或创建学习空间需要用户显式确认。", 422
        )
    if decision == DECISION_CREATE:
        if thread_id is not None:
            raise StudyThreadError(
                "INVALID_STUDY_THREAD_INPUT", "创建新空间时不能指定既有空间标识。"
            )
        if idempotency_key is None:
            raise StudyThreadError("INVALID_IDEMPOTENCY_KEY", "幂等标识不能为空。")
        result = thread_service.create_thread(
            problem_statement="" if problem_statement is None else problem_statement,
            db_path=db_path,
            idempotency_key=idempotency_key,
            title=title,
            source=source,
            note_id=note_id,
        )
        return {
            "decision": DECISION_CREATE,
            "status": result["status"],
            "bundle": result["bundle"],
        }
    if decision == DECISION_ENTER:
        if any(
            value is not None
            for value in (problem_statement, title, source, note_id)
        ):
            raise StudyThreadError(
                "INVALID_STUDY_THREAD_INPUT", "进入既有空间时只接受空间标识。"
            )
        if thread_id is None:
            raise StudyThreadError(
                "INVALID_STUDY_THREAD_INPUT", "进入既有空间需要空间标识。"
            )
        identifier = require_id(thread_id, what="学习空间标识")
        return {
            "decision": DECISION_ENTER,
            "status": REUSED,
            "bundle": thread_service.get_thread_bundle(identifier, db_path=db_path),
        }
    raise StudyThreadError(
        "INVALID_STUDY_THREAD_INPUT", "确认动作必须是创建或进入既有空间。"
    )


def _text_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [
        item.strip()
        for item in value
        if isinstance(item, str) and item.strip()
    ]


def _chunk_ids(source_refs: object) -> list[str]:
    if not isinstance(source_refs, list):
        return []
    result: list[str] = []
    for item in source_refs:
        if not isinstance(item, Mapping):
            continue
        chunk_id = item.get("chunkId")
        if isinstance(chunk_id, str) and chunk_id.strip():
            cleaned = chunk_id.strip()
            if cleaned not in result:
                result.append(cleaned)
    return result


def _workspace_learning_units(
    conn, source: object
) -> list[dict[str, Any]]:
    if source_kind(source) != SOURCE_KIND_DOCUMENT or not isinstance(source, Mapping):
        return []
    document_id = source.get("documentId")
    unit_id = source.get("learningUnitId")
    if not (
        isinstance(document_id, str)
        and document_id.strip()
        and isinstance(unit_id, str)
        and unit_id.strip()
    ):
        return []
    clean_document_id = document_id.strip()
    unit = get_learning_unit(conn, unit_id.strip())
    if unit is None or str(unit["document_id"]) != clean_document_id:
        return []
    revision = unit["content_revision_id"]
    if revision is None:
        document = get_document(conn, clean_document_id)
        if document is not None:
            revision = document["current_content_revision_id"]
    return [
        {
            "documentId": clean_document_id,
            "learningUnitId": str(unit["id"]),
            "revision": None if revision is None else str(revision),
            "title": unit["title"],
            "keyPoints": _text_list(load_json(unit["key_points_json"], [])),
            "difficulties": _text_list(load_json(unit["difficulties_json"], [])),
            "chunkIds": _chunk_ids(load_json(unit["source_refs_json"], [])),
        }
    ]


def _workspace_notes(conn, thread) -> list[dict[str, Any]]:
    note_id = thread["note_id"]
    if note_id is None:
        return []
    note = note_service.get_note_in_tx(conn, str(note_id))
    if note is None:
        return []
    return [
        {
            "noteId": note["id"],
            "revision": note["revision"],
            "title": note["title"],
            "bodyMarkdown": note["bodyMarkdown"],
            "deleted": note["deletedAt"] is not None,
        }
    ]


def _workspace_checkpoints(conn, thread_id: str) -> list[dict[str, Any]]:
    return [
        {
            "checkpointId": str(row["id"]),
            "sequence": int(row["sequence"]),
            "entryKind": row["entry_kind"],
            "learnerQuote": row["learner_quote"],
            "checkpointSummary": row["checkpoint_summary"],
        }
        for row in list_checkpoints(conn, thread_id)
    ]


def read_workspace_concept_candidates(
    thread_id: str,
    *,
    db_path: Path | str,
    proposed_concepts: Sequence[Mapping[str, Any]] | None = None,
    proposed_relations: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Read the workspace's unconfirmed Concept / Relation candidates."""
    identifier = require_id(thread_id, what="学习空间标识")
    try:
        with readable_thread_connection(db_path) as conn:
            thread = require_thread(conn, identifier)
            source = load_json(thread["source_json"], None)
            workspace_payload = {
                "id": str(thread["id"]),
                "revision": int(thread["revision"]),
                "title": thread["title"],
                "problemStatement": thread["problem_statement"],
            }
            return candidates.build_concept_candidate_projection(
                workspace=workspace_payload,
                learning_units=_workspace_learning_units(conn, source),
                notes=_workspace_notes(conn, thread),
                checkpoints=_workspace_checkpoints(conn, identifier),
                proposed_concepts=proposed_concepts,
                proposed_relations=proposed_relations,
            )
    except candidates.ConceptCandidateError as exc:
        raise StudyThreadError(exc.code, str(exc), exc.status) from exc

def _overlay_activity_scope(
    thread, source: object
) -> tuple[list[tuple[str, str]], list[str]]:
    resources: set[tuple[str, str]] = set()
    note_id = thread["note_id"]
    if isinstance(note_id, str) and note_id:
        resources.add(("note", note_id))
    if isinstance(source, Mapping):
        document_id = source.get("documentId")
        if isinstance(document_id, str) and document_id.strip():
            resources.add(("document", document_id.strip()))
        unit_id = source.get("learningUnitId")
        if isinstance(unit_id, str) and unit_id.strip():
            resources.add(("lesson", unit_id.strip()))
            resources.add(("reading", unit_id.strip()))
    activity_ids = [f"activity-pack-{thread['id']}"]
    return sorted(resources), activity_ids

def _overlay_observation(row: Mapping[str, Any]) -> dict[str, Any]:
    raw_details = row.get("details_json")
    details = load_json(raw_details, {}) if isinstance(raw_details, str) else {}
    if not isinstance(details, Mapping):
        details = {}
    returned_details = dict(details)
    objective_ids: set[str] = set()
    for key in ("objectiveVersionId", "objective_version_id"):
        value = returned_details.get(key)
        if isinstance(value, str) and value.strip():
            objective_ids.add(value.strip())
    for column in ("question_objective_version_id", "pack_objective_version_id"):
        value = row.get(column)
        if isinstance(value, str) and value.strip():
            objective_ids.add(value.strip())
    hint_recorded = bool(row.get("hint_recorded"))
    body = row.get("body")
    return {
        "id": str(row.get("id") or ""),
        "activityId": str(row.get("activity_id") or ""),
        "resourceRef": {
            "kind": str(row.get("resource_kind") or ""),
            "id": str(row.get("resource_id") or ""),
            "revision": row.get("observed_revision"),
        },
        "sourceType": str(row.get("source_type") or ""),
        "method": str(row.get("method") or ""),
        "hintUsed": bool(row.get("hint_used")) if hint_recorded else None,
        "occurredAt": row.get("occurred_at"),
        "observedRevision": row.get("observed_revision"),
        "body": body if isinstance(body, str) else str(body or ""),
        "details": returned_details,
        "objectiveVersionIds": sorted(objective_ids),
        "createdAt": row.get("created_at"),
    }


def read_workspace_concept_overlays(
    thread_id: str, *, db_path: Path | str
) -> dict[str, Any]:
    """Read the Concept Map Objective / Activity / Evidence overlay projection."""
    identifier = require_id(thread_id, what="学习空间标识")
    with readable_thread_connection(db_path) as conn:
        thread = require_thread(conn, identifier)
        source = load_json(thread["source_json"], None)
        workspace_payload = {
            "id": str(thread["id"]),
            "revision": int(thread["revision"]),
            "title": thread["title"],
            "problemStatement": thread["problem_statement"],
        }
        projection = candidates.build_concept_candidate_projection(
            workspace=workspace_payload,
            learning_units=_workspace_learning_units(conn, source),
            notes=_workspace_notes(conn, thread),
            checkpoints=_workspace_checkpoints(conn, identifier),
        )
        raw_objective_id = thread["objective_version_id"]
        objective_version_id = (
            raw_objective_id.strip()
            if isinstance(raw_objective_id, str) and raw_objective_id.strip()
            else None
        )
        objective_version = (
            objectives.read_objective_version_in_tx(conn, objective_version_id)
            if objective_version_id is not None
            else None
        )
        rows = list_recent_observations(
            conn,
            study_thread_id=identifier,
            objective_version_id=objective_version_id,
            limit=OVERLAY_OBSERVATION_LIMIT,
        )
        observations = [_overlay_observation(dict(row)) for row in rows]
        scope_resources, scope_activity_ids = _overlay_activity_scope(thread, source)
        discovered_ids = list_activity_ids_for_scope(
            conn,
            resources=scope_resources,
            activity_ids=scope_activity_ids,
            limit=OVERLAY_OBSERVATION_LIMIT,
        )
        activity_ids = sorted(
            {
                observation["activityId"]
                for observation in observations
                if observation["activityId"]
            }
            | set(discovered_ids)
        )
        activities = [
            activity
            for activity in (
                activity_service.get_activity_in_tx(conn, activity_id)
                for activity_id in activity_ids
            )
            if activity is not None
        ]
        return overlays.build_concept_overlay_projection(
            workspace={
                "id": str(thread["id"]),
                "revision": int(thread["revision"]),
            },
            concepts=projection["concepts"],
            objective_version_id=objective_version_id,
            objective_version=objective_version,
            observations=observations,
            activities=activities,
        )
