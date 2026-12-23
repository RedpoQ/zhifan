"""One read-only bootstrap for opening a study thread (#1226).

This is the read the first screen waits for, and it is deliberately the smallest
one that can paint: the thread bundle, and nothing else. The bundle is what the
header, the problem statement and the workbench's default view are built from.

Everything else the workbench wants - the explainer cache, the released chapter,
the transcript, the practice pack, the source reading, the sealed Objective, the
thread list and the coach preview - is answered by
``study_thread_entry_reads.read_study_thread_entry_extras``, after the first
screen is readable. Two of those reads used to be here and made opening slower
than not composing at all: the explainer and the release were *parallel* reads on
the baseline, and folding them into this one put them in series in front of the
first paint.

This module composes the reads that already have owners. It writes nothing,
calls no model, and decides no learning rule of its own. Read order never
matters: the payload is a snapshot, and the thread's revision is checked again
before returning.

Two reads are deliberately not here because they belong to other slices: the
Agent capability / desktop config status pair (#1227) and explainer generation
(#1228).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from app.services import (
    interactive_explainer_service as explainer_service,
    model_access,
    study_thread_service as thread_service,
)
from app.services.study_thread_common import (
    DEFAULT_CHECKPOINT_LIMIT,
    StudyThreadError,
    readable_thread_connection,
    require_id,
    require_thread,
)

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


def read_study_thread_bootstrap(
    thread_id: str,
    *,
    db_path: Path | str,
    checkpoint_limit: int = DEFAULT_CHECKPOINT_LIMIT,
    now: str | None = None,
) -> dict[str, Any]:
    """Read the first-screen facts of one thread in one read-only composition.

    The thread's revision is checked after every read rather than between two of
    them. The payload is a snapshot, so a write that lands while the explainer is
    being read would otherwise be published as if it were current.
    """
    identifier = require_id(thread_id, what="学习线程标识")
    bundle = thread_service.get_thread_bundle(
        identifier,
        db_path=db_path,
        checkpoint_limit=checkpoint_limit,
        now=now,
    )
    revision = int(bundle["thread"]["revision"])
    explainer = _read_explainer(identifier, db_path=db_path)
    _assert_revision(identifier, revision, db_path=db_path)
    return {
        "threadId": identifier,
        "threadRevision": revision,
        "bundle": bundle,
        "explainer": explainer,
    }
