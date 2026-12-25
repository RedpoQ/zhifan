"""SQL primitives for independently identified FSRS cards and review history."""
from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from typing import Any

#: 0577's record of a merged card id; written by the migration, read only here.
ALIAS_TABLE = "fsrs_card_id_aliases"


def create_card(
    conn: sqlite3.Connection,
    *,
    card_id: str,
    learning_unit_id: str | None,
    objective_version_id: str | None,
    model_version: str,
    params_hash: str,
    rating_map_version: str,
    created_at: str,
) -> None:
    conn.execute(
        """
        INSERT INTO fsrs_cards (
          id, learning_unit_id, objective_version_id, model_version, params_hash,
          rating_map_version, state, review_count, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, 'new', 0, ?, ?)
        """,
        (card_id, learning_unit_id, objective_version_id, model_version, params_hash,
         rating_map_version, created_at, created_at),
    )


def resolve_card_id(conn: sqlite3.Connection, card_id: str) -> str:
    """The card that now carries ``card_id``; the one alias rule.

    0577 merged each historical ``pack-card-*`` card into the release card of its
    own target and dropped the old row, so the old id is not a card any more. This
    table is the only place it survives: every read of a card — and every write
    that names one — comes through here, so an old id and the merged id are the
    same card instead of each caller guessing at a prefix. An id with no alias is
    its own card, which leaves every existing caller unchanged.
    """
    row = conn.execute(
        f"SELECT card_id FROM {ALIAS_TABLE} WHERE old_card_id = ?", (card_id,)
    ).fetchone()
    return card_id if row is None else str(row["card_id"])


def get_card(conn: sqlite3.Connection, card_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM fsrs_cards WHERE id = ?", (resolve_card_id(conn, card_id),)
    ).fetchone()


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
          id, card_id, attempt_id, rating, reviewed_at, previous_stability,
          previous_difficulty, next_stability, next_difficulty, model_version,
          params_hash, rating_map_version
        ) VALUES (
          :id, :card_id, :attempt_id, :rating, :reviewed_at, :previous_stability,
          :previous_difficulty, :next_stability, :next_difficulty, :model_version,
          :params_hash, :rating_map_version
        )
        """,
        values,
    )


def get_review_for_attempt(
    conn: sqlite3.Connection, card_id: str, attempt_id: str
) -> sqlite3.Row | None:
    """The one rating this Attempt already committed on this card, if any."""
    return conn.execute(
        "SELECT * FROM fsrs_review_history WHERE card_id = ? AND attempt_id = ?",
        (card_id, attempt_id),
    ).fetchone()


def list_due_cards(conn: sqlite3.Connection, now: str) -> list[sqlite3.Row]:
    """Every card due now, with its own target identity, read-only.

    Left joins: a card that names an Objective version and no LearningUnit
    (a material-free Instrument) has no unit row to join. A card that names a
    unit keeps the current-revision test the unit-scoped queue always applied;
    whether an Objective version's material is still current is the owning
    service's answer, not this query's.
    """
    return list(conn.execute(
        """SELECT c.id, c.learning_unit_id, c.objective_version_id, c.due_at,
                  u.title AS unit_title, u.status AS unit_status,
                  CASE WHEN u.id IS NULL THEN 0
                       WHEN u.content_revision_id = d.current_content_revision_id THEN 1
                       ELSE 0 END AS unit_current
           FROM fsrs_cards c
           LEFT JOIN learning_units u ON u.id = c.learning_unit_id
           LEFT JOIN documents d ON d.id = u.document_id
           WHERE c.due_at <= ?
           ORDER BY c.due_at, c.id""",
        (now,),
    ))


def get_release_review_card(conn: sqlite3.Connection, attempt_id: str) -> str | None:
    row = conn.execute(
        "SELECT card_id FROM release_review_attempts WHERE attempt_id = ?", (attempt_id,)
    ).fetchone()
    return row["card_id"] if row is not None else None


def insert_release_review_attempt(
    conn: sqlite3.Connection,
    *,
    attempt_id: str,
    card_id: str,
    counts_toward_daily_limit: bool,
) -> None:
    conn.execute(
        """INSERT INTO release_review_attempts (attempt_id, card_id, counts_toward_daily_limit)
           VALUES (?, ?, ?)""",
        (attempt_id, card_id, counts_toward_daily_limit),
    )


def reviewed_release_targets_since(
    conn: sqlite3.Connection, day_start: str, now: str
) -> set[str]:
    """One counted review per review target per day, keyed by target identity.

    The key mirrors ``fsrs_card_service.review_target``: an Objective version when
    the card names one, the LearningUnit otherwise. Unit keying is unchanged, so
    several cards of one unit still count once a day.
    """
    return {
        row["target_key"]
        for row in conn.execute(
            """SELECT DISTINCT CASE
                     WHEN c.objective_version_id IS NOT NULL
                       THEN 'objective:' || c.objective_version_id
                     ELSE 'unit:' || c.learning_unit_id END AS target_key
               FROM release_review_attempts r
               JOIN fsrs_cards c ON c.id = r.card_id
               JOIN answer_attempts a ON a.id = r.attempt_id
               WHERE r.counts_toward_daily_limit = 1 AND a.created_at BETWEEN ? AND ?""",
            (day_start, now),
        )
    }


def latest_attempt_question_ids(
    conn: sqlite3.Connection, card_ids: Iterable[str]
) -> dict[str, str]:
    """The stored question of the latest Attempt that rated each card, read-only.

    A card schedules a review target, not one question, so this names the question
    whose judged Attempt last moved the card. A card with no rated Attempt is
    absent from the answer, never invented or reported as an error. Errors are
    not swallowed here: a pre-0577 snapshot without ``attempt_id`` raises the
    sqlite error, and the caller that reads snapshots decides its fallback.
    """
    ids = sorted({str(card_id) for card_id in card_ids if card_id})
    if not ids:
        return {}
    placeholders = ", ".join("?" for _ in ids)
    rows = conn.execute(
        f"""SELECT h.card_id, a.question_id
            FROM fsrs_review_history h
            JOIN answer_attempts a ON a.id = h.attempt_id
            WHERE h.card_id IN ({placeholders})
            ORDER BY h.card_id ASC, h.reviewed_at DESC, h.id DESC;""",
        ids,
    ).fetchall()
    latest: dict[str, str] = {}
    for row in rows:
        card_id = str(row["card_id"])
        question_id = row["question_id"]
        if card_id in latest or question_id is None:
            continue
        latest[card_id] = str(question_id)
    return latest


def list_reviews(conn: sqlite3.Connection, card_id: str) -> list[sqlite3.Row]:
    """Every rating the card now carrying ``card_id`` has committed.

    Read through :func:`resolve_card_id`, so the history a merged card inherited
    is reachable through either name.
    """
    return list(conn.execute(
        "SELECT * FROM fsrs_review_history WHERE card_id = ? ORDER BY reviewed_at, id",
        (resolve_card_id(conn, card_id),),
    ))
