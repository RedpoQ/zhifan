"""0017: independent FSRS cards and immutable review history.

Cards have stable identities and may coexist for one learning unit. This schema
records FSRS-7 memory state and the exact four-level training rating. It has no
relationship to the legacy review scheduling tables.
"""
from __future__ import annotations

import sqlite3

from . import Migration

TABLES = ("fsrs_cards", "fsrs_review_history")

STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS fsrs_cards (
      id TEXT PRIMARY KEY NOT NULL,
      learning_unit_id TEXT NOT NULL,
      model_version TEXT NOT NULL,
      params_hash TEXT NOT NULL,
      rating_map_version TEXT NOT NULL,
      difficulty REAL,
      stability REAL,
      stability_fast REAL,
      state TEXT NOT NULL CHECK(state IN ('new', 'review')),
      due_at TEXT,
      last_review_at TEXT,
      review_count INTEGER NOT NULL DEFAULT 0 CHECK(review_count >= 0),
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL,
      FOREIGN KEY(learning_unit_id) REFERENCES learning_units(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
      CHECK(
        (state = 'new' AND difficulty IS NULL AND stability IS NULL
          AND stability_fast IS NULL AND due_at IS NULL AND last_review_at IS NULL
          AND review_count = 0)
        OR
        (state = 'review' AND difficulty BETWEEN 1 AND 10 AND stability > 0
          AND stability_fast > 0 AND due_at IS NOT NULL AND last_review_at IS NOT NULL
          AND review_count > 0)
      )
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_fsrs_cards_learning_unit ON fsrs_cards(learning_unit_id, id)",
    """
    CREATE TABLE IF NOT EXISTS fsrs_review_history (
      id TEXT PRIMARY KEY NOT NULL,
      card_id TEXT NOT NULL,
      rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 4),
      reviewed_at TEXT NOT NULL,
      previous_stability REAL,
      previous_difficulty REAL,
      next_stability REAL NOT NULL CHECK(next_stability > 0),
      next_difficulty REAL NOT NULL CHECK(next_difficulty BETWEEN 1 AND 10),
      model_version TEXT NOT NULL,
      params_hash TEXT NOT NULL,
      rating_map_version TEXT NOT NULL,
      FOREIGN KEY(card_id) REFERENCES fsrs_cards(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_fsrs_review_history_card ON fsrs_review_history(card_id, reviewed_at, id)",
)


def apply(connection: sqlite3.Connection) -> None:
    """Create the FSRS persistence tables within the migration runner's transaction."""
    for statement in STATEMENTS:
        connection.execute(statement)


MIGRATION = Migration(version="0017_fsrs_cards", name="fsrs_cards", apply=apply)
