"""Let same-artifact edits append revisions for every stored artifact kind.

0576 made saved revisions immutable and forced a live artifact update to
advance its revision by exactly one after archiving the prior envelope. 0578
added a live-row guard whose field/archive checks still hold, but it whitelisted
only ``interactive_html`` for that update. A11 requires the same append-only
revision path for OpenUI cards and lessons too: the live envelope may change
title/document/raw/sources while identity fields stay fixed, the prior envelope
must already be archived under ``<id>@<revision>``, and saved rows stay
immutable. Recreating the one guard keeps all of those checks and drops only
the renderer-kind restriction. The legacy abort text stays verbatim so existing
assertions on the guard remain valid.
"""
from __future__ import annotations

import sqlite3

from . import Migration
from .m0578_state_invariants import ARCHIVE_SEPARATOR

GUARD = "artifacts_live_refresh_guard"
APPENDABLE_RENDERER_KINDS = ("interactive_html", "openui", "lesson")
ABORT_MESSAGE = (
    "a committed artifact is immutable except for an archived "
    "explainer refresh"
)


def apply(conn: sqlite3.Connection) -> None:
    kinds = ", ".join(f"'{kind}'" for kind in APPENDABLE_RENDERER_KINDS)
    conn.execute(f"DROP TRIGGER IF EXISTS {GUARD}")
    conn.execute(f"""
        CREATE TRIGGER {GUARD} BEFORE UPDATE ON artifacts
        WHEN COALESCE(instr(OLD.id, '{ARCHIVE_SEPARATOR}'), 0) = 0 AND (
            OLD.renderer_kind NOT IN ({kinds})
            OR NEW.revision <> OLD.revision + 1
            OR NEW.rowid IS NOT OLD.rowid
            OR NEW.id IS NOT OLD.id
            OR NEW.kind IS NOT OLD.kind
            OR NEW.renderer_kind IS NOT OLD.renderer_kind
            OR NEW.run_id IS NOT OLD.run_id
            OR NEW.schema_version IS NOT OLD.schema_version
            OR NEW.catalog_version IS NOT OLD.catalog_version
            OR NEW.ephemeral IS NOT OLD.ephemeral
            OR NEW.created_at IS NOT OLD.created_at
            OR NEW.practice_question_id IS NOT OLD.practice_question_id
            OR NEW.practice_choice_json IS NOT OLD.practice_choice_json
            OR NOT EXISTS (
                SELECT 1 FROM artifacts AS saved
                 WHERE saved.id = OLD.id || '{ARCHIVE_SEPARATOR}' || OLD.revision
                   AND saved.revision IS OLD.revision
                   AND saved.title IS OLD.title
                   AND saved.raw IS OLD.raw
                   AND saved.document_json IS OLD.document_json
                   AND saved.sources_json IS OLD.sources_json
                   AND saved.updated_at IS OLD.updated_at
                   AND saved.kind IS OLD.kind
                   AND saved.renderer_kind IS OLD.renderer_kind
                   AND saved.run_id IS OLD.run_id
                   AND saved.schema_version IS OLD.schema_version
                   AND saved.catalog_version IS OLD.catalog_version
                   AND saved.ephemeral IS OLD.ephemeral
                   AND saved.created_at IS OLD.created_at
                   AND saved.practice_question_id IS OLD.practice_question_id
                   AND saved.practice_choice_json IS OLD.practice_choice_json
            )
        )
        BEGIN SELECT RAISE(ABORT, '{ABORT_MESSAGE}'); END
    """)


MIGRATION = Migration(
    version="0876_artifact_revision_append",
    name="artifact_revision_append",
    apply=apply,
)
