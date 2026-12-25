"""Count a pointer at a unit's retained revision as still locatable (#611).

Reprocessing rebuilds a document's readable material and moves
``documents.current_content_revision_id`` forward, while the chapters a reader
already has keep their own ``learning_units.content_revision_id`` and stay
readable from the retained sidecars (#414). Eligibility to be opened is
therefore "this revision's material is still readable", not "this is the
document's newest revision".

The fact this step reads is the existing retention evidence — the one
``document_ingestion._candidate_is_referenced`` keeps a revision's sidecars with
and ``source_traceability.get_chunk_sources`` accepts: a revision is readable
while it is the document's ``current_content_revision_id``, or while a
``learning_units`` row of that document still names it in
``content_revision_id``. No new table, column or sidecar rule is introduced.

``study_thread_locatable_revisions`` states that fact once per (document, unit):
``content_revision_id`` is the revision a pointer to that unit may name — the
unit's own retained revision, or the document's own when the unit names none —
and ``names_document_revision`` is what lets a pointer stored before revisions
existed be re-anchored. ``study_thread_ready_bindings`` is 0579's thread-keyed
projection with its readiness expression replaced; its triggers, the projection
table and the singleton selection stay exactly as that step defined them, and
the bindings are recomputed once so a unit whose thread became ready again gets
its binding back.

Two views, not one, on purpose: a pointer-shaped view would have to enumerate
every (unit, paragraph) shape, and SQLite cannot flatten that into the join
0579's triggers run. Measured at 800 units x 6 paragraphs x 40 threads, that
shape costs 2.4 ms per thread write and 3.2 ms per document revision change,
against 0.05 / 0.26 ms for the shape below (0579 itself: 0.08 / 0.32 ms). The
paragraph dimension therefore stays in the bindings view, where it is evaluated
per stored thread, exactly as 0579 wrote it.
"""
from __future__ import annotations

import sqlite3

from . import Migration

VIEWS = ("study_thread_ready_bindings", "study_thread_locatable_revisions")

# Legacy chunk ids were compared as strings by source_status; this repeats the
# frozen 0579 coercion verbatim, per the convention for copied step bodies (see
# 0578 on the frozen 0553 chunk test).
_CHUNK_ID = """CASE json_type({value}, '$.chunkId')
        WHEN 'true' THEN 'True'
        WHEN 'false' THEN 'False'
        ELSE CAST(json_extract({value}, '$.chunkId') AS TEXT)
    END"""

_LOCATABLE_REVISIONS = """
CREATE VIEW study_thread_locatable_revisions AS
SELECT d.id AS document_id, u.id AS learning_unit_id,
       COALESCE(u.content_revision_id, d.current_content_revision_id) AS content_revision_id,
       CASE WHEN u.content_revision_id IS NULL
              OR u.content_revision_id = d.current_content_revision_id
            THEN 1 ELSE 0 END AS names_document_revision,
       u.source_refs_json AS source_refs_json
  FROM documents AS d
  JOIN learning_units AS u ON u.document_id = d.id
"""

_READY_BINDINGS = f"""
CREATE VIEW study_thread_ready_bindings AS
SELECT t.id AS thread_id, t.created_at, t.source_document_id AS document_id,
       t.source_learning_unit_id AS learning_unit_id
  FROM study_threads AS t
  JOIN study_thread_locatable_revisions AS r
    ON r.document_id = t.source_document_id
   AND r.learning_unit_id = t.source_learning_unit_id
   AND (r.content_revision_id IS t.source_content_revision_id
        OR (t.source_content_revision_id IS NULL AND r.names_document_revision = 1))
 WHERE t.deleted_at IS NULL
   AND json_type(t.source_json, '$.conversationId') IS NULL
   AND (t.source_chunk_id IS NULL OR EXISTS (
       SELECT 1 FROM chunks AS c, json_each(
           CASE WHEN json_valid(r.source_refs_json) THEN
               CASE WHEN json_type(r.source_refs_json) = 'array' THEN r.source_refs_json END
           END
       ) AS ref
        WHERE c.id = t.source_chunk_id AND c.document_id = t.source_document_id
          AND {_CHUNK_ID.format(value="CASE WHEN ref.type = 'object' THEN ref.value END")} = c.id
   ))
"""

# One current binding per material unit, oldest ready thread first: the 0579
# selection, replayed so the new readiness expression takes effect immediately.
_REFRESH_ALL_BINDINGS = """
INSERT INTO study_thread_current_bindings (document_id, learning_unit_id, thread_id)
SELECT document_id, learning_unit_id, thread_id FROM (
    SELECT document_id, learning_unit_id, thread_id,
           row_number() OVER (
               PARTITION BY document_id, learning_unit_id ORDER BY created_at, thread_id
           ) AS position
      FROM study_thread_ready_bindings
) WHERE position = 1
"""


def apply(conn: sqlite3.Connection) -> None:
    for view in VIEWS:
        conn.execute(f"DROP VIEW IF EXISTS {view}")
    conn.execute(_LOCATABLE_REVISIONS)
    conn.execute(_READY_BINDINGS)
    conn.execute("DELETE FROM study_thread_current_bindings")
    conn.execute(_REFRESH_ALL_BINDINGS)


MIGRATION = Migration(
    version="0580_retained_revision_bindings", name="retained_revision_bindings", apply=apply,
)
