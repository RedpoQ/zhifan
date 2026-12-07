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
#: their context instead of guessing from a NULL title. ``folder_id`` is the
#: organizational pointer only: NULL means "未整理" (there is no unfiled row).
_NOTE_VIEW_SELECT = """
SELECT n.id AS id,
       n.current_revision AS current_revision,
       n.created_at AS created_at,
       n.updated_at AS updated_at,
       n.deleted_at AS deleted_at,
       n.folder_id AS folder_id,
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
    folder_id: str | None = None,
    unfiled: bool = False,
) -> list[sqlite3.Row]:
    """Current-revision projections, newest first.

    ``unfiled`` is the "未整理" listing and means ``folder_id IS NULL``: one
    definition, no synthetic folder row. ``folder_id`` and ``unfiled`` are
    mutually exclusive (the service enforces it).
    """
    where: list[str] = []
    params: list[object] = []
    if not include_deleted:
        where.append("n.deleted_at IS NULL")
    if unfiled:
        where.append("n.folder_id IS NULL")
    elif folder_id is not None:
        where.append("n.folder_id = ?")
        params.append(folder_id)
    clause = f" WHERE {' AND '.join(where)}" if where else ""
    return list(
        conn.execute(
            f"{_NOTE_VIEW_SELECT}{clause}"
            " ORDER BY n.updated_at DESC, n.id ASC LIMIT ? OFFSET ?;",
            (*params, limit, offset),
        ).fetchall()
    )


def count_note_views(
    conn: sqlite3.Connection,
    *,
    include_deleted: bool,
    folder_id: str | None = None,
    unfiled: bool = False,
) -> int:
    where: list[str] = []
    params: list[object] = []
    if not include_deleted:
        where.append("deleted_at IS NULL")
    if unfiled:
        where.append("folder_id IS NULL")
    elif folder_id is not None:
        where.append("folder_id = ?")
        params.append(folder_id)
    clause = f" WHERE {' AND '.join(where)}" if where else ""
    return int(
        conn.execute(f"SELECT COUNT(*) FROM notes{clause};", tuple(params)).fetchone()[0]
    )


def count_notes_per_folder(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Live note counts grouped by ``folder_id`` (NULL = 未整理)."""
    return list(
        conn.execute(
            """
            SELECT folder_id, COUNT(*) AS note_count
            FROM notes
            WHERE deleted_at IS NULL
            GROUP BY folder_id;
            """
        ).fetchall()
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


# ---------------------------------------------------------------------------
# Folders
# ---------------------------------------------------------------------------


def insert_note_folder(
    conn: sqlite3.Connection,
    *,
    id: str,
    name: str,
    parent_id: str | None,
    created_at: str,
    updated_at: str,
) -> None:
    conn.execute(
        """
        INSERT INTO note_folders (id, name, parent_id, created_at, updated_at, deleted_at)
        VALUES (?, ?, ?, ?, ?, NULL);
        """,
        (id, name, parent_id, created_at, updated_at),
    )


def get_note_folder(conn: sqlite3.Connection, folder_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM note_folders WHERE id = ?;", (folder_id,)
    ).fetchone()


def find_live_note_folder_by_name(
    conn: sqlite3.Connection, *, name: str, parent_id: str | None
) -> sqlite3.Row | None:
    """A live sibling with this name, if any (deleted folders do not block reuse)."""
    return conn.execute(
        """
        SELECT * FROM note_folders
        WHERE name = ? AND deleted_at IS NULL
          AND COALESCE(parent_id, '') = COALESCE(?, '');
        """,
        (name, parent_id),
    ).fetchone()


def list_note_folders(
    conn: sqlite3.Connection, *, include_deleted: bool = False
) -> list[sqlite3.Row]:
    clause = "" if include_deleted else " WHERE deleted_at IS NULL"
    return list(
        conn.execute(
            f"SELECT * FROM note_folders{clause} ORDER BY COALESCE(parent_id, ''), name, id;"
        ).fetchall()
    )


def list_child_folder_ids(conn: sqlite3.Connection, folder_id: str) -> list[str]:
    return [
        row["id"]
        for row in conn.execute(
            "SELECT id FROM note_folders WHERE parent_id = ? AND deleted_at IS NULL;",
            (folder_id,),
        )
    ]


def rename_note_folder(
    conn: sqlite3.Connection, *, folder_id: str, name: str, updated_at: str
) -> int:
    cursor = conn.execute(
        """
        UPDATE note_folders
        SET name = ?, updated_at = ?
        WHERE id = ? AND deleted_at IS NULL;
        """,
        (name, updated_at, folder_id),
    )
    return cursor.rowcount


def soft_delete_note_folder(
    conn: sqlite3.Connection, *, folder_id: str, deleted_at: str, updated_at: str
) -> int:
    cursor = conn.execute(
        """
        UPDATE note_folders
        SET deleted_at = ?, updated_at = ?
        WHERE id = ? AND deleted_at IS NULL;
        """,
        (deleted_at, updated_at, folder_id),
    )
    return cursor.rowcount


def clear_folder_for_notes(conn: sqlite3.Connection, folder_id: str) -> int:
    """Move every *live* note in a folder to "未整理" (``folder_id = NULL``).

    Not part of a note's content, so ``updated_at`` stays as it is. A soft-deleted
    note keeps its link and is not counted, so the count is "live notes moved" (#576).
    """
    cursor = conn.execute(
        "UPDATE notes SET folder_id = NULL WHERE folder_id = ? AND deleted_at IS NULL;", (folder_id,)
    )
    return cursor.rowcount


def set_note_folder(
    conn: sqlite3.Connection, *, note_id: str, folder_id: str | None
) -> int:
    cursor = conn.execute(
        "UPDATE notes SET folder_id = ? WHERE id = ?;", (folder_id, note_id)
    )
    return cursor.rowcount


# ---------------------------------------------------------------------------
# Tags
# ---------------------------------------------------------------------------


def insert_note_tag(
    conn: sqlite3.Connection, *, id: str, name: str, created_at: str
) -> None:
    conn.execute(
        "INSERT INTO note_tags (id, name, created_at) VALUES (?, ?, ?);",
        (id, name, created_at),
    )


def get_note_tag(conn: sqlite3.Connection, tag_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM note_tags WHERE id = ?;", (tag_id,)).fetchone()


def find_note_tag_by_name(conn: sqlite3.Connection, name: str) -> sqlite3.Row | None:
    """Name lookup is case-insensitive through the column's NOCASE collation."""
    return conn.execute("SELECT * FROM note_tags WHERE name = ?;", (name,)).fetchone()


def list_note_tags(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return list(conn.execute("SELECT * FROM note_tags ORDER BY name, id;").fetchall())


def delete_note_tag(conn: sqlite3.Connection, tag_id: str) -> int:
    return conn.execute("DELETE FROM note_tags WHERE id = ?;", (tag_id,)).rowcount


def link_note_tag(
    conn: sqlite3.Connection, *, note_id: str, tag_id: str, created_at: str
) -> None:
    conn.execute(
        """
        INSERT INTO note_tag_relations (note_id, tag_id, created_at)
        VALUES (?, ?, ?)
        ON CONFLICT(note_id, tag_id) DO NOTHING;
        """,
        (note_id, tag_id, created_at),
    )


def unlink_note_tag(conn: sqlite3.Connection, *, note_id: str, tag_id: str) -> int:
    return conn.execute(
        "DELETE FROM note_tag_relations WHERE note_id = ? AND tag_id = ?;",
        (note_id, tag_id),
    ).rowcount


def clear_note_tag_relations(conn: sqlite3.Connection, note_id: str) -> int:
    return conn.execute(
        "DELETE FROM note_tag_relations WHERE note_id = ?;", (note_id,)
    ).rowcount


def count_tag_relations(conn: sqlite3.Connection, tag_id: str) -> int:
    return int(
        conn.execute(
            "SELECT COUNT(*) FROM note_tag_relations WHERE tag_id = ?;", (tag_id,)
        ).fetchone()[0]
    )


def count_tag_relations_per_tag(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            """
            SELECT r.tag_id AS tag_id, COUNT(*) AS note_count
            FROM note_tag_relations AS r
            JOIN notes AS n ON n.id = r.note_id AND n.deleted_at IS NULL
            GROUP BY r.tag_id;
            """
        ).fetchall()
    )


def list_note_tags_of(conn: sqlite3.Connection, note_id: str) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            """
            SELECT t.id AS id, t.name AS name
            FROM note_tag_relations AS r
            JOIN note_tags AS t ON t.id = r.tag_id
            WHERE r.note_id = ?
            ORDER BY t.name, t.id;
            """,
            (note_id,),
        ).fetchall()
    )


def list_tags_for_notes(
    conn: sqlite3.Connection, note_ids: list[str]
) -> dict[str, list[dict[str, str]]]:
    """Batch tag lookup for a listing (one query, not one per note)."""
    if not note_ids:
        return {}
    placeholders = ", ".join("?" for _ in note_ids)
    rows = conn.execute(
        f"""
        SELECT r.note_id AS note_id, t.id AS id, t.name AS name
        FROM note_tag_relations AS r
        JOIN note_tags AS t ON t.id = r.tag_id
        WHERE r.note_id IN ({placeholders})
        ORDER BY t.name, t.id;
        """,
        tuple(note_ids),
    ).fetchall()
    grouped: dict[str, list[dict[str, str]]] = {note_id: [] for note_id in note_ids}
    for row in rows:
        grouped[row["note_id"]].append({"id": row["id"], "name": row["name"]})
    return grouped


# ---------------------------------------------------------------------------
# Goal links (many relations, one body)
# ---------------------------------------------------------------------------


def link_note_goal(
    conn: sqlite3.Connection, *, note_id: str, goal_id: str, created_at: str
) -> None:
    conn.execute(
        """
        INSERT INTO note_goal_relations (note_id, goal_id, created_at)
        VALUES (?, ?, ?)
        ON CONFLICT(note_id, goal_id) DO NOTHING;
        """,
        (note_id, goal_id, created_at),
    )


def unlink_note_goal(conn: sqlite3.Connection, *, note_id: str, goal_id: str) -> int:
    return conn.execute(
        "DELETE FROM note_goal_relations WHERE note_id = ? AND goal_id = ?;",
        (note_id, goal_id),
    ).rowcount


def clear_note_goal_relations(conn: sqlite3.Connection, note_id: str) -> int:
    return conn.execute(
        "DELETE FROM note_goal_relations WHERE note_id = ?;", (note_id,)
    ).rowcount


def list_note_goal_ids(conn: sqlite3.Connection, note_id: str) -> list[str]:
    return [
        row["goal_id"]
        for row in conn.execute(
            "SELECT goal_id FROM note_goal_relations WHERE note_id = ? ORDER BY goal_id;",
            (note_id,),
        )
    ]


def list_goal_ids_for_notes(
    conn: sqlite3.Connection, note_ids: list[str]
) -> dict[str, list[str]]:
    if not note_ids:
        return {}
    placeholders = ", ".join("?" for _ in note_ids)
    rows = conn.execute(
        f"""
        SELECT note_id, goal_id
        FROM note_goal_relations
        WHERE note_id IN ({placeholders})
        ORDER BY goal_id;
        """,
        tuple(note_ids),
    ).fetchall()
    grouped: dict[str, list[str]] = {note_id: [] for note_id in note_ids}
    for row in rows:
        grouped[row["note_id"]].append(row["goal_id"])
    return grouped


def count_notes_linked_to_goal(conn: sqlite3.Connection, goal_id: str) -> int:
    return int(
        conn.execute(
            """
            SELECT COUNT(*) FROM note_goal_relations AS r
            JOIN notes AS n ON n.id = r.note_id AND n.deleted_at IS NULL
            WHERE r.goal_id = ?;
            """,
            (goal_id,),
        ).fetchone()[0]
    )


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------

#: Search joins the index to the note it belongs to. The index holds one row per
#: note (its current revision), and the join `revision = current_revision` keeps
#: that honest even if an older build left a stale row behind. Deleted notes are
#: excluded here, not by deleting index rows, so a future restore needs no
#: re-indexing.
_SEARCH_SELECT = """
SELECT f.note_id AS note_id,
       f.revision AS revision,
       r.title AS title,
       r.body_markdown AS body_markdown,
       n.folder_id AS folder_id,
       n.updated_at AS updated_at
FROM note_search_fts AS f
JOIN notes AS n ON n.id = f.note_id AND n.current_revision = f.revision
JOIN note_revisions AS r ON r.note_id = f.note_id AND r.revision = f.revision
"""


def search_notes_fts(
    conn: sqlite3.Connection, match_query: str, *, limit: int, offset: int
) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            """
            SELECT note_id, revision, title, body_markdown, folder_id, updated_at, score
            FROM (
              SELECT f.note_id AS note_id,
                     f.revision AS revision,
                     r.title AS title,
                     r.body_markdown AS body_markdown,
                     n.folder_id AS folder_id,
                     n.updated_at AS updated_at,
                     bm25(note_search_fts) AS score
              FROM note_search_fts AS f
              JOIN notes AS n ON n.id = f.note_id AND n.current_revision = f.revision
              JOIN note_revisions AS r ON r.note_id = f.note_id AND r.revision = f.revision
              WHERE note_search_fts MATCH ? AND n.deleted_at IS NULL
            )
            ORDER BY score ASC, updated_at DESC, note_id ASC
            LIMIT ? OFFSET ?;
            """,
            (match_query, limit, offset),
        ).fetchall()
    )


def count_notes_fts(conn: sqlite3.Connection, match_query: str) -> int:
    return int(
        conn.execute(
            """
            SELECT COUNT(*)
            FROM note_search_fts AS f
            JOIN notes AS n ON n.id = f.note_id AND n.current_revision = f.revision
            WHERE note_search_fts MATCH ? AND n.deleted_at IS NULL;
            """,
            (match_query,),
        ).fetchone()[0]
    )


def search_notes_like(
    conn: sqlite3.Connection, pattern: str, *, limit: int, offset: int
) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            f"""
            {_SEARCH_SELECT}
            WHERE n.deleted_at IS NULL
              AND (r.title LIKE ? ESCAPE '\\' OR r.body_markdown LIKE ? ESCAPE '\\')
            ORDER BY n.updated_at DESC, n.id ASC
            LIMIT ? OFFSET ?;
            """,
            (pattern, pattern, limit, offset),
        ).fetchall()
    )


def count_notes_like(conn: sqlite3.Connection, pattern: str) -> int:
    return int(
        conn.execute(
            f"""
            SELECT COUNT(*) FROM ({_SEARCH_SELECT}
              WHERE n.deleted_at IS NULL
                AND (r.title LIKE ? ESCAPE '\\' OR r.body_markdown LIKE ? ESCAPE '\\'));
            """,
            (pattern, pattern),
        ).fetchone()[0]
    )


# ---------------------------------------------------------------------------
# External source references
# ---------------------------------------------------------------------------


def external_record_exists(conn: sqlite3.Connection, record_id: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM external_learning_records WHERE id = ?;", (record_id,)
    ).fetchone() is not None


def link_note_external_source(conn: sqlite3.Connection, *, note_id: str, record_id: str) -> int:
    return conn.execute(
        """
        INSERT INTO note_external_sources (note_id, external_record_id) VALUES (?, ?)
        ON CONFLICT(note_id, external_record_id) DO NOTHING;
        """,
        (note_id, record_id),
    ).rowcount


def unlink_note_external_source(conn: sqlite3.Connection, *, note_id: str, record_id: str) -> int:
    return conn.execute(
        "DELETE FROM note_external_sources WHERE note_id = ? AND external_record_id = ?;",
        (note_id, record_id),
    ).rowcount


def list_note_external_sources(conn: sqlite3.Connection, note_id: str) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT s.external_record_id, r.id IS NOT NULL AS available
        FROM note_external_sources AS s
        LEFT JOIN external_learning_records AS r ON r.id = s.external_record_id
        WHERE s.note_id = ?
        ORDER BY s.external_record_id;
        """,
        (note_id,),
    ).fetchall()


# ---------------------------------------------------------------------------
# Links
# ---------------------------------------------------------------------------

#: One link row joined to what it points at. ``deleted_at`` is returned rather
#: than stored, so "the target was deleted" can never go stale.
_LINK_SELECT = """
SELECT l.source_note_id AS source_note_id,
       l.label AS label,
       l.source_revision AS source_revision,
       l.target_note_id AS target_note_id,
       l.resolution AS resolution,
       l.candidate_note_ids AS candidate_note_ids,
       l.created_at AS created_at,
       t.title AS target_title,
       tn.current_revision AS target_revision,
       tn.deleted_at AS target_deleted_at
FROM note_links AS l
LEFT JOIN notes AS tn ON tn.id = l.target_note_id
LEFT JOIN note_revisions AS t
  ON t.note_id = tn.id AND t.revision = tn.current_revision
"""


def clear_note_links(conn: sqlite3.Connection, note_id: str) -> int:
    """Drop the link set derived from a note's previous revision."""
    return conn.execute(
        "DELETE FROM note_links WHERE source_note_id = ?;", (note_id,)
    ).rowcount


def insert_note_link(
    conn: sqlite3.Connection,
    *,
    source_note_id: str,
    label: str,
    source_revision: int,
    target_note_id: str | None,
    resolution: str,
    candidate_note_ids: str,
    created_at: str,
) -> None:
    conn.execute(
        """
        INSERT INTO note_links (
          source_note_id, label, source_revision, target_note_id, resolution,
          candidate_note_ids, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?);
        """,
        (
            source_note_id,
            label,
            source_revision,
            target_note_id,
            resolution,
            candidate_note_ids,
            created_at,
        ),
    )


def find_notes_by_title(
    conn: sqlite3.Connection, title: str, *, include_deleted: bool = False
) -> list[sqlite3.Row]:
    """Notes whose current revision carries exactly this title.

    More than one *live* row means the title is ambiguous - the caller must not
    pick the first one (A17). ``include_deleted`` lets the resolver recognise
    "this link used to point at a note that was deleted", so a re-save keeps the
    broken-link hint instead of degrading it to "never existed".
    """
    clause = "" if include_deleted else " AND n.deleted_at IS NULL"
    return list(
        conn.execute(
            f"""
            SELECT n.id AS id, r.title AS title, n.updated_at AS updated_at,
                   n.deleted_at AS deleted_at
            FROM notes AS n
            JOIN note_revisions AS r
              ON r.note_id = n.id AND r.revision = n.current_revision
            WHERE r.title = ?{clause}
            ORDER BY n.updated_at DESC, n.id ASC;
            """,
            (title,),
        ).fetchall()
    )


def list_note_link_rows(conn: sqlite3.Connection, note_id: str) -> list[sqlite3.Row]:
    """Outgoing links of a note's *current* revision, in label order."""
    return list(
        conn.execute(
            f"""
            {_LINK_SELECT}
            JOIN notes AS sn ON sn.id = l.source_note_id
            WHERE l.source_note_id = ? AND l.source_revision = sn.current_revision
            ORDER BY l.label ASC;
            """,
            (note_id,),
        ).fetchall()
    )


def list_backlink_rows(conn: sqlite3.Connection, note_id: str) -> list[sqlite3.Row]:
    """Notes whose current revision links here; stale rows and deleted sources excluded."""
    return list(
        conn.execute(
            """
            SELECT l.source_note_id AS source_note_id,
                   l.label AS label,
                   l.source_revision AS source_revision,
                   l.created_at AS created_at,
                   s.title AS source_title,
                   n.current_revision AS source_revision_current,
                   n.updated_at AS source_updated_at
            FROM note_links AS l
            JOIN notes AS n ON n.id = l.source_note_id AND n.deleted_at IS NULL
            JOIN note_revisions AS s
              ON s.note_id = n.id AND s.revision = n.current_revision
            WHERE l.target_note_id = ?
              AND l.source_revision = n.current_revision
              AND l.source_note_id <> ?
            ORDER BY n.updated_at DESC, l.source_note_id ASC, l.label ASC;
            """,
            (note_id, note_id),
        ).fetchall()
    )


def count_backlinks(conn: sqlite3.Connection, note_id: str) -> int:
    return int(
        conn.execute(
            """
            SELECT COUNT(*)
            FROM note_links AS l
            JOIN notes AS n ON n.id = l.source_note_id AND n.deleted_at IS NULL
            WHERE l.target_note_id = ?
              AND l.source_revision = n.current_revision
              AND l.source_note_id <> ?;
            """,
            (note_id, note_id),
        ).fetchone()[0]
    )
