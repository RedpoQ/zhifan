"""Thin API for the single workspace snapshot.

Contract: `DESKTOP_V1_CONTRACTS.md` §2.1 — `GET` / `PUT
/api/workspaces/{workspaceId}/snapshot`.

This layer only validates the request, calls
``app/services/workspace_snapshot_service`` and maps error codes. It never
imports ``app.storage`` (gate G10), never holds a transaction and never writes
SQL; the database path comes from ``service.default_db_path()``.

Router registration is owned by W0 (``app/api/router.py``); until that lands the
router is not reachable through ``app.main:app``. Tests mount it directly.

`PUT` requires ``expectedRevision``. ``workspaceId`` is backend-owned: the client
sends W3's placeholder ``workspace_local`` when it has no id yet, and the first
save returns the generated id.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services import workspace_snapshot_service as service

router = APIRouter(tags=["workspaces"])


class SaveSnapshotRequest(BaseModel):
    expectedRevision: int = Field(ge=0)
    schemaVersion: int = Field(ge=1)
    payload: dict[str, Any]


def _call(fn, *args, **kwargs) -> Any:
    try:
        return fn(*args, db_path=service.default_db_path(), **kwargs)
    except service.WorkspaceError as exc:
        detail: dict[str, Any] = {"code": exc.code, "message": str(exc)}
        if exc.details:
            detail["details"] = exc.details
        raise HTTPException(status_code=exc.status, detail=detail) from exc


@router.get("/workspaces/{workspace_id}/snapshot")
def get_snapshot(workspace_id: str):
    return _call(service.get_snapshot, workspace_id)


@router.put("/workspaces/{workspace_id}/snapshot")
def save_snapshot(workspace_id: str, body: SaveSnapshotRequest):
    return _call(
        service.save_snapshot,
        workspace_id,
        expected_revision=body.expectedRevision,
        schema_version=body.schemaVersion,
        payload=body.payload,
    )
