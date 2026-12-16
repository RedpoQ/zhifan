"""0853: append-only review records for answer Attempts.

An ambiguous question or one with more than one valid solution can be reviewed
without rewriting the learner's original Attempt. Each review row snapshots the
original judgment, states the review verdict (``upheld`` / ``overturned`` /
``ambiguous``), the reason, and the explicit derived-state impact explanation.
The Attempt, Question, FSRS schedule, weakness row, and Evidence ledger stay
untouched; the review is an overlay that a reader can project over the original
judgment.

Rows are append-only: the triggers reject replacement, update, and delete, and
``(attempt_id, idempotency_key)`` is unique so a retry returns the committed
review instead of inserting another one.
"""

from __future__ import annotations

import sqlite3

from . import Migration

TABLES = ("answer_attempt_reviews",)

STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS answer_attempt_reviews (
      id TEXT PRIMARY KEY NOT NULL,
      attempt_id TEXT NOT NULL,
      original_result TEXT NOT NULL,
      original_judgment_json TEXT NOT NULL
        CHECK(json_valid(original_judgment_json)
          AND json_type(original_judgment_json) = 'object'),
      verdict TEXT NOT NULL
        CHECK(verdict IN ('upheld', 'overturned', 'ambiguous')),
      reason TEXT NOT NULL CHECK(length(trim(reason)) > 0),
      derived_state_impact_json TEXT NOT NULL
        CHECK(json_valid(derived_state_impact_json)
          AND json_type(derived_state_impact_json) = 'object'),
      idempotency_key TEXT NOT NULL CHECK(length(trim(idempotency_key)) > 0),
      request_fingerprint TEXT NOT NULL
        CHECK(length(trim(request_fingerprint)) > 0),
      created_at TEXT NOT NULL,
      UNIQUE(attempt_id, idempotency_key),
      FOREIGN KEY(attempt_id) REFERENCES answer_attempts(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_answer_attempt_reviews_attempt"
    " ON answer_attempt_reviews(attempt_id, created_at, id)",
    """
    CREATE TRIGGER IF NOT EXISTS answer_attempt_reviews_no_replace
    BEFORE INSERT ON answer_attempt_reviews
    WHEN EXISTS (
      SELECT 1 FROM answer_attempt_reviews
      WHERE id = NEW.id
        OR (attempt_id = NEW.attempt_id AND idempotency_key = NEW.idempotency_key)
    )
    BEGIN SELECT RAISE(ABORT, 'answer attempt review is append-only'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS answer_attempt_reviews_no_update
    BEFORE UPDATE ON answer_attempt_reviews
    BEGIN SELECT RAISE(ABORT, 'answer attempt review is append-only'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS answer_attempt_reviews_no_delete
    BEFORE DELETE ON answer_attempt_reviews
    BEGIN SELECT RAISE(ABORT, 'answer attempt review is append-only'); END
    """,
)


def apply(connection: sqlite3.Connection) -> None:
    """Create the append-only review table inside the runner's transaction."""
    for statement in STATEMENTS:
        connection.execute(statement)


MIGRATION = Migration(
    version="0853_answer_attempt_reviews",
    name="answer_attempt_reviews",
    apply=apply,
)
