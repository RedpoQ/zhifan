"""Notes: stable identity, integer revisions, Markdown body, soft delete.

Boundary (plan §5.4, DESKTOP_V1_CONTRACTS §1.3):

* a note has one stable domain id. Renaming, moving (later: folders) and linking
  never change it, and nothing here derives identity from a path or a title;
* a save is **append-only**: it writes a new ``note_revisions`` row and moves the
  pointer. The previous revision is never rewritten, so a conflict cannot be
  "resolved" by silently overwriting text;
* a body update must carry ``expectedRevision``. If the server's current
  revision differs, the write is refused with ``REVISION_CONFLICT`` (HTTP 409)
  and the caller keeps its draft;
* body updates and saves with a source carry an ``idempotencyKey``. Replaying
  the same fingerprint returns the current note snapshot (``already_applied``).
  A different fingerprint with the same key raises ``IDEMPOTENCY_CONFLICT``;
* deletion is soft. The revision trail stays intact; editing a deleted note is
  refused instead of resurrecting it behind the user's back;
* **organization is not content.** Folders, tags and goal links are separate
  relations keyed by the note id; they never create a second body, never change
  the revision counter and never touch ``updated_at``. "未整理" is the query
  ``folder_id IS NULL``, not a stored folder;
* external source references belong to the note. A guarded standalone link
  change preserves the body revision. A save can append a revision and attach
  a source in one transaction;
* **search is derived, and updated where the write happens.** ``note_search_fts``
  is maintained by a trigger on ``note_revisions``, so a save and its index entry
  commit or roll back together and a read never has to repair the index;
* reads use a read-only connection and never migrate, backfill or write.

What this module deliberately does **not** own: SQL
(``app/storage/note_repository.py``), the shared action log that will supply
``WriteResult.actionId`` (W1-03), Markdown export, and link parsing between notes
(W4-04). Until that lands the write result carries ``status`` /
``resourceIds`` / ``revisions`` and the note snapshot.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.storage import database as storage_database
from app.storage.database import connection, readonly_connection
from app.storage.note_link_parser import parse_note_links
from app.storage.note_link_resolution import (
    LINK_AMBIGUOUS,
    LINK_RESOLVED,
    LINK_UNRESOLVED,
    LinkResolution,
    classify_link_candidates,
)
from app.storage.note_repository import (
    advance_current_revision,
    clear_folder_for_notes,
    clear_note_links,
    count_note_views,
    count_notes_fts,
    count_notes_like,
    count_notes_per_folder,
    count_tag_relations_per_tag,
    external_record_exists,
    find_live_note_folder_by_name,
    find_note_tag_by_name,
    find_notes_by_title,
    find_revision_by_idempotency_key,
    get_note_folder,
    get_note_tag,
    get_note_view,
    insert_note,
    insert_note_folder,
    insert_note_link,
    insert_note_revision,
    insert_note_tag,
    link_note_external_source,
    link_note_goal,
    link_note_tag,
    list_backlink_rows,
    list_child_folder_ids,
    list_goal_ids_for_notes,
    list_note_external_sources,
    list_note_goal_ids,
    list_note_link_rows,
    list_note_tags_of,
    list_note_views,
    list_tags_for_notes,
    search_notes_fts,
    search_notes_like,
    unlink_note_external_source,
    unlink_note_goal,
    unlink_note_tag,
)
from app.storage.note_repository import (
    delete_note_tag as _delete_note_tag_row,
)
from app.storage.note_repository import (
    get_note_revision as _get_note_revision_row,
)
from app.storage.note_repository import (
    list_note_folders as _list_note_folders,
)
from app.storage.note_repository import (
    list_note_tags as _list_note_tags,
)
from app.storage.note_repository import (
    rename_note_folder as _rename_note_folder_row,
)
from app.storage.note_repository import (
    set_note_folder as _set_note_folder_row,
)
from app.storage.note_repository import (
    soft_delete_note as _soft_delete_note_row,
)
from app.storage.note_repository import (
    soft_delete_note_folder as _soft_delete_note_folder_row,
)

APPLIED = "applied"
ALREADY_APPLIED = "already_applied"

MAX_ID_LENGTH = 200
MAX_TITLE_LENGTH = 200
MAX_FOLDER_NAME_LENGTH = 200
MAX_TAG_NAME_LENGTH = 60
#: 2 MiB of Markdown. The bound exists so one note cannot make snapshots and
#: future FTS updates unbounded; it is a parameter, not a product rule.
MAX_BODY_LENGTH = 2 * 1024 * 1024
DEFAULT_LIST_LIMIT = 50
MAX_LIST_LIMIT = 200

#: FTS5's trigram tokenizer cannot match queries shorter than three characters.
#: Below that the service takes the explicit substring path instead of returning
#: a misleading "no results".
FTS_MIN_QUERY_LENGTH = 3
MAX_SEARCH_QUERY_LENGTH = 200
DEFAULT_SEARCH_LIMIT = 20
MAX_SEARCH_LIMIT = 100
EXCERPT_RADIUS = 40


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


def _require_external_record_id(value: object) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_ID_LENGTH:
        raise NoteError("INVALID_NOTE_INPUT", "外部学习记录标识不合法。")
    return value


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
    return None if value is None else _require_key(value)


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
        # NULL means "未整理"; there is no unfiled folder row to drift from.
        "folderId": row["folder_id"],
    }


def _with_relations(
    conn: sqlite3.Connection, notes: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Attach tags and goal ids in two batched queries (never one per note)."""
    if not notes:
        return notes
    note_ids = [note["id"] for note in notes]
    tags = list_tags_for_notes(conn, note_ids)
    goals = list_goal_ids_for_notes(conn, note_ids)
    for note in notes:
        note["tags"] = tags.get(note["id"], [])
        note["goalIds"] = goals.get(note["id"], [])
    return notes


def _one_with_relations(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    return _with_relations(conn, [_note_dict(row)])[0]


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
    """Recognize a committed request and return the current note snapshot.

    The stored revision identifies the request. A different fingerprint with
    the same key is a conflict.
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
# Composable in-transaction entry points
#
# A cross-owner command (study threads) has to create a note / append a revision
# as *part of its own* SQLite transaction. These helpers run on a caller-owned
# connection and never begin, commit or roll back. Idempotency and revision
# expectations stay with the caller's command receipt, so the note revision is
# written with no key: retrying the command never reaches this helper because
# the receipt is checked first. The public ``create_note`` / ``update_note``
# keep owning their own transaction.
# ---------------------------------------------------------------------------


def get_note_in_tx(conn: sqlite3.Connection, note_id: str) -> dict[str, Any] | None:
    """Read one live-or-deleted note inside a caller-owned transaction."""
    row = get_note_view(conn, _require_id(note_id))
    return None if row is None else _note_dict(row)


def get_note_revision_in_tx(
    conn: sqlite3.Connection, note_id: str, revision: int
) -> dict[str, Any] | None:
    """Read a historical revision (the quote a checkpoint was written against)."""
    row = _get_note_revision_row(conn, _require_id(note_id), _require_revision(revision))
    if row is None:
        return None
    return {
        "noteId": row["note_id"],
        "revision": int(row["revision"]),
        "title": row["title"],
        "bodyMarkdown": row["body_markdown"],
        "createdAt": row["created_at"],
    }


def create_note_in_tx(
    conn: sqlite3.Connection,
    *,
    title: str,
    body_markdown: str = "",
    note_id: str | None = None,
    timestamp: str | None = None,
    idempotency_key: str | None = None,
    request_fingerprint: str | None = None,
) -> dict[str, Any]:
    """Create note revision 1 inside the caller's transaction (no commit)."""
    clean_title = _require_title(title)
    body = _require_body(body_markdown)
    # No public wrapper in front: study threads call this directly (#576).
    key = _optional_key(idempotency_key)
    identifier = _require_id(note_id) if note_id is not None else f"note-{uuid.uuid4().hex}"
    created_at = timestamp or _now()
    if get_note_view(conn, identifier) is not None:
        raise NoteError(
            "IDEMPOTENCY_CONFLICT",
            "笔记标识已存在，请改用新的笔记标识。",
            409,
            details={"noteId": identifier},
        )
    insert_note(conn, id=identifier, created_at=created_at, updated_at=created_at)
    insert_note_revision(
        conn,
        note_id=identifier,
        revision=1,
        title=clean_title,
        body_markdown=body,
        idempotency_key=key,
        request_fingerprint=request_fingerprint,
        created_at=created_at,
    )
    _sync_note_links(
        conn, note_id=identifier, revision=1, body_markdown=body, created_at=created_at
    )
    return _write_result(APPLIED, _note_dict(get_note_view(conn, identifier)))


def update_note_in_tx(
    conn: sqlite3.Connection,
    note_id: str,
    *,
    expected_revision: int,
    title: str | None = None,
    body_markdown: str | None = None,
    timestamp: str | None = None,
    idempotency_key: str | None = None,
    request_fingerprint: str | None = None,
) -> dict[str, Any]:
    """Append a note revision inside the caller's transaction (no commit)."""
    identifier = _require_id(note_id)
    expected = _require_revision(expected_revision)
    key = _optional_key(idempotency_key)
    if title is None and body_markdown is None:
        raise NoteError("INVALID_NOTE_INPUT", "更新必须包含标题或正文。")
    new_title = None if title is None else _require_title(title)
    new_body = None if body_markdown is None else _require_body(body_markdown)
    updated_at = timestamp or _now()
    current = get_note_view(conn, identifier)
    if current is None:
        raise NoteError("RESOURCE_NOT_FOUND", "笔记不存在。", 404)
    if current["deleted_at"] is not None:
        raise NoteError("RESOURCE_NOT_FOUND", "笔记已删除，无法编辑。", 404)
    if int(current["current_revision"]) != expected:
        raise _conflict(identifier, int(current["current_revision"]))
    next_revision = expected + 1
    stored_title = new_title if new_title is not None else current["title"]
    stored_body = new_body if new_body is not None else current["body_markdown"]
    insert_note_revision(
        conn,
        note_id=identifier,
        revision=next_revision,
        title=stored_title,
        body_markdown=stored_body,
        idempotency_key=key,
        request_fingerprint=request_fingerprint,
        created_at=updated_at,
    )
    moved = advance_current_revision(
        conn,
        note_id=identifier,
        expected_revision=expected,
        next_revision=next_revision,
        updated_at=updated_at,
    )
    if moved != 1:
        raise _conflict(identifier, expected)
    _sync_note_links(
        conn,
        note_id=identifier,
        revision=next_revision,
        body_markdown=stored_body,
        created_at=updated_at,
    )
    return _write_result(APPLIED, _note_dict(get_note_view(conn, identifier)))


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
    external_record_id: str | None = None,
) -> dict[str, Any]:
    """Create revision 1 and attach the confirmed source, when supplied."""
    clean_title = _require_title(title)
    body = _require_body(body_markdown)
    record_id = None if external_record_id is None else _require_external_record_id(external_record_id)
    key = _optional_key(idempotency_key) if record_id is None else _require_key(idempotency_key)
    requested_id = _require_id(note_id) if note_id is not None else None
    # A generated note ID is excluded so the same create request can replay.
    payload = {
        "op": "create_note",
        "noteId": requested_id,
        "title": clean_title,
        "bodyMarkdown": body,
    }
    if record_id is not None:
        payload["externalRecordId"] = record_id
    fingerprint = _fingerprint(payload)
    identifier = requested_id or f"note-{uuid.uuid4().hex}"
    timestamp = _now()

    with _writable(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        replayed = _replay(conn, key, fingerprint)
        if replayed is not None:
            return replayed
        # One mutation path: the public entry and the composable entry both run
        # the same insert/link sequence; only the transaction owner differs.
        result = create_note_in_tx(
            conn,
            title=clean_title,
            body_markdown=body,
            note_id=identifier,
            timestamp=timestamp,
            idempotency_key=key,
            request_fingerprint=None if key is None else fingerprint,
        )
        if record_id is not None:
            _attach_external_source_in_tx(conn, note_id=identifier, record_id=record_id)
        conn.commit()
    return result


def update_note(
    note_id: str,
    *,
    expected_revision: int,
    idempotency_key: str,
    db_path: Path | str,
    title: str | None = None,
    body_markdown: str | None = None,
    external_record_id: str | None = None,
) -> dict[str, Any]:
    """Append a guarded revision and attach the confirmed source, when supplied."""
    identifier = _require_id(note_id)
    expected = _require_revision(expected_revision)
    key = _require_key(idempotency_key)
    if title is None and body_markdown is None:
        raise NoteError("INVALID_NOTE_INPUT", "更新必须包含标题或正文。")
    new_title = None if title is None else _require_title(title)
    new_body = None if body_markdown is None else _require_body(body_markdown)
    record_id = None if external_record_id is None else _require_external_record_id(external_record_id)
    payload = {
        "op": "update_note",
        "noteId": identifier,
        "expectedRevision": expected,
        "title": new_title,
        "bodyMarkdown": new_body,
    }
    if record_id is not None:
        payload["externalRecordId"] = record_id
    fingerprint = _fingerprint(payload)
    timestamp = _now()

    with _writable(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        replayed = _replay(conn, key, fingerprint)
        if replayed is not None:
            return replayed
        # BEGIN IMMEDIATE serializes the replay check and save. An integrity
        # failure must escape so the connection rolls back every partial write.
        result = update_note_in_tx(
            conn,
            identifier,
            expected_revision=expected,
            title=new_title,
            body_markdown=new_body,
            timestamp=timestamp,
            idempotency_key=key,
            request_fingerprint=fingerprint,
        )
        if record_id is not None:
            _attach_external_source_in_tx(conn, note_id=identifier, record_id=record_id)
        conn.commit()
    return result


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
        if row is not None and (row["deleted_at"] is None or include_deleted):
            note = _one_with_relations(conn, row)
            note["externalSources"] = []
            if row["deleted_at"] is None:
                note["externalSources"] = [
                    {
                        "recordId": source["external_record_id"],
                        "status": "available" if source["available"] else "missing",
                    }
                    for source in list_note_external_sources(conn, identifier)
                ]
            return note
    raise NoteError("RESOURCE_NOT_FOUND", "笔记不存在。", 404)


def list_notes(
    *,
    db_path: Path | str,
    include_deleted: bool = False,
    limit: int = DEFAULT_LIST_LIMIT,
    offset: int = 0,
    folder_id: str | None = None,
    unfiled: bool = False,
) -> dict[str, Any]:
    """List current revisions, optionally scoped to one folder or to 未整理.

    ``unfiled`` and ``folder_id`` are mutually exclusive: "未整理" is
    ``folder_id IS NULL``, not a folder id, so the caller must say which listing
    it wants instead of passing a magic value.
    """
    limit, offset = _paging(limit=limit, offset=offset, max_limit=MAX_LIST_LIMIT)
    if unfiled and folder_id is not None:
        raise NoteError("INVALID_NOTE_INPUT", "folderId 与 unfiled 不能同时使用。")
    if folder_id is not None:
        folder_id = _require_id(folder_id)

    with _readable(db_path) as conn:
        rows = list_note_views(
            conn,
            include_deleted=include_deleted,
            limit=limit,
            offset=offset,
            folder_id=folder_id,
            unfiled=unfiled,
        )
        total = count_note_views(
            conn,
            include_deleted=include_deleted,
            folder_id=folder_id,
            unfiled=unfiled,
        )
        items = _with_relations(conn, [_note_dict(row) for row in rows])
    return {"items": items, "total": total, "limit": limit, "offset": offset}


# ---------------------------------------------------------------------------
# Shared input helpers for organization
# ---------------------------------------------------------------------------


def _paging(*, limit: int, offset: int, max_limit: int) -> tuple[int, int]:
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise NoteError("INVALID_NOTE_INPUT", "limit 必须是正整数。")
    if limit > max_limit:
        raise NoteError("INVALID_NOTE_INPUT", f"limit 不能超过 {max_limit}。")
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise NoteError("INVALID_NOTE_INPUT", "offset 不能为负。")
    return limit, offset


def _require_label(value: object, *, max_length: int, what: str) -> str:
    if not isinstance(value, str):
        raise NoteError("INVALID_NOTE_INPUT", f"{what}必须是文本。")
    text = value.strip()
    if not text:
        raise NoteError("INVALID_NOTE_INPUT", f"{what}不能为空。")
    if len(text) > max_length:
        raise NoteError("INVALID_NOTE_INPUT", f"{what}不能超过 {max_length} 个字符。")
    return text


def _unique_ids(values: object, *, what: str) -> list[str]:
    """Order-preserving de-duplication; rejects non-lists and empty ids."""
    if values is None:
        return []
    if isinstance(values, (str, bytes)) or not isinstance(values, (list, tuple)):
        raise NoteError("INVALID_NOTE_INPUT", f"{what}必须是数组。")
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        identifier = _require_id(value)
        if identifier in seen:
            continue
        seen.add(identifier)
        result.append(identifier)
    return result


def _folder_dict(row: sqlite3.Row, note_count: int) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "parentId": row["parent_id"],
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
        "deletedAt": row["deleted_at"],
        "noteCount": note_count,
    }


def _require_live_note(conn: sqlite3.Connection, identifier: str) -> sqlite3.Row:
    row = get_note_view(conn, identifier)
    if row is None:
        raise NoteError("RESOURCE_NOT_FOUND", "笔记不存在。", 404)
    if row["deleted_at"] is not None:
        raise NoteError("RESOURCE_NOT_FOUND", "笔记已删除。", 404)
    return row


# ---------------------------------------------------------------------------
# Folders
# ---------------------------------------------------------------------------


def create_note_folder(
    *,
    db_path: Path | str,
    name: str,
    parent_id: str | None = None,
    folder_id: str | None = None,
) -> dict[str, Any]:
    """Create a folder. Folders never own notes, so nothing is copied or moved."""
    clean_name = _require_label(
        name, max_length=MAX_FOLDER_NAME_LENGTH, what="文件夹名称"
    )
    parent = None if parent_id is None else _require_id(parent_id)
    identifier = _require_id(folder_id) if folder_id is not None else f"folder-{uuid.uuid4().hex}"
    timestamp = _now()

    with _writable(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        if parent is not None:
            parent_row = get_note_folder(conn, parent)
            if parent_row is None or parent_row["deleted_at"] is not None:
                raise NoteError("RESOURCE_NOT_FOUND", "上级文件夹不存在。", 404)
        sibling = find_live_note_folder_by_name(conn, name=clean_name, parent_id=parent)
        if sibling is not None:
            raise NoteError(
                "IDEMPOTENCY_CONFLICT",
                "同级已存在同名文件夹，请换一个名称。",
                409,
                details={"folderId": sibling["id"]},
            )
        if get_note_folder(conn, identifier) is not None:
            raise NoteError(
                "IDEMPOTENCY_CONFLICT",
                "文件夹标识已存在。",
                409,
                details={"folderId": identifier},
            )
        insert_note_folder(
            conn,
            id=identifier,
            name=clean_name,
            parent_id=parent,
            created_at=timestamp,
            updated_at=timestamp,
        )
        folder = _folder_dict(get_note_folder(conn, identifier), 0)
        conn.commit()
    return folder


def list_note_folders(*, db_path: Path | str) -> dict[str, Any]:
    """Live folders plus the 未整理 count (``folder_id IS NULL``)."""
    with _readable(db_path) as conn:
        rows = _list_note_folders(conn)
        counts = {
            row["folder_id"]: int(row["note_count"]) for row in count_notes_per_folder(conn)
        }
    return {
        "items": [_folder_dict(row, counts.get(row["id"], 0)) for row in rows],
        "unfiledCount": counts.get(None, 0),
    }


def rename_note_folder(folder_id: str, *, db_path: Path | str, name: str) -> dict[str, Any]:
    """Rename in place: notes keep their folder link and their own identity."""
    identifier = _require_id(folder_id)
    clean_name = _require_label(
        name, max_length=MAX_FOLDER_NAME_LENGTH, what="文件夹名称"
    )
    timestamp = _now()

    with _writable(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        folder = get_note_folder(conn, identifier)
        if folder is None or folder["deleted_at"] is not None:
            raise NoteError("RESOURCE_NOT_FOUND", "文件夹不存在。", 404)
        sibling = find_live_note_folder_by_name(
            conn, name=clean_name, parent_id=folder["parent_id"]
        )
        if sibling is not None and sibling["id"] != identifier:
            raise NoteError(
                "IDEMPOTENCY_CONFLICT",
                "同级已存在同名文件夹，请换一个名称。",
                409,
                details={"folderId": sibling["id"]},
            )
        if _rename_note_folder_row(
            conn, folder_id=identifier, name=clean_name, updated_at=timestamp
        ) != 1:
            raise NoteError("RESOURCE_NOT_FOUND", "文件夹不存在。", 404)
        counts = {row["folder_id"]: int(row["note_count"]) for row in count_notes_per_folder(conn)}
        renamed = _folder_dict(get_note_folder(conn, identifier), counts.get(identifier, 0))
        conn.commit()
    return renamed


def delete_note_folder(folder_id: str, *, db_path: Path | str) -> dict[str, Any]:
    """Delete a folder without deleting a single note.

    Notes move to 未整理 (``folder_id = NULL``) in the same transaction, then the
    folder row is soft-deleted. Refuses while live child folders exist instead of
    leaving orphans that render as unreachable.
    """
    identifier = _require_id(folder_id)
    timestamp = _now()

    with _writable(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        folder = get_note_folder(conn, identifier)
        if folder is None or folder["deleted_at"] is not None:
            raise NoteError("RESOURCE_NOT_FOUND", "文件夹不存在。", 404)
        children = list_child_folder_ids(conn, identifier)
        if children:
            raise NoteError(
                "REVISION_CONFLICT",
                "文件夹还有子文件夹，请先移动或删除它们。",
                409,
                details={"folderId": identifier, "childFolderIds": children},
            )
        moved = clear_folder_for_notes(conn, identifier)
        if _soft_delete_note_folder_row(
            conn, folder_id=identifier, deleted_at=timestamp, updated_at=timestamp
        ) != 1:
            raise NoteError("RESOURCE_NOT_FOUND", "文件夹不存在。", 404)
        deleted = _folder_dict(get_note_folder(conn, identifier), 0)
        conn.commit()
    return {"status": APPLIED, "folder": deleted, "movedNoteCount": moved}


def move_note_to_folder(
    note_id: str, *, db_path: Path | str, folder_id: str | None
) -> dict[str, Any]:
    """Point a note at a folder (or at 未整理 when ``folder_id`` is None).

    Deliberately not a revision write: the id, the revision counter, the body and
    ``updated_at`` are untouched, so a move can neither lose text nor make a
    concurrent editor's ``expectedRevision`` stale.
    """
    identifier = _require_id(note_id)
    target = None if folder_id is None else _require_id(folder_id)

    with _writable(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _require_live_note(conn, identifier)
        if target is not None:
            folder = get_note_folder(conn, target)
            if folder is None or folder["deleted_at"] is not None:
                raise NoteError("RESOURCE_NOT_FOUND", "文件夹不存在。", 404)
        if _set_note_folder_row(conn, note_id=identifier, folder_id=target) != 1:
            raise NoteError("RESOURCE_NOT_FOUND", "笔记不存在。", 404)
        note = _one_with_relations(conn, get_note_view(conn, identifier))
        conn.commit()
    return note


# ---------------------------------------------------------------------------
# Tags
# ---------------------------------------------------------------------------


def create_note_tag(*, db_path: Path | str, name: str, tag_id: str | None = None) -> dict[str, Any]:
    clean_name = _require_label(name, max_length=MAX_TAG_NAME_LENGTH, what="标签名称")
    identifier = _require_id(tag_id) if tag_id is not None else f"tag-{uuid.uuid4().hex}"
    timestamp = _now()

    with _writable(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        existing = find_note_tag_by_name(conn, clean_name)
        if existing is not None:
            raise NoteError(
                "IDEMPOTENCY_CONFLICT",
                "标签已存在。",
                409,
                details={"tagId": existing["id"]},
            )
        if get_note_tag(conn, identifier) is not None:
            raise NoteError(
                "IDEMPOTENCY_CONFLICT", "标签标识已存在。", 409, details={"tagId": identifier}
            )
        insert_note_tag(conn, id=identifier, name=clean_name, created_at=timestamp)
        created = {"id": identifier, "name": clean_name, "createdAt": timestamp, "noteCount": 0}
        conn.commit()
    return created


def list_note_tags(*, db_path: Path | str) -> dict[str, Any]:
    with _readable(db_path) as conn:
        rows = _list_note_tags(conn)
        counts = {row["tag_id"]: int(row["note_count"]) for row in count_tag_relations_per_tag(conn)}
    return {
        "items": [
            {
                "id": row["id"],
                "name": row["name"],
                "createdAt": row["created_at"],
                "noteCount": counts.get(row["id"], 0),
            }
            for row in rows
        ]
    }


def delete_note_tag(tag_id: str, *, db_path: Path | str) -> dict[str, Any]:
    """Delete a tag and its relations; only live notes are counted as detached."""
    identifier = _require_id(tag_id)

    with _writable(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        tag = get_note_tag(conn, identifier)
        if tag is None:
            raise NoteError("RESOURCE_NOT_FOUND", "标签不存在。", 404)
        counts = {row["tag_id"]: int(row["note_count"]) for row in count_tag_relations_per_tag(conn)}
        detached = counts.get(identifier, 0)
        conn.execute("DELETE FROM note_tag_relations WHERE tag_id = ?;", (identifier,))
        if _delete_note_tag_row(conn, identifier) != 1:
            raise NoteError("RESOURCE_NOT_FOUND", "标签不存在。", 404)
        conn.commit()
    return {"status": APPLIED, "tagId": identifier, "detachedNoteCount": detached}


def set_note_tags(
    note_id: str, *, db_path: Path | str, tag_ids: object
) -> dict[str, Any]:
    """Replace a note's tags. Idempotent: the same set twice is a no-op."""
    identifier = _require_id(note_id)
    wanted = _unique_ids(tag_ids, what="tagIds")
    timestamp = _now()

    with _writable(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _require_live_note(conn, identifier)
        for tag_id in wanted:
            if get_note_tag(conn, tag_id) is None:
                raise NoteError(
                    "RESOURCE_NOT_FOUND", "标签不存在。", 404, details={"tagId": tag_id}
                )
        current = {row["id"] for row in list_note_tags_of(conn, identifier)}
        for tag_id in current - set(wanted):
            unlink_note_tag(conn, note_id=identifier, tag_id=tag_id)
        for tag_id in wanted:
            link_note_tag(conn, note_id=identifier, tag_id=tag_id, created_at=timestamp)
        note = _one_with_relations(conn, get_note_view(conn, identifier))
        conn.commit()
    return note


# ---------------------------------------------------------------------------
# Goal links
# ---------------------------------------------------------------------------


def set_note_goals(
    note_id: str, *, db_path: Path | str, goal_ids: object
) -> dict[str, Any]:
    """Replace a note's goal links.

    Several goals, one note: each link is a row in ``note_goal_relations``; the
    body stays a single append-only revision chain (A16).
    """
    identifier = _require_id(note_id)
    wanted = _unique_ids(goal_ids, what="goalIds")
    timestamp = _now()

    with _writable(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _require_live_note(conn, identifier)
        current = set(list_note_goal_ids(conn, identifier))
        for goal_id in current - set(wanted):
            unlink_note_goal(conn, note_id=identifier, goal_id=goal_id)
        for goal_id in wanted:
            try:
                link_note_goal(
                    conn, note_id=identifier, goal_id=goal_id, created_at=timestamp
                )
            except sqlite3.IntegrityError as exc:
                raise NoteError(
                    "RESOURCE_NOT_FOUND", "目标不存在。", 404, details={"goalId": goal_id}
                ) from exc
        note = _one_with_relations(conn, get_note_view(conn, identifier))
        conn.commit()
    return note


# ---------------------------------------------------------------------------
# External source references
# ---------------------------------------------------------------------------


def _attach_external_source_in_tx(
    conn: sqlite3.Connection, *, note_id: str, record_id: str
) -> int:
    if not external_record_exists(conn, record_id):
        raise NoteError(
            "RESOURCE_NOT_FOUND", "外部学习记录不存在。", 404, details={"recordId": record_id}
        )
    return link_note_external_source(conn, note_id=note_id, record_id=record_id)


def set_note_external_source(
    note_id: str,
    record_id: str,
    *,
    attached: bool,
    expected_revision: int,
    db_path: Path | str,
) -> dict[str, str]:
    """Change one reference with a body revision guard, leaving that revision intact."""
    identifier = _require_id(note_id)
    record_id = _require_external_record_id(record_id)
    expected = _require_revision(expected_revision)

    with _writable(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        note = _require_live_note(conn, identifier)
        current_revision = int(note["current_revision"])
        if current_revision != expected:
            raise _conflict(identifier, current_revision)

        if attached:
            changed = _attach_external_source_in_tx(conn, note_id=identifier, record_id=record_id)
        else:
            changed = unlink_note_external_source(conn, note_id=identifier, record_id=record_id)
        conn.commit()
    return {"status": APPLIED if changed else ALREADY_APPLIED, "recordId": record_id}


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------


def _fts_phrase(query: str) -> str:
    """A quoted FTS5 string: user text is matched literally, quotes doubled."""
    return '"' + query.replace('"', '""') + '"'


def _like_pattern(query: str) -> str:
    escaped = (
        query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    )
    return f"%{escaped}%"


def _excerpt(body: str, query: str) -> str:
    """A plain-text window around the first match; no Markdown rendering."""
    if not body:
        return ""
    index = body.find(query)
    if index < 0:
        window = body.strip().splitlines()[0] if body.strip() else ""
        return window[: EXCERPT_RADIUS * 2]
    start = max(0, index - EXCERPT_RADIUS)
    end = min(len(body), index + len(query) + EXCERPT_RADIUS)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(body) else ""
    return f"{prefix}{body[start:end].strip()}{suffix}"


def search_notes(
    *,
    db_path: Path | str,
    query: str,
    limit: int = DEFAULT_SEARCH_LIMIT,
    offset: int = 0,
) -> dict[str, Any]:
    """Full-text search over note titles and bodies.

    Three outcomes are kept distinct on purpose (plan §10):
    empty query is a validation error, no match is an empty page with
    ``total = 0``, and a failing database raises instead of pretending the vault
    is empty. ``mode`` reports which path answered, so a short query is never
    silently presented as "nothing found".
    """
    if not isinstance(query, str):
        raise NoteError("INVALID_NOTE_INPUT", "查询必须是文本。")
    text = query.strip()
    if not text:
        raise NoteError("INVALID_NOTE_INPUT", "请输入要搜索的内容。")
    if len(text) > MAX_SEARCH_QUERY_LENGTH:
        raise NoteError(
            "INVALID_NOTE_INPUT", f"查询不能超过 {MAX_SEARCH_QUERY_LENGTH} 个字符。"
        )
    limit, offset = _paging(limit=limit, offset=offset, max_limit=MAX_SEARCH_LIMIT)

    mode = "fts" if len(text) >= FTS_MIN_QUERY_LENGTH else "substring"
    with _readable(db_path) as conn:
        if mode == "fts":
            match = _fts_phrase(text)
            rows = search_notes_fts(conn, match, limit=limit, offset=offset)
            total = count_notes_fts(conn, match)
        else:
            pattern = _like_pattern(text)
            rows = search_notes_like(conn, pattern, limit=limit, offset=offset)
            total = count_notes_like(conn, pattern)
        items = [
            {
                "id": row["note_id"],
                "revision": int(row["revision"]),
                "title": row["title"],
                "excerpt": _excerpt(row["body_markdown"], text),
                "folderId": row["folder_id"],
                "updatedAt": row["updated_at"],
            }
            for row in rows
        ]
    return {"items": items, "total": total, "limit": limit, "offset": offset, "mode": mode}


# ---------------------------------------------------------------------------
# Links
# ---------------------------------------------------------------------------

#: A resolved link whose target was deleted is *derived* on read; it is not a
#: stored state, so a restore cannot leave a stale "broken" flag behind.
#: The three stored values themselves live in
#: ``app/storage/note_link_resolution.py`` so the 0010 backfill uses the same
#: policy instead of a second copy of it.
LINK_TARGET_DELETED = "deleted"


def _label_candidates(conn: sqlite3.Connection, label: str) -> list[tuple[str, bool]]:
    """Every note carrying this title, live or soft-deleted."""
    return [
        (str(row["id"]), row["deleted_at"] is not None)
        for row in find_notes_by_title(conn, label, include_deleted=True)
    ]


def _resolve_label(conn: sqlite3.Connection, label: str) -> LinkResolution:
    """Resolution for one ``[[label]]``; the policy lives in one shared module."""
    return classify_link_candidates(_label_candidates(conn, label))


def _sync_note_links(
    conn: sqlite3.Connection,
    *,
    note_id: str,
    revision: int,
    body_markdown: str,
    created_at: str,
) -> None:
    """Replace a note's link set from the revision that was just written.

    Runs inside the caller's transaction (both save paths). Labels come from
    ``app/storage/note_link_parser.py``, the same codec the 0010 backfill uses, so
    a note saved before and after the upgrade indexes identically.
    """
    clear_note_links(conn, note_id)
    for label in parse_note_links(body_markdown):
        decision = _resolve_label(conn, label)
        insert_note_link(
            conn,
            source_note_id=note_id,
            label=label,
            source_revision=revision,
            target_note_id=decision.target_note_id,
            resolution=decision.resolution,
            candidate_note_ids=json.dumps(list(decision.candidate_note_ids), ensure_ascii=False),
            created_at=created_at,
        )


def _stored_candidate_ids(row: sqlite3.Row) -> list[str]:
    try:
        parsed = json.loads(row["candidate_note_ids"] or "[]")
    except (TypeError, ValueError):  # pragma: no cover - the column has a JSON CHECK
        return []
    if not isinstance(parsed, list):
        return []
    return [str(value) for value in parsed]


def _link_hint(
    *,
    status: str,
    label: str,
    target_title: str | None,
    live_ids: list[str],
    stored_ids: list[str],
) -> str:
    """Explain the stored decision **and** what is true now, separately.

    The resolution itself is frozen at save time (a link is a relation recorded by
    a revision), so the hint must never assert a present-tense fact it cannot
    guarantee: "还没有同名笔记" was wrong as soon as someone created a note with
    that title, and "有多篇同名笔记" was wrong as soon as one of them was deleted.
    Each branch therefore states what was recorded, what is true now when it
    differs, and what action re-resolves it.
    """
    if status == LINK_TARGET_DELETED:
        # No restore endpoint exists yet, so the hint must not promise one.
        return "目标笔记已删除，链接已断。"

    if status == LINK_RESOLVED:
        if target_title and target_title != label:
            return f"目标已改名为「{target_title}」，链接仍然有效。"
        return ""

    if status == LINK_UNRESOLVED:
        if not live_ids:
            return "保存时没有同名笔记（保存不会自动创建）；重新保存这篇笔记会重新解析。"
        if len(live_ids) == 1:
            return (
                f"保存时没有同名笔记；现在有 1 篇「{label}」，"
                "重新保存这篇笔记后链接会指向它。"
            )
        return (
            f"保存时没有同名笔记；现在有 {len(live_ids)} 篇同名笔记，"
            "重新保存时需要写明完整标题以消歧。"
        )

    # stored == ambiguous
    if len(live_ids) == len(stored_ids) and len(live_ids) > 1:
        return "保存时有多篇同名笔记，链接未自动选择；请写明完整标题，或先查看候选。"
    if not live_ids:
        return (
            f"保存时有多篇同名笔记（{len(stored_ids)} 篇）；"
            "这些同名笔记现在都不在了（可能已删除或改名），链接仍未选择目标。"
        )
    if len(live_ids) == 1:
        return (
            f"保存时有多篇同名笔记（{len(stored_ids)} 篇）；现在只剩 1 篇「{label}」，"
            "重新保存这篇笔记后会解析到它。"
        )
    return (
        f"保存时有多篇同名笔记（{len(stored_ids)} 篇）；现在有 {len(live_ids)} 篇，"
        "重新保存后会按当前情况重新消歧。"
    )


def _link_dict(row: sqlite3.Row, *, live_candidates: list[sqlite3.Row]) -> dict[str, Any]:
    label = str(row["label"])
    stored = row["resolution"]
    stored_ids = _stored_candidate_ids(row)
    live_ids = [str(candidate["id"]) for candidate in live_candidates]

    if stored == LINK_RESOLVED and row["target_deleted_at"] is not None:
        status = LINK_TARGET_DELETED
    elif stored == LINK_RESOLVED:
        status = LINK_RESOLVED
    elif stored == LINK_AMBIGUOUS:
        status = LINK_AMBIGUOUS
    else:
        status = LINK_UNRESOLVED

    return {
        "label": label,
        "status": status,
        "targetNoteId": row["target_note_id"],
        "targetTitle": row["target_title"],
        "targetRevision": (
            int(row["target_revision"]) if row["target_revision"] is not None else None
        ),
        "sourceRevision": int(row["source_revision"]),
        # Live candidates for the statuses that have no target yet. They are
        # re-read rather than echoed from the stored array: the stored array is
        # the evidence of the save-time decision, this is "which notes match now".
        "candidates": (
            [
                {"id": str(candidate["id"]), "title": str(candidate["title"])}
                for candidate in live_candidates
            ]
            if status in (LINK_AMBIGUOUS, LINK_UNRESOLVED)
            else []
        ),
        "hint": _link_hint(
            status=status,
            label=label,
            target_title=row["target_title"],
            live_ids=live_ids,
            stored_ids=stored_ids,
        ),
    }


def list_note_links(note_id: str, *, db_path: Path | str) -> dict[str, Any]:
    """Outgoing links of the note's current revision, with resolution status."""
    identifier = _require_id(note_id)
    with _readable(db_path) as conn:
        note = get_note_view(conn, identifier)
        if note is None or note["deleted_at"] is not None:
            raise NoteError("RESOURCE_NOT_FOUND", "笔记不存在。", 404)
        rows = list_note_link_rows(conn, identifier)
        items = [
            _link_dict(
                row,
                live_candidates=(
                    find_notes_by_title(conn, str(row["label"]))
                    if row["resolution"] in (LINK_AMBIGUOUS, LINK_UNRESOLVED)
                    else []
                ),
            )
            for row in rows
        ]
    return {
        "items": items,
        "total": len(items),
        "revision": int(note["current_revision"]),
    }


def list_note_backlinks(note_id: str, *, db_path: Path | str) -> dict[str, Any]:
    """Notes whose current revision links to this one."""
    identifier = _require_id(note_id)
    with _readable(db_path) as conn:
        note = get_note_view(conn, identifier)
        if note is None or note["deleted_at"] is not None:
            raise NoteError("RESOURCE_NOT_FOUND", "笔记不存在。", 404)
        rows = list_backlink_rows(conn, identifier)
    items = [
        {
            "sourceNoteId": row["source_note_id"],
            "sourceTitle": row["source_title"],
            "sourceRevision": int(row["source_revision"]),
            "label": row["label"],
            "updatedAt": row["source_updated_at"],
        }
        for row in rows
    ]
    return {"items": items, "total": len(items)}


def link_candidates(label: str, *, db_path: Path | str) -> dict[str, Any]:
    """Notes that share a title, for explicit disambiguation (A17).

    Returns every live match, not "the best one": choosing for the user is the
    bug this endpoint exists to avoid.
    """
    text = _require_label(label, max_length=MAX_TITLE_LENGTH, what="链接标题")
    with _readable(db_path) as conn:
        rows = find_notes_by_title(conn, text)
    return {
        "label": text,
        "candidates": [
            {
                "id": row["id"],
                "title": row["title"],
                "updatedAt": row["updated_at"],
            }
            for row in rows
        ],
        "count": len(rows),
    }
