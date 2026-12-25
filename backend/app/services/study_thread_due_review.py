"""Read-only projections of due FSRS cards for study threads and learning units."""
from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from app.services.study_thread_common import (
    StudyThreadError,
    is_migration_gap,
    load_json,
    now_iso,
    readable_thread_connection,
    require_id,
)
from app.storage import fsrs_repository


def _is_missing_attempt_link(exc: sqlite3.OperationalError) -> bool:
    """Only the pre-0577 snapshot shape: ``fsrs_review_history`` lacks ``attempt_id``.

    That one additive column arrived in 0577. Any other missing column is a real
    error, not evidence that no Attempt rated the card.
    """
    text = str(exc).lower()
    return "no such column" in text and "attempt_id" in text


def _pack_question_id_from_card(card_id: object) -> str | None:
    """Read-only compatibility for card ids a pre-#577 build wrote.

    The pack no longer gives an item a card of its own, and the 0577 step merges
    those historical ``pack-card-*`` cards into the release identity, so this
    projection never creates one. It only keeps an un-migrated row readable (a
    database opened before the step runs, e.g. a read-only backup).
    """
    prefix = "pack-card-"
    if isinstance(card_id, str) and card_id.startswith(prefix):
        return card_id[len(prefix):]
    return None


def due_review_batch(
    conn: sqlite3.Connection,
    unit_ids: Iterable[str],
    *,
    now: str | None = None,
) -> dict[str, dict[str, Any]]:
    """Read-only batch of due FSRS cards, keyed by learning unit id.

    Uses the caller's connection for batched queries, with no per-unit reads.
    Each requested unit has ``dueReviewCount``, ``dueItems`` and ``nextDueAt``
    even when no cards are due.
    """
    requested = [str(unit_id) for unit_id in unit_ids if unit_id]
    base = {
        unit_id: {"dueReviewCount": 0, "dueItems": [], "nextDueAt": None}
        for unit_id in requested
    }
    if not requested:
        return base
    resolved_now = now or now_iso()
    placeholders = ", ".join("?" for _ in requested)
    try:
        rows = conn.execute(
            f"SELECT id, learning_unit_id, state, due_at FROM fsrs_cards"
            f" WHERE learning_unit_id IN ({placeholders})"
            " AND (state = 'new' OR due_at <= ?)"
            " ORDER BY learning_unit_id ASC, (due_at IS NULL) ASC, due_at ASC, id ASC;",
            (*requested, resolved_now),
        ).fetchall()
        future_rows = conn.execute(
            f"SELECT learning_unit_id, MIN(due_at) AS next_due FROM fsrs_cards"
            f" WHERE learning_unit_id IN ({placeholders})"
            " AND state = 'review' AND due_at > ?"
            " GROUP BY learning_unit_id;",
            (*requested, resolved_now),
        ).fetchall()
    except sqlite3.OperationalError as exc:
        if is_migration_gap(exc):
            return base
        raise
    try:
        practice_question_ids = fsrs_repository.latest_attempt_question_ids(
            conn, (str(row["id"]) for row in rows)
        )
    except sqlite3.OperationalError as exc:
        if not (_is_missing_attempt_link(exc) or is_migration_gap(exc)):
            raise
        practice_question_ids = {}
    for row in rows:
        unit_id = str(row["learning_unit_id"])
        card_id = str(row["id"])
        base.setdefault(
            unit_id, {"dueReviewCount": 0, "dueItems": [], "nextDueAt": None}
        )["dueItems"].append(
            {
                "cardId": card_id,
                "questionId": _pack_question_id_from_card(row["id"]),
                "practiceQuestionId": practice_question_ids.get(card_id),
                "learningUnitId": unit_id,
                "state": str(row["state"]),
                "dueAt": row["due_at"],
            }
        )
    for row in future_rows:
        base.setdefault(
            str(row["learning_unit_id"]),
            {"dueReviewCount": 0, "dueItems": [], "nextDueAt": None},
        )["nextDueAt"] = row["next_due"]
    for payload in base.values():
        payload["dueReviewCount"] = len(payload["dueItems"])
    return base


def list_due_reviews_for_document(
    document_id: str, *, db_path: Path | str, now: str | None = None
) -> dict[str, dict[str, Any]]:
    """Read-only due-review projection for every unit of one document.

    Public entry for the learning-unit list (BA-4): resolves the document's unit
    ids, then delegates to :func:`due_review_batch` for the batched projection.
    """
    identifier = require_id(document_id, what="资料标识")
    with readable_thread_connection(db_path) as conn:
        document = conn.execute(
            "SELECT 1 FROM documents WHERE id = ?;", (identifier,)
        ).fetchone()
        if document is None:
            raise StudyThreadError("RESOURCE_NOT_FOUND", "资料不存在。", 404)
        unit_rows = conn.execute(
            "SELECT id FROM learning_units WHERE document_id = ? ORDER BY id ASC;",
            (identifier,),
        ).fetchall()
        return due_review_batch(
            conn, (str(row["id"]) for row in unit_rows), now=now
        )


def due_review_for_thread(
    conn: sqlite3.Connection, thread: sqlite3.Row, *, now: str | None = None
) -> dict[str, Any]:
    source = load_json(thread["source_json"], None)
    unit_id = None if source is None else source.get("learningUnitId")
    if unit_id is None:
        return {"dueReviewCount": 0, "dueItems": [], "nextDueAt": None}
    return due_review_batch(conn, [str(unit_id)], now=now)[str(unit_id)]
