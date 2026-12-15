"""Read-only on-demand queries over the learner's Answer Attempt history.

The automatic snapshot carries a bounded recent window; these queries let the
coach look past that window and inspect one Attempt in full. Every fact is
projected by ``recent_attempt_facts`` so the verdict wording, hint state,
submission kind, truncation and missing markers stay the owners' definitions.
This module opens read-only connections, writes nothing and never reads the
question's standard answer column.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import closing
from pathlib import Path

from app.services.agent import recent_attempt_facts
from app.services.agent.recent_attempt_facts import AttemptRef
from app.storage import (
    activity_repository,
    get_readonly_connection,
    repositories as storage_repositories,
    study_thread_repository,
)

ATTEMPT_HISTORY_SOURCE = "agent.attempt_history.search"
ATTEMPT_DETAIL_SOURCE = "agent.attempt_history.detail"
DEFAULT_HISTORY_LIMIT = 10
MAX_HISTORY_PAGE_SIZE = 20
MAX_HISTORY_KEYWORD_CHARS = 200
HISTORY_RECORDS = "records"
HISTORY_NO_RECORDS = "no_records"


def _optional_text(value: object) -> str | None:
    return value if isinstance(value, str) else None


def read_unit_revision(
    *, db_path: Path | str, document_id: str, learning_unit_id: str
) -> str | None:
    """The unit's current content revision when it belongs to the document."""

    with closing(get_readonly_connection(db_path)) as conn:
        row = storage_repositories.get_learning_unit(conn, learning_unit_id)
    if row is None or str(row["document_id"]) != document_id:
        return None
    revision = row["content_revision_id"]
    return None if revision is None else str(revision)


def read_thread_revision(*, db_path: Path | str, thread_id: str) -> int | None:
    with closing(get_readonly_connection(db_path)) as conn:
        row = study_thread_repository.get_thread(conn, thread_id)
    if row is None:
        return None
    return int(row["revision"])


def read_attempt_locator(
    *, db_path: Path | str, attempt_id: str
) -> dict[str, object] | None:
    with closing(get_readonly_connection(db_path)) as conn:
        row = activity_repository.get_answer_attempt_locator(conn, attempt_id)
        if row is None:
            return None
        link = activity_repository.attempt_thread_links(conn, [attempt_id]).get(
            attempt_id, {}
        )
        thread_id = None if link.get("ambiguous") else link.get("threadId")
        thread_revision = None
        if thread_id:
            thread = study_thread_repository.get_thread(conn, str(thread_id))
            if thread is not None:
                thread_revision = int(thread["revision"])
    return {
        "attemptId": row["attemptId"],
        "questionId": row["questionId"],
        "documentId": row["documentId"],
        "learningUnitId": row["learningUnitId"],
        "contentRevisionId": row["contentRevisionId"],
        "threadId": None if thread_id is None else str(thread_id),
        "threadRevision": thread_revision,
    }


def search_attempt_history(
    *,
    db_path: Path | str,
    as_of: str,
    since: str | None = None,
    until: str | None = None,
    keyword: str | None = None,
    thread_id: str | None = None,
    document_id: str | None = None,
    learning_unit_id: str | None = None,
    content_revision_id: str | None = None,
    limit: int = DEFAULT_HISTORY_LIMIT,
    offset: int = 0,
) -> dict[str, object]:
    with closing(get_readonly_connection(db_path)) as conn:
        rows, total = activity_repository.search_answer_attempt_refs(
            conn,
            since=since,
            until=_until_bound(until),
            keyword=keyword,
            thread_id=thread_id,
            document_id=document_id,
            learning_unit_id=learning_unit_id,
            content_revision_id=content_revision_id,
            limit=limit,
            offset=offset,
        )
        refs = [
            AttemptRef(
                attempt_id=str(row["attemptId"]),
                source=ATTEMPT_HISTORY_SOURCE,
                question_id=str(row["questionId"]),
                document_id=str(row["documentId"]),
                learning_unit_id=str(row["learningUnitId"]),
                content_revision_id=(
                    None
                    if row["contentRevisionId"] is None
                    else str(row["contentRevisionId"])
                ),
                result=str(row["result"]),
                occurred_at=str(row["occurredAt"]),
            )
            for row in rows
        ]
        items = recent_attempt_facts.collect_attempt_items(conn, refs=refs, as_of=as_of)
    has_more = offset + len(items) < total
    return {
        "source": ATTEMPT_HISTORY_SOURCE,
        "timestamp": as_of,
        "state": HISTORY_RECORDS if items else HISTORY_NO_RECORDS,
        "items": items,
        "count": len(items),
        "total": total,
        "limit": limit,
        "offset": offset,
        "hasMore": has_more,
        "nextOffset": offset + len(items) if has_more else None,
    }


def read_attempt_detail(
    *, db_path: Path | str, attempt_id: str, as_of: str
) -> dict[str, object] | None:
    with closing(get_readonly_connection(db_path)) as conn:
        row = activity_repository.get_answer_attempt_locator(conn, attempt_id)
        if row is None:
            return None
        ref = AttemptRef(
            attempt_id=str(row["attemptId"]),
            source=ATTEMPT_DETAIL_SOURCE,
            question_id=str(row["questionId"]),
            document_id=None if row["documentId"] is None else str(row["documentId"]),
            learning_unit_id=(
                None
                if row["learningUnitId"] is None
                else str(row["learningUnitId"])
            ),
            content_revision_id=(
                None
                if row["contentRevisionId"] is None
                else str(row["contentRevisionId"])
            ),
            result=str(row["result"]),
            occurred_at=(
                None if row["occurredAt"] is None else str(row["occurredAt"])
            ),
        )
        items = recent_attempt_facts.collect_attempt_items(
            conn, refs=[ref], as_of=as_of
        )
    return items[0] if items else None



def mapping_text(arguments: Mapping[str, object], key: str) -> str | None:
    return _optional_text(arguments.get(key))


def _until_bound(value: str | None) -> str | None:
    if value is not None and len(value) == 10 and value[4] == "-" and value[7] == "-":
        return value + "T23:59:59.999999+00:00"
    return value
