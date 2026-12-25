"""Read-only Attempt outcomes for a learning unit's question selection."""
from __future__ import annotations

import sqlite3


def list_attempt_outcomes_for_learning_unit(
    conn: sqlite3.Connection, learning_unit_id: str
) -> list[sqlite3.Row]:
    """Newest first; append-only rowid breaks timestamp ties, read-only."""
    return list(conn.execute(
        """SELECT a.* FROM answer_attempts a
           JOIN questions q ON q.id = a.question_id
           WHERE q.learning_unit_id = ?
           ORDER BY a.created_at DESC, a.rowid DESC""",
        (learning_unit_id,),
    ))
