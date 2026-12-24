"""One read-only bootstrap for opening a study thread (#1226).

The bundle already consults the explainer cache to identify the practice
target. A checked miss can also answer the opening pane. On a hit only the
pane requests the full explanation.

The workbench requests auxiliary facts after paint. Model readiness stays
with the application shell. This read never generates an explanation.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from app.services import study_thread_service as thread_service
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


def read_study_thread_bootstrap(
    thread_id: str,
    *,
    db_path: Path | str,
    checkpoint_limit: int = DEFAULT_CHECKPOINT_LIMIT,
    now: str | None = None,
) -> dict[str, Any]:
    """Read the first-screen facts of one thread in one read-only composition.

    The thread's revision is checked after every read rather than between two of
    them. The payload is a snapshot, so a write that lands between the bundle and
    this check would otherwise be published as if it were current.
    """
    identifier = require_id(thread_id, what="学习线程标识")
    bundle = thread_service.get_thread_bundle(
        identifier,
        db_path=db_path,
        checkpoint_limit=checkpoint_limit,
        now=now,
        check_explainer_model=True,
    )
    miss = bundle.pop("explainerMiss", None)
    revision = int(bundle["thread"]["revision"])
    _assert_revision(identifier, revision, db_path=db_path)
    result = {
        "threadId": identifier,
        "threadRevision": revision,
        "bundle": bundle,
    }
    if miss is not None:
        result["explainerMiss"] = miss
    return result
