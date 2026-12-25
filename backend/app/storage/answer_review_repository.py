"""SQL primitives for append-only AnswerAttempt review records."""

from __future__ import annotations

import sqlite3


def insert_answer_attempt_review(
    conn: sqlite3.Connection,
    *,
    id: str,
    attempt_id: str,
    original_result: str,
    original_judgment_json: str,
    verdict: str,
    reason: str,
    derived_state_impact_json: str,
    idempotency_key: str,
    request_fingerprint: str,
    created_at: str,
) -> None:
    """Insert one review row inside the caller's transaction."""
    if not conn.in_transaction:
        raise RuntimeError(
            "insert_answer_attempt_review requires a caller-owned transaction"
        )
    conn.execute(
        """
        INSERT INTO answer_attempt_reviews (
          id, attempt_id, original_result, original_judgment_json, verdict,
          reason, derived_state_impact_json, idempotency_key,
          request_fingerprint, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            id,
            attempt_id,
            original_result,
            original_judgment_json,
            verdict,
            reason,
            derived_state_impact_json,
            idempotency_key,
            request_fingerprint,
            created_at,
        ),
    )


def get_answer_attempt_review_by_key(
    conn: sqlite3.Connection,
    *,
    attempt_id: str,
    idempotency_key: str,
) -> sqlite3.Row | None:
    return conn.execute(
        """
        SELECT * FROM answer_attempt_reviews
        WHERE attempt_id = ? AND idempotency_key = ?;
        """,
        (attempt_id, idempotency_key),
    ).fetchone()


def list_answer_attempt_reviews(
    conn: sqlite3.Connection,
    attempt_id: str,
) -> list[sqlite3.Row]:
    """Newest first; append-only rowid breaks timestamp ties by insertion order."""
    return list(
        conn.execute(
            """
            SELECT * FROM answer_attempt_reviews
            WHERE attempt_id = ?
            ORDER BY created_at DESC, rowid DESC;
            """,
            (attempt_id,),
        )
    )


def get_answer_attempt_derived_state(
    conn: sqlite3.Connection,
    *,
    attempt_id: str,
    question_id: str,
) -> dict[str, object]:
    """Read the existing derived states that reference this Attempt or Question."""
    fsrs_rows = list(
        conn.execute(
            """
            SELECT card_id, rating, reviewed_at
            FROM fsrs_review_history
            WHERE attempt_id = ?
            ORDER BY reviewed_at, id;
            """,
            (attempt_id,),
        )
    )
    release_row = conn.execute(
        """
        SELECT card_id, counts_toward_daily_limit
        FROM release_review_attempts
        WHERE attempt_id = ?;
        """,
        (attempt_id,),
    ).fetchone()
    weakness_rows = list(
        conn.execute(
            """
            SELECT id, attempt_id, evidence_type, review_status
            FROM weakness_items
            WHERE question_id = ?
            ORDER BY created_at, id;
            """,
            (question_id,),
        )
    )
    return {
        "fsrsHistory": [dict(row) for row in fsrs_rows],
        "releaseCard": dict(release_row) if release_row is not None else None,
        "weaknessRows": [dict(row) for row in weakness_rows],
    }
