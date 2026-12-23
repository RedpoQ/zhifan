"""Today-desk projection of manual check schedules (#119).

Why this module exists: the today desk read only ReviewSession's open sessions
and Release's FSRS cards, so a manual "check again tomorrow" wrote a
``review_schedules`` row that no surface ever consumed. Once the source session
closed, both lists on the desk were empty even though the check was overdue.
This is the read-only projection that turns those rows into desk items.

Boundaries:

* the schedule's state, transitions and due date stay owned by
  ``review_session_service``; this module reads them through that module's
  public ``list_schedules`` and adds nothing but the desk's due/not-yet/unknown
  classification and the destination that resumes the work;
* the classification compares **instants** in UTC (``due_at <= now``), the same
  rule Release's queue applies (``fsrs_repository.list_due_cards``). A local
  date is a formatting decision made from the same instant where it is shown;
  no per-user timezone is invented here, and no day boundary is re-defined.
  ``now`` is a parameter so a test never waits for midnight;
* a schedule with no usable date is reported as ``unknown``. It is never counted
  as zero due items, and a failed read never renders as "nothing due";
* nothing is copied into FSRS, no second persistent queue is created, and no
  schedule row is written, reopened or rewritten. Returns a fresh read only
  (ARCHITECTURE_CONTRACT §6);
* the response carries an ``identity`` descriptor (``projection_identity``) next
  to the items; it covers the schedule rows read **and** the source sessions read
  for them, because ``sessionState`` / ``title`` / ``threadId`` come from those
  sessions. ``PROJECTION_VERSION`` is bumped when the classification or the
  shape changes meaning, so two reads of two versions never compare equal even
  when their rows happen to match.
"""
from __future__ import annotations

from collections.abc import Mapping
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.services import projection_identity, review_session_service
from app.services.review_session_service import ReviewSessionError
from app.storage.database import get_readonly_connection
from app.storage.study_thread_repository import thread_id_for_review_session

PROJECTION_VERSION = "review_schedule_projection_v1"

#: The only schedule state the desk may show. ``deferred`` / ``ignored`` /
#: ``reviewed`` are explicit decisions recorded in the schedule itself; the desk
#: does not overrule them (issue #119 forbids a second authority over state).
DESK_STATES = ("scheduled",)

DUE = "due"
FUTURE = "future"
UNKNOWN = "unknown"

READY = "ready"
MISSING = "missing"

DEFAULT_LIMIT = 20
READ_WINDOW = 200

_STATUS_ORDER = {DUE: 0, FUTURE: 1, UNKNOWN: 2}
BUCKETS = (DUE, FUTURE, UNKNOWN)


def _identity_token(row: dict[str, Any]) -> dict[str, Any]:
    """The stored facts a reading of this schedule can be traced to.

    No title, no session title, no display field: the desk renders text, the
    stamp identifies rows and their revisions.
    """
    return {
        "scheduleId": row["id"],
        "revision": row["revision"],
        "dueAt": row["dueAt"],
        "state": row["state"],
        "sessionId": row["sessionId"],
        "scopeKind": row["scopeKind"],
    }


def _source_tokens(
    source_cache: Mapping[str, tuple[dict[str, Any] | None, str, str | None]],
) -> list[dict[str, Any]]:
    """The identity of every session the desk read on behalf of those rows.

    ``sessionState`` and ``title`` come from the session, and ``threadId`` from
    the binding of that session, so the session's revision is an input of this
    read. A rename changes a rendered title and leaves the revision alone, which
    is why the token carries the revision and not the title.
    """
    return [
        {
            "kind": "source",
            "sessionId": session_id,
            "revision": None if session is None else session["revision"],
            "threadId": thread_id,
        }
        for session_id, (session, _status, thread_id) in source_cache.items()
    ]


def _bucket_counts(items: list[dict[str, Any]]) -> dict[str, int]:
    """Buckets over the page that is actually returned, not over everything read.

    ``total`` carries the count before ``limit`` truncation, inside the
    ``READ_WINDOW`` rows this projection reads, so a caller that needs today's
    whole due set reads ``total`` instead of adding these up.
    """
    counts = dict.fromkeys(BUCKETS, 0)
    for item in items:
        counts[item["dueStatus"]] += 1
    return counts


def _instant(value: str | None) -> datetime | None:
    """Parse one stored ``due_at``; ``None`` when there is no usable instant.

    ``review_schedules.due_at`` is caller-supplied ISO text, so it can carry any
    offset. Comparing the text would order ``09:00+08:00`` before ``02:00Z``
    even though it happens later, which is why every comparison here is made on
    the parsed instant.
    """
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _due_status(due_at: datetime | None, current: datetime) -> str:
    if due_at is None:
        return UNKNOWN
    # The boundary counts as due: a check scheduled exactly for this instant is
    # not "still in the future", the same ``due_at <= now`` rule Release uses.
    return DUE if due_at <= current else FUTURE


def _source(conn, session_id: str | None) -> tuple[dict[str, Any] | None, str]:
    """The session a row came from, and whether that source is still usable."""
    if session_id is None:
        return None, MISSING
    try:
        session = review_session_service.get_session_in_tx(
            conn, session_id, include_records=False
        )
    except ReviewSessionError:
        return None, MISSING
    return session, READY


def _descending_instant(value: str | None) -> tuple[int, int, int, int, int, int]:
    parsed = _instant(value)
    if parsed is None:
        return (1, 0, 0, 0, 0, 0)
    utc = parsed.astimezone(UTC)
    return (0, -utc.toordinal(), -utc.hour, -utc.minute, -utc.second, -utc.microsecond)


def _fold_priority(
    item: dict[str, Any], due_at: datetime | None, row: dict[str, Any]
) -> tuple[Any, ...]:
    due_key = (
        (0, due_at.astimezone(UTC))
        if due_at is not None
        else (1, datetime.min.replace(tzinfo=UTC))
    )
    return (
        0 if item["sourceStatus"] == READY else 1,
        _STATUS_ORDER[item["dueStatus"]],
        due_key,
        -int(row["revision"]),
        _descending_instant(row.get("createdAt")),
        item["scheduleId"],
    )


def read_today_checks(
    *,
    db_path: Path | str,
    now: datetime | None = None,
    limit: int = DEFAULT_LIMIT,
) -> dict[str, Any]:
    """Manual check schedules the today desk must show, newest facts first.

    Ordering: due before later, then unknown dates, and within a group by the
    parsed instant. Multiple ``scheduled`` rows sharing a non-null ``session_id``
    are folded into one representative row (preferring ``ready`` source, then
    earliest ``due_status`` / ``due_at``, then latest ``revision`` / ``createdAt``)
    before applying ``limit``. Rows with ``session_id=None`` are preserved.
    A future check is reported, not hidden: the desk has to say "this is
    scheduled for Friday" without pretending it is due today.
    """
    current = (datetime.now(UTC) if now is None else now).astimezone(UTC)
    clamped_limit = max(1, min(int(limit), READ_WINDOW))
    rows = review_session_service.list_schedules(
        db_path=db_path, states=DESK_STATES, limit=READ_WINDOW
    )

    items: list[dict[str, Any]] = []
    source_cache: dict[str, tuple[dict[str, Any] | None, str, str | None]] = {}
    chosen_by_session: dict[str, tuple[tuple[Any, ...], int]] = {}
    with closing(get_readonly_connection(db_path)) as conn:
        conn.execute("BEGIN;")
        for row in rows:
            session_id = row["sessionId"]
            session_key = str(session_id).strip() if session_id is not None else ""
            if session_id is None:
                session, source_status, thread_id = None, MISSING, None
            else:
                cache_key = str(session_id)
                cached = source_cache.get(cache_key)
                if cached is None:
                    session, source_status = _source(conn, session_id)
                    thread_id = (
                        None
                        if source_status != READY
                        else thread_id_for_review_session(conn, cache_key)
                    )
                    cached = (session, source_status, thread_id)
                    source_cache[cache_key] = cached
                session, source_status, thread_id = cached
            due_at = _instant(row["dueAt"])
            status = _due_status(due_at, current)
            item = {
                "scheduleId": row["id"],
                "sessionId": session_id,
                "dueAt": row["dueAt"],
                "dueStatus": status,
                "state": row["state"],
                "revision": row["revision"],
                "scopeKind": row["scopeKind"],
                "scope": row["scope"],
                "title": None if session is None else session["title"],
                "sessionState": None if session is None else session["state"],
                "sourceStatus": source_status,
                "threadId": thread_id,
                "mastery": None,
                "capabilityConclusion": None,
            }
            if not session_key:
                items.append(item)
                continue
            priority = _fold_priority(item, due_at, row)
            existing = chosen_by_session.get(session_key)
            if existing is None:
                chosen_by_session[session_key] = (priority, len(items))
                items.append(item)
            elif priority < existing[0]:
                items[existing[1]] = item
                chosen_by_session[session_key] = (priority, existing[1])

    items.sort(
        key=lambda item: (
            _STATUS_ORDER[item["dueStatus"]],
            _instant(item["dueAt"]) or current,
            item["scheduleId"],
        )
    )
    shown = items[:clamped_limit]
    identity = projection_identity.descriptor(
        kind="review_schedule",
        version=PROJECTION_VERSION,
        identity=[_identity_token(row) for row in rows] + _source_tokens(source_cache),
        as_of=current.isoformat(),
        scope={
            "limit": clamped_limit,
            "window": READ_WINDOW,
            "states": list(DESK_STATES),
        },
    )
    return {
        **identity,
        "counts": _bucket_counts(shown),
        "total": len(items),
        "items": shown,
    }
