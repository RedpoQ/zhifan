"""Storage primitives for notes and their append-only revisions.

Ownership (docs/architecture/DESKTOP_V1_CONTRACTS.md §4): this module owns the
row-level reads and writes for ``notes`` and ``note_revisions``. Like every
other module in ``app/storage`` it receives an open connection and never
commits, rolls back, or opens one of its own (G8), and it never imports
``app.services`` (G1).

Two deliberate boundaries:

* these primitives do not decide business rules - what a valid title is, whether
  a write is a replay, whether ``expectedRevision`` still holds. That is
  ``app/services/note_service.py``;
* the text lives only in ``note_revisions``. ``notes`` carries the pointer
  ``current_revision``, so a read of "the note" is always a join against the
  revision it currently points at. Nothing here copies a body into a second
  table.
"""
from __future__ import annotations

import sqlite3

#: The one projection that means "the note as it is now". ``deleted_at`` is
#: returned so callers can decide whether a soft-deleted note is visible in
#: their context instead of guessing from a NULL title.
_NOTE_VIEW_SELECT = """
SELECT n.id AS id,
       n.current_revision AS current_revision,
       n.created_at AS created_at,
       n.updated_at AS updated_at,
       n.deleted_at AS deleted_at,
       r.title AS title,
       r.body_markdown AS body_markdown,
       r.created_at AS revision_created_at
FROM notes AS n
JOIN note_revisions AS r
  ON r.note_id = n.id AND r.revision = n.current_revision
"""


def insert_note(
    conn: sqlite3.Connection,
    *,
    id: str,
    created_at: str,
    updated_at: str,
) -> None:
    """Insert the note shell; revision 1 must be inserted immediately after."""
    conn.execute(
        """
        INSERT INTO notes (id, current_revision, created_at, updated_at, deleted_at)
        VALUES (?, 1, ?, ?, NULL);
        """,
        (id, created_at, updated_at),
    )


def insert_note_revision(
    conn: sqlite3.Connection,
    *,
    note_id: str,
    revision: int,
    title: str,
    body_markdown: str,
    idempotency_key: str | None,
    request_fingerprint: str | None,
    created_at: str,
) -> None:
    conn.execute(
        """
        INSERT INTO note_revisions (
          note_id, revision, title, body_markdown,
          idempotency_key, request_fingerprint, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?);
        """,
        (note_id, revision, title, body_markdown, idempotency_key, request_fingerprint, created_at),
    )


def get_note(conn: sqlite3.Connection, note_id: str) -> sqlite3.Row | None:
    """Note metadata (no title/body): use :func:`get_note_view` for a snapshot."""
    return conn.execute(
        "SELECT * FROM notes WHERE id = ?;", (note_id,)
    ).fetchone()


def get_note_view(conn: sqlite3.Connection, note_id: str) -> sqlite3.Row | None:
    """Current revision of a note, soft-deleted or not."""
    return conn.execute(f"{_NOTE_VIEW_SELECT} WHERE n.id = ?;", (note_id,)).fetchone()


def get_note_revision(
    conn: sqlite3.Connection, note_id: str, revision: int
) -> sqlite3.Row | None:
    return conn.execute(
        """
        SELECT note_id, revision, title, body_markdown, created_at
        FROM note_revisions
        WHERE note_id = ? AND revision = ?;
        """,
        (note_id, revision),
    ).fetchone()


def find_revision_by_idempotency_key(
    conn: sqlite3.Connection, idempotency_key: str
) -> sqlite3.Row | None:
    """The revision a previous write with this key produced, if any."""
    return conn.execute(
        """
        SELECT note_id, revision, title, body_markdown, request_fingerprint, created_at
        FROM note_revisions
        WHERE idempotency_key = ?;
        """,
        (idempotency_key,),
    ).fetchone()


def advance_current_revision(
    conn: sqlite3.Connection,
    *,
    note_id: str,
    expected_revision: int,
    next_revision: int,
    updated_at: str,
) -> int:
    """Move the pointer, refusing to move from anything but ``expected_revision``.

    The precondition lives in the UPDATE's WHERE clause so a concurrent writer
    cannot slip a second revision in between the read and the write. A soft
    deleted note is never advanced.
    """
    cursor = conn.execute(
        """
        UPDATE notes
        SET current_revision = ?, updated_at = ?
        WHERE id = ? AND current_revision = ? AND deleted_at IS NULL;
        """,
        (next_revision, updated_at, note_id, expected_revision),
    )
    return cursor.rowcount


def soft_delete_note(
    conn: sqlite3.Connection,
    *,
    note_id: str,
    deleted_at: str,
    updated_at: str,
    expected_revision: int | None,
) -> int:
    """Stamp ``deleted_at``; the revision trail stays exactly where it is."""
    if expected_revision is None:
        cursor = conn.execute(
            """
            UPDATE notes
            SET deleted_at = ?, updated_at = ?
            WHERE id = ? AND deleted_at IS NULL;
            """,
            (deleted_at, updated_at, note_id),
        )
    else:
        cursor = conn.execute(
            """
            UPDATE notes
            SET deleted_at = ?, updated_at = ?
            WHERE id = ? AND deleted_at IS NULL AND current_revision = ?;
            """,
            (deleted_at, updated_at, note_id, expected_revision),
        )
    return cursor.rowcount


def list_note_views(
    conn: sqlite3.Connection,
    *,
    include_deleted: bool,
    limit: int,
    offset: int,
) -> list[sqlite3.Row]:
    clause = "" if include_deleted else " WHERE n.deleted_at IS NULL"
    return list(
        conn.execute(
            f"{_NOTE_VIEW_SELECT}{clause}"
            " ORDER BY n.updated_at DESC, n.id ASC LIMIT ? OFFSET ?;",
            (limit, offset),
        ).fetchall()
    )


def count_note_views(conn: sqlite3.Connection, *, include_deleted: bool) -> int:
    clause = "" if include_deleted else " AND deleted_at IS NULL"
    return int(
        conn.execute(f"SELECT COUNT(*) FROM notes WHERE 1 = 1{clause};").fetchone()[0]
    )


def list_note_revisions(conn: sqlite3.Connection, note_id: str) -> list[sqlite3.Row]:
    """Revision history, newest first. Read-only helper for the C wave."""
    return list(
        conn.execute(
            """
            SELECT note_id, revision, title, body_markdown, created_at
            FROM note_revisions
            WHERE note_id = ?
            ORDER BY revision DESC;
            """,
            (note_id,),
        ).fetchall()
    )
