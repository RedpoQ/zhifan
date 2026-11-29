from __future__ import annotations

import json
import sqlite3
import uuid
from typing import Any

from .history import (
    ensure_instrument_snapshot,
    instrument_snapshot_v2,
    observation_context,
    require_current_question,
    require_current_unit,
    require_revision,
)


def _reserve_write(conn: sqlite3.Connection) -> None:
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE;")


def _require_projection_current(conn: sqlite3.Connection, table: str, row_id: str) -> None:
    _reserve_write(conn)
    row = conn.execute(f"SELECT learning_unit_id, question_id FROM {table} WHERE id = ?", (row_id,)).fetchone()
    if row is not None:
        require_current_unit(conn, row["learning_unit_id"])
        require_current_question(conn, row["question_id"])


def insert_document(
    conn: sqlite3.Connection,
    *,
    id: str,
    title: str,
    file_name: str,
    file_path: str,
    page_count: int,
    status: str,
    created_at: str,
    updated_at: str,
    current_content_revision_id: str | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO documents (
          id,
          title,
          file_name,
          file_path,
          page_count,
          status,
          created_at,
          updated_at, current_content_revision_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (id, title, file_name, file_path, page_count, status, created_at, updated_at,
         current_content_revision_id or f"initial_{uuid.uuid4().hex}"),
    )


def insert_pages(conn: sqlite3.Connection, pages: list[dict[str, Any]]) -> None:
    conn.executemany(
        """
        INSERT INTO pages (
          id,
          document_id,
          page_number,
          text,
          created_at
        ) VALUES (?, ?, ?, ?, ?);
        """,
        [
            (
                page["id"],
                page["document_id"],
                page["page_number"],
                page["text"],
                page["created_at"],
            )
            for page in pages
        ],
    )


def insert_chunks(conn: sqlite3.Connection, chunks: list[dict[str, Any]]) -> None:
    conn.executemany(
        """
        INSERT INTO chunks (
          id,
          document_id,
          page_start,
          page_end,
          section,
          content,
          token_count,
          created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
        """,
        [
            (
                chunk["id"],
                chunk["document_id"],
                chunk["page_start"],
                chunk["page_end"],
                chunk["section"],
                chunk["content"],
                chunk["token_count"],
                chunk["created_at"],
            )
            for chunk in chunks
        ],
    )


def insert_chunks_fts(conn: sqlite3.Connection, chunks: list[dict[str, Any]]) -> None:
    conn.executemany(
        """
        INSERT INTO chunks_fts (
          chunk_id,
          document_id,
          content
        ) VALUES (?, ?, ?);
        """,
        [
            (chunk["id"], chunk["document_id"], chunk["content"])
            for chunk in chunks
        ],
    )


def get_document(conn: sqlite3.Connection, document_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM documents WHERE id = ?;",
        (document_id,),
    ).fetchone()


def list_pages(conn: sqlite3.Connection, document_id: str) -> list[sqlite3.Row]:
    rows = conn.execute(
        """
        SELECT * FROM pages
        WHERE document_id = ?
        ORDER BY page_number ASC;
        """,
        (document_id,),
    ).fetchall()
    return list(rows)


def list_chunks(conn: sqlite3.Connection, document_id: str) -> list[sqlite3.Row]:
    rows = conn.execute(
        """
        SELECT * FROM chunks
        WHERE document_id = ?
        ORDER BY page_start ASC, page_end ASC, id ASC;
        """,
        (document_id,),
    ).fetchall()
    return list(rows)


def insert_learning_unit(
    conn: sqlite3.Connection,
    *,
    id: str,
    document_id: str,
    title: str,
    summary: str,
    key_points_json: str,
    difficulties_json: str,
    source_refs_json: str,
    status: str,
    created_at: str,
    updated_at: str,
    content_revision_id: str | None = None,
    expected_current_revision: str | None = None,
) -> None:
    _reserve_write(conn)
    doc = get_document(conn, document_id)
    revision = content_revision_id or doc["current_content_revision_id"]
    require_revision(conn, document_id, expected_current_revision or revision)
    conn.execute(
        """
        INSERT INTO learning_units (
          id, document_id, title, summary,
          key_points_json, difficulties_json, source_refs_json,
          status, created_at, updated_at, content_revision_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (id, document_id, title, summary,
         key_points_json, difficulties_json, source_refs_json,
         status, created_at, updated_at, revision),
    )


def list_learning_units(conn: sqlite3.Connection, document_id: str) -> list[sqlite3.Row]:
    rows = conn.execute(
        """
        SELECT * FROM learning_units
        WHERE document_id = ?
        ORDER BY created_at ASC, id ASC;
        """,
        (document_id,),
    ).fetchall()
    return list(rows)


def get_learning_unit(conn: sqlite3.Connection, learning_unit_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM learning_units WHERE id = ?;",
        (learning_unit_id,),
    ).fetchone()


def delete_learning_units_by_document(conn: sqlite3.Connection, document_id: str) -> None:
    conn.execute(
        "DELETE FROM learning_units WHERE document_id = ?;",
        (document_id,),
    )


def insert_question(
    conn: sqlite3.Connection,
    *,
    id: str,
    learning_unit_id: str,
    type: str,
    stem: str,
    answer: str,
    explanation: str,
    source_refs_json: str,
    difficulty: str | None,
    created_at: str,
    interaction_mode: str = "text",
    options_json: str = "[]",
    correct_answers_json: str = "[]",
    distractors_json: str = "[]",
    evaluation_json: str = "{}",
    generation_path: str = "unknown",
    objective_version_id: str | None = None,
) -> None:
    # Keep storage importable on its own; importing the services package while
    # app.storage is still initializing creates a circular import.
    from app.models.question_types import normalize_question_type

    _reserve_write(conn)
    require_current_unit(conn, learning_unit_id)
    normalized_type = normalize_question_type(type)
    values = {
        "id": id, "learning_unit_id": learning_unit_id, "type": normalized_type,
        "interaction_mode": interaction_mode, "stem": stem, "answer": answer,
        "explanation": explanation, "options_json": options_json,
        "correct_answers_json": correct_answers_json, "distractors_json": distractors_json,
        "evaluation_json": evaluation_json, "source_refs_json": source_refs_json,
        "difficulty": difficulty, "created_at": created_at,
        "objective_version_id": objective_version_id,
    }
    objective_target = None
    admitted_scope = None
    if objective_version_id is not None:
        # Keep storage importable while service modules are initializing. The
        # admission is repeated inside this transaction immediately before the
        # snapshot and single INSERT are built.
        from app.services.instrument_objective_service import admit_objective_question
        admission = admit_objective_question(conn, values)
        objective = admission["objective"]
        admitted_scope = admission["scope"]
        objective_target = {
            "objectiveId": objective["objective_id"],
            "objectiveVersionId": objective_version_id,
            "constructFamily": objective["construct_family"],
            "bindingSemantics": "designed_to_observe",
        }
    snapshot = instrument_snapshot_v2(
        conn, values, generation_path=generation_path,
        objective_target=objective_target, admitted_scope=admitted_scope,
    )
    conn.execute(
        """
        INSERT INTO questions (
          id, learning_unit_id, type, interaction_mode, stem, answer,
          explanation, options_json, correct_answers_json, distractors_json,
          evaluation_json, source_refs_json, difficulty, instrument_snapshot_json,
          objective_version_id, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            id, learning_unit_id, normalized_type, interaction_mode, stem, answer,
            explanation, options_json, correct_answers_json, distractors_json,
            evaluation_json, source_refs_json, difficulty,
            json.dumps(snapshot, ensure_ascii=False), objective_version_id, created_at,
        ),
    )


def list_questions(conn: sqlite3.Connection, learning_unit_id: str) -> list[sqlite3.Row]:
    rows = conn.execute(
        """
        SELECT * FROM questions
        WHERE learning_unit_id = ?
        ORDER BY created_at ASC, id ASC;
        """,
        (learning_unit_id,),
    ).fetchall()
    return list(rows)


def get_question(conn: sqlite3.Connection, question_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM questions WHERE id = ?;",
        (question_id,),
    ).fetchone()


def list_attempt_outcomes_for_learning_unit(
    conn: sqlite3.Connection, learning_unit_id: str
) -> list[sqlite3.Row]:
    """Latest-first Attempt outcomes for the unit's questions, read-only."""
    return list(conn.execute(
        """SELECT a.question_id, a.result
           FROM answer_attempts a
           INNER JOIN questions q ON q.id = a.question_id
           WHERE q.learning_unit_id = ?
           ORDER BY a.created_at DESC, a.rowid DESC;""",
        (learning_unit_id,),
    ))


def delete_questions_by_learning_unit(conn: sqlite3.Connection, learning_unit_id: str) -> None:
    conn.execute(
        "DELETE FROM questions WHERE learning_unit_id = ?;",
        (learning_unit_id,),
    )


def insert_answer_attempt(
    conn: sqlite3.Connection,
    *,
    id: str,
    question_id: str,
    user_answer: str,
    result: str,
    missing_points_json: str,
    error_reason: str,
    source_refs_json: str,
    created_at: str,
    interaction_mode: str = "text",
    answer_payload_json: str = "{}",
    evaluation_json: str = "{}",
    observation_context_json: str | None = None,
) -> None:
    _reserve_write(conn)
    from .history import require_answerable_question
    question = require_answerable_question(conn, question_id)
    if observation_context_json is None:
        snapshot = ensure_instrument_snapshot(conn, question)
        observation_context_json = json.dumps(observation_context(snapshot, legacy=True))
    conn.execute(
        """
        INSERT INTO answer_attempts (
          id, question_id, interaction_mode, user_answer, answer_payload_json, result,
          missing_points_json, error_reason, evaluation_json, source_refs_json, created_at, observation_context_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            id, question_id, interaction_mode, user_answer, answer_payload_json, result,
            missing_points_json, error_reason, evaluation_json, source_refs_json, created_at, observation_context_json,
        ),
    )


def get_answer_attempt(conn: sqlite3.Connection, attempt_id: str) -> sqlite3.Row | None:
    """One Attempt row (read-only), used to project the recorded answer facts."""

    return conn.execute(
        "SELECT * FROM answer_attempts WHERE id = ?;",
        (attempt_id,),
    ).fetchone()


def list_answer_attempts(conn: sqlite3.Connection, question_id: str) -> list[sqlite3.Row]:
    """Newest first; append-only rowid breaks timestamp ties by insertion order."""
    rows = conn.execute(
        """
        SELECT * FROM answer_attempts
        WHERE question_id = ?
        ORDER BY created_at DESC, rowid DESC;
        """,
        (question_id,),
    ).fetchall()
    return list(rows)


def insert_answer_attempt_idempotency(
    conn: sqlite3.Connection,
    *,
    question_id: str,
    idempotency_key: str,
    request_fingerprint: str,
    attempt_id: str,
    created_at: str,
) -> None:
    """Record which Attempt a client's idempotency key produced.

    Written in the caller's transaction, next to ``insert_answer_attempt``: the
    mapping and its Attempt are one fact, so a failure here must roll the
    Attempt back rather than leave an unmapped row behind.
    """
    _reserve_write(conn)
    conn.execute(
        """
        INSERT INTO answer_attempt_idempotency (
          question_id, idempotency_key, request_fingerprint, attempt_id, created_at
        ) VALUES (?, ?, ?, ?, ?);
        """,
        (question_id, idempotency_key, request_fingerprint, attempt_id, created_at),
    )


def get_answer_attempt_idempotency(
    conn: sqlite3.Connection,
    *,
    question_id: str,
    idempotency_key: str,
) -> sqlite3.Row | None:
    """The committed (fingerprint, Attempt) pair for a key, with the Attempt's facts.

    Joined to ``answer_attempts`` so a replay can rebuild the original response
    from stored facts instead of re-judging the submission.
    """
    return conn.execute(
        """
        SELECT m.attempt_id, m.request_fingerprint, m.created_at,
               aa.user_answer, aa.result, aa.missing_points_json, aa.error_reason,
               aa.evaluation_json, aa.observation_context_json
        FROM answer_attempt_idempotency m
        JOIN answer_attempts aa ON aa.id = m.attempt_id
        WHERE m.question_id = ? AND m.idempotency_key = ?;
        """,
        (question_id, idempotency_key),
    ).fetchone()


def insert_weakness_item(
    conn: sqlite3.Connection,
    *,
    id: str,
    document_id: str,
    learning_unit_id: str,
    question_id: str,
    attempt_id: str,
    concept: str,
    missing_point: str,
    error_reason: str,
    source_refs_json: str,
    review_status: str,
    created_at: str,
    updated_at: str,
    evidence_type: str | None = None,
) -> None:
    """Insert the question's one weakness row.

    ``evidence_type`` records which class the row is evidence *of*
    (``failed_criterion`` / ``hint_dependency``, closed by the 0019 CHECK).
    ``None`` is kept for callers that predate the column, exactly like the rows
    that were written before it: readers fall back to the historical sentence
    rule instead of being told a class the writer did not state.
    """
    _reserve_write(conn)
    require_current_unit(conn, learning_unit_id)
    require_current_question(conn, question_id)
    conn.execute(
        """
        INSERT INTO weakness_items (
          id, document_id, learning_unit_id, question_id, attempt_id,
          concept, missing_point, error_reason, source_refs_json,
          review_status, review_count, last_reviewed_at,
          created_at, updated_at, evidence_type
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, ?, ?, ?);
        """,
        (id, document_id, learning_unit_id, question_id, attempt_id,
         concept, missing_point, error_reason, source_refs_json,
         review_status, created_at, updated_at, evidence_type),
    )


def find_weakness_item_for_question(
    conn: sqlite3.Connection,
    *,
    document_id: str,
    learning_unit_id: str,
    question_id: str,
) -> sqlite3.Row | None:
    return conn.execute(
        """
        SELECT * FROM weakness_items
        WHERE document_id = ?
          AND learning_unit_id = ?
          AND question_id = ?
        ORDER BY created_at ASC, id ASC
        LIMIT 1;
        """,
        (document_id, learning_unit_id, question_id),
    ).fetchone()


def update_weakness_item(
    conn: sqlite3.Connection,
    *,
    id: str,
    attempt_id: str,
    missing_point: str,
    error_reason: str,
    source_refs_json: str,
    updated_at: str,
    evidence_type: str | None = None,
) -> None:
    """Rewrite a weakness row's statement (and the class that statement is).

    ``evidence_type`` follows the texts it is written with: the class describes
    the statement now stored, so a writer that replaces the statement also
    states its class. A caller that only moves ``review_status`` uses
    :func:`update_weakness_review_status` and leaves both untouched.
    """
    _require_projection_current(conn, "weakness_items", id)
    conn.execute(
        """
        UPDATE weakness_items
        SET attempt_id = ?,
            missing_point = ?,
            error_reason = ?,
            source_refs_json = ?,
            updated_at = ?,
            evidence_type = ?
        WHERE id = ?;
        """,
        (attempt_id, missing_point, error_reason, source_refs_json, updated_at, evidence_type, id),
    )


def list_weakness_items(conn: sqlite3.Connection, document_id: str) -> list[sqlite3.Row]:
    rows = conn.execute(
        """
        SELECT * FROM weakness_items
        WHERE document_id = ?
        ORDER BY created_at DESC, id DESC;
        """,
        (document_id,),
    ).fetchall()
    return list(rows)


def get_weakness_item(conn: sqlite3.Connection, weakness_item_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM weakness_items WHERE id = ?;",
        (weakness_item_id,),
    ).fetchone()


def insert_review_task(
    conn: sqlite3.Connection,
    *,
    id: str,
    weakness_item_id: str,
    document_id: str,
    learning_unit_id: str,
    question_id: str,
    source_attempt_id: str,
    action_type: str,
    status: str,
    created_at: str,
) -> None:
    _reserve_write(conn)
    require_current_unit(conn, learning_unit_id)
    require_current_question(conn, question_id)
    conn.execute(
        """
        INSERT INTO review_tasks (
          id, weakness_item_id, document_id, learning_unit_id,
          question_id, source_attempt_id, action_type, status,
          created_at, started_at, action_completed_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL);
        """,
        (
            id,
            weakness_item_id,
            document_id,
            learning_unit_id,
            question_id,
            source_attempt_id,
            action_type,
            status,
            created_at,
        ),
    )


def insert_recall_review_task(
    conn: sqlite3.Connection,
    *,
    id: str,
    document_id: str,
    learning_unit_id: str,
    question_id: str,
    source_attempt_id: str,
    created_at: str,
    started_at: str,
) -> None:
    """Create a record-derived recall review in the caller's transaction.

    Recall reviews have no WeaknessItem, so they cannot use insert_review_task.
    """
    _reserve_write(conn)
    conn.execute(
        """
        INSERT INTO review_tasks (
          id, weakness_item_id, document_id, learning_unit_id,
          question_id, source_attempt_id, action_type, status,
          created_at, started_at
        ) VALUES (?, NULL, ?, ?, ?, ?, 'review_learning_unit', 'in_progress', ?, ?);
        """,
        (id, document_id, learning_unit_id, question_id, source_attempt_id, created_at, started_at),
    )


_REVIEW_TASK_SELECT = """
SELECT
  rt.*,
  wi.concept,
  wi.missing_point,
  wi.error_reason,
  wi.source_refs_json,
  lu.title AS learning_unit_title,
  q.stem AS question_stem
FROM review_tasks rt
JOIN weakness_items wi ON wi.id = rt.weakness_item_id
JOIN learning_units lu ON lu.id = rt.learning_unit_id
JOIN questions q ON q.id = rt.question_id
"""


def find_review_task_for_weakness(
    conn: sqlite3.Connection,
    weakness_item_id: str,
) -> sqlite3.Row | None:
    return conn.execute(
        _REVIEW_TASK_SELECT + " WHERE rt.weakness_item_id = ?;",
        (weakness_item_id,),
    ).fetchone()


def get_review_task(conn: sqlite3.Connection, review_task_id: str) -> sqlite3.Row | None:
    return conn.execute(
        _REVIEW_TASK_SELECT + " WHERE rt.id = ?;",
        (review_task_id,),
    ).fetchone()


def get_review_task_record(
    conn: sqlite3.Connection,
    review_task_id: str,
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM review_tasks WHERE id = ?;",
        (review_task_id,),
    ).fetchone()


def list_review_tasks(conn: sqlite3.Connection, document_id: str) -> list[sqlite3.Row]:
    rows = conn.execute(
        _REVIEW_TASK_SELECT
        + """
        WHERE rt.document_id = ?
        ORDER BY
          CASE rt.status
            WHEN 'in_progress' THEN 0
            WHEN 'pending' THEN 1
            WHEN 'awaiting_validation' THEN 2
            ELSE 3
          END,
          rt.created_at DESC,
          rt.id DESC;
        """,
        (document_id,),
    ).fetchall()
    return list(rows)


def sync_review_task_source_attempt(
    conn: sqlite3.Connection,
    *,
    review_task_id: str,
    source_attempt_id: str,
    next_status: str,
) -> int:
    """Point the task at new evidence and apply the caller's status decision.

    The transition itself is a Review-domain rule, so this primitive only
    writes the already-decided status. It returns the row count so callers can
    tell an applied update from a missing task.
    """
    _require_projection_current(conn, "review_tasks", review_task_id)
    cursor = conn.execute(
        """
        UPDATE review_tasks
        SET source_attempt_id = ?,
            status = ?
        WHERE id = ?;
        """,
        (source_attempt_id, next_status, review_task_id),
    )
    return cursor.rowcount


def update_review_task_started(
    conn: sqlite3.Connection,
    *,
    review_task_id: str,
    started_at: str,
) -> None:
    _require_projection_current(conn, "review_tasks", review_task_id)
    conn.execute(
        """
        UPDATE review_tasks
        SET status = 'in_progress', started_at = ?
        WHERE id = ? AND status = 'pending';
        """,
        (started_at, review_task_id),
    )


def update_review_task_completed(
    conn: sqlite3.Connection,
    *,
    review_task_id: str,
    action_completed_at: str,
) -> None:
    _require_projection_current(conn, "review_tasks", review_task_id)
    conn.execute(
        """
        UPDATE review_tasks
        SET status = 'awaiting_validation', action_completed_at = ?
        WHERE id = ? AND status = 'in_progress';
        """,
        (action_completed_at, review_task_id),
    )


def update_recall_review_task_completed(
    conn: sqlite3.Connection,
    *,
    review_task_id: str,
    action_completed_at: str,
    validation_attempt_id: str,
    validated_at: str,
) -> None:
    """Record the single recall validation Attempt on a record-derived review.

    This is the recall path's own completion shape; it is not the
    WeaknessItem-backed transition in update_review_task_validation.
    """
    _reserve_write(conn)
    conn.execute(
        """
        UPDATE review_tasks
        SET status = 'awaiting_validation',
            action_completed_at = ?,
            validation_attempt_id = ?,
            validation_count = 1,
            validation_result = 'unknown',
            validated_at = ?
        WHERE id = ?;
        """,
        (action_completed_at, validation_attempt_id, validated_at, review_task_id),
    )


def get_review_validation_attempt_by_key(
    conn: sqlite3.Connection,
    *,
    review_task_id: str,
    idempotency_key: str,
) -> sqlite3.Row | None:
    return conn.execute(
        """
        SELECT rva.*, aa.user_answer, aa.answer_payload_json,
               aa.missing_points_json, aa.error_reason, aa.evaluation_json, aa.observation_context_json,
               q.explanation, q.source_refs_json,
               (
                 SELECT COUNT(*)
                 FROM review_validation_attempts previous
                 WHERE previous.review_task_id = rva.review_task_id
                   AND previous.rowid <= rva.rowid
               ) AS validation_count
        FROM review_validation_attempts rva
        JOIN answer_attempts aa ON aa.id = rva.answer_attempt_id
        JOIN questions q ON q.id = aa.question_id
        WHERE rva.review_task_id = ? AND rva.idempotency_key = ?;
        """,
        (review_task_id, idempotency_key),
    ).fetchone()


def get_latest_review_validation_feedback(
    conn: sqlite3.Connection,
    *,
    review_task_id: str,
) -> sqlite3.Row | None:
    """Return feedback only when an actual validation Attempt exists."""
    return conn.execute(
        """
        SELECT rva.result, rva.created_at,
               aa.missing_points_json, aa.error_reason,
               q.explanation, q.source_refs_json
        FROM review_validation_attempts rva
        JOIN answer_attempts aa ON aa.id = rva.answer_attempt_id
        JOIN questions q ON q.id = aa.question_id
        WHERE rva.review_task_id = ?
        ORDER BY rva.created_at DESC, rva.rowid DESC
        LIMIT 1;
        """,
        (review_task_id,),
    ).fetchone()


def insert_review_validation_attempt(
    conn: sqlite3.Connection,
    *,
    answer_attempt_id: str,
    review_task_id: str,
    idempotency_key: str,
    request_fingerprint: str,
    result: str,
    created_at: str,
) -> None:
    _require_projection_current(conn, "review_tasks", review_task_id)
    conn.execute(
        """
        INSERT INTO review_validation_attempts (
          answer_attempt_id, review_task_id, idempotency_key,
          request_fingerprint, result, created_at
        ) VALUES (?, ?, ?, ?, ?, ?);
        """,
        (
            answer_attempt_id,
            review_task_id,
            idempotency_key,
            request_fingerprint,
            result,
            created_at,
        ),
    )


def insert_recall_review_validation_attempt(
    conn: sqlite3.Connection,
    *,
    answer_attempt_id: str,
    review_task_id: str,
    idempotency_key: str,
    request_fingerprint: str,
    result: str,
    created_at: str,
) -> None:
    """Insert the recall path's validation row in the caller's transaction."""
    _reserve_write(conn)
    conn.execute(
        """
        INSERT INTO review_validation_attempts (
          answer_attempt_id, review_task_id, idempotency_key,
          request_fingerprint, result, created_at
        ) VALUES (?, ?, ?, ?, ?, ?);
        """,
        (answer_attempt_id, review_task_id, idempotency_key, request_fingerprint, result, created_at),
    )


def update_review_task_validation(
    conn: sqlite3.Connection,
    *,
    review_task_id: str,
    expected_status: str,
    next_status: str,
    validation_attempt_id: str,
    validation_result: str,
    validated_at: str,
) -> bool:
    _require_projection_current(conn, "review_tasks", review_task_id)
    cursor = conn.execute(
        """
        UPDATE review_tasks
        SET status = ?,
            validation_attempt_id = ?,
            validation_count = validation_count + 1,
            validation_result = ?,
            validated_at = ?,
            source_attempt_id = CASE
              WHEN ? = 'pending' THEN ?
              ELSE source_attempt_id
            END
        WHERE id = ? AND status = ?;
        """,
        (
            next_status,
            validation_attempt_id,
            validation_result,
            validated_at,
            next_status,
            validation_attempt_id,
            review_task_id,
            expected_status,
        ),
    )
    return cursor.rowcount == 1


def update_weakness_review_status(
    conn: sqlite3.Connection,
    *,
    weakness_item_id: str,
    review_status: str,
    updated_at: str,
) -> None:
    _require_projection_current(conn, "weakness_items", weakness_item_id)
    conn.execute(
        """
        UPDATE weakness_items
        SET review_status = ?, updated_at = ?
        WHERE id = ?;
        """,
        (review_status, updated_at, weakness_item_id),
    )


# Explicit operational projections. Raw getters/lists above remain historical reads.
def list_current_learning_units(conn: sqlite3.Connection, document_id: str) -> list[sqlite3.Row]:
    return list(conn.execute("""SELECT lu.* FROM learning_units lu JOIN documents d ON d.id = lu.document_id
        WHERE lu.document_id = ? AND lu.content_revision_id = d.current_content_revision_id
        ORDER BY lu.created_at, lu.id""", (document_id,)).fetchall())


def list_current_weakness_items(conn: sqlite3.Connection, document_id: str) -> list[sqlite3.Row]:
    return list(conn.execute("""SELECT wi.* FROM weakness_items wi
        JOIN learning_units lu ON lu.id = wi.learning_unit_id JOIN documents d ON d.id = lu.document_id
        WHERE wi.document_id = ? AND lu.content_revision_id = d.current_content_revision_id
        ORDER BY wi.created_at DESC, wi.id DESC""", (document_id,)).fetchall())


def list_current_review_tasks(conn: sqlite3.Connection, document_id: str) -> list[sqlite3.Row]:
    return list(conn.execute(_REVIEW_TASK_SELECT + """
        JOIN documents d ON d.id = lu.document_id
        WHERE rt.document_id = ? AND lu.content_revision_id = d.current_content_revision_id
        ORDER BY CASE rt.status WHEN 'in_progress' THEN 0 WHEN 'pending' THEN 1
        WHEN 'awaiting_validation' THEN 2 ELSE 3 END, rt.created_at DESC, rt.id DESC""", (document_id,)).fetchall())


def list_document_ids_with_weakness_items(conn: sqlite3.Connection) -> list[str]:
    """Documents that own at least one WeaknessItem, for repair scans."""
    return [
        str(row[0])
        for row in conn.execute(
            "SELECT DISTINCT document_id FROM weakness_items ORDER BY document_id;"
        ).fetchall()
    ]
