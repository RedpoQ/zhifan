"""Read-only queries behind the legacy review projection (W6).

Contract: plan §5.5 / A20 and ``docs/architecture/DESKTOP_V1_CONTRACTS.md`` §2.

The legacy review domain has one table with two shapes:

* ``legacy_weakness``: ``review_tasks.weakness_item_id IS NOT NULL`` - created
  by ``app/services/review_task_service.py`` from a WeaknessItem;
* ``legacy_recall``: ``review_tasks.weakness_item_id IS NULL`` - created by
  ``app/services/recall_service.py`` from a source-bound self-retelling.

This module only **reads** those rows. It never writes, never copies a status
into a second table and never invents a shadow identity: the caller's identity
stays ``review_tasks.id``. State transitions keep their single owner in
``review_task_service`` / ``recall_service`` (and their SQL lives in
``app/storage/repositories.py``, gate G3).
"""
from __future__ import annotations

import sqlite3

_LEGACY_SELECT = """
SELECT
  rt.id,
  rt.weakness_item_id,
  rt.document_id,
  rt.learning_unit_id,
  rt.question_id,
  rt.source_attempt_id,
  rt.action_type,
  rt.status,
  rt.created_at,
  rt.started_at,
  rt.action_completed_at,
  rt.validation_attempt_id,
  rt.validation_count,
  rt.validation_result,
  rt.validated_at,
  wi.concept,
  wi.missing_point,
  wi.error_reason,
  wi.source_refs_json,
  wi.review_status AS weakness_review_status,
  lu.title AS learning_unit_title,
  lu.content_revision_id AS learning_unit_revision,
  d.title AS document_title,
  d.current_content_revision_id AS document_current_revision,
  q.stem AS question_stem,
  q.instrument_snapshot_json
FROM review_tasks rt
LEFT JOIN weakness_items wi ON wi.id = rt.weakness_item_id
JOIN learning_units lu ON lu.id = rt.learning_unit_id
JOIN documents d ON d.id = rt.document_id
JOIN questions q ON q.id = rt.question_id
"""


def list_legacy_review_task_rows(
    conn: sqlite3.Connection,
    *,
    document_id: str | None = None,
    limit: int = 100,
) -> list[sqlite3.Row]:
    """Every legacy task, weakness-shaped and recall-shaped alike.

    Rows whose learning unit is no longer the document's current revision are
    still returned: the projection marks them ``scopeCurrent = false`` instead
    of silently hiding history or acting on it.
    """
    if document_id is None:
        rows = conn.execute(
            _LEGACY_SELECT + " ORDER BY rt.created_at DESC, rt.id DESC LIMIT ?;",
            (limit,),
        ).fetchall()
    else:
        rows = conn.execute(
            _LEGACY_SELECT
            + " WHERE rt.document_id = ? ORDER BY rt.created_at DESC, rt.id DESC LIMIT ?;",
            (document_id, limit),
        ).fetchall()
    return list(rows)


def get_legacy_review_task_row(
    conn: sqlite3.Connection, review_task_id: str
) -> sqlite3.Row | None:
    return conn.execute(
        _LEGACY_SELECT + " WHERE rt.id = ?;", (review_task_id,)
    ).fetchone()


def count_legacy_verification_attempts(
    conn: sqlite3.Connection, review_task_id: str
) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS total FROM review_validation_attempts"
        " WHERE review_task_id = ?;",
        (review_task_id,),
    ).fetchone()
    return int(row["total"] or 0)


def get_legacy_source_attempt_summary(
    conn: sqlite3.Connection, attempt_id: str
) -> sqlite3.Row | None:
    """The original Attempt the task was derived from; never rewritten."""
    return conn.execute(
        "SELECT id, question_id, result, user_answer, created_at"
        " FROM answer_attempts WHERE id = ?;",
        (attempt_id,),
    ).fetchone()
