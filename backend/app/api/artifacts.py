"""Thin API for teaching artifacts.

Contract: `docs/architecture/DESKTOP_V1_CONTRACTS.md` §6.2 —
`GET /api/artifacts/{artifactId}` returning the ``ArtifactView`` envelope, or
404 ``RESOURCE_NOT_FOUND`` when the id has no row.

This layer only validates the path parameter, calls
``app/services/artifact_service`` and maps the error code. It never imports
``app.storage`` (gate G10), never holds a transaction and never writes SQL; the
database path comes from ``service.default_db_path()``, and the read itself goes
through the service's read-only connection, so a GET cannot write (§6.2).

There is no POST/PUT here: this slice creates artifacts through the
``artifact.create`` tool handler (W2), not through HTTP, and there is no update
path at all.

Router registration is owned by W0 (``app/api/router.py``); until that lands the
router is not reachable through ``app.main:app``. Tests mount it directly.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.services import artifact_service as service

router = APIRouter(tags=["artifacts"])


def _call(fn, *args, **kwargs) -> Any:
    try:
        return fn(*args, db_path=service.default_db_path(), **kwargs)
    except service.ArtifactError as exc:
        # ``ArtifactError`` is the reused domain error class, so a new artifact
        # failure cannot invent a code the frozen set (§1.5) does not have.
        raise HTTPException(
            status_code=exc.status,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc


@router.get("/artifacts/{artifact_id}")
def get_artifact(artifact_id: str):
    return _call(service.get_artifact, artifact_id)
