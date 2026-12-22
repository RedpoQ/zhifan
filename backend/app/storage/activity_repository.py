"""Storage primitives for learning activities and observations.

Ownership (docs/architecture/DESKTOP_V1_CONTRACTS.md §4): this module owns the
row-level writes and reads for ``learning_activities``, ``activity_resources``,
``activity_goals``, ``external_learning_records`` and ``learning_observations``.
Like every other module in ``app/storage`` it receives an open connection and
never commits, rolls back, or opens one of its own (G8), and it never imports
``app.services`` (G1).

Two deliberate boundaries:

* These primitives do not decide business rules (idempotency replay, revision
  conflicts, which activity an observation belongs to); that is
  ``app/services/activity_service.py``.
* Legacy facts are never copied here. ``list_legacy_attempt_refs`` only *reads*
  ``answer_attempts`` so a projection can point at the original row.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from typing import Any

from app.models.answer_submission import (
    EVIDENCE_HINT_DEPENDENCY,
    HINT_DEPENDENCY_MISSING_POINT,
)


def insert_activity(
    conn: sqlite3.Connection,
    *,
    id: str,
    activity_kind: str,
    title: str | None,
    status: str,
    started_at: str,
    ended_at: str | None,
    duration_seconds: int | None,
    timezone: str | None,
    created_at: str,
    updated_at: str,
) -> None:
    conn.execute(
        """
        INSERT INTO learning_activities (
          id, activity_kind, title, status, started_at, ended_at,
          duration_seconds, timezone, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            id, activity_kind, title, status, started_at, ended_at,
            duration_seconds, timezone, created_at, updated_at,
        ),
    )


def get_activity(conn: sqlite3.Connection, activity_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM learning_activities WHERE id = ?", (activity_id,)
    ).fetchone()


def update_activity_completion(
    conn: sqlite3.Connection,
    *,
    activity_id: str,
    status: str,
    ended_at: str,
    duration_seconds: int | None,
    updated_at: str,
    expected_status: str,
) -> int:
    """Close an activity, refusing to move it out of ``expected_status``.

    The precondition lives in the UPDATE's WHERE clause so a concurrent writer
    cannot slip a different status transition in between read and write.
    """
    cursor = conn.execute(
        """
        UPDATE learning_activities
        SET status = ?, ended_at = ?, duration_seconds = ?, updated_at = ?
        WHERE id = ? AND status = ?;
        """,
        (status, ended_at, duration_seconds, updated_at, activity_id, expected_status),
    )
    return cursor.rowcount


def list_activity_resources(conn: sqlite3.Connection, activity_id: str) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            """
            SELECT * FROM activity_resources
            WHERE activity_id = ?
            ORDER BY resource_kind, resource_id;
            """,
            (activity_id,),
        ).fetchall()
    )


def list_activity_ids_for_scope(
    conn: sqlite3.Connection,
    *,
    resources: Sequence[tuple[str, str]] = (),
    activity_ids: Sequence[str] = (),
    limit: int = 200,
) -> list[str]:
    """Return activity ids linked to any supplied resource or explicit id."""
    clauses: list[str] = []
    params: list[object] = []
    for kind, identifier in resources:
        clauses.append(
            "EXISTS (SELECT 1 FROM activity_resources ar"
            " WHERE ar.activity_id = a.id"
            " AND ar.resource_kind = ? AND ar.resource_id = ?)"
        )
        params.extend((kind, identifier))
    if activity_ids:
        placeholders = ", ".join("?" for _ in activity_ids)
        clauses.append(f"a.id IN ({placeholders})")
        params.extend(activity_ids)
    if not clauses or limit <= 0:
        return []
    rows = conn.execute(
        f"""
        SELECT a.id FROM learning_activities a
        WHERE {' OR '.join(clauses)}
        ORDER BY a.started_at DESC, a.rowid DESC
        LIMIT ?;
        """,
        (*params, limit),
    ).fetchall()
    return [str(row[0]) for row in rows]


def link_activity_resource(
    conn: sqlite3.Connection,
    *,
    activity_id: str,
    resource_kind: str,
    resource_id: str,
    resource_revision: str | None,
    created_at: str,
) -> None:
    """Link a resource to an activity; repeating the call only fills a gap.

    An observation inserted afterwards holds a composite foreign key on this
    row, so linking must happen first in the same transaction.
    """
    conn.execute(
        """
        INSERT INTO activity_resources (
          activity_id, resource_kind, resource_id, resource_revision, created_at
        ) VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(activity_id, resource_kind, resource_id) DO UPDATE SET
          resource_revision = COALESCE(activity_resources.resource_revision, excluded.resource_revision);
        """,
        (activity_id, resource_kind, resource_id, resource_revision, created_at),
    )


def link_activity_goal(
    conn: sqlite3.Connection, *, activity_id: str, goal_id: str, created_at: str
) -> None:
    conn.execute(
        """
        INSERT INTO activity_goals (activity_id, goal_id, created_at)
        VALUES (?, ?, ?)
        ON CONFLICT(activity_id, goal_id) DO NOTHING;
        """,
        (activity_id, goal_id, created_at),
    )


def list_activity_goals(conn: sqlite3.Connection, activity_id: str) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT * FROM activity_goals WHERE activity_id = ? ORDER BY goal_id;",
            (activity_id,),
        ).fetchall()
    )


def insert_external_learning_record(
    conn: sqlite3.Connection,
    *,
    id: str,
    activity_id: str | None,
    raw_text: str,
    parsed_json: str,
    occurred_on: str | None,
    timezone: str | None,
    reported_at: str,
    dedupe_key: str,
    request_fingerprint: str,
    created_at: str,
    platform: str | None = None,
    source_url: str | None = None,
) -> None:
    """Insert one record; ``platform``/``source_url`` are ``NULL`` when unstated.

    ``NULL`` is the only spelling of "not recorded": the Service layer normalises
    a blank string away before it gets here, and the column ``CHECK`` refuses a
    stored blank as a second line.
    """
    conn.execute(
        """
        INSERT INTO external_learning_records (
          id, activity_id, raw_text, parsed_json, occurred_on, timezone,
          reported_at, dedupe_key, request_fingerprint, created_at,
          platform, source_url
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            id, activity_id, raw_text, parsed_json, occurred_on, timezone,
            reported_at, dedupe_key, request_fingerprint, created_at,
            platform, source_url,
        ),
    )


def get_external_learning_record(
    conn: sqlite3.Connection, record_id: str
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM external_learning_records WHERE id = ?", (record_id,)
    ).fetchone()


def list_external_learning_records(
    conn: sqlite3.Connection, *, limit: int
) -> list[sqlite3.Row]:
    """Newest reported external records first, with a caller-owned row window."""
    return list(
        conn.execute(
            """
            SELECT * FROM external_learning_records
            ORDER BY reported_at DESC, rowid DESC
            LIMIT ?;
            """,
            (limit,),
        ).fetchall()
    )


def count_external_learning_records(conn: sqlite3.Connection) -> int:
    row = conn.execute(
        "SELECT COUNT(*) FROM external_learning_records;"
    ).fetchone()
    return int(row[0]) if row is not None else 0


def find_external_record_by_dedupe_key(
    conn: sqlite3.Connection, dedupe_key: str
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM external_learning_records WHERE dedupe_key = ?", (dedupe_key,)
    ).fetchone()


def insert_learning_observation(
    conn: sqlite3.Connection,
    *,
    id: str,
    activity_id: str,
    resource_kind: str,
    resource_id: str,
    source_type: str,
    method: str,
    hint_used: bool,
    occurred_at: str,
    observed_revision: str | None,
    body: str,
    details_json: str,
    dedupe_key: str,
    request_fingerprint: str,
    supersedes_id: str | None,
    created_at: str,
    hint_recorded: int = 0,
) -> None:
    conn.execute(
        """
        INSERT INTO learning_observations (
          id, activity_id, resource_kind, resource_id, source_type, method,
          hint_used, occurred_at, observed_revision, body, details_json,
          dedupe_key, request_fingerprint, supersedes_id, created_at,
          hint_recorded
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            id, activity_id, resource_kind, resource_id, source_type, method,
            1 if hint_used else 0, occurred_at, observed_revision, body,
            details_json, dedupe_key, request_fingerprint, supersedes_id,
            created_at, 1 if hint_recorded else 0,
        ),
    )


def find_observation_by_dedupe_key(
    conn: sqlite3.Connection, dedupe_key: str
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM learning_observations WHERE dedupe_key = ?", (dedupe_key,)
    ).fetchone()


def get_observation(conn: sqlite3.Connection, observation_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM learning_observations WHERE id = ?", (observation_id,)
    ).fetchone()


def list_activity_observations(
    conn: sqlite3.Connection, activity_id: str
) -> list[sqlite3.Row]:
    """Newest first; rowid breaks timestamp ties by insertion order."""
    return list(
        conn.execute(
            """
            SELECT * FROM learning_observations
            WHERE activity_id = ?
            ORDER BY occurred_at DESC, rowid DESC;
            """,
            (activity_id,),
        ).fetchall()
    )


def list_recent_observations(
    conn: sqlite3.Connection,
    *,
    study_thread_id: str | None = None,
    objective_version_id: str | None = None,
    content_revision_id: str | None = None,
    learning_unit_id: str | None = None,
    document_id: str | None = None,
    limit: int = 200,
) -> list[sqlite3.Row]:
    """Newest-first read-only observations inside the stated scope dimensions.

    Every supplied dimension is a hard filter: a row that cannot prove it belongs
    to that thread, Objective version, content revision or learning unit is
    excluded rather than guessed into scope. Thread identity comes from the
    deterministic practice-pack activity id or an explicit thread field in the
    observation details; the frozen pack receipt supplies the Objective version,
    revision and unit of a pack observation, and a question-bound observation
    falls back to the question's own Objective version and unit. No row is
    written, updated or migrated here.
    """

    clauses: list[str] = []
    params: list[object] = []
    pack_activity = (
        None if study_thread_id is None else f"activity-pack-{study_thread_id}"
    )
    if study_thread_id is not None:
        clauses.append(
            "(activity_id = ? OR json_extract(details_json, '$.threadId') = ?"
            " OR json_extract(details_json, '$.studyThreadId') = ?)"
        )
        params.extend((pack_activity, study_thread_id, study_thread_id))
    if objective_version_id is not None:
        clauses.append(
            "(json_extract(details_json, '$.objectiveVersionId') = ?"
            " OR question_objective_version_id = ?"
            " OR pack_objective_version_id = ?)"
        )
        params.extend(
            (objective_version_id, objective_version_id, objective_version_id)
        )
    if content_revision_id is not None:
        clauses.append(
            "COALESCE(NULLIF(observed_revision, ''),"
            " NULLIF(resource_revision, ''),"
            " NULLIF(json_extract(details_json, '$.contentRevisionId'), ''),"
            " NULLIF(pack_content_revision_id, '')) = ?"
        )
        params.append(content_revision_id)
    if learning_unit_id is not None:
        unit_clause = (
            "(json_extract(details_json, '$.unitId') = ?"
            " OR question_learning_unit_id = ?"
            " OR pack_unit_id = ?"
            " OR (resource_kind IN ('reading', 'lesson') AND resource_id = ?)"
        )
        unit_params: list[object] = [
            learning_unit_id,
            learning_unit_id,
            learning_unit_id,
            learning_unit_id,
        ]
        if pack_activity is not None:
            unit_clause += " OR activity_id = ?"
            unit_params.append(pack_activity)
        clauses.append(unit_clause + ")")
        params.extend(unit_params)
    if document_id is not None:
        doc_clause = (
            "((resource_kind = 'document' AND resource_id = ?)"
            " OR (resource_kind IN ('reading', 'lesson') AND resource_id IN"
            " (SELECT id FROM learning_units WHERE document_id = ?))"
            " OR question_document_id = ?"
        )
        doc_params: list[object] = [document_id, document_id, document_id]
        if pack_activity is not None:
            doc_clause += " OR activity_id = ?"
            doc_params.append(pack_activity)
        clauses.append(doc_clause + ")")
        params.extend(doc_params)
    if not clauses or limit <= 0:
        return []
    question_id = (
        "COALESCE(json_extract(o.details_json, '$.questionId'),"
        " CASE WHEN o.resource_kind = 'practice' THEN o.resource_id ELSE NULL END)"
    )
    pack_receipt = (
        "FROM study_thread_receipts sr"
        " WHERE sr.command = 'generate_structured_practice_pack'"
        " AND json_extract(o.details_json, '$.packId') IS NOT NULL"
        " AND json_extract(sr.result_json, '$.pack.packId')"
        " = json_extract(o.details_json, '$.packId')"
        " ORDER BY sr.rowid DESC LIMIT 1"
    )
    where = " AND ".join(clauses)
    rows = conn.execute(
        f"""
        SELECT * FROM (
          SELECT o.*, o.rowid AS rowid,
            (SELECT json_extract(sr.result_json, '$.objectiveVersionId')
               {pack_receipt}) AS pack_objective_version_id,
            (SELECT json_extract(sr.result_json, '$.contentRevisionId')
               {pack_receipt}) AS pack_content_revision_id,
            (SELECT json_extract(sr.result_json, '$.unitId')
               {pack_receipt}) AS pack_unit_id,
            (SELECT q.objective_version_id FROM questions q
              WHERE q.id = {question_id}) AS question_objective_version_id,
            (SELECT q.learning_unit_id FROM questions q
              WHERE q.id = {question_id}) AS question_learning_unit_id,
            (SELECT lu.document_id FROM questions q
               JOIN learning_units lu ON lu.id = q.learning_unit_id
              WHERE q.id = {question_id}) AS question_document_id,
            (SELECT ar.resource_revision FROM activity_resources ar
              WHERE ar.activity_id = o.activity_id
                AND ar.resource_kind = o.resource_kind
                AND ar.resource_id = o.resource_id) AS resource_revision
          FROM learning_observations o
        ) scoped
        WHERE {where}
        ORDER BY occurred_at DESC, rowid DESC
        LIMIT ?;
        """,
        (*params, limit),
    ).fetchall()
    return list(rows)


def get_document_current_revision(conn: sqlite3.Connection, document_id: str) -> str | None:
    """Current content revision, or ``None`` when the document does not exist."""
    row = conn.execute(
        "SELECT current_content_revision_id FROM documents WHERE id = ?", (document_id,)
    ).fetchone()
    return None if row is None else row["current_content_revision_id"]


def get_learning_unit_revision(conn: sqlite3.Connection, unit_id: str) -> str | None:
    """Content revision the unit was extracted from, or ``None`` when unknown."""
    row = conn.execute(
        "SELECT content_revision_id FROM learning_units WHERE id = ?", (unit_id,)
    ).fetchone()
    return None if row is None else row["content_revision_id"]


def list_legacy_attempt_refs(
    conn: sqlite3.Connection, *, document_id: str, limit: int = 100
) -> list[dict[str, Any]]:
    """Read-only adapter over legacy ``answer_attempts`` rows.

    Returns references, not copies: the identity stays ``attemptId`` in
    ``answer_attempts``. No row is created, updated or migrated here.
    """
    rows = conn.execute(
        """
        SELECT a.id AS attempt_id,
               a.question_id AS question_id,
               q.learning_unit_id AS learning_unit_id,
               lu.content_revision_id AS content_revision_id,
               a.result AS result,
               a.created_at AS occurred_at,
               (SELECT COUNT(*) FROM attempt_self_assessments s
                 WHERE s.attempt_id = a.id) AS self_assessment_count,
               (SELECT COUNT(*) FROM recall_submissions r
                 WHERE r.attempt_id = a.id) AS recall_submission_count
        FROM answer_attempts a
        JOIN questions q ON q.id = a.question_id
        JOIN learning_units lu ON lu.id = q.learning_unit_id
        WHERE lu.document_id = ?
        ORDER BY a.created_at DESC, a.rowid DESC
        LIMIT ?;
        """,
        (document_id, limit),
    ).fetchall()
    return [
        {
            "observationRef": {
                "kind": "legacy_attempt",
                "attemptId": row["attempt_id"],
                "questionId": row["question_id"],
                "learningUnitId": row["learning_unit_id"],
                "documentId": document_id,
                "contentRevisionId": row["content_revision_id"],
            },
            "sourceType": "app_observed",
            "occurredAt": row["occurred_at"],
            "systemEvaluation": {
                "result": row["result"],
                "limitation": "legacy_text_match_is_not_competence",
            },
            "selfAssessmentCount": row["self_assessment_count"],
            "recallSubmissionCount": row["recall_submission_count"],
        }
        for row in rows
    ]


def attempt_support_facts(
    conn: sqlite3.Connection, attempt_ids: Sequence[str]
) -> dict[str, dict[str, Any]]:
    """Read-only hint support facts an Attempt already committed.

    ``requestFingerprint`` is the idempotency mapping's committed fingerprint and
    ``hasHintDependency`` the same hint-dependency WeaknessItem probe Release
    reads. Both are quoted, never decided, and no row is written.
    """
    ids = [str(item) for item in attempt_ids if item]
    if not ids:
        return {}
    placeholders = ", ".join("?" for _ in ids)
    rows = conn.execute(
        f"""SELECT a.id AS attempt_id,
                   i.request_fingerprint AS request_fingerprint,
                   EXISTS (
                       SELECT 1 FROM weakness_items w
                       WHERE w.attempt_id = a.id
                         AND (w.evidence_type = ?
                              OR (w.evidence_type IS NULL AND w.missing_point = ?))
                   ) AS has_hint_dependency
            FROM answer_attempts a
            LEFT JOIN answer_attempt_idempotency i ON i.attempt_id = a.id
            WHERE a.id IN ({placeholders});
        """,
        (EVIDENCE_HINT_DEPENDENCY, HINT_DEPENDENCY_MISSING_POINT, *ids),
    ).fetchall()
    return {
        str(row["attempt_id"]): {
            "requestFingerprint": row["request_fingerprint"],
            "hasHintDependency": bool(row["has_hint_dependency"]),
        }
        for row in rows
    }


def attempt_thread_links(
    conn: sqlite3.Connection, attempt_ids: Sequence[str]
) -> dict[str, dict[str, Any]]:
    """Read-only study-thread links of Answer Attempts.

    A challenge Attempt names its challenge in the payload the Answer owner wrote
    with it; a practice-pack Attempt maps to its receipt through the committed
    idempotency key (``pack:<key>``) and the same item id. Two different threads
    for one Attempt cannot be proven, so the link stays ``ambiguous`` instead of
    guessing one.
    """
    ids = [str(item) for item in attempt_ids if item]
    if not ids:
        return {}
    placeholders = ", ".join("?" for _ in ids)
    found: dict[str, list[tuple[str, str]]] = {}
    challenge_rows = conn.execute(
        f"""SELECT a.id AS attempt_id, c.thread_id AS thread_id
            FROM answer_attempts a
            JOIN study_thread_challenges c
              ON c.id = json_extract(a.answer_payload_json, '$.challengeId')
            WHERE a.id IN ({placeholders});
        """,
        ids,
    ).fetchall()
    for row in challenge_rows:
        found.setdefault(str(row["attempt_id"]), []).append(
            (str(row["thread_id"]), "study_thread_challenges")
        )
    pack_rows = conn.execute(
        f"""SELECT i.attempt_id AS attempt_id, r.thread_id AS thread_id
            FROM answer_attempt_idempotency i
            JOIN answer_attempts a ON a.id = i.attempt_id
            JOIN study_thread_receipts r
              ON i.idempotency_key = 'pack:' || r.idempotency_key
            WHERE i.attempt_id IN ({placeholders})
              AND r.thread_id IS NOT NULL
              AND json_extract(a.answer_payload_json, '$.source')
                  = 'study_thread_practice_pack'
              AND json_extract(r.result_json, '$.itemId')
                  = json_extract(a.answer_payload_json, '$.itemId');
        """,
        ids,
    ).fetchall()
    for row in pack_rows:
        found.setdefault(str(row["attempt_id"]), []).append(
            (str(row["thread_id"]), "study_thread_receipts")
        )
    links: dict[str, dict[str, Any]] = {}
    for attempt_id, pairs in found.items():
        thread_ids = sorted({thread_id for thread_id, _ in pairs})
        links[attempt_id] = {
            "threadId": thread_ids[0] if len(thread_ids) == 1 else None,
            "ambiguous": len(thread_ids) > 1,
            "sources": sorted({source for _, source in pairs}),
        }
    return links


def get_answer_attempt_locator(
    conn: sqlite3.Connection, attempt_id: str
) -> dict[str, Any] | None:
    """The ownership identifiers an Attempt points at, for scope checks."""

    row = conn.execute(
        """
        SELECT a.id AS attempt_id,
               a.question_id AS question_id,
               q.learning_unit_id AS learning_unit_id,
               lu.document_id AS document_id,
               lu.content_revision_id AS content_revision_id,
               a.result AS result,
               a.created_at AS occurred_at
        FROM answer_attempts a
        LEFT JOIN questions q ON q.id = a.question_id
        LEFT JOIN learning_units lu ON lu.id = q.learning_unit_id
        WHERE a.id = ?;
        """,
        (attempt_id,),
    ).fetchone()
    if row is None:
        return None
    return {
        "attemptId": str(row["attempt_id"]),
        "questionId": row["question_id"],
        "learningUnitId": row["learning_unit_id"],
        "documentId": row["document_id"],
        "contentRevisionId": row["content_revision_id"],
        "result": row["result"],
        "occurredAt": row["occurred_at"],
    }


def _attempt_thread_condition(alias: str) -> str:
    return f"""(
        EXISTS (
            SELECT 1 FROM study_thread_challenges c
            WHERE c.id = json_extract({alias}.answer_payload_json, '$.challengeId')
              AND c.thread_id = ?
        )
        OR EXISTS (
            SELECT 1 FROM answer_attempt_idempotency i
            JOIN study_thread_receipts r
              ON i.idempotency_key = 'pack:' || r.idempotency_key
            WHERE i.attempt_id = {alias}.id
              AND r.thread_id = ?
              AND json_extract({alias}.answer_payload_json, '$.source')
                  = 'study_thread_practice_pack'
              AND json_extract(r.result_json, '$.itemId')
                  = json_extract({alias}.answer_payload_json, '$.itemId')
        )
    )"""


def _like_pattern(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def search_answer_attempt_refs(
    conn: sqlite3.Connection,
    *,
    since: str | None = None,
    until: str | None = None,
    keyword: str | None = None,
    thread_id: str | None = None,
    document_id: str | None = None,
    learning_unit_id: str | None = None,
    content_revision_id: str | None = None,
    limit: int = 10,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    """Read-only Attempt references filtered by the stated history criteria.

    Results are ordered newest first and paged by explicit ``limit``/``offset``;
    the returned total is computed with the same filters so the caller can tell
    "last page" from "no records". Only the question stem and the learner's own
    answer are searched, never the question's standard answer or explanation.
    """

    clauses: list[str] = []
    params: list[object] = []
    if since is not None:
        clauses.append("a.created_at >= ?")
        params.append(since)
    if until is not None:
        clauses.append("a.created_at <= ?")
        params.append(until)
    if keyword is not None:
        pattern = _like_pattern(keyword)
        clauses.append(
            "(q.stem LIKE ? ESCAPE '\\' OR a.user_answer LIKE ? ESCAPE '\\')"
        )
        params.extend((pattern, pattern))
    if thread_id is not None:
        clauses.append(_attempt_thread_condition("a"))
        params.extend((thread_id, thread_id))
    if document_id is not None:
        clauses.append("lu.document_id = ?")
        params.append(document_id)
    if learning_unit_id is not None:
        clauses.append("q.learning_unit_id = ?")
        params.append(learning_unit_id)
    if content_revision_id is not None:
        clauses.append("lu.content_revision_id = ?")
        params.append(content_revision_id)
    where = "" if not clauses else " WHERE " + " AND ".join(clauses)
    base = """
        FROM answer_attempts a
        JOIN questions q ON q.id = a.question_id
        JOIN learning_units lu ON lu.id = q.learning_unit_id
    """
    total = conn.execute(
        f"SELECT COUNT(*) {base}{where};", tuple(params)
    ).fetchone()[0]
    rows = conn.execute(
        f"""
        SELECT a.id AS attempt_id,
               a.question_id AS question_id,
               lu.document_id AS document_id,
               q.learning_unit_id AS learning_unit_id,
               lu.content_revision_id AS content_revision_id,
               a.result AS result,
               a.created_at AS occurred_at
        {base}{where}
        ORDER BY a.created_at DESC, a.id DESC
        LIMIT ? OFFSET ?;
        """,
        (*params, limit, offset),
    ).fetchall()
    return [
        {
            "attemptId": str(row["attempt_id"]),
            "questionId": str(row["question_id"]),
            "documentId": str(row["document_id"]),
            "learningUnitId": str(row["learning_unit_id"]),
            "contentRevisionId": row["content_revision_id"],
            "result": row["result"],
            "occurredAt": row["occurred_at"],
        }
        for row in rows
    ], int(total)
