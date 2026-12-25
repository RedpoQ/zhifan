"""0006: multi-granularity review sessions, their records and follow-up checks.

Semantics (plan §5.5, DESKTOP_V1_CONTRACTS §2):

* a review session is *an activity the learner performed against an explicit
  scope*; it never claims mastery. ``state = completed`` means "this activity
  ended", nothing else. There is deliberately no ``mastered`` column;
* the scope is a discriminated union written to ``scope_json`` with an explicit
  ``scope_kind`` (``concept`` / ``note`` / ``resource_section`` /
  ``capability`` / ``phase``). Revision values inside the scope are frozen
  pointers recorded by the caller, see ``review_session_service.validate_scope``;
* prompts (what was asked), hints (what was revealed) and responses (what the
  learner actually wrote) are **separate tables**. Nothing merges them into one
  "grade" row;
* a response may point at a ``learning_observations`` row, so the fact store
  stays W1's; this table stores session content, not capability conclusions;
* a teaching segment belongs to the same session and the same activity; closing
  it returns the learner to the same session (the answer draft lives on the
  client, so nothing is duplicated here);
* ``review_schedules`` answers only *when to suggest checking again*. ``due_at``
  is nullable and stays NULL when the server has no explicit due date; unknown
  must never be rendered as "worst" and never implies mastery;
* legacy ``review_tasks`` (``legacy_weakness`` / ``legacy_recall``) are **not
  touched**: this step only adds tables, no ALTER, no UPDATE, no backfill. The
  old state machine keeps its four values and its meaning.

All statements run inside the runner's single ``BEGIN IMMEDIATE``; this module
never commits, never opens a connection and never imports ``app.services``.
"""
from __future__ import annotations

import sqlite3

from . import Migration

SCOPE_KINDS = ("concept", "note", "resource_section", "capability", "phase")
SESSION_STATES = ("prepared", "active", "completed", "abandoned")
PROMPT_INTERACTIONS = ("recall", "explain", "apply", "code", "text")
PROMPT_ORIGINS = ("user", "model", "instrument")
SELF_ASSESSMENTS = ("understood", "partial", "unsure")
RESPONSE_SOURCE_TYPES = ("user_report", "app_observed", "model_inference")
TEACHING_STATES = ("open", "closed")
TEACHING_ARTIFACT_KINDS = ("note", "lesson", "openui", "document")
SCHEDULE_STATES = ("scheduled", "deferred", "ignored", "reviewed")

#: Tables this step creates, in dependency order. Exposed so tests can assert
#: the exact set instead of hardcoding it twice.
TABLES = (
    "review_sessions",
    "review_session_prompts",
    "review_session_hints",
    "review_session_responses",
    "review_teaching_segments",
    "review_schedules",
)


def _check(values: tuple[str, ...]) -> str:
    return "(" + ", ".join(f"'{value}'" for value in values) + ")"


_SCOPE_KIND_CHECK = _check(SCOPE_KINDS)
_SESSION_STATE_CHECK = _check(SESSION_STATES)
_INTERACTION_CHECK = _check(PROMPT_INTERACTIONS)
_ORIGIN_CHECK = _check(PROMPT_ORIGINS)
_SELF_ASSESSMENT_CHECK = _check(SELF_ASSESSMENTS)
_RESPONSE_SOURCE_CHECK = _check(RESPONSE_SOURCE_TYPES)
_TEACHING_STATE_CHECK = _check(TEACHING_STATES)
_ARTIFACT_KIND_CHECK = _check(TEACHING_ARTIFACT_KINDS)
_SCHEDULE_STATE_CHECK = _check(SCHEDULE_STATES)

_JSON_OBJECT = "json_valid({column}) AND json_type({column}) = 'object'"

STATEMENTS: tuple[str, ...] = (
    f"""
    CREATE TABLE IF NOT EXISTS review_sessions (
      id TEXT PRIMARY KEY NOT NULL CHECK(length(trim(id)) > 0),
      scope_kind TEXT NOT NULL CHECK(scope_kind IN {_SCOPE_KIND_CHECK}),
      scope_json TEXT NOT NULL CHECK({_JSON_OBJECT.format(column="scope_json")}),
      state TEXT NOT NULL DEFAULT 'prepared' CHECK(state IN {_SESSION_STATE_CHECK}),
      revision INTEGER NOT NULL DEFAULT 1
        CHECK(typeof(revision) = 'integer' AND revision > 0),
      activity_id TEXT,
      title TEXT CHECK(title IS NULL OR length(trim(title)) > 0),
      idempotency_key TEXT
        CHECK(idempotency_key IS NULL OR length(trim(idempotency_key)) > 0),
      request_fingerprint TEXT
        CHECK(request_fingerprint IS NULL OR length(request_fingerprint) = 64),
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL,
      started_at TEXT,
      ended_at TEXT,
      FOREIGN KEY(activity_id) REFERENCES learning_activities(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
      CHECK(state <> 'prepared' OR started_at IS NULL),
      CHECK(state NOT IN ('active', 'completed') OR started_at IS NOT NULL),
      CHECK((state IN ('completed', 'abandoned') AND ended_at IS NOT NULL)
            OR (state IN ('prepared', 'active') AND ended_at IS NULL)),
      CHECK((idempotency_key IS NULL) = (request_fingerprint IS NULL))
    )
    """,
    # A caller-supplied idempotency key is unique, but sessions created without
    # one must not collide with each other (NULL <> NULL in SQLite).
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_review_sessions_idempotency
    ON review_sessions(idempotency_key)
    WHERE idempotency_key IS NOT NULL
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_review_sessions_state
    ON review_sessions(state, created_at)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_review_sessions_scope
    ON review_sessions(scope_kind, created_at)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_review_sessions_activity
    ON review_sessions(activity_id)
    """,
    f"""
    CREATE TABLE IF NOT EXISTS review_session_prompts (
      id TEXT PRIMARY KEY NOT NULL CHECK(length(trim(id)) > 0),
      session_id TEXT NOT NULL,
      sequence INTEGER NOT NULL
        CHECK(typeof(sequence) = 'integer' AND sequence > 0),
      interaction TEXT NOT NULL CHECK(interaction IN {_INTERACTION_CHECK}),
      body TEXT NOT NULL CHECK(length(trim(body)) > 0),
      origin TEXT NOT NULL CHECK(origin IN {_ORIGIN_CHECK}),
      origin_ref TEXT CHECK(origin_ref IS NULL OR length(trim(origin_ref)) > 0),
      dedupe_key TEXT NOT NULL UNIQUE CHECK(length(trim(dedupe_key)) > 0),
      request_fingerprint TEXT NOT NULL CHECK(length(request_fingerprint) = 64),
      created_at TEXT NOT NULL,
      FOREIGN KEY(session_id) REFERENCES review_sessions(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
      UNIQUE(session_id, sequence)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_review_session_prompts_session
    ON review_session_prompts(session_id, sequence)
    """,
    f"""
    CREATE TABLE IF NOT EXISTS review_session_hints (
      id TEXT PRIMARY KEY NOT NULL CHECK(length(trim(id)) > 0),
      session_id TEXT NOT NULL,
      prompt_id TEXT,
      level INTEGER CHECK(level IS NULL OR (typeof(level) = 'integer' AND level > 0)),
      body TEXT NOT NULL CHECK(length(trim(body)) > 0),
      revealed_at TEXT NOT NULL,
      dedupe_key TEXT NOT NULL UNIQUE CHECK(length(trim(dedupe_key)) > 0),
      request_fingerprint TEXT NOT NULL CHECK(length(request_fingerprint) = 64),
      created_at TEXT NOT NULL,
      FOREIGN KEY(session_id) REFERENCES review_sessions(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
      FOREIGN KEY(prompt_id) REFERENCES review_session_prompts(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_review_session_hints_session
    ON review_session_hints(session_id, revealed_at)
    """,
    f"""
    CREATE TABLE IF NOT EXISTS review_session_responses (
      id TEXT PRIMARY KEY NOT NULL CHECK(length(trim(id)) > 0),
      session_id TEXT NOT NULL,
      prompt_id TEXT,
      body TEXT NOT NULL CHECK(length(trim(body)) > 0),
      self_assessment TEXT CHECK(self_assessment IS NULL
        OR self_assessment IN {_SELF_ASSESSMENT_CHECK}),
      source_type TEXT NOT NULL CHECK(source_type IN {_RESPONSE_SOURCE_CHECK}),
      hint_used INTEGER NOT NULL DEFAULT 0 CHECK(hint_used IN (0, 1)),
      occurred_at TEXT NOT NULL,
      observation_id TEXT,
      dedupe_key TEXT NOT NULL UNIQUE CHECK(length(trim(dedupe_key)) > 0),
      request_fingerprint TEXT NOT NULL CHECK(length(request_fingerprint) = 64),
      created_at TEXT NOT NULL,
      FOREIGN KEY(session_id) REFERENCES review_sessions(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
      FOREIGN KEY(prompt_id) REFERENCES review_session_prompts(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
      FOREIGN KEY(observation_id) REFERENCES learning_observations(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_review_session_responses_session
    ON review_session_responses(session_id, occurred_at)
    """,
    f"""
    CREATE TABLE IF NOT EXISTS review_teaching_segments (
      id TEXT PRIMARY KEY NOT NULL CHECK(length(trim(id)) > 0),
      session_id TEXT NOT NULL,
      reason TEXT NOT NULL CHECK(length(trim(reason)) > 0),
      state TEXT NOT NULL DEFAULT 'open' CHECK(state IN {_TEACHING_STATE_CHECK}),
      artifact_kind TEXT CHECK(artifact_kind IS NULL
        OR artifact_kind IN {_ARTIFACT_KIND_CHECK}),
      artifact_id TEXT CHECK(artifact_id IS NULL OR length(trim(artifact_id)) > 0),
      started_at TEXT NOT NULL,
      ended_at TEXT,
      dedupe_key TEXT NOT NULL UNIQUE CHECK(length(trim(dedupe_key)) > 0),
      request_fingerprint TEXT NOT NULL CHECK(length(request_fingerprint) = 64),
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL,
      FOREIGN KEY(session_id) REFERENCES review_sessions(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
      CHECK((artifact_kind IS NULL AND artifact_id IS NULL)
            OR (artifact_kind IS NOT NULL AND artifact_id IS NOT NULL)),
      CHECK((state = 'open' AND ended_at IS NULL)
            OR (state = 'closed' AND ended_at IS NOT NULL))
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_review_teaching_segments_session
    ON review_teaching_segments(session_id, started_at)
    """,
    f"""
    CREATE TABLE IF NOT EXISTS review_schedules (
      id TEXT PRIMARY KEY NOT NULL CHECK(length(trim(id)) > 0),
      session_id TEXT,
      scope_kind TEXT CHECK(scope_kind IS NULL OR scope_kind IN {_SCOPE_KIND_CHECK}),
      scope_json TEXT CHECK(scope_json IS NULL OR ({_JSON_OBJECT.format(column="scope_json")})),
      due_at TEXT,
      state TEXT NOT NULL DEFAULT 'scheduled' CHECK(state IN {_SCHEDULE_STATE_CHECK}),
      reason TEXT NOT NULL CHECK(length(trim(reason)) > 0),
      evidence_json TEXT NOT NULL DEFAULT '{{}}'
        CHECK({_JSON_OBJECT.format(column="evidence_json")}),
      revision INTEGER NOT NULL DEFAULT 1
        CHECK(typeof(revision) = 'integer' AND revision > 0),
      dedupe_key TEXT NOT NULL UNIQUE CHECK(length(trim(dedupe_key)) > 0),
      request_fingerprint TEXT NOT NULL CHECK(length(request_fingerprint) = 64),
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL,
      FOREIGN KEY(session_id) REFERENCES review_sessions(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
      CHECK(session_id IS NOT NULL OR scope_kind IS NOT NULL),
      CHECK((scope_kind IS NULL) = (scope_json IS NULL))
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_review_schedules_session
    ON review_schedules(session_id)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_review_schedules_due
    ON review_schedules(state, due_at)
    """,
    # Session content is a record of what happened: corrections are appended as
    # a new prompt/hint/response instead of rewriting the old row.
    """
    CREATE TRIGGER IF NOT EXISTS review_session_prompts_no_update
    BEFORE UPDATE ON review_session_prompts
    BEGIN SELECT RAISE(ABORT, 'review prompt is append-only'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS review_session_prompts_no_delete
    BEFORE DELETE ON review_session_prompts
    BEGIN SELECT RAISE(ABORT, 'review prompt is append-only'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS review_session_hints_no_update
    BEFORE UPDATE ON review_session_hints
    BEGIN SELECT RAISE(ABORT, 'review hint is append-only'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS review_session_hints_no_delete
    BEFORE DELETE ON review_session_hints
    BEGIN SELECT RAISE(ABORT, 'review hint is append-only'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS review_session_responses_no_update
    BEFORE UPDATE ON review_session_responses
    BEGIN SELECT RAISE(ABORT, 'review response is append-only'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS review_session_responses_no_delete
    BEFORE DELETE ON review_session_responses
    BEGIN SELECT RAISE(ABORT, 'review response is append-only'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS review_sessions_no_delete
    BEFORE DELETE ON review_sessions
    BEGIN SELECT RAISE(ABORT, 'review session history is append-only'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS review_teaching_segments_no_delete
    BEFORE DELETE ON review_teaching_segments
    BEGIN SELECT RAISE(ABORT, 'review teaching segment is append-only'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS review_schedules_no_delete
    BEFORE DELETE ON review_schedules
    BEGIN SELECT RAISE(ABORT, 'review schedule is append-only'); END
    """,
)


def apply(connection: sqlite3.Connection) -> None:
    """Create the review session tables inside the runner's transaction."""
    for statement in STATEMENTS:
        connection.execute(statement)


MIGRATION = Migration(version="0006_review_sessions", name="review_sessions", apply=apply)
