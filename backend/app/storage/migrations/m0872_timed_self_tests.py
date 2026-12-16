"""0872: lightweight timed self-tests over existing Questions.

Semantics (Issue #872):

* a self-test is a fixed snapshot of existing locally judgeable Questions from
  one scope (a document or a learning unit). ``self_test_items`` records the
  ordered Question references and their answer/definition fingerprint at
  creation time; later questions or edits are not part of this test;
* the server owns the timer. ``duration_seconds`` is chosen at creation and
  ``started_at`` / ``deadline_at`` are written once by ``start_self_test``.
  Triggers refuse changing them afterwards, so reopening a session computes
  remaining time from the persisted deadline and a client cannot reset it;
* draft answers, doubt marks and explicit skips live on ``self_test_items``
  until the learner submits. Nothing on the item row is an answer key;
  delivery projections hide ``questions.answer`` / ``explanation`` /
  ``evaluation_json`` before submission;
* submitting writes formal AnswerAttempts through the existing Answer owner
  (``answer_service.submit_answer_in_connection``) and stores only each item's
  Attempt reference. Skips use the existing declared ``skip`` action and never
  count as wrong; unanswered items write no Attempt. Weakness, FSRS and release
  scheduling are deliberately not written by this domain;
* a submitted test is immutable. The submission idempotency key is stored on the
  session row; the Answer owner's own idempotency index makes retries return the
  committed Attempts instead of inserting a second set.
"""
from __future__ import annotations

import sqlite3

from . import Migration

TABLES = ("self_tests", "self_test_items")

STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS self_tests (
      id TEXT PRIMARY KEY NOT NULL CHECK(length(trim(id)) > 0),
      scope_kind TEXT NOT NULL CHECK(scope_kind IN ('document', 'learning_unit')),
      scope_id TEXT NOT NULL CHECK(length(trim(scope_id)) > 0),
      title TEXT CHECK(title IS NULL OR length(trim(title)) > 0),
      status TEXT NOT NULL DEFAULT 'prepared'
        CHECK(status IN ('prepared', 'active', 'submitted')),
      duration_seconds INTEGER NOT NULL
        CHECK(typeof(duration_seconds) = 'integer'
          AND duration_seconds BETWEEN 30 AND 7200),
      started_at TEXT,
      deadline_at TEXT,
      submitted_at TEXT,
      idempotency_key TEXT
        CHECK(idempotency_key IS NULL OR length(trim(idempotency_key)) > 0),
      request_fingerprint TEXT
        CHECK(request_fingerprint IS NULL OR length(request_fingerprint) = 64),
      submission_idempotency_key TEXT
        CHECK(submission_idempotency_key IS NULL
          OR length(trim(submission_idempotency_key)) > 0),
      submission_fingerprint TEXT
        CHECK(submission_fingerprint IS NULL OR length(submission_fingerprint) = 64),
      revision INTEGER NOT NULL DEFAULT 1
        CHECK(typeof(revision) = 'integer' AND revision > 0),
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL,
      CHECK(status <> 'prepared' OR (started_at IS NULL AND deadline_at IS NULL)),
      CHECK(status NOT IN ('active', 'submitted')
        OR (started_at IS NOT NULL AND deadline_at IS NOT NULL)),
      CHECK(status <> 'submitted'
        OR (submitted_at IS NOT NULL
          AND submission_idempotency_key IS NOT NULL
          AND submission_fingerprint IS NOT NULL)),
      CHECK(status = 'submitted'
        OR (submitted_at IS NULL
          AND submission_idempotency_key IS NULL
          AND submission_fingerprint IS NULL)),
      CHECK((idempotency_key IS NULL) = (request_fingerprint IS NULL))
    )
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_self_tests_idempotency
    ON self_tests(idempotency_key)
    WHERE idempotency_key IS NOT NULL
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_self_tests_scope
    ON self_tests(scope_kind, scope_id, created_at)
    """,
    """
    CREATE TABLE IF NOT EXISTS self_test_items (
      id TEXT PRIMARY KEY NOT NULL CHECK(length(trim(id)) > 0),
      self_test_id TEXT NOT NULL,
      sequence INTEGER NOT NULL
        CHECK(typeof(sequence) = 'integer' AND sequence > 0),
      question_id TEXT NOT NULL,
      question_fingerprint TEXT NOT NULL
        CHECK(length(question_fingerprint) = 64),
      draft_answer TEXT NOT NULL DEFAULT '',
      draft_answer_payload_json TEXT NOT NULL DEFAULT '{}'
        CHECK(json_valid(draft_answer_payload_json)
          AND json_type(draft_answer_payload_json) = 'object'),
      marked_doubt INTEGER NOT NULL DEFAULT 0 CHECK(marked_doubt IN (0, 1)),
      skipped INTEGER NOT NULL DEFAULT 0 CHECK(skipped IN (0, 1)),
      attempt_id TEXT,
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL,
      UNIQUE(self_test_id, sequence),
      UNIQUE(self_test_id, question_id),
      CHECK(NOT (skipped = 1
        AND (length(trim(draft_answer)) > 0 OR draft_answer_payload_json <> '{}'))),
      FOREIGN KEY(self_test_id) REFERENCES self_tests(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
      FOREIGN KEY(question_id) REFERENCES questions(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
      FOREIGN KEY(attempt_id) REFERENCES answer_attempts(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_self_test_items_test
    ON self_test_items(self_test_id, sequence)
    """,
    """
    CREATE TRIGGER IF NOT EXISTS self_tests_no_delete
    BEFORE DELETE ON self_tests
    BEGIN SELECT RAISE(ABORT, 'self test history is append-only'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS self_tests_no_replace
    BEFORE INSERT ON self_tests
    WHEN EXISTS (SELECT 1 FROM self_tests WHERE id = NEW.id)
    BEGIN SELECT RAISE(ABORT, 'self test id already exists'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS self_tests_scope_immutable
    BEFORE UPDATE ON self_tests
    WHEN NEW.scope_kind IS NOT OLD.scope_kind
      OR NEW.scope_id IS NOT OLD.scope_id
      OR NEW.title IS NOT OLD.title
      OR NEW.created_at IS NOT OLD.created_at
      OR (OLD.idempotency_key IS NOT NULL
        AND NEW.idempotency_key IS NOT OLD.idempotency_key)
      OR (OLD.request_fingerprint IS NOT NULL
        AND NEW.request_fingerprint IS NOT OLD.request_fingerprint)
    BEGIN SELECT RAISE(ABORT, 'self test scope is immutable'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS self_tests_timer_immutable
    BEFORE UPDATE ON self_tests
    WHEN (OLD.started_at IS NOT NULL OR OLD.deadline_at IS NOT NULL)
      AND (NEW.started_at IS NOT OLD.started_at
        OR NEW.deadline_at IS NOT OLD.deadline_at
        OR NEW.duration_seconds IS NOT OLD.duration_seconds)
    BEGIN SELECT RAISE(ABORT, 'self test timer is fixed once started'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS self_tests_status_guard
    BEFORE UPDATE OF status ON self_tests
    WHEN NOT (
      (OLD.status = 'prepared' AND NEW.status IN ('prepared', 'active'))
      OR (OLD.status = 'active' AND NEW.status IN ('active', 'submitted'))
      OR (OLD.status = 'submitted' AND NEW.status = 'submitted')
    )
    BEGIN SELECT RAISE(ABORT, 'invalid self test status transition'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS self_tests_submission_immutable
    BEFORE UPDATE ON self_tests
    WHEN OLD.status = 'submitted'
      AND (NEW.status IS NOT OLD.status
        OR NEW.submitted_at IS NOT OLD.submitted_at
        OR NEW.submission_idempotency_key IS NOT OLD.submission_idempotency_key
        OR NEW.submission_fingerprint IS NOT OLD.submission_fingerprint
        OR NEW.duration_seconds IS NOT OLD.duration_seconds
        OR NEW.started_at IS NOT OLD.started_at
        OR NEW.deadline_at IS NOT OLD.deadline_at)
    BEGIN SELECT RAISE(ABORT, 'submitted self test is immutable'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS self_test_items_no_delete
    BEFORE DELETE ON self_test_items
    BEGIN SELECT RAISE(ABORT, 'self test item is append-only'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS self_test_items_no_replace
    BEFORE INSERT ON self_test_items
    WHEN EXISTS (
      SELECT 1 FROM self_test_items
      WHERE id = NEW.id
        OR (self_test_id = NEW.self_test_id AND sequence = NEW.sequence)
        OR (self_test_id = NEW.self_test_id AND question_id = NEW.question_id)
    )
    BEGIN SELECT RAISE(ABORT, 'self test item already exists'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS self_test_items_identity_immutable
    BEFORE UPDATE ON self_test_items
    WHEN NEW.self_test_id IS NOT OLD.self_test_id
      OR NEW.question_id IS NOT OLD.question_id
      OR NEW.sequence IS NOT OLD.sequence
      OR NEW.question_fingerprint IS NOT OLD.question_fingerprint
      OR NEW.created_at IS NOT OLD.created_at
      OR (OLD.attempt_id IS NOT NULL AND NEW.attempt_id IS NOT OLD.attempt_id)
    BEGIN SELECT RAISE(ABORT, 'self test item identity is immutable'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS self_test_items_locked_after_submit
    BEFORE UPDATE ON self_test_items
    WHEN EXISTS (
      SELECT 1 FROM self_tests
      WHERE id = OLD.self_test_id AND status = 'submitted'
    )
    BEGIN SELECT RAISE(ABORT, 'submitted self test is immutable'); END
    """,
)


def apply(connection: sqlite3.Connection) -> None:
    """Create the timed self-test tables inside the runner's transaction."""
    for statement in STATEMENTS:
        connection.execute(statement)


MIGRATION = Migration(
    version="0872_timed_self_tests", name="timed_self_tests", apply=apply
)
