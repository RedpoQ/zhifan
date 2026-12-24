"""The two reads the workbench makes when it opens a thread (#1226).

They live beside the study-thread routes rather than inside them because the
route module is at its size ceiling, and because these two answer the opening
alone: one payload for the first screen, one for the facts that follow it. The
split is the point - folding either back into a broader read is what made opening
slower than the reads it replaced.

Only transport lives here: the parameters are validated, the owner's service is
called, and its refusal is turned into a status. No learning rule and no read of
its own.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.services import (
    study_thread_bootstrap,
    study_thread_entry_reads,
    study_thread_service as service,
)
from app.services.study_thread_common import StudyThreadError

router = APIRouter(tags=["study-threads"])


def _call(fn, *args, **kwargs) -> Any:
    try:
        return fn(*args, db_path=service.default_db_path(), **kwargs)
    except StudyThreadError as exc:
        detail: dict[str, Any] = {"code": exc.code, "message": str(exc)}
        if exc.details:
            detail["details"] = exc.details
        raise HTTPException(status_code=exc.status, detail=detail) from exc


@router.get("/study-threads/{thread_id}/bootstrap")
def get_study_thread_bootstrap(
    thread_id: str,
    checkpoint_limit: int = Query(
        default=service.DEFAULT_CHECKPOINT_LIMIT, ge=1, le=service.MAX_CHECKPOINT_LIMIT
    ),
):
    return _call(
        study_thread_bootstrap.read_study_thread_bootstrap,
        thread_id,
        checkpoint_limit=checkpoint_limit,
    )


@router.get("/study-threads/{thread_id}/entry-extras")
def get_study_thread_entry_extras(
    thread_id: str,
    thread_limit: int = Query(
        default=study_thread_entry_reads.DEFAULT_SHELL_THREAD_LIMIT,
        ge=1,
        le=service.MAX_LIST_LIMIT,
    ),
):
    return _call(
        study_thread_entry_reads.read_study_thread_entry_extras,
        thread_id,
        thread_limit=thread_limit,
    )
