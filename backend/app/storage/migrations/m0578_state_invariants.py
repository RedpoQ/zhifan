"""Enforce persisted state and retain committed receipts, reviews and artifacts.

Log invalid enum values before repair. The overwritten values are no longer
recoverable from SQLite.
"""
from __future__ import annotations

import logging
import sqlite3

from . import Migration
from .m0576_artifact_revision_cas import ARCHIVE_SEPARATOR

logger = logging.getLogger(__name__)

_DOCUMENT_STATUS = "{row}status IS NULL OR {row}status NOT IN ('processing', 'ready', 'failed')"
# Residual first-ingest rows follow the same chunk test as the frozen 0553 step.
_DOCUMENT_REPLACEMENT = """
    CASE WHEN status = 'parsed' AND EXISTS (
        SELECT 1 FROM chunks
        WHERE chunks.document_id = documents.id
          AND trim(chunks.content, char(9, 10, 11, 12, 13, 32)) <> ''
    ) THEN 'ready' ELSE 'failed' END
"""
_UNIT_STATUS = "{row}status IS NULL OR {row}status NOT IN ('active', 'hidden', 'merged')"
_AUTH_MODE = "{row}auth_mode NOT IN ('api_key', 'local_no_key', 'custom')"
_PROVIDER_SOURCE = "{row}source IS NULL OR {row}source NOT IN ('user', 'legacy_migration')"
_ACTIVITY_END = "({row}status IN ('completed', 'abandoned')) <> ({row}ended_at IS NOT NULL)"
_ACTIVE_STATES = "state IN ('queued', 'running', 'awaiting_confirmation')"


def _interrupt_duplicate_runs(conn: sqlite3.Connection) -> None:
    # No runtime can resume these rows across startup. Keep their event history.
    duplicate_runs = conn.execute(f"""
        SELECT id FROM agent_runs WHERE {_ACTIVE_STATES} AND conversation_id IN (
            SELECT conversation_id FROM agent_runs WHERE {_ACTIVE_STATES}
             GROUP BY conversation_id HAVING COUNT(*) > 1
        )
    """).fetchall()
    for (run_id,) in duplicate_runs:
        conn.execute("""
            UPDATE agent_runs
               SET state = 'interrupted', finish_reason = 'interrupted',
                   finished_at = strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now'),
                   updated_at = strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now'),
                   error_code = 'RUN_INTERRUPTED',
                   error_message = 'the application restarted while this run was active',
                   last_seq = max(last_seq, COALESCE(
                       (SELECT MAX(seq) FROM run_events WHERE run_id = agent_runs.id), 0
                   )) + CASE WHEN EXISTS (
                       SELECT 1 FROM run_events WHERE run_id = agent_runs.id AND type = 'terminal'
                   ) THEN 0 ELSE 1 END
             WHERE id = ?
        """, (run_id,))
        conn.execute("""
            INSERT INTO run_events (run_id, seq, type, timestamp, payload_json)
            SELECT id, last_seq, 'terminal', finished_at,
                   json_object('state', state, 'reason', 'restart',
                               'errorCode', error_code, 'errorMessage', error_message)
              FROM agent_runs
             WHERE id = ? AND NOT EXISTS (
                 SELECT 1 FROM run_events WHERE run_id = agent_runs.id AND type = 'terminal'
             )
        """, (run_id,))


def apply(conn: sqlite3.Connection) -> None:
    for table, column, replacement, invalid in (
        ("documents", "status", _DOCUMENT_REPLACEMENT, _DOCUMENT_STATUS),
        ("learning_units", "status", "'active'", _UNIT_STATUS),
        ("agent_providers", "auth_mode", "NULL", _AUTH_MODE),
        ("agent_providers", "source", "'user'", _PROVIDER_SOURCE),
        (
            "learning_activities", "ended_at",
            "CASE WHEN status IN ('completed', 'abandoned') THEN updated_at END", _ACTIVITY_END,
        ),
    ):
        where = invalid.format(row="")
        for row_id, old_value, new_value in conn.execute(
            f"SELECT id, {column}, {replacement} FROM {table} WHERE {where}"
        ):
            try:
                logger.warning(
                    "%s table=%s id=%r column=%s old=%r new=%r",
                    MIGRATION.version, table, row_id, column, old_value, new_value,
                )
            except Exception:
                # A failing log handler must not prevent the migration.
                continue
        conn.execute(f"UPDATE {table} SET {column} = {replacement} WHERE {where}")
        # Keep the foreign-key parent tables in place.
        for event in ("INSERT", "UPDATE"):
            conn.execute(f"""
                CREATE TRIGGER IF NOT EXISTS {table}_{column}_{event.lower()}_guard BEFORE {event} ON {table}
                WHEN {invalid.format(row='NEW.')}
                BEGIN SELECT RAISE(ABORT, 'invalid {table}.{column}'); END
            """)

    _interrupt_duplicate_runs(conn)

    # SQLite REPLACE can skip DELETE triggers when recursive_triggers is off.
    for table, conflict in (
        ("study_thread_receipts", "idempotency_key = NEW.idempotency_key"),
        ("fsrs_review_history", "id = NEW.id OR (card_id = NEW.card_id AND attempt_id = NEW.attempt_id)"),
        ("artifacts", "id = NEW.id"),
    ):
        conn.execute(f"""
            CREATE TRIGGER IF NOT EXISTS {table}_no_replace BEFORE INSERT ON {table}
            WHEN EXISTS (SELECT 1 FROM {table} WHERE rowid = NEW.rowid OR {conflict})
            BEGIN SELECT RAISE(ABORT, '{table} cannot replace committed rows'); END
        """)
    for event in ("UPDATE", "DELETE"):
        conn.execute(f"""
            CREATE TRIGGER IF NOT EXISTS fsrs_review_history_no_{event.lower()} BEFORE {event} ON fsrs_review_history
            BEGIN SELECT RAISE(ABORT, 'fsrs_review_history is immutable'); END
        """)
    live_artifact = f"COALESCE(instr(OLD.id, '{ARCHIVE_SEPARATOR}'), 0) = 0"
    conn.execute(f"""
        CREATE TRIGGER IF NOT EXISTS artifacts_live_no_delete BEFORE DELETE ON artifacts
        WHEN {live_artifact}
        BEGIN SELECT RAISE(ABORT, 'a committed artifact cannot be deleted'); END
    """)
    conn.execute(f"""
        CREATE TRIGGER IF NOT EXISTS artifacts_live_refresh_guard BEFORE UPDATE ON artifacts
        WHEN {live_artifact} AND (
            OLD.renderer_kind <> 'interactive_html' OR NEW.revision <> OLD.revision + 1
            OR NEW.rowid IS NOT OLD.rowid OR NEW.id IS NOT OLD.id OR NEW.kind IS NOT OLD.kind
            OR NEW.renderer_kind IS NOT OLD.renderer_kind OR NEW.run_id IS NOT OLD.run_id
            OR NEW.schema_version IS NOT OLD.schema_version
            OR NEW.catalog_version IS NOT OLD.catalog_version
            OR NEW.ephemeral IS NOT OLD.ephemeral OR NEW.created_at IS NOT OLD.created_at
            OR NEW.practice_question_id IS NOT OLD.practice_question_id
            OR NEW.practice_choice_json IS NOT OLD.practice_choice_json
            OR NOT EXISTS (
                SELECT 1 FROM artifacts AS saved
                 WHERE saved.id = OLD.id || '{ARCHIVE_SEPARATOR}' || OLD.revision
                   AND saved.revision IS OLD.revision AND saved.title IS OLD.title
                   AND saved.raw IS OLD.raw AND saved.document_json IS OLD.document_json
                   AND saved.sources_json IS OLD.sources_json AND saved.updated_at IS OLD.updated_at
                   AND saved.kind IS OLD.kind AND saved.renderer_kind IS OLD.renderer_kind
                   AND saved.run_id IS OLD.run_id AND saved.schema_version IS OLD.schema_version
                   AND saved.catalog_version IS OLD.catalog_version
                   AND saved.ephemeral IS OLD.ephemeral AND saved.created_at IS OLD.created_at
                   AND saved.practice_question_id IS OLD.practice_question_id
                   AND saved.practice_choice_json IS OLD.practice_choice_json
            )
        )
        BEGIN SELECT RAISE(ABORT, 'a committed artifact is immutable except for an archived explainer refresh'); END
    """)
    conn.execute(f"""
        CREATE UNIQUE INDEX IF NOT EXISTS uq_agent_runs_active_conversation
        ON agent_runs(conversation_id) WHERE {_ACTIVE_STATES}
    """)


MIGRATION = Migration(
    version="0578_state_invariants", name="state_invariants", apply=apply,
)
