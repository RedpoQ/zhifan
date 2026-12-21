"""Teaching Activity lifecycle for one Adaptive teaching run.

The activity row itself (kind/status validation, resource and goal links, close
transitions) belongs to ``app.services.activity_service``; this module only owns
the teaching-run policy on top of that owner:

* one deterministic Activity identity per run (``teaching_activity_id``), so a
  retry of the same run reuses the row instead of creating a duplicate;
* the Activity row and its legal resource/goal links commit in one transaction;
* a run that failed, was cancelled or was interrupted closes the Activity with
  the existing ``abandoned`` state; a run that generated its answer leaves it
  ``active`` while the learner's Observation is still outstanding;
* nothing here claims Objective mastery, writes Evidence, or adds a status.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.services import activity_service
from app.services.activity_service import ActivityError
from app.storage.database import connection

TEACHING_ACTIVITY_PREFIX = "activity-teaching-"


def teaching_activity_id(run_id: str) -> str:
    """The deterministic Activity identity of one agent run."""
    text = str(run_id or "").strip()
    if not text:
        raise ActivityError("INVALID_RUN_REF", "运行标识不能为空。")
    return f"{TEACHING_ACTIVITY_PREFIX}{text}"


def ensure_teaching_activity(
    *,
    run_id: str,
    db_path: Path | str,
    title: str | None = None,
    resources: Iterable[Mapping[str, Any]] = (),
    goal_ids: Iterable[str] = (),
    started_at: str | None = None,
    timezone: str | None = None,
) -> dict[str, Any]:
    """Create or reuse the teaching Activity of one run in one transaction.

    Replaying the same run returns the row that already exists. Refused refs
    leave nothing behind: the activity owner validates them, and the Activity
    row and its links commit together or not at all. The database must already
    exist; a missing file is refused instead of silently creating a database.
    """
    identifier = teaching_activity_id(run_id)
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    with connection(Path(db_path), create=False) as conn:
        try:
            conn.execute("BEGIN IMMEDIATE")
            existing = activity_service.get_activity_in_tx(conn, identifier)
            if existing is not None:
                activity = existing
            else:
                activity = activity_service.start_activity_in_connection(
                    conn,
                    activity_kind="teaching",
                    title=title,
                    status="active",
                    started_at=started_at,
                    timezone=timezone,
                    resources=resources,
                    goal_ids=goal_ids,
                    activity_id=identifier,
                    timestamp=timestamp,
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    return activity


def abandon_teaching_activity(
    *, run_id: str, db_path: Path | str, ended_at: str | None = None
) -> dict[str, Any] | None:
    """Close the run's teaching Activity as ``abandoned``.

    A run without a database, without an Activity, or whose Activity is already
    closed has nothing to change: the existing row is returned, or ``None`` when
    no Activity was ever recorded for the run.
    """
    identifier = teaching_activity_id(run_id)
    if not Path(db_path).exists():
        return None
    try:
        return activity_service.complete_activity(
            identifier, db_path=db_path, status="abandoned", ended_at=ended_at
        )
    except ActivityError as exc:
        if exc.code == "RESOURCE_NOT_FOUND":
            return None
        if exc.code != "REVISION_CONFLICT":
            raise
    return activity_service.get_activity(identifier, db_path=db_path)


@dataclass(frozen=True, slots=True)
class TeachingActivityLedger:
    """The teaching Activity lifecycle bound to one database."""

    db_path: Path | str

    def ensure(self, *, run_id: str, **kwargs: Any) -> dict[str, Any]:
        return ensure_teaching_activity(run_id=run_id, db_path=self.db_path, **kwargs)

    def abandon(
        self, *, run_id: str, ended_at: str | None = None
    ) -> dict[str, Any] | None:
        return abandon_teaching_activity(
            run_id=run_id, db_path=self.db_path, ended_at=ended_at
        )


__all__ = [
    "TEACHING_ACTIVITY_PREFIX",
    "TeachingActivityLedger",
    "abandon_teaching_activity",
    "ensure_teaching_activity",
    "teaching_activity_id",
]
