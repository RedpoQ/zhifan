"""Read-only joins between goal tables and W1's activity/report tables.

Ownership note (DESKTOP_V1_CONTRACTS §4): the *writes* for
``learning_activities`` / ``activity_goals`` / ``external_learning_records`` stay
in ``app/storage/activity_repository.py`` and its service. This module only
contains ``SELECT`` statements that a goal progress projection needs; it must
never insert, update or delete, and it never opens a connection or a transaction
of its own (the caller owns both).

Keeping these reads here (instead of copying them into ``activity_repository``)
follows the same shape as W2's read-only document query module: one domain reads
another domain's rows without becoming a second write owner.
"""
from __future__ import annotations

import sqlite3


def list_goal_activities(conn: sqlite3.Connection, goal_id: str) -> list[sqlite3.Row]:
    """Activities explicitly linked to this goal, oldest first."""
    return list(
        conn.execute(
            """
            SELECT a.*
            FROM learning_activities a
            JOIN activity_goals g ON g.activity_id = a.id
            WHERE g.goal_id = ?
            ORDER BY a.started_at, a.rowid;
            """,
            (goal_id,),
        ).fetchall()
    )


def list_goal_external_records(conn: sqlite3.Connection, goal_id: str) -> list[sqlite3.Row]:
    """User-reported external records whose activity is linked to this goal."""
    return list(
        conn.execute(
            """
            SELECT r.*
            FROM external_learning_records r
            JOIN activity_goals g ON g.activity_id = r.activity_id
            WHERE g.goal_id = ?
            ORDER BY r.reported_at DESC, r.rowid DESC;
            """,
            (goal_id,),
        ).fetchall()
    )


def count_external_records(conn: sqlite3.Connection) -> dict[str, int]:
    """How many reports exist overall and how many carry a goal link."""
    row = conn.execute(
        """
        SELECT
          (SELECT COUNT(*) FROM external_learning_records) AS total,
          (SELECT COUNT(*) FROM external_learning_records r
             WHERE r.activity_id IS NOT NULL
               AND EXISTS (SELECT 1 FROM activity_goals g WHERE g.activity_id = r.activity_id))
            AS linked;
        """
    ).fetchone()
    total = int(row["total"])
    linked = int(row["linked"])
    return {"total": total, "linked": linked, "unlinked": total - linked}


def count_observations_for_goal(conn: sqlite3.Connection, goal_id: str) -> int:
    """Observations recorded inside activities of this goal (facts, not grades)."""
    row = conn.execute(
        """
        SELECT COUNT(*)
        FROM learning_observations o
        JOIN activity_goals g ON g.activity_id = o.activity_id
        WHERE g.goal_id = ?;
        """,
        (goal_id,),
    ).fetchone()
    return int(row[0])
