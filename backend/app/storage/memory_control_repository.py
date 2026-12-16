"""SQL primitives for the append-only memory recall control log.

Ownership: ``memory_recall_controls`` (m0865). This module only stores rows;
``app.services.agent.memory_control`` owns validation, scope keys and decisions.
No row is updated or deleted (the schema triggers refuse both).
"""

from __future__ import annotations

import sqlite3


def insert_control(
    conn: sqlite3.Connection,
    *,
    id: str,
    action: str,
    scope_key: str,
    source_ref: str,
    created_at: str,
) -> None:
    """Insert one event; a repeated identical command is a no-op.

    The append-only BEFORE INSERT trigger raises ABORT on any duplicate, which
    ``INSERT OR IGNORE`` cannot suppress. The conditional insert skips the row
    instead, so a repeated command never reaches the trigger and keeps the
    existing ledger row unchanged.
    """

    conn.execute(
        """
        INSERT INTO memory_recall_controls
          (id, action, scope_key, source_ref, created_at)
        SELECT ?, ?, ?, ?, ?
        WHERE NOT EXISTS (
          SELECT 1 FROM memory_recall_controls
          WHERE id = ?
             OR (action = ? AND scope_key = ? AND source_ref = ?)
        );
        """,
        (
            id,
            action,
            scope_key,
            source_ref,
            created_at,
            id,
            action,
            scope_key,
            source_ref,
        ),
    )


def get_control(
    conn: sqlite3.Connection,
    *,
    action: str,
    scope_key: str,
    source_ref: str,
) -> sqlite3.Row | None:
    return conn.execute(
        """
        SELECT * FROM memory_recall_controls
        WHERE action = ? AND scope_key = ? AND source_ref = ?;
        """,
        (action, scope_key, source_ref),
    ).fetchone()


def list_controls_for_scope(
    conn: sqlite3.Connection, *, scope_key: str
) -> list[sqlite3.Row]:
    """Global revocations plus every event bound to this exact run scope."""

    return list(
        conn.execute(
            """
            SELECT * FROM memory_recall_controls
            WHERE scope_key = ? OR scope_key = '*'
            ORDER BY created_at, id;
            """,
            (scope_key,),
        )
    )


def list_all_controls(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT * FROM memory_recall_controls ORDER BY created_at, id;"
        )
    )


__all__ = [
    "get_control",
    "insert_control",
    "list_all_controls",
    "list_controls_for_scope",
]
