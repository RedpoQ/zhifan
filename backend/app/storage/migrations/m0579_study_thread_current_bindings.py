"""Keep the oldest currently resolvable thread for each material unit."""
from __future__ import annotations

import logging
import sqlite3

from . import Migration

TABLES = ("study_thread_current_bindings",)

logger = logging.getLogger(__name__)


def _json_id(value: str, path: str) -> str:
    # Legacy chunk and revision bindings were compared as strings by source_status.
    return f"""CASE json_type({value}, '{path}')
        WHEN 'true' THEN 'True'
        WHEN 'false' THEN 'False'
        ELSE CAST(json_extract({value}, '{path}') AS TEXT)
    END"""


def _source_key(key: str) -> str:
    path = f"$.{key}"
    return f"CASE WHEN json_type(source_json, '{path}') = 'text' THEN json_extract(source_json, '{path}') END"


# These are the persisted document bindings that study_thread_scope.source_status
# resolves as ready. SQLite also evaluates them on connections outside the app.
_READY_BINDINGS = f"""
CREATE VIEW IF NOT EXISTS study_thread_ready_bindings AS
SELECT t.id AS thread_id, t.created_at, t.source_document_id AS document_id,
       t.source_learning_unit_id AS learning_unit_id
  FROM study_threads AS t
  JOIN documents AS d ON d.id = t.source_document_id
  JOIN learning_units AS u ON u.id = t.source_learning_unit_id AND u.document_id = d.id
 WHERE t.deleted_at IS NULL
   AND json_type(t.source_json, '$.conversationId') IS NULL
   AND CASE WHEN t.source_content_revision_id IS NULL
       THEN u.content_revision_id IS NULL OR u.content_revision_id = COALESCE(d.current_content_revision_id, 'None')
       ELSE t.source_content_revision_id = COALESCE(d.current_content_revision_id, 'None')
         AND (u.content_revision_id IS NULL OR u.content_revision_id = t.source_content_revision_id)
       END
   AND (t.source_chunk_id IS NULL OR EXISTS (
       SELECT 1 FROM chunks AS c, json_each(
           CASE WHEN json_valid(u.source_refs_json) THEN
               CASE WHEN json_type(u.source_refs_json) = 'array' THEN u.source_refs_json END
           END
       ) AS ref
        WHERE c.id = t.source_chunk_id AND c.document_id = d.id
          AND {_json_id("CASE WHEN ref.type = 'object' THEN ref.value END", '$.chunkId')} = c.id
   ))
"""


def _refresh_bindings(scope: str) -> tuple[str, str]:
    return (
        f"DELETE FROM study_thread_current_bindings WHERE {scope}",
        f"""
        INSERT INTO study_thread_current_bindings (document_id, learning_unit_id, thread_id)
        SELECT document_id, learning_unit_id, thread_id FROM (
            SELECT document_id, learning_unit_id, thread_id,
                   row_number() OVER (
                       PARTITION BY document_id, learning_unit_id ORDER BY created_at, thread_id
                   ) AS position
              FROM study_thread_ready_bindings WHERE {scope}
        ) WHERE position = 1
        """,
    )


def _binding_trigger(
    conn: sqlite3.Connection,
    table: str,
    event: str,
    scope: str,
    *,
    guard: str = "",
) -> None:
    clear, refill = _refresh_bindings(scope)
    name = f"{table}_current_binding_{event.split()[0].lower()}"
    conn.execute(f"""
        CREATE TRIGGER IF NOT EXISTS {name} AFTER {event} ON {table}
        BEGIN
            {guard}
            {clear};
            {refill};
        END
    """)


def _install_triggers(conn: sqlite3.Connection) -> None:
    guard = """
        SELECT RAISE(ABORT, 'study_threads already has a current binding for this document and learning unit')
         WHERE NEW.explicit_start = 0 AND EXISTS (
             SELECT 1 FROM study_thread_ready_bindings AS ready
             JOIN study_thread_current_bindings USING (document_id, learning_unit_id)
             WHERE ready.thread_id = NEW.id
         );
    """
    for table, update_columns, scope in (
        (
            "study_threads", "source_json, deleted_at, created_at",
            "(document_id, learning_unit_id) = ({row}.source_document_id, {row}.source_learning_unit_id)",
        ),
        ("documents", "id, current_content_revision_id", "document_id = {row}.id"),
        (
            "learning_units", "id, document_id, content_revision_id, source_refs_json",
            "learning_unit_id = {row}.id",
        ),
        (
            "chunks", "id, document_id", """
            (document_id, learning_unit_id) IN (
                SELECT source_document_id, source_learning_unit_id
                FROM study_threads WHERE source_chunk_id = {row}.id AND deleted_at IS NULL
            )
            """,
        ),
    ):
        old_scope = scope.format(row="OLD")
        new_scope = scope.format(row="NEW")
        insert_guard = guard if table == "study_threads" else ""
        _binding_trigger(conn, table, "INSERT", new_scope, guard=insert_guard)
        _binding_trigger(conn, table, f"UPDATE OF {update_columns}", f"{old_scope} OR {new_scope}")
        _binding_trigger(conn, table, "DELETE", old_scope)

    # REPLACE can remove the old thread without firing its DELETE trigger.
    conn.execute("""
        CREATE TRIGGER IF NOT EXISTS study_threads_no_replace BEFORE INSERT ON study_threads
        WHEN EXISTS (SELECT 1 FROM study_threads WHERE id = NEW.id OR rowid = NEW.rowid)
        BEGIN SELECT RAISE(ABORT, 'study_threads cannot replace a stored thread'); END
    """)


def apply(conn: sqlite3.Connection) -> None:
    columns = {row[1] for row in conn.execute("PRAGMA table_xinfo(study_threads)")}
    for name, expression in (
        ("source_document_id", _source_key("documentId")),
        ("source_learning_unit_id", _source_key("learningUnitId")),
        ("source_chunk_id", _json_id("source_json", "$.chunkId")),
        ("source_content_revision_id", _json_id("source_json", "$.contentRevisionId")),
    ):
        if name not in columns:
            conn.execute(f"""
                ALTER TABLE study_threads ADD COLUMN {name} TEXT GENERATED ALWAYS AS ({expression})
            """)
    if "explicit_start" not in columns:
        conn.execute("""
            ALTER TABLE study_threads ADD COLUMN explicit_start INTEGER NOT NULL DEFAULT 0
            CHECK(explicit_start IN (0, 1))
        """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_study_threads_live_unit
        ON study_threads (source_document_id, source_learning_unit_id, created_at, id)
        WHERE deleted_at IS NULL
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_study_threads_live_chunk
        ON study_threads (source_chunk_id)
        WHERE deleted_at IS NULL AND source_chunk_id IS NOT NULL
    """)
    conn.execute(_READY_BINDINGS)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS study_thread_current_bindings (
            document_id TEXT NOT NULL,
            learning_unit_id TEXT NOT NULL,
            thread_id TEXT NOT NULL UNIQUE REFERENCES study_threads(id) ON DELETE CASCADE,
            PRIMARY KEY (document_id, learning_unit_id)
        )
    """)
    for statement in _refresh_bindings("1"):
        conn.execute(statement)
    for thread_id, kept_id in conn.execute("""
        SELECT ready.thread_id, current.thread_id
          FROM study_thread_ready_bindings AS ready
          JOIN study_thread_current_bindings AS current USING (document_id, learning_unit_id)
         WHERE ready.thread_id <> current.thread_id
         ORDER BY ready.created_at, ready.thread_id
    """):
        try:
            logger.warning(
                "%s study_threads id=%r retained without current binding; current thread id=%r",
                MIGRATION.version, thread_id, kept_id,
            )
        except Exception:
            continue
    _install_triggers(conn)


MIGRATION = Migration(
    version="0579_study_thread_current_bindings", name="study_thread_current_bindings", apply=apply,
)
