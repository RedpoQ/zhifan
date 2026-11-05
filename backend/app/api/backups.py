"""Thin API for consistent backups: create, list, inspect, restore.

Contract: `docs/ARCHITECTURE_CONTRACT.md` §6. This layer only validates input,
calls ``app/services/backup_service`` and maps error codes. It never imports
``app.storage`` (gate G10), never holds a transaction and never writes SQL; the
database path comes from ``service.default_db_path()``.

Restore is a POST and requires ``{"confirm": true}``: it replaces the live
database and the file resources, so a mis-click or a retried request must not be
able to do it silently. Reading (list/inspect) is side-effect free.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.services import backup_service as service

router = APIRouter(tags=["backups"])


class RestoreRequest(BaseModel):
    confirm: bool = False


def _call(fn, *args, **kwargs) -> Any:
    try:
        return fn(*args, db_path=service.default_db_path(), **kwargs)
    except service.BackupError as exc:
        detail: dict[str, Any] = {"code": exc.code, "message": str(exc)}
        if exc.details:
            detail["details"] = exc.details
        raise HTTPException(status_code=exc.status, detail=detail) from exc


@router.post("/backups")
def create_backup():
    return _call(service.create_backup)


@router.get("/backups")
def list_backups():
    return _call(service.list_backups)


@router.get("/backups/{snapshot_id}")
def inspect_backup(snapshot_id: str):
    return _call(service.inspect_backup, snapshot_id)


@router.post("/backups/{snapshot_id}/restore")
def restore_backup(snapshot_id: str, body: RestoreRequest):
    return _call(service.restore_backup, snapshot_id, confirm=body.confirm)
