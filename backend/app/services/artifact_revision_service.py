"""Same-artifact revision edits, append-only restore and read-only history.

All persistence goes through the existing owners: ``artifact_service`` owns the
artifact envelope and compare-and-set refresh, ``artifact_repository`` owns the
saved revision rows, and ``activity_service`` owns observation reads. This
module only validates a requested edit, derives an appended restore revision and
projects the history a read-only view can show.
"""
from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from app.services import activity_service, artifact_service
from app.services.artifact_revision_validation import validate_revision_document
from app.storage.artifact_repository import list_saved_revisions
from app.storage.database import readonly_connection

ArtifactError = artifact_service.ArtifactError
HISTORY_ACTIVITY_PREFIX = "activity-openui-"


def _require_revision(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ArtifactError(
            "INVALID_OBSERVATION", f"{field} 必须是从 1 开始的整数。", 422
        )
    return value


def edit_artifact_revision(
    *,
    artifact_id: str,
    expected_revision: int,
    document: Any,
    title: str | None = None,
    raw: str | None = None,
    db_path: Path | str,
) -> dict[str, Any]:
    expected = _require_revision(expected_revision, "expectedRevision")
    current = artifact_service.get_artifact(artifact_id, db_path=db_path)
    try:
        validate_revision_document(str(current["kind"]), document)
    except ValueError as exc:
        raise ArtifactError(
            "INVALID_OBSERVATION", f"新修订结构不合法：{exc}", 422
        ) from exc
    if title is not None and (not isinstance(title, str) or not title.strip()):
        raise ArtifactError("INVALID_OBSERVATION", "title 不能为空。", 422)
    if raw is not None and not isinstance(raw, str):
        raise ArtifactError("INVALID_OBSERVATION", "raw 必须是字符串。", 422)
    if raw is None:
        raw = (
            str(document.get("summaryMarkdown") or "")
            if str(current["kind"]) == "interactive_html"
            and isinstance(document, Mapping)
            else json.dumps(document, ensure_ascii=False)
        )
    updated = artifact_service.update_artifact(
        artifact_id=artifact_id,
        title=title,
        document=document,
        raw=raw,
        sources=None,
        expected_revision=expected,
        db_path=db_path,
    )
    return artifact_service.project_artifact_view(updated)


def restore_artifact_revision(
    *,
    artifact_id: str,
    source_revision: int,
    expected_revision: int,
    db_path: Path | str,
) -> dict[str, Any]:
    source_number = _require_revision(source_revision, "sourceRevision")
    expected = _require_revision(expected_revision, "expectedRevision")
    source = artifact_service.get_artifact(
        artifact_id, revision=source_number, db_path=db_path
    )
    try:
        validate_revision_document(str(source["kind"]), source["document"])
    except ValueError as exc:
        raise ArtifactError(
            "INVALID_OBSERVATION", f"恢复的修订结构不合法：{exc}", 422
        ) from exc
    updated = artifact_service.update_artifact(
        artifact_id=artifact_id,
        title=str(source["title"]),
        document=source["document"],
        raw=str(source["raw"]),
        sources=list(source["sources"]),
        expected_revision=expected,
        db_path=db_path,
    )
    return artifact_service.project_artifact_view(updated)


def list_artifact_revisions(
    *, artifact_id: str, db_path: Path | str
) -> dict[str, Any]:
    identifier = artifact_service.readable_identifier(artifact_id)
    if identifier is None:
        raise ArtifactError("RESOURCE_NOT_FOUND", "交互内容不存在。", 404)
    with readonly_connection(Path(db_path)) as conn:
        rows = list_saved_revisions(conn, identifier)
    if not rows:
        raise ArtifactError("RESOURCE_NOT_FOUND", "交互内容不存在。", 404)
    revisions = [
        {
            "revision": int(row["revision"]),
            "title": row["title"],
            "kind": "interactive_html"
            if row["renderer_kind"] == "interactive_html"
            else row["kind"],
            "rendererKind": row["renderer_kind"],
            "schemaVersion": int(row["schema_version"]),
            "catalogVersion": int(row["catalog_version"]),
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
        }
        for row in sorted(rows, key=lambda row: int(row["revision"]))
    ]
    return {
        "artifactId": identifier,
        "currentRevision": max(item["revision"] for item in revisions),
        "revisions": revisions,
    }


def list_artifact_submissions(
    *, artifact_id: str, revision: int, db_path: Path | str
) -> dict[str, Any]:
    number = _require_revision(revision, "revision")
    artifact_service.get_artifact(artifact_id, revision=number, db_path=db_path)
    activity_id = f"{HISTORY_ACTIVITY_PREFIX}{artifact_id}-r{number}"
    try:
        page = activity_service.list_observations(activity_id, db_path=db_path)
    except activity_service.ActivityError as exc:
        if exc.code != "RESOURCE_NOT_FOUND":
            raise
        observations: list[Mapping[str, Any]] = []
    else:
        observations = [
            item
            for item in page["observations"]
            if isinstance(item, Mapping)
            and item.get("method") == artifact_service.OPENUI_SUBMISSION_METHOD
            and item.get("observedRevision") == str(number)
        ]
    submissions: list[dict[str, Any]] = []
    for item in observations:
        raw_details = item.get("details")
        details = raw_details if isinstance(raw_details, Mapping) else {}
        submissions.append(
            {
                "observationId": item.get("id"),
                "componentId": details.get("componentId"),
                "answer": details.get("answer"),
                "body": item.get("body"),
                "occurredAt": item.get("occurredAt"),
                "observedRevision": item.get("observedRevision"),
                "hintState": item.get("hintState"),
            }
        )
    submissions.reverse()
    return {
        "artifactId": artifact_id,
        "revision": number,
        "submissions": submissions,
    }
