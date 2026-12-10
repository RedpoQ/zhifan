"""The single workspace snapshot: load, save with ``expectedRevision``, degrade.

Contract: `DESKTOP_V1_CONTRACTS.md` §2.1, client decoder
`frontend/src/lib/workspace/workspace-snapshot.ts` (W3).

What this module owns:

* the ``workspaceId``. The client may not invent one, so the reserved alias
  ``workspace_local`` (W3's ``WORKSPACE_DEFAULT_ID``) means "the current
  workspace": the first save generates a real id and returns it, later saves
  through the alias update the same row. Any *other* unknown id is
  ``RESOURCE_NOT_FOUND`` - a stale id must never silently create a second
  workspace.
* the ``revision``. It is the compare-and-set token: a save is applied only when
  the caller's ``expectedRevision`` equals the stored one, otherwise
  ``REVISION_CONFLICT`` (409) with the current revision in the error details so
  the client can offer "keep local / take server". A retried save is therefore a
  conflict, not a replay - the client re-reads and retries. (Notes need an
  idempotency key because they append revisions; a snapshot overwrite does not.)
* degradation. A stored row that cannot be decoded (damaged JSON, non-object, or
  a ``schema_version`` newer than this build) is returned as ``payload = null``
  with ``resetRequired = true`` and a reason, and the row is **left untouched**.
  Resetting the layout never touches domain data, and reads never write.

What it does not own: the layout itself (W3), and any domain text. The payload
holds layout, tabs, sizes, focus and each view's ``serializeState()``; note
bodies and documents live in their own tables.

The only fields this module rewrites inside the payload are ``workspaceId`` and
``revision``, because the backend owns both and the client echoes them in its
snapshot object. Everything else is stored as sent.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.storage import database as storage_database
from app.storage.database import connection, readonly_connection
from app.storage.workspace_repository import (
    cas_snapshot,
    get_any_snapshot,
    insert_snapshot,
)
from app.storage.workspace_repository import (
    get_snapshot as _get_snapshot_row,
)

#: Mirrors W3's ``WORKSPACE_SCHEMA_VERSION``. A stored row above this is not
#: decoded; bump both together.
SUPPORTED_SCHEMA_VERSION = 1

#: Mirrors W3's ``WORKSPACE_DEFAULT_ID``: the client's placeholder for "the
#: workspace I do not have an id for yet".
CURRENT_WORKSPACE_ALIAS = "workspace_local"

#: A layout payload is bounded so one row cannot grow without limit. This is a
#: parameter, not a product rule; it is far above any real split/tab tree.
MAX_PAYLOAD_BYTES = 1024 * 1024

#: Degrade reasons; the first three mirror W3's ``SnapshotRejectReason``.
MALFORMED_JSON = "malformed-json"
NOT_AN_OBJECT = "not-an-object"
UNSUPPORTED_SCHEMA = "unsupported-schema"


class WorkspaceError(ValueError):
    """Domain error carrying a contract code, an HTTP status and details."""

    def __init__(
        self,
        code: str,
        message: str,
        status: int = 422,
        *,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        self.code = code
        self.status = status
        self.details = dict(details or {})
        super().__init__(message)


def default_db_path() -> Path:
    """Resolve the active database path for callers that may not import storage.

    The API layer is forbidden from importing ``app.storage`` (gate G10), so it
    asks the application layer instead. The attribute is read at call time so
    tests can monkeypatch the storage module.
    """
    return storage_database.get_default_database_path()


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _envelope(
    *,
    workspace_id: str,
    revision: int,
    schema_version: int | None,
    payload: Mapping[str, Any] | None,
    updated_at: str | None,
    reset_required: bool = False,
    degraded_reason: str | None = None,
) -> dict[str, Any]:
    return {
        "workspaceId": workspace_id,
        "revision": revision,
        "schemaVersion": schema_version,
        "payload": None if payload is None else dict(payload),
        "resetRequired": reset_required,
        "degradedReason": degraded_reason,
        "updatedAt": updated_at,
    }


def _decode(row: Mapping[str, Any]) -> dict[str, Any]:
    """Turn a stored row into the wire envelope, degrading instead of raising."""
    base = {
        "workspace_id": row["workspace_id"],
        "revision": int(row["revision"]),
        "schema_version": int(row["schema_version"]),
        "updated_at": row["updated_at"],
    }
    if int(row["schema_version"]) > SUPPORTED_SCHEMA_VERSION:
        return _envelope(
            **base,
            payload=None,
            reset_required=True,
            degraded_reason=UNSUPPORTED_SCHEMA,
        )
    try:
        payload = json.loads(row["payload_json"])
    except (TypeError, ValueError):
        return _envelope(
            **base, payload=None, reset_required=True, degraded_reason=MALFORMED_JSON
        )
    if not isinstance(payload, dict):
        return _envelope(
            **base, payload=None, reset_required=True, degraded_reason=NOT_AN_OBJECT
        )
    return _envelope(**base, payload=payload)


def _bootstrap(workspace_id: str) -> dict[str, Any]:
    """No snapshot yet is not an error: the client renders an empty layout."""
    return _envelope(
        workspace_id=workspace_id,
        revision=0,
        schema_version=None,
        payload=None,
        updated_at=None,
    )


def get_snapshot(workspace_id: str, *, db_path: Path | str) -> dict[str, Any]:
    """Read the snapshot. Read-only: no repair, no backfill, no write."""
    identifier = _require_identifier(workspace_id)
    with readonly_connection(db_path) as conn:
        if identifier == CURRENT_WORKSPACE_ALIAS:
            row = get_any_snapshot(conn)
            return _bootstrap(identifier) if row is None else _decode(row)
        row = _get_snapshot_row(conn, identifier)
        if row is None:
            raise WorkspaceError("RESOURCE_NOT_FOUND", "工作区不存在。", 404)
        return _decode(row)


def save_snapshot(
    workspace_id: str,
    *,
    expected_revision: int,
    schema_version: int,
    payload: Mapping[str, Any],
    db_path: Path | str,
) -> dict[str, Any]:
    """Compare-and-set the snapshot; the first save generates the workspace id."""
    identifier = _require_identifier(workspace_id)
    expected = _require_revision(expected_revision)
    version = _require_schema_version(schema_version)
    body = _require_payload(payload)
    timestamp = _now()

    with connection(Path(db_path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        existing = get_any_snapshot(conn)

        if existing is None:
            if identifier != CURRENT_WORKSPACE_ALIAS:
                # An empty store plus a real id is a stale client: the workspace
                # was reset, or the id belongs to another install. Creating a row
                # under it would silently fork the single workspace, so this is
                # the same 404 the non-empty branch answers (#576).
                raise WorkspaceError("RESOURCE_NOT_FOUND", "工作区不存在。", 404)
            if expected != 0:
                # The caller believes a snapshot exists, but none does.
                raise WorkspaceError(
                    "REVISION_CONFLICT",
                    "工作区快照不存在，请重新读取后再保存。",
                    409,
                    details={"expectedRevision": expected, "currentRevision": 0},
                )
            new_id = _new_workspace_id()
            revision = 1
            document = _serialize_payload(body, workspace_id=new_id, revision=revision,
                                          schema_version=version)
            try:
                insert_snapshot(
                    conn,
                    workspace_id=new_id,
                    revision=revision,
                    schema_version=version,
                    payload_json=document,
                    updated_at=timestamp,
                )
            except sqlite3.IntegrityError as exc:
                # Lost the race for the single workspace row.
                current = get_any_snapshot(conn)
                raise _conflict(expected, current) from exc
            row = _get_snapshot_row(conn, new_id)
            result = _decode(row)
            conn.commit()
            return result

        target = existing["workspace_id"]
        if identifier != CURRENT_WORKSPACE_ALIAS and identifier != target:
            # A real but unknown id: never create a second workspace for it.
            raise WorkspaceError("RESOURCE_NOT_FOUND", "工作区不存在。", 404)

        revision = int(existing["revision"]) + 1
        document = _serialize_payload(
            body, workspace_id=target, revision=revision, schema_version=version
        )
        updated = cas_snapshot(
            conn,
            workspace_id=target,
            expected_revision=expected,
            schema_version=version,
            payload_json=document,
            updated_at=timestamp,
        )
        if updated != 1:
            current = get_any_snapshot(conn)
            raise _conflict(expected, current)
        row = _get_snapshot_row(conn, target)
        result = _decode(row)
        conn.commit()
        return result


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def _require_identifier(workspace_id: object) -> str:
    text = str(workspace_id or "").strip()
    if not text or len(text) > 200:
        raise WorkspaceError("INVALID_WORKSPACE_ID", "工作区标识不合法。", 422)
    return text


def _require_revision(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise WorkspaceError(
            "INVALID_EXPECTED_REVISION", "expectedRevision 必须是非负整数。", 422
        )
    return value


def _require_schema_version(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise WorkspaceError("INVALID_SNAPSHOT", "schemaVersion 必须是整数。", 422)
    if value < 1 or value > SUPPORTED_SCHEMA_VERSION:
        # Refuse a version this build cannot read back: storing it would only
        # make the next GET degrade the row for every older client.
        raise WorkspaceError(
            "UNSUPPORTED_SCHEMA_VERSION",
            "该快照版本不受支持。",
            422,
            details={"supported": SUPPORTED_SCHEMA_VERSION, "received": value},
        )
    return value


def _require_payload(value: object) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise WorkspaceError("INVALID_SNAPSHOT", "快照必须是 JSON 对象。", 422)
    return value


def _serialize_payload(
    payload: Mapping[str, Any],
    *,
    workspace_id: str,
    revision: int,
    schema_version: int,
) -> str:
    """Store the payload with the server-owned identity fields normalized."""
    document = dict(payload)
    document["workspaceId"] = workspace_id
    document["revision"] = revision
    document["schemaVersion"] = schema_version
    try:
        encoded = json.dumps(document, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError) as exc:
        raise WorkspaceError("INVALID_SNAPSHOT", "快照无法序列化为 JSON。", 422) from exc
    if len(encoded.encode("utf-8")) > MAX_PAYLOAD_BYTES:
        raise WorkspaceError(
            "INVALID_SNAPSHOT",
            "快照超出大小上限。",
            422,
            details={"maxBytes": MAX_PAYLOAD_BYTES},
        )
    return encoded


def _conflict(expected: int, current: Mapping[str, Any] | None) -> WorkspaceError:
    current_revision = 0 if current is None else int(current["revision"])
    return WorkspaceError(
        "REVISION_CONFLICT",
        "工作区已在别处更新，请保留本地布局并重新读取。",
        409,
        details={"expectedRevision": expected, "currentRevision": current_revision},
    )


def _new_workspace_id() -> str:
    return f"workspace_{uuid.uuid4().hex}"
