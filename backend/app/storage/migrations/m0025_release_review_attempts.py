"""0025: associate formal review submissions with their FSRS cards."""
from __future__ import annotations

import sqlite3

from . import Migration

TABLES = ("release_review_attempts",)


def apply(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS release_review_attempts (
          attempt_id TEXT PRIMARY KEY NOT NULL REFERENCES answer_attempts(id),
          card_id TEXT NOT NULL REFERENCES fsrs_cards(id),
          counts_toward_daily_limit INTEGER NOT NULL CHECK(counts_toward_daily_limit IN (0, 1))
        )
        """
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_release_review_attempts_card ON release_review_attempts(card_id)"
    )


MIGRATION = Migration(
    version="0025_release_review_attempts", name="release_review_attempts", apply=apply
)
