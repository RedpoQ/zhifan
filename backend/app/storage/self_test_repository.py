"""Row-level SQL for timed self-tests (migration 0872).

This module owns the SQL for ``self_tests`` and ``self_test_items``. Like every
module in ``app/storage`` it receives an open connection and never begins,
commits, rolls back or opens its own connection (G8); it never imports
``app.services`` (G1).

The state decisions (which scope may start a test, what counts as answered,
whether a submission replays) live in ``app/services/self_test_service.py``.
Here only row reads and condition-bearing writes are kept, so a stale writer
cannot update a test that already left the expected state.
"""
from __future__ import annotations

import sqlite3


def get_self_test(conn: sqlite3.Connection, self_test_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM self_tests WHERE id = ?;",
        (self_test_id,),
    ).fetchone()


def find_self_test_by_idempotency_key(
    conn: sqlite3.Connection, idempotency_key: str
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM self_tests WHERE idempotency_key = ?;",
        (idempotency_key,),
    ).fetchone()


def insert_self_test(
    conn: sqlite3.Connection,
    *,
    id: str,
    scope_kind: str,
    scope_id: str,
    title: str | None,
    duration_seconds: int,
    idempotency_key: str | None,
    request_fingerprint: str | None,
    created_at: str,
    updated_at: str,
) -> None:
    conn.execute(
        """
        INSERT INTO self_tests (
          id, scope_kind, scope_id, title, status, duration_seconds,
          idempotency_key, request_fingerprint, revision, created_at, updated_at
        ) VALUES (?, ?, ?, ?, 'prepared', ?, ?, ?, 1, ?, ?);
        """,
        (
            id, scope_kind, scope_id, title, duration_seconds,
            idempotency_key, request_fingerprint, created_at, updated_at,
        ),
    )


def insert_self_test_item(
    conn: sqlite3.Connection,
    *,
    id: str,
    self_test_id: str,
    sequence: int,
    question_id: str,
    question_fingerprint: str,
    created_at: str,
    updated_at: str,
) -> None:
    conn.execute(
        """
        INSERT INTO self_test_items (
          id, self_test_id, sequence, question_id, question_fingerprint,
          draft_answer, draft_answer_payload_json, marked_doubt, skipped,
          attempt_id, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, '', '{}', 0, 0, NULL, ?, ?);
        """,
        (
            id, self_test_id, sequence, question_id, question_fingerprint,
            created_at, updated_at,
        ),
    )


def list_self_test_items(
    conn: sqlite3.Connection, self_test_id: str
) -> list[sqlite3.Row]:
    rows = conn.execute(
        """
        SELECT * FROM self_test_items
        WHERE self_test_id = ?
        ORDER BY sequence ASC, id ASC;
        """,
        (self_test_id,),
    ).fetchall()
    return list(rows)


def get_self_test_item(
    conn: sqlite3.Connection, self_test_id: str, item_id: str
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM self_test_items WHERE self_test_id = ? AND id = ?;",
        (self_test_id, item_id),
    ).fetchone()


def mark_self_test_started(
    conn: sqlite3.Connection,
    *,
    self_test_id: str,
    started_at: str,
    deadline_at: str,
    updated_at: str,
) -> int:
    cursor = conn.execute(
        """
        UPDATE self_tests
        SET status = 'active',
            started_at = ?,
            deadline_at = ?,
            updated_at = ?,
            revision = revision + 1
        WHERE id = ? AND status = 'prepared';
        """,
        (started_at, deadline_at, updated_at, self_test_id),
    )
    return cursor.rowcount


def update_self_test_item_draft(
    conn: sqlite3.Connection,
    *,
    self_test_id: str,
    item_id: str,
    draft_answer: str,
    draft_answer_payload_json: str,
    marked_doubt: int,
    skipped: int,
    updated_at: str,
) -> int:
    cursor = conn.execute(
        """
        UPDATE self_test_items
        SET draft_answer = ?,
            draft_answer_payload_json = ?,
            marked_doubt = ?,
            skipped = ?,
            updated_at = ?
        WHERE id = ? AND self_test_id = ?;
        """,
        (
            draft_answer, draft_answer_payload_json, marked_doubt, skipped,
            updated_at, item_id, self_test_id,
        ),
    )
    return cursor.rowcount


def set_self_test_item_attempt(
    conn: sqlite3.Connection,
    *,
    self_test_id: str,
    item_id: str,
    attempt_id: str,
    updated_at: str,
) -> int:
    cursor = conn.execute(
        """
        UPDATE self_test_items
        SET attempt_id = ?, updated_at = ?
        WHERE id = ? AND self_test_id = ? AND attempt_id IS NULL;
        """,
        (attempt_id, updated_at, item_id, self_test_id),
    )
    return cursor.rowcount


def mark_self_test_submitted(
    conn: sqlite3.Connection,
    *,
    self_test_id: str,
    submitted_at: str,
    submission_idempotency_key: str,
    submission_fingerprint: str,
    updated_at: str,
) -> int:
    cursor = conn.execute(
        """
        UPDATE self_tests
        SET status = 'submitted',
            submitted_at = ?,
            submission_idempotency_key = ?,
            submission_fingerprint = ?,
            updated_at = ?,
            revision = revision + 1
        WHERE id = ? AND status = 'active';
        """,
        (
            submitted_at, submission_idempotency_key, submission_fingerprint,
            updated_at, self_test_id,
        ),
    )
    return cursor.rowcount
