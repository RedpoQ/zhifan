"""0014: which Attempt a client's idempotency key already produced.

Why a side table instead of a column on ``answer_attempts``:

* ``answer_attempts`` is the append-only learner-fact table. The columns have to
  keep meaning "what the learner submitted and how it was judged"; a nullable
  ``idempotency_key`` column would make an optional transport header part of the
  fact schema, and older rows would carry ``NULL`` that means "old client", not
  "no key".
* The uniqueness rule is not one column. A key is only meaningful inside the
  resource that was addressed, so the constraint has to be
  ``(question_id, idempotency_key)`` — exactly what ``recall_submissions``
  (schema.sql) and ``review_validation_attempts`` (``UNIQUE(review_task_id,
  idempotency_key)``) already do. That is a composite primary key, i.e. a new
  index on the fact table, not an attribute of an attempt.

What the row is:

* ``(question_id, idempotency_key)`` — the scope. ``question_id`` because the
  request is ``POST /questions/{question_id}/answer`` and a retry re-addresses
  that resource. There is no user column anywhere in this local-first schema
  (one workspace, no accounts) and no persisted session on the answer path
  (the study session is frontend state), so those two candidate scopes would be
  constants or would break dedupe across restarts.
* ``request_fingerprint`` — sha256 of the canonical submission payload
  (``app.services.answer_service.submission_fingerprint``). Same key + same
  fingerprint replays the committed result; same key + different fingerprint is
  an ``IDEMPOTENCY_CONFLICT``.
* ``attempt_id`` — one-to-one with the Attempt the first submission wrote. The
  UNIQUE key makes "one attempt, two mappings" impossible; the foreign key makes
  a mapping without an attempt impossible.
* ``created_at`` — wall-clock record of the first submission, not an ordering key.

What it deliberately does *not* do:

* it does not backfill. Attempts written before this table existed had no key
  because no client sent one; inventing mappings would fabricate request
  identities. Those rows stay unmapped and keep being read and re-interpreted
  from ``answer_attempts`` alone;
* it does not store the outcome. ``result``, ``evaluation``, ``observation`` and
  the Evidence derived from them stay in ``answer_attempts`` and are recomputed
  by the learning-semantics services. This table is a retry index, never a second
  fact source;
* it does not delete or rewrite. ``ON DELETE RESTRICT`` on both foreign keys and
  the no-update trigger keep a recorded mapping immutable; attempts have no
  delete path at all, so neither side of the mapping can be silently pulled out
  from under the other.

The INSERT trigger rejects a mapping whose Attempt belongs to another question.
SQLite cannot express that with a plain foreign key without adding a
``UNIQUE(id, question_id)`` index to ``answer_attempts``, and touching the fact
table is out of scope here, so the cross-column rule is enforced at insert time.
"""
from __future__ import annotations

import sqlite3

from . import Migration

TABLES = ("answer_attempt_idempotency",)

STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS answer_attempt_idempotency (
      question_id TEXT NOT NULL,
      idempotency_key TEXT NOT NULL CHECK(length(trim(idempotency_key)) > 0),
      request_fingerprint TEXT NOT NULL CHECK(length(trim(request_fingerprint)) > 0),
      attempt_id TEXT NOT NULL UNIQUE,
      created_at TEXT NOT NULL,
      PRIMARY KEY(question_id, idempotency_key),
      FOREIGN KEY(question_id) REFERENCES questions(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
      FOREIGN KEY(attempt_id) REFERENCES answer_attempts(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT
    )
    """,
    # The mapping is written once, in the same transaction as its Attempt. A
    # rewrite would let a retry change what it replays, so updates are refused;
    # DELETE stays possible because dropping a mapping only loses dedupe and
    # never a learner fact (no cleanup path uses it today).
    """
    CREATE TRIGGER IF NOT EXISTS answer_attempt_idempotency_no_update
    BEFORE UPDATE ON answer_attempt_idempotency
    BEGIN SELECT RAISE(ABORT, 'answer attempt idempotency mapping is immutable'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS answer_attempt_idempotency_attempt_question_guard
    BEFORE INSERT ON answer_attempt_idempotency
    BEGIN
      SELECT RAISE(ABORT, 'idempotent answer must map an attempt of the same question')
        WHERE NOT EXISTS (
          SELECT 1 FROM answer_attempts
          WHERE id = NEW.attempt_id AND question_id = NEW.question_id
        );
    END
    """,
)


def apply(connection: sqlite3.Connection) -> None:
    """Create the retry index and its guards. Runs inside the runner's transaction."""
    for statement in STATEMENTS:
        connection.execute(statement)


MIGRATION = Migration(
    version="0014_answer_attempt_idempotency",
    name="answer_attempt_idempotency",
    apply=apply,
)
