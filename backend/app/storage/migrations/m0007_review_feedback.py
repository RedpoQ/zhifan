"""0007: review response feedback and the teaching-segment draft reference.

Semantics (plan §5.5, W6-05 / W6-06):

* a response holds the learner's actual words plus an optional **self**
  assessment. That assessment is a ``user_report``; it is never a correctness
  verdict and never becomes mastery;
* a **model** (or an explicit user) judgement is a *separate* fact stored in
  ``review_response_feedback``, with its own ``source_type`` and an optional
  ``verdict``. Keeping them in different rows is what makes "self-report vs
  automatic judgement" separable in the UI instead of a single blended score;
* feedback is append-only: a correction is a new row, the old one is never
  rewritten. ``dedupe_key`` makes a retried write return the same row instead of
  a second judgement;
* ``review_teaching_segments.draft_ref`` remembers *where the answer draft
  lives* while the learner is in the teaching detour. It is an opaque client
  key (the draft itself stays in the workspace draft store), so returning from
  teaching restores the same session, the same activity link and the same
  draft reference;
* nothing here writes ``weakness_items`` / ``review_tasks``, and no column can
  express "mastered".

This step adds one table and one nullable column. The runner owns the single
``BEGIN IMMEDIATE`` and the ``PRAGMA foreign_key_check``; the column is added
idempotently so a manual re-apply cannot fail on a duplicate column.
"""
from __future__ import annotations

import sqlite3

from . import Migration

FEEDBACK_SOURCE_TYPES = ("model_inference", "user_report")
FEEDBACK_VERDICTS = ("correct", "partial", "wrong", "unknown")

TABLES = ("review_response_feedback",)

_SOURCE_CHECK = "(" + ", ".join(f"'{value}'" for value in FEEDBACK_SOURCE_TYPES) + ")"
_VERDICT_CHECK = "(" + ", ".join(f"'{value}'" for value in FEEDBACK_VERDICTS) + ")"

_DRAFT_REF_COLUMN = "draft_ref"


def _column_exists(conn: sqlite3.Connection, table: str, column: str) -> bool:
    return any(
        str(row["name"]) == column for row in conn.execute(f"PRAGMA table_info({table})")
    )


STATEMENTS: tuple[str, ...] = (
    f"""
    CREATE TABLE IF NOT EXISTS review_response_feedback (
      id TEXT PRIMARY KEY NOT NULL CHECK(length(trim(id)) > 0),
      response_id TEXT NOT NULL,
      source_type TEXT NOT NULL CHECK(source_type IN {_SOURCE_CHECK}),
      verdict TEXT CHECK(verdict IS NULL OR verdict IN {_VERDICT_CHECK}),
      body TEXT NOT NULL CHECK(length(trim(body)) > 0),
      model_ref TEXT CHECK(model_ref IS NULL OR length(trim(model_ref)) > 0),
      produced_at TEXT NOT NULL,
      dedupe_key TEXT NOT NULL UNIQUE CHECK(length(trim(dedupe_key)) > 0),
      request_fingerprint TEXT NOT NULL CHECK(length(request_fingerprint) = 64),
      created_at TEXT NOT NULL,
      FOREIGN KEY(response_id) REFERENCES review_session_responses(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_review_response_feedback_response
    ON review_response_feedback(response_id, produced_at)
    """,
    """
    CREATE TRIGGER IF NOT EXISTS review_response_feedback_no_update
    BEFORE UPDATE ON review_response_feedback
    BEGIN SELECT RAISE(ABORT, 'review feedback is append-only'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS review_response_feedback_no_delete
    BEFORE DELETE ON review_response_feedback
    BEGIN SELECT RAISE(ABORT, 'review feedback is append-only'); END
    """,
)


def apply(connection: sqlite3.Connection) -> None:
    """Create the feedback table and add the teaching draft reference column."""
    for statement in STATEMENTS:
        connection.execute(statement)
    if not _column_exists(connection, "review_teaching_segments", _DRAFT_REF_COLUMN):
        connection.execute(
            "ALTER TABLE review_teaching_segments"
            f" ADD COLUMN {_DRAFT_REF_COLUMN} TEXT"
            " CHECK(draft_ref IS NULL OR length(trim(draft_ref)) > 0);"
        )


MIGRATION = Migration(version="0007_review_feedback", name="review_feedback", apply=apply)
