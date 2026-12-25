"""Read-only question and Attempt primitives for an Objective review target.

``repositories.list_questions`` / ``attempt_outcome_repository`` are keyed by
LearningUnit because every older review path named a Unit. Issue #289 adds a
second, real scope: a card may schedule an Objective version that owns no
LearningUnit (#286's material-free and material-set Instruments). These are the
same two queries under that scope, kept here so ``repositories.py`` does not grow
and so no second ranking rule appears beside ``due_review_submission``.

Nothing here writes; the caller owns the read transaction.
"""
from __future__ import annotations

import sqlite3


def list_questions_for_objective_version(
    conn: sqlite3.Connection, objective_version_id: str
) -> list[sqlite3.Row]:
    """Questions bound to one exact Instrument target, oldest first."""
    return list(conn.execute(
        """SELECT * FROM questions
           WHERE objective_version_id = ?
           ORDER BY created_at ASC, id ASC""",
        (objective_version_id,),
    ))


def list_attempt_outcomes_for_objective_version(
    conn: sqlite3.Connection, objective_version_id: str
) -> list[sqlite3.Row]:
    """Newest first; append-only rowid breaks timestamp ties, read-only."""
    return list(conn.execute(
        """SELECT a.* FROM answer_attempts a
           JOIN questions q ON q.id = a.question_id
           WHERE q.objective_version_id = ?
           ORDER BY a.created_at DESC, a.rowid DESC""",
        (objective_version_id,),
    ))
