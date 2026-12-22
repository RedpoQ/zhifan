"""1186: one frozen reading location per note that was excerpted from material.

Why this is a table and not a column on an existing one:

* ``notes`` holds identity, the revision pointer and the lifecycle timestamps
  and nothing else (0003 keeps the text itself in ``note_revisions``); its
  ``notes_update_guard`` trigger only accepts a revision advance, so a second
  fact cannot ride along on that row;
* ``note_revisions`` is the append-only body trail. A source location is not a
  property of one revision - it survives every later save - and a column there
  would be written once per save, i.e. copied into history that never changes it;
* ``note_external_sources`` (0024) is a relation to ``external_learning_records``
  with a foreign key to that table and a ``(note_id, external_record_id)``
  primary key. A reading location has no such row to point at, and reusing that
  table would either break the foreign key or silently change what it means.

One row per note: the first version excerpts one block into one note, so a
second location for the same note is not a state this version may produce. Every
location field is required - a location without the revision it was read from
cannot be checked against the material and must not be stored at all.

The labels (``document_title`` / ``unit_title``) are frozen at excerpt time on
purpose: they are what the citation said, and they are the only way to name the
source once a reprocessed document no longer reads that revision. Whether the
location is *still* readable is derived on read from
``documents.current_content_revision_id`` and ``learning_units.content_revision_id``
(:func:`app.services.source_traceability.revision_is_readable`), never stored
here.

No foreign key to ``documents`` or ``learning_units``: a stored citation must
survive the removal of its target so the reader is told "来源已失效" instead of
losing the row (or blocking the delete of the document).
"""
from __future__ import annotations

import sqlite3

from . import Migration

TABLES = ("note_source_anchors",)

STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS note_source_anchors (
      note_id TEXT PRIMARY KEY NOT NULL
        REFERENCES notes(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
      document_id TEXT NOT NULL CHECK(length(trim(document_id)) > 0),
      learning_unit_id TEXT NOT NULL CHECK(length(trim(learning_unit_id)) > 0),
      content_revision_id TEXT NOT NULL CHECK(length(trim(content_revision_id)) > 0),
      block_id TEXT NOT NULL CHECK(length(trim(block_id)) > 0),
      char_start INTEGER NOT NULL
        CHECK(typeof(char_start) = 'integer' AND char_start >= 0),
      char_end INTEGER NOT NULL
        CHECK(typeof(char_end) = 'integer' AND char_end > char_start),
      quote TEXT NOT NULL CHECK(length(quote) > 0),
      chunk_ids_json TEXT NOT NULL DEFAULT '[]'
        CHECK(json_valid(chunk_ids_json) AND json_type(chunk_ids_json) = 'array'),
      page_number INTEGER CHECK(page_number IS NULL OR page_number >= 1),
      section TEXT CHECK(section IS NULL OR length(trim(section)) > 0),
      document_title TEXT NOT NULL DEFAULT '',
      unit_title TEXT NOT NULL DEFAULT '',
      created_at TEXT NOT NULL CHECK(length(trim(created_at)) > 0)
    )
    """,
    """
    CREATE TRIGGER IF NOT EXISTS note_source_anchors_no_update
    BEFORE UPDATE ON note_source_anchors
    BEGIN SELECT RAISE(ABORT, 'note source anchor is frozen'); END
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_note_source_anchors_document
    ON note_source_anchors(document_id, learning_unit_id)
    """,
)


def apply(connection: sqlite3.Connection) -> None:
    """Create the anchor table. Runs inside the runner's transaction."""
    for statement in STATEMENTS:
        connection.execute(statement)


MIGRATION = Migration(
    version="1186_note_source_anchors", name="note_source_anchors", apply=apply
)
