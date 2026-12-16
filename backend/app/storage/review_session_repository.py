"""Row-level storage for review sessions, their records and follow-up checks.

Ownership (docs/architecture/DESKTOP_V1_CONTRACTS.md §4): this module owns the
SQL for the six tables created by ``migrations/m0006_review_sessions.py``. Like
every module in ``app/storage`` it receives an open connection and never
commits, rolls back, begins a transaction, or opens its own (G8); it never
imports ``app.services`` (G1).

Deliberate boundaries:

* this module stores and returns rows; deciding what a legal scope is, which
  state transition is allowed, whether a write is an idempotent replay and when
  a follow-up check should be suggested is
  ``app/services/review_session_service.py``;
* the legacy ``review_tasks`` / ``weakness_items`` tables are **not** touched
  here. Their read-only projection lives in
  ``app/storage/legacy_review_repository.py``;
* ``review_sessions.state`` transitions always carry a precondition in the
  UPDATE's WHERE clause (``state`` + ``revision``), so a stale writer cannot
  slip a transition in between read and write.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Sequence


def require_persisted_row(
    row: sqlite3.Row | None, resource: str
) -> sqlite3.Row:
    if row is None:
        raise RuntimeError(f"Persisted review {resource} could not be read back")
    return row

# ---------------------------------------------------------------------------
# review_sessions
# ---------------------------------------------------------------------------


def get_session(conn: sqlite3.Connection, session_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM review_sessions WHERE id = ?;", (session_id,)
    ).fetchone()


def find_session_by_idempotency_key(
    conn: sqlite3.Connection, idempotency_key: str
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM review_sessions WHERE idempotency_key = ?;",
        (idempotency_key,),
    ).fetchone()


def insert_session(
    conn: sqlite3.Connection,
    *,
    id: str,
    scope_kind: str,
    scope_json: str,
    state: str,
    revision: int,
    activity_id: str | None,
    title: str | None,
    idempotency_key: str | None,
    request_fingerprint: str | None,
    created_at: str,
    updated_at: str,
    started_at: str | None,
    ended_at: str | None,
) -> None:
    conn.execute(
        """
        INSERT INTO review_sessions (
          id, scope_kind, scope_json, state, revision, activity_id, title,
          idempotency_key, request_fingerprint, created_at, updated_at,
          started_at, ended_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            id, scope_kind, scope_json, state, revision, activity_id, title,
            idempotency_key, request_fingerprint, created_at, updated_at,
            started_at, ended_at,
        ),
    )


def transition_session(
    conn: sqlite3.Connection,
    *,
    session_id: str,
    from_state: str,
    to_state: str,
    expected_revision: int,
    updated_at: str,
    started_at: str | None,
    ended_at: str | None,
) -> int:
    """Move one session, only from the expected state and revision.

    Returns the number of updated rows; ``0`` means another writer already
    moved it (or the caller's revision was stale) and the caller must report a
    conflict instead of pretending the transition happened.
    """
    cursor = conn.execute(
        """
        UPDATE review_sessions
        SET state = ?,
            revision = revision + 1,
            updated_at = ?,
            started_at = COALESCE(started_at, ?),
            ended_at = ?
        WHERE id = ? AND state = ? AND revision = ?;
        """,
        (
            to_state, updated_at, started_at, ended_at,
            session_id, from_state, expected_revision,
        ),
    )
    return cursor.rowcount


def list_sessions(
    conn: sqlite3.Connection,
    *,
    scope_kind: str | None = None,
    states: Sequence[str] | None = None,
    limit: int = 50,
) -> list[sqlite3.Row]:
    """Return the newest sessions, optionally narrowed by scope and state.

    ``states`` narrows the rows **before** ``LIMIT`` runs, so a caller that only
    wants the still-open sessions never loses them to newer closed ones. When
    ``states`` is ``None`` the query is the legacy listing: every state, same
    order, same window.
    """
    if states is not None and not states:
        # `state IN ()` is not valid SQL; an explicit empty selection selects
        # nothing, which is what the caller asked for.
        return []

    conditions: list[str] = []
    parameters: list[object] = []
    if scope_kind is not None:
        conditions.append("scope_kind = ?")
        parameters.append(scope_kind)
    if states is not None:
        placeholders = ", ".join("?" for _ in states)
        conditions.append(f"state IN ({placeholders})")
        parameters.extend(states)
    where = f" WHERE {' AND '.join(conditions)}" if conditions else ""

    rows = conn.execute(
        f"""
        SELECT * FROM review_sessions{where}
        ORDER BY created_at DESC, id DESC
        LIMIT ?;
        """,
        (*parameters, limit),
    ).fetchall()
    return list(rows)


# ---------------------------------------------------------------------------
# review_session_prompts
# ---------------------------------------------------------------------------


def find_prompt_by_dedupe_key(
    conn: sqlite3.Connection, dedupe_key: str
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM review_session_prompts WHERE dedupe_key = ?;",
        (dedupe_key,),
    ).fetchone()


def get_prompt(conn: sqlite3.Connection, prompt_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM review_session_prompts WHERE id = ?;", (prompt_id,)
    ).fetchone()


def next_prompt_sequence(conn: sqlite3.Connection, session_id: str) -> int:
    row = conn.execute(
        "SELECT COALESCE(MAX(sequence), 0) AS last FROM review_session_prompts"
        " WHERE session_id = ?;",
        (session_id,),
    ).fetchone()
    return int(row["last"]) + 1


def insert_prompt(
    conn: sqlite3.Connection,
    *,
    id: str,
    session_id: str,
    sequence: int,
    interaction: str,
    body: str,
    origin: str,
    origin_ref: str | None,
    dedupe_key: str,
    request_fingerprint: str,
    created_at: str,
) -> None:
    conn.execute(
        """
        INSERT INTO review_session_prompts (
          id, session_id, sequence, interaction, body, origin, origin_ref,
          dedupe_key, request_fingerprint, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            id, session_id, sequence, interaction, body, origin, origin_ref,
            dedupe_key, request_fingerprint, created_at,
        ),
    )


def list_prompts(conn: sqlite3.Connection, session_id: str) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            """
            SELECT * FROM review_session_prompts
            WHERE session_id = ?
            ORDER BY sequence, id;
            """,
            (session_id,),
        ).fetchall()
    )


# ---------------------------------------------------------------------------
# review_session_hints
# ---------------------------------------------------------------------------


def find_hint_by_dedupe_key(
    conn: sqlite3.Connection, dedupe_key: str
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM review_session_hints WHERE dedupe_key = ?;",
        (dedupe_key,),
    ).fetchone()


def insert_hint(
    conn: sqlite3.Connection,
    *,
    id: str,
    session_id: str,
    prompt_id: str | None,
    level: int | None,
    body: str,
    revealed_at: str,
    dedupe_key: str,
    request_fingerprint: str,
    created_at: str,
) -> None:
    conn.execute(
        """
        INSERT INTO review_session_hints (
          id, session_id, prompt_id, level, body, revealed_at,
          dedupe_key, request_fingerprint, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            id, session_id, prompt_id, level, body, revealed_at,
            dedupe_key, request_fingerprint, created_at,
        ),
    )


def list_hints(conn: sqlite3.Connection, session_id: str) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            """
            SELECT * FROM review_session_hints
            WHERE session_id = ?
            ORDER BY revealed_at, id;
            """,
            (session_id,),
        ).fetchall()
    )


# ---------------------------------------------------------------------------
# review_session_responses
# ---------------------------------------------------------------------------


def find_response_by_dedupe_key(
    conn: sqlite3.Connection, dedupe_key: str
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM review_session_responses WHERE dedupe_key = ?;",
        (dedupe_key,),
    ).fetchone()


def get_response(conn: sqlite3.Connection, response_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM review_session_responses WHERE id = ?;", (response_id,)
    ).fetchone()


def insert_response(
    conn: sqlite3.Connection,
    *,
    id: str,
    session_id: str,
    prompt_id: str | None,
    body: str,
    self_assessment: str | None,
    source_type: str,
    hint_used: int,
    occurred_at: str,
    observation_id: str | None,
    dedupe_key: str,
    request_fingerprint: str,
    created_at: str,
    hint_recorded: int = 0,
) -> None:
    conn.execute(
        """
        INSERT INTO review_session_responses (
          id, session_id, prompt_id, body, self_assessment, source_type,
          hint_used, occurred_at, observation_id, dedupe_key,
          request_fingerprint, created_at, hint_recorded
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            id, session_id, prompt_id, body, self_assessment, source_type,
            hint_used, occurred_at, observation_id, dedupe_key,
            request_fingerprint, created_at, 1 if hint_recorded else 0,
        ),
    )


def list_responses(conn: sqlite3.Connection, session_id: str) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            """
            SELECT * FROM review_session_responses
            WHERE session_id = ?
            ORDER BY occurred_at, id;
            """,
            (session_id,),
        ).fetchall()
    )


# ---------------------------------------------------------------------------
# review_teaching_segments
# ---------------------------------------------------------------------------


def find_teaching_segment_by_dedupe_key(
    conn: sqlite3.Connection, dedupe_key: str
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM review_teaching_segments WHERE dedupe_key = ?;",
        (dedupe_key,),
    ).fetchone()


def get_teaching_segment(
    conn: sqlite3.Connection, segment_id: str
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM review_teaching_segments WHERE id = ?;", (segment_id,)
    ).fetchone()


def insert_teaching_segment(
    conn: sqlite3.Connection,
    *,
    id: str,
    session_id: str,
    reason: str,
    state: str,
    artifact_kind: str | None,
    artifact_id: str | None,
    draft_ref: str | None,
    started_at: str,
    ended_at: str | None,
    dedupe_key: str,
    request_fingerprint: str,
    created_at: str,
    updated_at: str,
) -> None:
    conn.execute(
        """
        INSERT INTO review_teaching_segments (
          id, session_id, reason, state, artifact_kind, artifact_id,
          draft_ref, started_at, ended_at, dedupe_key, request_fingerprint,
          created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            id, session_id, reason, state, artifact_kind, artifact_id,
            draft_ref, started_at, ended_at, dedupe_key, request_fingerprint,
            created_at, updated_at,
        ),
    )


def close_teaching_segment(
    conn: sqlite3.Connection,
    *,
    segment_id: str,
    ended_at: str,
    updated_at: str,
) -> int:
    cursor = conn.execute(
        """
        UPDATE review_teaching_segments
        SET state = 'closed', ended_at = ?, updated_at = ?
        WHERE id = ? AND state = 'open';
        """,
        (ended_at, updated_at, segment_id),
    )
    return cursor.rowcount


def list_teaching_segments(
    conn: sqlite3.Connection, session_id: str
) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            """
            SELECT * FROM review_teaching_segments
            WHERE session_id = ?
            ORDER BY started_at, id;
            """,
            (session_id,),
        ).fetchall()
    )


# ---------------------------------------------------------------------------
# review_schedules
# ---------------------------------------------------------------------------


def find_schedule_by_dedupe_key(
    conn: sqlite3.Connection, dedupe_key: str
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM review_schedules WHERE dedupe_key = ?;",
        (dedupe_key,),
    ).fetchone()


def get_schedule(conn: sqlite3.Connection, schedule_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM review_schedules WHERE id = ?;", (schedule_id,)
    ).fetchone()


def insert_schedule(
    conn: sqlite3.Connection,
    *,
    id: str,
    session_id: str | None,
    scope_kind: str | None,
    scope_json: str | None,
    due_at: str | None,
    state: str,
    reason: str,
    evidence_json: str,
    revision: int,
    dedupe_key: str,
    request_fingerprint: str,
    created_at: str,
    updated_at: str,
) -> None:
    conn.execute(
        """
        INSERT INTO review_schedules (
          id, session_id, scope_kind, scope_json, due_at, state, reason,
          evidence_json, revision, dedupe_key, request_fingerprint,
          created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            id, session_id, scope_kind, scope_json, due_at, state, reason,
            evidence_json, revision, dedupe_key, request_fingerprint,
            created_at, updated_at,
        ),
    )


def update_schedule_state(
    conn: sqlite3.Connection,
    *,
    schedule_id: str,
    state: str,
    due_at: str | None,
    reason: str,
    expected_revision: int,
    updated_at: str,
) -> int:
    cursor = conn.execute(
        """
        UPDATE review_schedules
        SET state = ?, due_at = ?, reason = ?, revision = revision + 1,
            updated_at = ?
        WHERE id = ? AND revision = ?;
        """,
        (state, due_at, reason, updated_at, schedule_id, expected_revision),
    )
    return cursor.rowcount


def list_schedules(
    conn: sqlite3.Connection,
    *,
    session_id: str | None = None,
    states: Sequence[str] | None = None,
    limit: int = 50,
) -> list[sqlite3.Row]:
    """Explicit due dates first and ascending; unknown dates last, not worst.

    ``states`` narrows the rows **before** ``LIMIT`` runs, the same rule
    ``list_sessions`` already follows (#395): a caller that only wants the still
    ``scheduled`` checks never loses them to newer ``reviewed`` ones. When
    ``states`` is ``None`` the query is the legacy listing: every state, same
    order, same window.
    """
    if states is not None and not states:
        # `state IN ()` is not valid SQL; an explicit empty selection selects
        # nothing, which is what the caller asked for.
        return []

    conditions: list[str] = []
    parameters: list[object] = []
    if session_id is not None:
        conditions.append("session_id = ?")
        parameters.append(session_id)
    if states is not None:
        placeholders = ", ".join("?" for _ in states)
        conditions.append(f"state IN ({placeholders})")
        parameters.extend(states)
    where = f" WHERE {' AND '.join(conditions)}" if conditions else ""

    rows = conn.execute(
        f"""
        SELECT * FROM review_schedules{where}
        ORDER BY CASE WHEN due_at IS NULL THEN 1 ELSE 0 END, due_at,
                 created_at DESC, id
        LIMIT ?;
        """,
        (*parameters, limit),
    ).fetchall()
    return list(rows)


def find_open_teaching_segment(
    conn: sqlite3.Connection, session_id: str
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM review_teaching_segments"
        " WHERE session_id = ? AND state = 'open'"
        " ORDER BY started_at, id LIMIT 1;",
        (session_id,),
    ).fetchone()


# ---------------------------------------------------------------------------
# review_response_feedback
# ---------------------------------------------------------------------------


def find_feedback_by_dedupe_key(
    conn: sqlite3.Connection, dedupe_key: str
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM review_response_feedback WHERE dedupe_key = ?;",
        (dedupe_key,),
    ).fetchone()


def insert_feedback(
    conn: sqlite3.Connection,
    *,
    id: str,
    response_id: str,
    source_type: str,
    verdict: str | None,
    body: str,
    model_ref: str | None,
    produced_at: str,
    dedupe_key: str,
    request_fingerprint: str,
    created_at: str,
) -> None:
    conn.execute(
        """
        INSERT INTO review_response_feedback (
          id, response_id, source_type, verdict, body, model_ref,
          produced_at, dedupe_key, request_fingerprint, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            id, response_id, source_type, verdict, body, model_ref,
            produced_at, dedupe_key, request_fingerprint, created_at,
        ),
    )


def list_feedbacks(
    conn: sqlite3.Connection, response_id: str
) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            """
            SELECT * FROM review_response_feedback
            WHERE response_id = ?
            ORDER BY produced_at, id;
            """,
            (response_id,),
        ).fetchall()
    )


def list_session_feedbacks(
    conn: sqlite3.Connection, session_id: str
) -> list[sqlite3.Row]:
    """Every feedback row of a session, with its response id, in one query."""
    return list(
        conn.execute(
            """
            SELECT f.* FROM review_response_feedback f
            JOIN review_session_responses r ON r.id = f.response_id
            WHERE r.session_id = ?
            ORDER BY f.produced_at, f.id;
            """,
            (session_id,),
        ).fetchall()
    )
