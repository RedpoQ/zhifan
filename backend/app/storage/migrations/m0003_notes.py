"""0003: notes and their append-only revisions.

Semantics (plan §5.4, DESKTOP_V1_CONTRACTS §1.3/§4):

* a note has one stable domain id that never changes; folder moves, renames and
  links refer to that id, not to a path or a title;
* the body is Markdown and lives **only** in ``note_revisions``. ``notes`` keeps
  the pointer ``current_revision`` plus lifecycle timestamps, so there is exactly
  one source of truth for the text;
* revisions are an integer sequence per note, contiguous and append-only
  (``1, 2, 3, ...``). A save inserts a new row; the previous row is never
  updated or deleted - the triggers below reject both;
* deletion is soft: ``deleted_at`` is stamped and the history stays readable.
  A hard ``DELETE`` on either table is refused so a "delete" can never destroy
  the revision trail;
* every accepted write carries the idempotency key that produced it, unique
  across the domain. Replaying a request therefore finds the *same* revision
  instead of appending a second one; the fingerprint comparison that decides
  "same request" vs ``IDEMPOTENCY_CONFLICT`` belongs to
  ``app/services/note_service.py``.

Out of scope for this step (C wave): ``note_folders``, ``note_tags``,
``note_tag_relations``, ``note_goal_relations``, ``note_links`` and the FTS
index. They are separate tables and separate migrations; nothing here presumes
their shape.
"""
from __future__ import annotations

import sqlite3

from . import Migration

#: Tables this step creates, in dependency order. Exposed so schema tests can
#: assert the exact set of tables an upgrade adds instead of hardcoding it.
TABLES = ("notes", "note_revisions")

#: Title/body bounds are enforced by the service; the database only rejects the
#: states that would make the revision trail meaningless (empty title, a
#: revision gap, a rewrite of history).
STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS notes (
      id TEXT PRIMARY KEY NOT NULL CHECK(length(trim(id)) > 0),
      current_revision INTEGER NOT NULL
        CHECK(typeof(current_revision) = 'integer' AND current_revision >= 1),
      created_at TEXT NOT NULL CHECK(length(trim(created_at)) > 0),
      updated_at TEXT NOT NULL CHECK(length(trim(updated_at)) > 0),
      deleted_at TEXT CHECK(deleted_at IS NULL OR length(trim(deleted_at)) > 0)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS note_revisions (
      note_id TEXT NOT NULL,
      revision INTEGER NOT NULL
        CHECK(typeof(revision) = 'integer' AND revision >= 1),
      title TEXT NOT NULL CHECK(length(trim(title)) > 0),
      body_markdown TEXT NOT NULL DEFAULT '',
      idempotency_key TEXT
        CHECK(idempotency_key IS NULL OR length(trim(idempotency_key)) > 0),
      request_fingerprint TEXT
        CHECK(request_fingerprint IS NULL OR length(request_fingerprint) = 64),
      created_at TEXT NOT NULL CHECK(length(trim(created_at)) > 0),
      PRIMARY KEY (note_id, revision),
      FOREIGN KEY(note_id) REFERENCES notes(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
      UNIQUE (idempotency_key),
      CHECK((idempotency_key IS NULL) = (request_fingerprint IS NULL))
    )
    """,
    # Listing orders by "recently touched, active first"; the ledger keeps that
    # cheap without a full scan once a vault has a few thousand notes.
    """
    CREATE INDEX IF NOT EXISTS idx_notes_updated
    ON notes(deleted_at, updated_at DESC, id)
    """,
    # Append-only revision trail: a correction is a new row.
    """
    CREATE TRIGGER IF NOT EXISTS note_revisions_no_update
    BEFORE UPDATE ON note_revisions
    BEGIN SELECT RAISE(ABORT, 'note revision is append-only'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS note_revisions_no_delete
    BEFORE DELETE ON note_revisions
    BEGIN SELECT RAISE(ABORT, 'note revision is append-only'); END
    """,
    # A note needs at least one revision; a history with a hole is a bug, not a
    # state the rest of the system should ever have to render.
    """
    CREATE TRIGGER IF NOT EXISTS notes_insert_guard
    BEFORE INSERT ON notes
    BEGIN
      SELECT RAISE(ABORT, 'a note must start at revision 1')
        WHERE NEW.current_revision <> 1;
      SELECT RAISE(ABORT, 'note id already exists')
        WHERE EXISTS (SELECT 1 FROM notes WHERE id = NEW.id);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS notes_update_guard
    BEFORE UPDATE ON notes
    BEGIN
      SELECT RAISE(ABORT, 'note id is immutable')
        WHERE NEW.id <> OLD.id;
      SELECT RAISE(ABORT, 'note created_at is immutable')
        WHERE NEW.created_at <> OLD.created_at;
      SELECT RAISE(ABORT, 'note revision must advance by one')
        WHERE NEW.current_revision NOT IN (OLD.current_revision, OLD.current_revision + 1);
      SELECT RAISE(ABORT, 'deleted note cannot take a new revision')
        WHERE OLD.deleted_at IS NOT NULL AND NEW.current_revision <> OLD.current_revision;
      SELECT RAISE(ABORT, 'note revision row does not exist')
        WHERE NEW.current_revision <> OLD.current_revision
          AND NOT EXISTS (
            SELECT 1 FROM note_revisions
            WHERE note_id = NEW.id AND revision = NEW.current_revision
          );
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS notes_no_delete
    BEFORE DELETE ON notes
    BEGIN SELECT RAISE(ABORT, 'note history is append-only; soft delete instead'); END
    """,
    # Revisions are per note, contiguous, and never added to a deleted note.
    """
    CREATE TRIGGER IF NOT EXISTS note_revisions_insert_guard
    BEFORE INSERT ON note_revisions
    BEGIN
      SELECT RAISE(ABORT, 'note does not exist')
        WHERE NOT EXISTS (SELECT 1 FROM notes WHERE id = NEW.note_id);
      SELECT RAISE(ABORT, 'note is soft deleted')
        WHERE EXISTS (
          SELECT 1 FROM notes WHERE id = NEW.note_id AND deleted_at IS NOT NULL
        );
      SELECT RAISE(ABORT, 'note revision must be contiguous')
        WHERE NEW.revision <> (
          SELECT COALESCE(MAX(revision), 0) + 1 FROM note_revisions WHERE note_id = NEW.note_id
        );
      SELECT RAISE(ABORT, 'note idempotency key already used')
        WHERE NEW.idempotency_key IS NOT NULL
          AND EXISTS (
            SELECT 1 FROM note_revisions WHERE idempotency_key = NEW.idempotency_key
          );
    END
    """,
)


def apply(connection: sqlite3.Connection) -> None:
    """Create the notes tables. Runs inside the runner's transaction."""
    for statement in STATEMENTS:
        connection.execute(statement)


MIGRATION = Migration(version="0003_notes", name="notes", apply=apply)
