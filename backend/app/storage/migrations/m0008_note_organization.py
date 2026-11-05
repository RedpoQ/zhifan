"""0008: note organization (folders, tags, goal links) and the search index.

Semantics (plan §5.4, A16/A17, DESKTOP_V1_CONTRACTS §4):

* **folders carry no identity for notes.** ``notes.folder_id`` is a nullable
  organizational pointer; moving a note changes that column only. The note id,
  its revision and its text are untouched, so links and goal links survive a
  move by construction. "未整理" is not a row and not a hidden folder: it is the
  query ``folder_id IS NULL``, so there is exactly one representation of
  "unfiled" and nothing can drift out of sync with it;
* **a note has one body.** Tags and goals are relation tables keyed by
  ``note_id``; adding a second goal adds a second row in
  ``note_goal_relations``, never a second copy of the text;
* **deleting a folder never deletes a note.** The service moves its notes to
  "未整理" and soft-deletes the folder (the row stays for diagnostics and
  possible restore); the schema allows both, the ordering is the service's job;
* **deleting a tag never deletes a note.** Tag rows are cheap labels: the
  service removes the relations and then the tag (hard delete). No "deleted tag"
  state to leak into every query. Re-creating a tag with the same name is legal;
* folders are soft-deleted and sibling names are unique among *live* folders, so
  a name is reusable after a folder is deleted without ever having two live
  folders that render identically at the same level;
* goal links use the existing ``goals`` table (W5) with ``ON DELETE RESTRICT``:
  archiving a goal in that domain never cascades into notes, and a note's link
  to a vanished goal id is refused instead of silently dropped.

Search index
------------

``note_search_fts`` is an FTS5 **trigram** index over title + body.

Why trigram instead of the default ``unicode61``: ``unicode61`` treats a run of
CJK ideographs as a single token, so searching "二分查" inside "二分查找" matches
nothing (verified against the bundled SQLite). Trigram matches substrings for any
script, which is what a Chinese-first note vault needs. Limitation, documented
and handled by the service rather than hidden: trigram needs at least three
characters, so shorter queries take an explicit substring path instead of
reporting "no results".

Why the index is maintained by a trigger: the contract for this slice is "the
index is updated in the same save transaction". ``note_revisions`` is
append-only, so a single ``AFTER INSERT`` trigger can replace the note's index
row with the revision that was just written - there is no update or delete path
to keep in sync, and no window where a saved note is missing from search. The
index holds exactly one row per note (its current revision), and the existing
revisions are backfilled inside this same migration transaction.
"""
from __future__ import annotations

import sqlite3

from . import Migration

#: Tables this step creates, in dependency order, including the FTS5 virtual
#: table and the shadow tables SQLite creates for it (declared so schema tests
#: can assert "the upgrade added exactly the expected tables").
TABLES = (
    "note_folders",
    "note_tags",
    "note_tag_relations",
    "note_goal_relations",
    "note_search_fts",
    "note_search_fts_data",
    "note_search_fts_idx",
    "note_search_fts_content",
    "note_search_fts_docsize",
    "note_search_fts_config",
)

#: FTS5 tokenizer. Trigrams match substrings for CJK and punctuation, which
#: ``unicode61`` cannot do; the cost is a three-character minimum, handled in
#: ``note_service.search_notes``.
FTS_TOKENIZER = "trigram"

STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS note_folders (
      id TEXT PRIMARY KEY NOT NULL CHECK(length(trim(id)) > 0),
      name TEXT NOT NULL CHECK(length(trim(name)) > 0),
      parent_id TEXT,
      created_at TEXT NOT NULL CHECK(length(trim(created_at)) > 0),
      updated_at TEXT NOT NULL CHECK(length(trim(updated_at)) > 0),
      deleted_at TEXT CHECK(deleted_at IS NULL OR length(trim(deleted_at)) > 0),
      FOREIGN KEY(parent_id) REFERENCES note_folders(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
      CHECK(parent_id IS NULL OR parent_id <> id)
    )
    """,
    # Two live folders at the same level must not render identically. Deleted
    # folders are excluded so a name becomes reusable, and notes are never
    # rewritten when that happens.
    """
    CREATE UNIQUE INDEX IF NOT EXISTS uq_note_folders_sibling_name
    ON note_folders(COALESCE(parent_id, ''), name)
    WHERE deleted_at IS NULL
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_note_folders_parent
    ON note_folders(parent_id, name)
    """,
    """
    CREATE TRIGGER IF NOT EXISTS note_folders_no_self_parent_insert
    BEFORE INSERT ON note_folders
    BEGIN
      SELECT RAISE(ABORT, 'a folder cannot be its own parent')
        WHERE NEW.parent_id IS NOT NULL AND NEW.parent_id = NEW.id;
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS note_folders_no_self_parent_update
    BEFORE UPDATE ON note_folders
    BEGIN
      SELECT RAISE(ABORT, 'a folder cannot be its own parent')
        WHERE NEW.parent_id IS NOT NULL AND NEW.parent_id = NEW.id;
      SELECT RAISE(ABORT, 'folder id is immutable') WHERE NEW.id <> OLD.id;
      SELECT RAISE(ABORT, 'folder created_at is immutable')
        WHERE NEW.created_at <> OLD.created_at;
    END
    """,
    """
    CREATE TABLE IF NOT EXISTS note_tags (
      id TEXT PRIMARY KEY NOT NULL CHECK(length(trim(id)) > 0),
      name TEXT NOT NULL COLLATE NOCASE CHECK(length(trim(name)) > 0),
      created_at TEXT NOT NULL CHECK(length(trim(created_at)) > 0),
      UNIQUE (name)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS note_tag_relations (
      note_id TEXT NOT NULL,
      tag_id TEXT NOT NULL,
      created_at TEXT NOT NULL CHECK(length(trim(created_at)) > 0),
      PRIMARY KEY (note_id, tag_id),
      FOREIGN KEY(note_id) REFERENCES notes(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
      FOREIGN KEY(tag_id) REFERENCES note_tags(id) ON DELETE RESTRICT ON UPDATE RESTRICT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_note_tag_relations_tag
    ON note_tag_relations(tag_id, note_id)
    """,
    """
    CREATE TABLE IF NOT EXISTS note_goal_relations (
      note_id TEXT NOT NULL,
      goal_id TEXT NOT NULL CHECK(length(trim(goal_id)) > 0),
      created_at TEXT NOT NULL CHECK(length(trim(created_at)) > 0),
      PRIMARY KEY (note_id, goal_id),
      FOREIGN KEY(note_id) REFERENCES notes(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
      FOREIGN KEY(goal_id) REFERENCES goals(id) ON DELETE RESTRICT ON UPDATE RESTRICT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_note_goal_relations_goal
    ON note_goal_relations(goal_id, note_id)
    """,
)

#: Statements that depend on ``notes.folder_id``, so they run after the ALTER.
POST_COLUMN_STATEMENTS: tuple[str, ...] = (
    # "未整理" is `folder_id IS NULL`; the index makes that listing cheap without
    # inventing an "unfiled" folder row.
    """
    CREATE INDEX IF NOT EXISTS idx_notes_folder
    ON notes(folder_id, deleted_at, updated_at DESC)
    """,
    f"""
    CREATE VIRTUAL TABLE IF NOT EXISTS note_search_fts USING fts5(
      note_id UNINDEXED,
      revision UNINDEXED,
      title,
      body,
      tokenize='{FTS_TOKENIZER}'
    )
    """,
    # One index row per note: the trigger deletes the note's previous row and
    # inserts the revision that was just appended, inside the writer's
    # transaction. A rollback therefore rolls the index back with the revision.
    """
    CREATE TRIGGER IF NOT EXISTS note_search_fts_sync
    AFTER INSERT ON note_revisions
    BEGIN
      DELETE FROM note_search_fts WHERE note_id = NEW.note_id;
      INSERT INTO note_search_fts(note_id, revision, title, body)
      VALUES (NEW.note_id, NEW.revision, NEW.title, NEW.body_markdown);
    END
    """,
)

#: ``notes.folder_id`` is added by ALTER (0003 owns the table). Adding a column
#: with a REFERENCES clause is legal in SQLite as long as its default is NULL,
#: which is exactly what "unfiled" means.
_ADD_FOLDER_COLUMN = (
    "ALTER TABLE notes ADD COLUMN folder_id TEXT"
    " REFERENCES note_folders(id) ON DELETE RESTRICT ON UPDATE RESTRICT"
)

#: Backfill so a database that already had notes before this step is searchable
#: immediately, without a read-path write. Only the current revision of each
#: note is indexed, matching what the trigger maintains from now on; the
#: ``NOT EXISTS`` guard keeps re-running the step from duplicating rows.
_BACKFILL = """
INSERT INTO note_search_fts(note_id, revision, title, body)
SELECT r.note_id, r.revision, r.title, r.body_markdown
FROM note_revisions AS r
JOIN notes AS n ON n.id = r.note_id AND n.current_revision = r.revision
WHERE NOT EXISTS (
  SELECT 1 FROM note_search_fts AS f WHERE f.note_id = r.note_id
)
"""


def _column_names(connection: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}


def apply(connection: sqlite3.Connection) -> None:
    """Create the organization tables, the folder column and the search index."""
    for statement in STATEMENTS:
        connection.execute(statement)
    if "folder_id" not in _column_names(connection, "notes"):
        connection.execute(_ADD_FOLDER_COLUMN)
    for statement in POST_COLUMN_STATEMENTS:
        connection.execute(statement)
    connection.execute(_BACKFILL)


MIGRATION = Migration(version="0008_note_organization", name="note_organization", apply=apply)
