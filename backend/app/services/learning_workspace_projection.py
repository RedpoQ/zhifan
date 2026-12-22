"""Read-only unified Learning Workspace projection.

This Pure Service assembles one deterministic projection for a study-thread
workspace from the projections other owners already produce: the thread bundle
workspace, Concept / Relation candidates with source provenance, the Concept Map
Objective / Activity / Evidence overlay, and the thread record summary. It owns
no table, writes nothing, calls no model, and never derives a mastery score.
Sidebar summaries and the Concept Map read the same identity, revision and
rollup stamp from one contract instead of stitching separate read endpoints.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from app.services import (
    concept_candidate_projection as candidates,
    learning_workspace_service as workspace_service,
    study_thread_continuity as continuity_service,
    study_thread_service as thread_service,
    thread_record_summary as record_summary,
)
from app.services.study_thread_common import (
    StudyThreadError,
    readable_thread_connection,
    require_id,
    require_thread,
    thread_dict,
)

PROJECTION_VERSION = "learning_workspace_projection_v1"
SOURCE_PROBLEM_STATEMENT = "problemStatement"
SOURCE_TITLE = "title"
SOURCE_NONE = "none"
FOCUS_SOURCE_PROBLEM = "来自学习工作区 · 核心问题"
FOCUS_SOURCE_TITLE = "来自学习工作区 · 标题"
FOCUS_SOURCE_NONE = "来源未指定"
FALLBACK_FOCUS_TEXT = "尚未设置聚焦问题"
BASE_LIMITATION = "统一工作区投影只读汇聚既有领域投影，不新增事实、模型调用或掌握结论"
SOURCE_REF_KEYS = (
    "documentId",
    "learningUnitId",
    "chunkId",
    "contentRevisionId",
    "conversationId",
)


def _json_key(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _stamp(payload: Mapping[str, Any]) -> str:
    digest = hashlib.sha256(_json_key(payload).encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


def _clean_text(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return value.strip()


def _optional_clean(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    return value.strip() or None


def _source_ref_payload(value: object) -> dict[str, Any] | None:
    if not isinstance(value, Mapping):
        return None
    payload: dict[str, Any] = {}
    for key in SOURCE_REF_KEYS:
        if value.get(key) is not None:
            payload[key] = value[key]
    return payload or None


def _source_state_payload(value: object) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {"status": "none", "source": None, "detail": None}
    detail = value.get("detail")
    return {
        "status": _clean_text(value.get("status")) or "none",
        "source": _source_ref_payload(value.get("source")),
        "detail": detail if isinstance(detail, str) else None,
    }


def _mounts_payload(value: object) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {
            "learningUnits": [],
            "objectiveVersionId": None,
            "activities": {
                "noteId": None,
                "conversationId": None,
                "reviewSessionId": None,
                "activeChallengeId": None,
                "checkpointCount": 0,
            },
            "sources": [],
        }
    learning_units: list[dict[str, Any]] = []
    raw_units = value.get("learningUnits")
    if isinstance(raw_units, Sequence) and not isinstance(raw_units, (str, bytes)):
        for unit in raw_units:
            if not isinstance(unit, Mapping):
                continue
            mount: dict[str, Any] = {}
            for key in (
                "documentId",
                "learningUnitId",
                "chunkId",
                "contentRevisionId",
            ):
                item = unit.get(key)
                if isinstance(item, str) and item.strip():
                    mount[key] = item.strip()
            if mount:
                learning_units.append(mount)
    activities = value.get("activities")
    raw_activities = activities if isinstance(activities, Mapping) else {}
    checkpoint_count = raw_activities.get("checkpointCount")
    raw_sources = value.get("sources")
    sources: list[dict[str, Any]] = []
    if isinstance(raw_sources, Sequence) and not isinstance(raw_sources, (str, bytes)):
        for source in raw_sources:
            payload = _source_ref_payload(source)
            if payload is not None:
                sources.append(payload)
    objective_version_id = value.get("objectiveVersionId")
    return {
        "learningUnits": learning_units,
        "objectiveVersionId": (
            objective_version_id.strip()
            if isinstance(objective_version_id, str) and objective_version_id.strip()
            else None
        ),
        "activities": {
            "noteId": raw_activities.get("noteId"),
            "conversationId": raw_activities.get("conversationId"),
            "reviewSessionId": raw_activities.get("reviewSessionId"),
            "activeChallengeId": raw_activities.get("activeChallengeId"),
            "checkpointCount": (
                int(checkpoint_count)
                if isinstance(checkpoint_count, int)
                and not isinstance(checkpoint_count, bool)
                else 0
            ),
        },
        "sources": sources,
    }


def _workspace_identity(workspace: Mapping[str, Any]) -> tuple[str, int]:
    identity = workspace.get("identity")
    if not isinstance(identity, Mapping):
        raise StudyThreadError(
            "INVALID_WORKSPACE_PROJECTION", "工作区投影缺少身份信息。", 422
        )
    workspace_id = _clean_text(identity.get("id"))
    revision = identity.get("revision")
    if not workspace_id:
        raise StudyThreadError(
            "INVALID_WORKSPACE_PROJECTION", "工作区投影缺少身份标识。", 422
        )
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
        raise StudyThreadError(
            "INVALID_WORKSPACE_PROJECTION", "工作区投影 revision 必须是正整数。", 422
        )
    return workspace_id, revision


def _child_projection(
    value: Mapping[str, Any] | None,
    *,
    name: str,
    workspace_id: str,
    revision: int,
) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise StudyThreadError(
            "INVALID_WORKSPACE_PROJECTION", f"{name} 投影缺失。", 422
        )
    workspace = value.get("workspace")
    if (
        not isinstance(workspace, Mapping)
        or _clean_text(workspace.get("id")) != workspace_id
        or workspace.get("revision") != revision
    ):
        raise StudyThreadError(
            "WORKSPACE_PROJECTION_CONFLICT",
            f"{name} 投影不属于当前工作区版本。",
            409,
        )
    return dict(value)


def _focus_question(problem_statement: str, title: str) -> dict[str, Any]:
    if problem_statement:
        text = problem_statement
        source = FOCUS_SOURCE_PROBLEM
        basis = SOURCE_PROBLEM_STATEMENT
    elif title:
        text = title
        source = FOCUS_SOURCE_TITLE
        basis = SOURCE_TITLE
    else:
        text = FALLBACK_FOCUS_TEXT
        source = FOCUS_SOURCE_NONE
        basis = SOURCE_NONE
    return {
        "text": text,
        "source": source,
        "basis": basis,
        "alternatives": {
            "problemStatement": problem_statement or None,
            "title": title or None,
        },
    }


def _mapping_sequence(value: object) -> list[Mapping[str, Any]]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        return []
    return [item for item in value if isinstance(item, Mapping)]


def _collect_sources(
    concepts: Sequence[Mapping[str, Any]],
    relations: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    unique: dict[str, dict[str, Any]] = {}
    for entry in [*concepts, *relations]:
        for raw in _mapping_sequence(entry.get("sources")):
            normalized = candidates.normalize_source(raw)
            unique.setdefault(_json_key(normalized), normalized)
    return list(unique.values())


def _collect_activities(
    evidence_overlays: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    unique: dict[str, dict[str, Any]] = {}
    for overlay in evidence_overlays:
        for activity in _mapping_sequence(overlay.get("activities")):
            unique.setdefault(_json_key(activity), dict(activity))
    return list(unique.values())


def _text_list(value: object) -> list[str]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        return []
    return [item.strip() for item in value if isinstance(item, str) and item.strip()]


def _limitations(
    candidate_projection: Mapping[str, Any],
    overlay_projection: Mapping[str, Any],
    record_summary_projection: Mapping[str, Any] | None,
) -> list[str]:
    combined = [BASE_LIMITATION]
    for item in _text_list(candidate_projection.get("limitations")):
        if item not in combined:
            combined.append(item)
    for item in _text_list(overlay_projection.get("limitations")):
        if item not in combined:
            combined.append(item)
    if record_summary_projection is not None:
        for item in _text_list(record_summary_projection.get("limitations")):
            if item not in combined:
                combined.append(item)
    return combined


def _record_summary_payload(value: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(value, Mapping):
        return None
    items = [dict(item) for item in _mapping_sequence(value.get("items"))]
    return {
        "version": value.get("version"),
        "threadId": value.get("threadId"),
        "state": value.get("state"),
        "items": items,
        "progress": [dict(item) for item in _mapping_sequence(value.get("progress"))],
        "needsHelp": [dict(item) for item in _mapping_sequence(value.get("needsHelp"))],
        "toVerify": [dict(item) for item in _mapping_sequence(value.get("toVerify"))],
        "withdrawnCount": value.get("withdrawnCount"),
        "counts": (
            dict(value["counts"]) if isinstance(value.get("counts"), Mapping) else {}
        ),
        "limitations": _text_list(value.get("limitations")),
    }


def build_learning_workspace_projection(
    *,
    workspace: Mapping[str, Any],
    source_state: Mapping[str, Any] | None = None,
    candidate_projection: Mapping[str, Any],
    overlay_projection: Mapping[str, Any],
    recovery_projection: Mapping[str, Any] | None = None,
    record_summary_projection: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Assemble one deterministic read-only Learning Workspace projection."""
    if not isinstance(workspace, Mapping):
        raise StudyThreadError(
            "INVALID_WORKSPACE_PROJECTION", "workspace 必须是对象。", 422
        )
    workspace_id, revision = _workspace_identity(workspace)
    candidate_child = _child_projection(
        candidate_projection,
        name="Concept 候选",
        workspace_id=workspace_id,
        revision=revision,
    )
    overlay_child = _child_projection(
        overlay_projection,
        name="Concept 覆盖层",
        workspace_id=workspace_id,
        revision=revision,
    )
    title = _clean_text(workspace.get("title"))
    problem_statement = _clean_text(workspace.get("problemStatement"))
    focus = _focus_question(problem_statement, title)
    mounts = _mounts_payload(workspace.get("mounts"))
    workspace_payload = {
        "id": workspace_id,
        "revision": revision,
        "identity": {"id": workspace_id, "revision": revision},
        "title": title or None,
        "problemStatement": problem_statement,
        "objectiveVersionId": mounts["objectiveVersionId"],
        "sourceState": _source_state_payload(source_state),
        "mounts": mounts,
    }
    concepts = [
        dict(item) for item in _mapping_sequence(candidate_child.get("concepts"))
    ]
    relations = [
        dict(item) for item in _mapping_sequence(candidate_child.get("relations"))
    ]
    evidence_overlays = [
        dict(item) for item in _mapping_sequence(overlay_child.get("concepts"))
    ]
    sources = _collect_sources(concepts, relations)
    activities = _collect_activities(evidence_overlays)
    objective = (
        dict(overlay_child["objective"])
        if isinstance(overlay_child.get("objective"), Mapping)
        else None
    )
    record_summary_payload = _record_summary_payload(record_summary_projection)
    recovery = recovery_projection if isinstance(recovery_projection, Mapping) else {}
    checkpoint_summary = _optional_clean(recovery.get("checkpointSummary"))
    next_action = _optional_clean(recovery.get("nextAction"))
    overlay_limitations = _text_list(overlay_child.get("limitations"))
    limitations = _limitations(
        candidate_child, overlay_child, record_summary_payload
    )
    candidate_stamp = candidate_child.get("stamp")
    overlay_stamp = overlay_child.get("stamp")
    sub_projections = {
        "conceptCandidates": {
            "projectionVersion": candidate_child.get("projectionVersion"),
            "stamp": candidate_stamp,
        },
        "conceptOverlays": {
            "projectionVersion": overlay_child.get("projectionVersion"),
            "stamp": overlay_stamp,
        },
        "recordSummary": (
            None
            if record_summary_payload is None
            else {
                "version": record_summary_payload.get("version"),
                "state": record_summary_payload.get("state"),
                "counts": record_summary_payload.get("counts"),
            }
        ),
        "workspace": {"id": workspace_id, "revision": revision},
    }
    payload: dict[str, Any] = {
        "projectionVersion": PROJECTION_VERSION,
        "workspace": workspace_payload,
        "focusQuestion": focus,
        "revision": revision,
        "readOnly": True,
        "writesFormalFacts": False,
        "limitations": limitations,
        "concepts": concepts,
        "relations": relations,
        "sources": sources,
        "objective": objective,
        "activities": activities,
        "evidenceOverlays": evidence_overlays,
        "overlayLimitations": overlay_limitations,
        "recordSummary": record_summary_payload,
        "checkpointSummary": checkpoint_summary,
        "nextAction": next_action,
        "subProjections": sub_projections,
    }
    result = dict(payload)
    result["stamp"] = _stamp(payload)
    return result


def _bundle_revision(bundle: Mapping[str, Any]) -> int | None:
    workspace = bundle.get("workspace")
    identity = workspace.get("identity") if isinstance(workspace, Mapping) else None
    revision = identity.get("revision") if isinstance(identity, Mapping) else None
    if isinstance(revision, bool) or not isinstance(revision, int):
        return None
    return revision


def read_learning_workspace_projection(
    thread_id: str, *, db_path: Path | str
) -> dict[str, Any]:
    """Read one workspace's unified projection without writing any row.

    Every section comes from its own read, so one concurrent checkpoint between
    them could return a projection whose workspace says revision N while its
    record summary already describes N+1. The last read is therefore the thread
    row itself, and it must still be the revision the bundle was read at: a
    moved revision is ``WORKSPACE_PROJECTION_CONFLICT`` (409) instead of a
    projection that mixes two revisions of one workspace.
    """
    identifier = require_id(thread_id, what="学习空间标识")
    bundle = thread_service.get_thread_bundle(identifier, db_path=db_path)
    bundle_revision = _bundle_revision(bundle)
    candidate_projection = workspace_service.read_workspace_concept_candidates(
        identifier, db_path=db_path
    )
    overlay_projection = workspace_service.read_workspace_concept_overlays(
        identifier, db_path=db_path
    )
    revoked_refs = record_summary.load_revoked_refs(db_path=db_path)
    with readable_thread_connection(db_path) as conn:
        row = require_thread(conn, identifier)
        if bundle_revision is None or int(row["revision"]) != bundle_revision:
            raise StudyThreadError(
                "WORKSPACE_PROJECTION_CONFLICT",
                "工作区在读取过程中发生了变更，请重新读取后再试。",
                409,
            )
        recovery = continuity_service.recovery_projection(thread_dict(row), row)
        summary = record_summary.build_thread_record_summary(
            conn, row, revoked_refs=revoked_refs
        )
    return build_learning_workspace_projection(
        workspace=bundle["workspace"],
        source_state=bundle["sourceState"],
        candidate_projection=candidate_projection,
        overlay_projection=overlay_projection,
        recovery_projection=recovery,
        record_summary_projection=summary,
    )
