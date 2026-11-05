"""Notes: stable identity, integer revisions, Markdown body, soft delete.

Boundary (plan §5.4, DESKTOP_V1_CONTRACTS §1.3):

* a note has one stable domain id. Renaming, moving (later: folders) and linking
  never change it, and nothing here derives identity from a path or a title;
* a save is **append-only**: it writes a new ``note_revisions`` row and moves the
  pointer. The previous revision is never rewritten, so a conflict cannot be
  "resolved" by silently overwriting text;
* every write must carry ``expectedRevision``. If the server's current revision
  differs, the write is refused with ``REVISION_CONFLICT`` (HTTP 409) and the
  caller keeps its draft;
* every write carries an ``idempotencyKey``. Same key + same request fingerprint
  returns the revision that key already produced (``already_applied``); same key
  + different fingerprint is ``IDEMPOTENCY_CONFLICT`` - never a second revision
  and never a silent overwrite;
* deletion is soft. The revision trail stays intact; editing a deleted note is
  refused instead of resurrecting it behind the user's back;
* reads use a read-only connection and never migrate, backfill or write.

What this module deliberately does **not** own: SQL (``app/storage/note_repository.py``),
folders/tags/links/search (C wave), and the shared action log that will supply
``WriteResult.actionId`` (W1-03). Until that lands the write result carries
``status`` / ``resourceIds`` / ``revisions`` and the note snapshot.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterator, Mapping

from app.storage import database as storage_database
from app.storage.database import connection, readonly_connection
from app.storage.note_repository import (
    advance_current_revision,
    count_note_views,
    find_revision_by_idempotency_key,
    get_note_view,
    insert_note,
    insert_note_revision,
    list_note_views,
    soft_delete_note as _soft_delete_note_row,
)

APPLIED = "applied"
ALREADY_APPLIED = "already_applied"

MAX_ID_LENGTH = 200
MAX_TITLE_LENGTH = 200
#: 2 MiB of Markdown. The bound exists so one note cannot make snapshots and
#: future FTS updates unbounded; it is a parameter, not a product rule.
MAX_BODY_LENGTH = 2 * 1024 * 1024
DEFAULT_LIST_LIMIT = 50
MAX_LIST_LIMIT = 200


class NoteError(ValueError):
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


def default_db_path() -> Path:
    """Resolve the active database path for callers that may not import storage.

    The API layer is forbidden from importing ``app.storage`` (gate G10), so it
    asks the application layer instead. The attribute is read at call time so
    tests can monkeypatch the storage module.
    """
    return storage_database.get_default_database_path()


def _now() -> str:
    # Microsecond resolution: notes are saved far more often than activities are
    # started, and "recently edited first" must not degrade into a tie broken by
    # a random id.
    return datetime.now(UTC).isoformat()


def _fingerprint(payload: Mapping[str, Any]) -> str:
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _require_id(value: object) -> str:
    text = str(value or "").strip()
    if not text or len(text) > MAX_ID_LENGTH:
        raise NoteError("INVALID_NOTE_INPUT", "笔记标识不合法。")
    return text


def _require_title(value: object) -> str:
    if not isinstance(value, str):
        raise NoteError("INVALID_NOTE_INPUT", "标题必须是文本。")
    text = value.strip()
    if not text:
        raise NoteError("INVALID_NOTE_INPUT", "标题不能为空。")
    if len(text) > MAX_TITLE_LENGTH:
        raise NoteError("INVALID_NOTE_INPUT", f"标题不能超过 {MAX_TITLE_LENGTH} 个字符。")
    return text


def _require_body(value: object) -> str:
    if not isinstance(value, str):
        raise NoteError("INVALID_NOTE_INPUT", "正文必须是文本。")
    if len(value) > MAX_BODY_LENGTH:
        raise NoteError("INVALID_NOTE_INPUT", "正文超出单篇笔记上限。")
    return value


def _require_revision(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise NoteError("INVALID_NOTE_INPUT", "expectedRevision 必须是正整数。")
    return value


def _require_key(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise NoteError("INVALID_NOTE_INPUT", "idempotencyKey 不能为空。")
    if len(value) > MAX_ID_LENGTH:
        raise NoteError("INVALID_NOTE_INPUT", "idempotencyKey 过长。")
    return value.strip()


def _optional_key(value: object) -> str | None:
    if value is None:
        return None
    return _require_key(value)


def _is_migration_gap(exc: sqlite3.Error) -> bool:
    """A missing table or file means the database was never migrated.

    Only that one case is translated: reads and writes report
    ``MIGRATION_REQUIRED`` instead of pretending the vault is empty (plan §10: an
    empty list must not hide a failed request). Anything else stays a real
    ``sqlite3`` error - the contract has no frozen code for "storage broke",
    and inventing one locally would fork the error vocabulary.
    """
    text = str(exc).lower()
    return "no such table" in text or "unable to open database file" in text


@contextmanager
def _writable(db_path: Path | str) -> Iterator[sqlite3.Connection]:
    try:
        with connection(Path(db_path)) as conn:
            yield conn
    except NoteError:
        raise
    except sqlite3.Error as exc:
        if _is_migration_gap(exc):
            raise NoteError(
                "MIGRATION_REQUIRED",
                "数据库尚未初始化或需要迁移，笔记暂不可用。",
                503,
            ) from exc
        raise


@contextmanager
def _readable(db_path: Path | str) -> Iterator[sqlite3.Connection]:
    try:
        with readonly_connection(Path(db_path)) as conn:
            yield conn
    except NoteError:
        raise
    except sqlite3.Error as exc:
        if _is_migration_gap(exc):
            raise NoteError(
                "MIGRATION_REQUIRED",
                "数据库尚未初始化或需要迁移，笔记暂不可用。",
                503,
            ) from exc
        raise


def _note_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "title": row["title"],
        "bodyMarkdown": row["body_markdown"],
        "revision": int(row["current_revision"]),
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
        "deletedAt": row["deleted_at"],
    }


def _write_result(status: str, note: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "status": status,
        "resourceIds": [note["id"]],
        "revisions": {note["id"]: note["revision"]},
        "note": dict(note),
    }


def _conflict(note_id: str, current_revision: int) -> NoteError:
    return NoteError(
        "REVISION_CONFLICT",
        "笔记已在别处更新，请保留本地草稿并重新读取。",
        409,
        details={"noteId": note_id, "currentRevision": current_revision},
    )


def _replay(
    conn: sqlite3.Connection, key: str | None, fingerprint: str
) -> dict[str, Any] | None:
    """Return the result a previous write with this key already produced.

    Same key + same fingerprint → the recorded revision is the answer.
    Same key + different fingerprint → refuse: the caller must not be allowed to
    reuse one key for a different payload, and must not get a fresh revision.
    """
    if key is None:
        return None
    row = find_revision_by_idempotency_key(conn, key)
    if row is None:
        return None
    if row["request_fingerprint"] != fingerprint:
        raise NoteError(
            "IDEMPOTENCY_CONFLICT",
            "同一幂等键已被用于不同内容，请改用新的请求标识。",
            409,
            details={"noteId": row["note_id"], "revision": int(row["revision"])},
        )
    noted = get_note_view(conn, row["note_id"])
    if noted is None:  # pragma: no cover - FK guarantees the note row exists
        raise NoteError("RESOURCE_NOT_FOUND", "笔记不存在。", 404)
    return _write_result(ALREADY_APPLIED, _note_dict(noted))


# ---------------------------------------------------------------------------
# Writes
# ---------------------------------------------------------------------------


def create_note(
    *,
    db_path: Path | str,
    title: str,
    body_markdown: str = "",
    idempotency_key: str | None = None,
    note_id: str | None = None,
) -> dict[str, Any]:
    """Create a note at revision 1. The body starts as a real, saved revision."""
    clean_title = _require_title(title)
    body = _require_body(body_markdown)
    key = _optional_key(idempotency_key)
    requested_id = _require_id(note_id) if note_id is not None else None
    # The fingerprint covers what the caller actually asked for. The generated id
    # is deliberately excluded: a retried "create this note" without an explicit
    # id must replay instead of creating a second note.
    fingerprint = _fingerprint(
        {
            "op": "create_note",
            "noteId": requested_id,
            "title": clean_title,
            "bodyMarkdown": body,
        }
    )
    identifier = requested_id or f"note-{uuid.uuid4().hex}"
    timestamp = _now()

    with _writable(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        replayed = _replay(conn, key, fingerprint)
        if replayed is not None:
            return replayed
        target = get_note_view(conn, identifier)
        if target is not None:
            raise NoteError(
                "IDEMPOTENCY_CONFLICT",
                "笔记标识已存在，请改用新的笔记标识。",
                409,
                details={"noteId": identifier},
            )
        insert_note(
            conn, id=identifier, created_at=timestamp, updated_at=timestamp
        )
        insert_note_revision(
            conn,
            note_id=identifier,
            revision=1,
            title=clean_title,
            body_markdown=body,
            idempotency_key=key,
            request_fingerprint=None if key is None else fingerprint,
            created_at=timestamp,
        )
        note = _note_dict(get_note_view(conn, identifier))
        conn.commit()
    return _write_result(APPLIED, note)


def update_note(
    note_id: str,
    *,
    expected_revision: int,
    idempotency_key: str,
    db_path: Path | str,
    title: str | None = None,
    body_markdown: str | None = None,
) -> dict[str, Any]:
    """Append a revision. Never rewrites the previous one, never ignores a conflict."""
    identifier = _require_id(note_id)
    expected = _require_revision(expected_revision)
    key = _require_key(idempotency_key)
    if title is None and body_markdown is None:
        raise NoteError("INVALID_NOTE_INPUT", "更新必须包含标题或正文。")
    new_title = None if title is None else _require_title(title)
    new_body = None if body_markdown is None else _require_body(body_markdown)
    fingerprint = _fingerprint(
        {
            "op": "update_note",
            "noteId": identifier,
            "expectedRevision": expected,
            "title": new_title,
            "bodyMarkdown": new_body,
        }
    )
    timestamp = _now()

    with _writable(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        replayed = _replay(conn, key, fingerprint)
        if replayed is not None:
            return replayed

        current = get_note_view(conn, identifier)
        if current is None:
            raise NoteError("RESOURCE_NOT_FOUND", "笔记不存在。", 404)
        if current["deleted_at"] is not None:
            raise NoteError("RESOURCE_NOT_FOUND", "笔记已删除，无法编辑。", 404)
        if int(current["current_revision"]) != expected:
            raise _conflict(identifier, int(current["current_revision"]))

        next_revision = expected + 1
        try:
            insert_note_revision(
                conn,
                note_id=identifier,
                revision=next_revision,
                title=new_title if new_title is not None else current["title"],
                body_markdown=(
                    new_body if new_body is not None else current["body_markdown"]
                ),
                idempotency_key=key,
                request_fingerprint=fingerprint,
                created_at=timestamp,
            )
        except sqlite3.IntegrityError as exc:
            # Losing a race on either the revision slot or the idempotency key.
            # A same-key/same-payload race is a replay, everything else is a
            # conflict the caller must resolve with a fresh read.
            replayed_after_race = _replay(conn, key, fingerprint)
            if replayed_after_race is not None:
                return replayed_after_race
            raise _conflict(identifier, int(current["current_revision"])) from exc

        moved = advance_current_revision(
            conn,
            note_id=identifier,
            expected_revision=expected,
            next_revision=next_revision,
            updated_at=timestamp,
        )
        if moved != 1:
            raise _conflict(identifier, expected)

        note = _note_dict(get_note_view(conn, identifier))
        conn.commit()
    return _write_result(APPLIED, note)


def soft_delete_note(
    note_id: str,
    *,
    db_path: Path | str,
    expected_revision: int | None = None,
) -> dict[str, Any]:
    """Mark a note deleted without touching its revisions.

    Safe to repeat: an already deleted note returns ``already_applied`` instead of
    rewriting the deletion timestamp.
    """
    identifier = _require_id(note_id)
    expected = None if expected_revision is None else _require_revision(expected_revision)
    timestamp = _now()

    with _writable(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        current = get_note_view(conn, identifier)
        if current is None:
            raise NoteError("RESOURCE_NOT_FOUND", "笔记不存在。", 404)
        current_revision = int(current["current_revision"])
        if current["deleted_at"] is not None:
            if expected is not None and expected != current_revision:
                raise _conflict(identifier, current_revision)
            note = _note_dict(current)
            conn.commit()
            return _write_result(ALREADY_APPLIED, note)
        if expected is not None and expected != current_revision:
            raise _conflict(identifier, current_revision)

        deleted = _soft_delete_note_row(
            conn,
            note_id=identifier,
            deleted_at=timestamp,
            updated_at=timestamp,
            expected_revision=expected,
        )
        if deleted != 1:
            raise _conflict(identifier, current_revision)
        note = _note_dict(get_note_view(conn, identifier))
        conn.commit()
    return _write_result(APPLIED, note)


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------


def get_note(
    note_id: str,
    *,
    db_path: Path | str,
    include_deleted: bool = False,
) -> dict[str, Any]:
    identifier = _require_id(note_id)
    with _readable(db_path) as conn:
        row = get_note_view(conn, identifier)
    if row is None or (row["deleted_at"] is not None and not include_deleted):
        raise NoteError("RESOURCE_NOT_FOUND", "笔记不存在。", 404)
    return _note_dict(row)


def list_notes(
    *,
    db_path: Path | str,
    include_deleted: bool = False,
    limit: int = DEFAULT_LIST_LIMIT,
    offset: int = 0,
) -> dict[str, Any]:
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise NoteError("INVALID_NOTE_INPUT", "limit 必须是正整数。")
    if limit > MAX_LIST_LIMIT:
        raise NoteError("INVALID_NOTE_INPUT", f"limit 不能超过 {MAX_LIST_LIMIT}。")
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise NoteError("INVALID_NOTE_INPUT", "offset 不能为负。")

    with _readable(db_path) as conn:
        rows = list_note_views(
            conn, include_deleted=include_deleted, limit=limit, offset=offset
        )
        total = count_note_views(conn, include_deleted=include_deleted)
    return {
        "items": [_note_dict(row) for row in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }
