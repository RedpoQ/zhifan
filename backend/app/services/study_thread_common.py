"""Shared validation and connection boundaries for study threads."""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.services.note_service import NoteError
from app.services.review_session_service import ReviewSessionError
from app.storage.database import connection, get_readonly_connection
from app.storage.study_thread_repository import get_thread as _get_thread_row

APPLIED = "applied"
ALREADY_APPLIED = "already_applied"
REUSED = "reused"

MAX_ID_LENGTH = 200
MAX_QUOTE_LENGTH = 8000
MAX_SUMMARY_LENGTH = 2000
MAX_PROMPT_LENGTH = 8000
MAX_ANSWER_LENGTH = 20000
DEFAULT_CHECKPOINT_LIMIT = 20


class StudyThreadError(ValueError):
    """Domain error carrying a frozen contract code and an HTTP status."""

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


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def is_migration_gap(exc: sqlite3.Error) -> bool:
    """Schema older than this code, or a database never migrated at all.

    A missing table, a missing column (an additive step such as 0577 not yet run)
    or an unopened file is a migration gap. Anything else - a lock, a corrupt
    file - stays a real ``sqlite3`` error.
    """
    text = str(exc).lower()
    return (
        "no such table" in text
        or "no such column" in text
        or "unable to open database file" in text
    )


@contextmanager
def writable_thread_connection(db_path: Path | str):
    try:
        with connection(Path(db_path)) as conn:
            yield conn
    except StudyThreadError:
        raise
    except NoteError as exc:
        raise StudyThreadError(
            exc.code, str(exc), exc.status, details=exc.details
        ) from exc
    except ReviewSessionError as exc:
        raise StudyThreadError(exc.code, str(exc), exc.status) from exc
    except sqlite3.Error as exc:
        if is_migration_gap(exc):
            raise StudyThreadError(
                "MIGRATION_REQUIRED",
                "数据库尚未初始化或需要迁移，学习线程暂不可用。",
                503,
            ) from exc
        raise


@contextmanager
def readable_thread_connection(db_path: Path | str):
    conn = get_readonly_connection(Path(db_path))
    try:
        conn.execute("BEGIN;")
        yield conn
    except StudyThreadError:
        raise
    except sqlite3.Error as exc:
        if is_migration_gap(exc):
            raise StudyThreadError(
                "MIGRATION_REQUIRED",
                "数据库尚未初始化或需要迁移，学习线程暂不可用。",
                503,
            ) from exc
        raise
    finally:
        conn.close()


def require_text(
    value: object,
    *,
    code: str,
    message: str,
    max_length: int | None = None,
) -> str:
    if not isinstance(value, str):
        raise StudyThreadError(code, message)
    text = value.strip()
    if not text:
        raise StudyThreadError(code, message)
    if max_length is not None and len(text) > max_length:
        raise StudyThreadError(code, f"{message}（最多 {max_length} 字）。")
    return text


def optional_text(value: object, *, code: str, message: str, max_length: int) -> str | None:
    if value is None:
        return None
    return require_text(value, code=code, message=message, max_length=max_length)


def require_id(value: object, *, what: str = "标识") -> str:
    text = require_text(value, code="INVALID_STUDY_THREAD_INPUT", message=f"{what}不能为空。")
    if len(text) > MAX_ID_LENGTH:
        raise StudyThreadError("INVALID_STUDY_THREAD_INPUT", f"{what}过长。")
    return text


def require_revision(value: object, *, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise StudyThreadError("INVALID_STUDY_THREAD_INPUT", f"{field} 必须是正整数。")
    return value


def load_json(text: str | None, fallback: Any) -> Any:
    if text is None:
        return fallback
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return fallback


def thread_dict(row: sqlite3.Row) -> dict[str, Any]:
    """One thread row as the wire shape. Every caller gets the same keys."""
    return {
        "id": row["id"],
        "title": row["title"],
        "problemStatement": row["problem_statement"],
        "checkpointSummary": row["checkpoint_summary"],
        "nextAction": row["next_action"],
        "revision": int(row["revision"]),
        "sourceRef": load_json(row["source_json"], None),
        "noteId": row["note_id"],
        "conversationId": row["conversation_id"],
        "reviewSessionId": row["review_session_id"],
        # The Objective version the learner last sealed in this thread (#153), or
        # NULL for a thread that never sealed one. The definition itself stays in
        # `objective_versions`; this is only the pointer the workbench reopens.
        "objectiveVersionId": row["objective_version_id"],
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
    }


def require_thread(conn: sqlite3.Connection, thread_id: str) -> sqlite3.Row:
    row = _get_thread_row(conn, thread_id)
    if row is None:
        raise StudyThreadError("RESOURCE_NOT_FOUND", "学习线程不存在。", 404)
    return row


def revision_conflict(row: sqlite3.Row) -> StudyThreadError:
    return StudyThreadError(
        "REVISION_CONFLICT",
        "学习线程已在别处更新，请重新读取后再试。",
        409,
        details={
            "threadId": row["id"],
            "currentRevision": int(row["revision"]),
            "thread": thread_dict(row),
        },
    )
