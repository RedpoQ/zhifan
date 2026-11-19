"""SQL primitives for independently identified FSRS cards and review history."""
from __future__ import annotations

import sqlite3
from typing import Any


def create_card(
    conn: sqlite3.Connection,
    *,
    card_id: str,
    learning_unit_id: str,
    model_version: str,
    params_hash: str,
    rating_map_version: str,
    created_at: str,
) -> None:
    conn.execute(
        """
        INSERT INTO fsrs_cards (
          id, learning_unit_id, model_version, params_hash, rating_map_version,
          state, review_count, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, 'new', 0, ?, ?)
        """,
        (card_id, learning_unit_id, model_version, params_hash, rating_map_version,
         created_at, created_at),
    )


def get_card(conn: sqlite3.Connection, card_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM fsrs_cards WHERE id = ?", (card_id,)).fetchone()


def update_card_after_review(
    conn: sqlite3.Connection,
    *,
    card_id: str,
    memory: dict[str, float],
    due_at: str,
    reviewed_at: str,
) -> None:
    conn.execute(
        """
        UPDATE fsrs_cards
        SET difficulty = ?, stability = ?, stability_fast = ?, state = 'review',
            due_at = ?, last_review_at = ?, review_count = review_count + 1,
            updated_at = ?
        WHERE id = ?
        """,
        (memory["difficulty"], memory["stability"], memory["stability_fast"],
         due_at, reviewed_at, reviewed_at, card_id),
    )


def insert_review(
    conn: sqlite3.Connection,
    *,
    values: dict[str, Any],
) -> None:
    conn.execute(
        """
        INSERT INTO fsrs_review_history (
          id, card_id, rating, reviewed_at, previous_stability, previous_difficulty,
          next_stability, next_difficulty, model_version, params_hash, rating_map_version
        ) VALUES (
          :id, :card_id, :rating, :reviewed_at, :previous_stability, :previous_difficulty,
          :next_stability, :next_difficulty, :model_version, :params_hash, :rating_map_version
        )
        """,
        values,
    )


def list_reviews(conn: sqlite3.Connection, card_id: str) -> list[sqlite3.Row]:
    return list(conn.execute(
        "SELECT * FROM fsrs_review_history WHERE card_id = ? ORDER BY reviewed_at, id",
        (card_id,),
    ))
