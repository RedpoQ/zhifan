"""0020: study threads, their append-only checkpoints, challenges and receipts.

Semantics (docs/architecture/STUDY_THREAD_V1_HANDOFF.md):

* a study thread is **one piece of work the learner is carrying**: a stable
  problem statement, a conversation, an artifact note and a source location.
  It records pointers and the learner's own confirmations; the note body stays
  with ``note_service``, the document stays with ``document_reading``, the
  session stays with ``review_session_service``;
* ``checkpoints`` are **append-only history**: every confirmed quote, open
  question, correction and challenge result is one new row. ``UPDATE`` and
  ``DELETE`` are refused by triggers, so a later edit cannot rewrite what the
  learner said yesterday. ``source_json`` snapshots the source version *at the
  time of writing*, which is what lets a historical entry stay readable after
  the document changes or the note is deleted;
* the thread row is the only mutable fact: ``revision`` guards every write and
  ``deleted_at`` is a soft delete, so nothing is ever hard-deleted out from
  under a checkpoint;
* ``challenges`` link a thread to one server review prompt. A prompt belongs to
  exactly one challenge (``UNIQUE(review_session_id, prompt_id)``), and a partial
  unique index keeps **at most one open challenge per thread** at a time. The
  ``INSERT`` trigger checks the prompt really belongs to the named session, and
  the challenge really belongs to the named thread, which plain FKs cannot say;
* ``receipts`` is the command retry index: one command writes its rows and its
  receipt in one transaction. The repository stores the service payload
  verbatim; it does not compare fingerprints or decide replays.

All statements run inside the runner's single ``BEGIN IMMEDIATE``; this module
never commits, never opens a connection and never imports ``app.services``.
No existing table is altered, backfilled or rewritten.
"""
from __future__ import annotations

import sqlite3

from . import Migration

#: What one confirmed step in the thread's history can be.
ENTRY_KINDS: tuple[str, ...] = (
    "learning_record",
    "open_question",
    "correction",
    "next_action",
    "challenge_result",
)

#: A challenge is one prompt bound to one thread. ``prepared`` is reserved for
#: a model-generated candidate that the learner has not started yet.
CHALLENGE_MODES: tuple[str, ...] = ("manual", "model")
CHALLENGE_STATES: tuple[str, ...] = ("prepared", "active", "submitted", "abandoned")

#: The states that count as "this thread still has one question to answer".
OPEN_CHALLENGE_STATES: tuple[str, ...] = ("prepared", "active")

TABLES: tuple[str, ...] = (
    "study_threads",
    "study_thread_checkpoints",
    "study_thread_challenges",
    "study_thread_receipts",
)


def _check(values: tuple[str, ...]) -> str:
    return "(" + ", ".join(f"'{value}'" for value in values) + ")"


_ENTRY_KIND_CHECK = _check(ENTRY_KINDS)
_MODE_CHECK = _check(CHALLENGE_MODES)
_STATE_CHECK = _check(CHALLENGE_STATES)
_OPEN_STATE_CHECK = _check(OPEN_CHALLENGE_STATES)

_JSON_OBJECT = "json_valid({column}) AND json_type({column}) = 'object'"


def _json_object(column: str) -> str:
    return f"({column} IS NULL OR ({_JSON_OBJECT.format(column=column)}))"


STATEMENTS: tuple[str, ...] = (
    f"""
    CREATE TABLE IF NOT EXISTS study_threads (
      id TEXT PRIMARY KEY NOT NULL CHECK(length(trim(id)) > 0),
      title TEXT CHECK(title IS NULL OR length(trim(title)) > 0),
      problem_statement TEXT NOT NULL CHECK(length(trim(problem_statement)) > 0),
      checkpoint_summary TEXT,
      next_action TEXT,
      revision INTEGER NOT NULL DEFAULT 1
        CHECK(typeof(revision) = 'integer' AND revision > 0),
      source_json TEXT CHECK({_json_object("source_json")}),
      note_id TEXT CHECK(note_id IS NULL OR length(trim(note_id)) > 0),
      conversation_id TEXT CHECK(conversation_id IS NULL OR length(trim(conversation_id)) > 0),
      review_session_id TEXT CHECK(review_session_id IS NULL
        OR length(trim(review_session_id)) > 0),
      deleted_at TEXT CHECK(deleted_at IS NULL OR length(trim(deleted_at)) > 0),
      created_at TEXT NOT NULL CHECK(length(trim(created_at)) > 0),
      updated_at TEXT NOT NULL CHECK(length(trim(updated_at)) > 0),
      FOREIGN KEY(note_id) REFERENCES notes(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
      FOREIGN KEY(conversation_id) REFERENCES conversations(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
      FOREIGN KEY(review_session_id) REFERENCES review_sessions(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT
    )
    """,
    # The list projection is "most recently touched first, stable by id". The
    # index is declared in that form so the DESC scan needs no temp b-tree.
    """
    CREATE INDEX IF NOT EXISTS idx_study_threads_recent
    ON study_threads(updated_at DESC, id DESC)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_study_threads_note
    ON study_threads(note_id)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_study_threads_conversation
    ON study_threads(conversation_id)
    """,
    # A thread id is what a checkpoint, a challenge and a receipt point at. A
    # rename would leave those pointers naming a thread that no longer exists.
    """
    CREATE TRIGGER IF NOT EXISTS study_threads_no_rekey
    BEFORE UPDATE OF id ON study_threads
    WHEN OLD.id IS NOT NEW.id
    BEGIN SELECT RAISE(ABORT, 'study thread id is immutable'); END
    """,
    f"""
    CREATE TABLE IF NOT EXISTS study_thread_checkpoints (
      id TEXT PRIMARY KEY NOT NULL CHECK(length(trim(id)) > 0),
      thread_id TEXT NOT NULL,
      sequence INTEGER NOT NULL
        CHECK(typeof(sequence) = 'integer' AND sequence > 0),
      entry_kind TEXT NOT NULL CHECK(entry_kind IN {_ENTRY_KIND_CHECK}),
      learner_quote TEXT,
      source_json TEXT CHECK({_json_object("source_json")}),
      evidence_quote TEXT,
      checkpoint_summary TEXT,
      next_action TEXT,
      note_id TEXT,
      note_revision INTEGER CHECK(note_revision IS NULL
        OR (typeof(note_revision) = 'integer' AND note_revision >= 1)),
      review_session_id TEXT,
      prompt_id TEXT,
      response_id TEXT,
      created_at TEXT NOT NULL CHECK(length(trim(created_at)) > 0),
      FOREIGN KEY(thread_id) REFERENCES study_threads(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
      FOREIGN KEY(note_id) REFERENCES notes(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
      FOREIGN KEY(review_session_id) REFERENCES review_sessions(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
      FOREIGN KEY(prompt_id) REFERENCES review_session_prompts(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
      FOREIGN KEY(response_id) REFERENCES review_session_responses(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
      UNIQUE(thread_id, sequence),
      CHECK((note_id IS NULL AND note_revision IS NULL)
            OR (note_id IS NOT NULL AND note_revision IS NOT NULL))
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_study_thread_checkpoints_thread
    ON study_thread_checkpoints(thread_id, sequence DESC)
    """,
    # History is append-only. A rewrite would make yesterday's quote and its
    # evidence disagree with what the learner actually confirmed.
    """
    CREATE TRIGGER IF NOT EXISTS study_thread_checkpoints_no_update
    BEFORE UPDATE ON study_thread_checkpoints
    BEGIN SELECT RAISE(ABORT, 'study thread checkpoint is append-only'); END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS study_thread_checkpoints_no_delete
    BEFORE DELETE ON study_thread_checkpoints
    BEGIN SELECT RAISE(ABORT, 'study thread checkpoint is append-only'); END
    """,
    # A checkpoint may only name a prompt that belongs to the session it names,
    # in a thread that exists. The FK proves the id exists, not the pairing.
    """
    CREATE TRIGGER IF NOT EXISTS study_thread_checkpoints_prompt_session_guard
    BEFORE INSERT ON study_thread_checkpoints
    WHEN NEW.prompt_id IS NOT NULL AND NEW.review_session_id IS NOT NULL
    BEGIN
      SELECT RAISE(ABORT, 'checkpoint prompt does not belong to its review session')
        WHERE NOT EXISTS (
          SELECT 1 FROM review_session_prompts
          WHERE id = NEW.prompt_id AND session_id = NEW.review_session_id
        );
    END
    """,
    # A recorded response must belong to the same session and prompt.
    """
    CREATE TRIGGER IF NOT EXISTS study_thread_checkpoints_response_guard
    BEFORE INSERT ON study_thread_checkpoints
    WHEN NEW.response_id IS NOT NULL
    BEGIN
      SELECT RAISE(ABORT, 'checkpoint response does not belong to its challenge')
        WHERE NOT EXISTS (
          SELECT 1 FROM review_session_responses
          WHERE id = NEW.response_id
            AND (NEW.review_session_id IS NULL
                 OR session_id = NEW.review_session_id)
            AND (NEW.prompt_id IS NULL OR prompt_id = NEW.prompt_id)
        );
    END
    """,
    f"""
    CREATE TABLE IF NOT EXISTS study_thread_challenges (
      id TEXT PRIMARY KEY NOT NULL CHECK(length(trim(id)) > 0),
      thread_id TEXT NOT NULL,
      review_session_id TEXT NOT NULL,
      prompt_id TEXT NOT NULL,
      mode TEXT NOT NULL CHECK(mode IN {_MODE_CHECK}),
      target_source_json TEXT CHECK({_json_object("target_source_json")}),
      state TEXT NOT NULL DEFAULT 'prepared' CHECK(state IN {_STATE_CHECK}),
      created_at TEXT NOT NULL CHECK(length(trim(created_at)) > 0),
      updated_at TEXT NOT NULL CHECK(length(trim(updated_at)) > 0),
      FOREIGN KEY(thread_id) REFERENCES study_threads(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
      FOREIGN KEY(review_session_id) REFERENCES review_sessions(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
      FOREIGN KEY(prompt_id) REFERENCES review_session_prompts(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
      UNIQUE(review_session_id, prompt_id)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_study_thread_challenges_thread
    ON study_thread_challenges(thread_id, state)
    """,
    f"""
    CREATE UNIQUE INDEX IF NOT EXISTS idx_study_thread_challenges_one_open
    ON study_thread_challenges(thread_id)
    WHERE state IN {_OPEN_STATE_CHECK}
    """,
    # The prompt must belong to the session the challenge names: the plain FK
    # would accept any prompt with any session.
    """
    CREATE TRIGGER IF NOT EXISTS study_thread_challenges_prompt_session_guard
    BEFORE INSERT ON study_thread_challenges
    BEGIN
      SELECT RAISE(ABORT, 'challenge prompt does not belong to its review session')
        WHERE NOT EXISTS (
          SELECT 1 FROM review_session_prompts
          WHERE id = NEW.prompt_id AND session_id = NEW.review_session_id
        );
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS study_thread_challenges_prompt_immutable
    BEFORE UPDATE ON study_thread_challenges
    WHEN OLD.id IS NOT NEW.id
      OR OLD.thread_id IS NOT NEW.thread_id
      OR OLD.review_session_id IS NOT NEW.review_session_id
      OR OLD.prompt_id IS NOT NEW.prompt_id
      OR OLD.mode IS NOT NEW.mode
      OR OLD.target_source_json IS NOT NEW.target_source_json
      OR OLD.created_at IS NOT NEW.created_at
    BEGIN SELECT RAISE(ABORT, 'challenge binding is immutable'); END
    """,
    """
    CREATE TABLE IF NOT EXISTS study_thread_receipts (
      idempotency_key TEXT PRIMARY KEY NOT NULL CHECK(length(trim(idempotency_key)) > 0),
      thread_id TEXT,
      command TEXT NOT NULL CHECK(length(trim(command)) > 0),
      request_fingerprint TEXT NOT NULL CHECK(length(request_fingerprint) = 64),
      result_json TEXT NOT NULL CHECK(json_valid(result_json)
        AND json_type(result_json) = 'object'),
      created_at TEXT NOT NULL CHECK(length(trim(created_at)) > 0),
      FOREIGN KEY(thread_id) REFERENCES study_threads(id)
        ON DELETE RESTRICT ON UPDATE RESTRICT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_study_thread_receipts_thread
    ON study_thread_receipts(thread_id)
    """,
    # A receipt is the answer a retry replays. Rewriting it would change what a
    # retry sees; deleting it only loses the ability to replay.
    """
    CREATE TRIGGER IF NOT EXISTS study_thread_receipts_no_update
    BEFORE UPDATE ON study_thread_receipts
    BEGIN SELECT RAISE(ABORT, 'study thread receipt is immutable'); END
    """,
)


def apply(connection: sqlite3.Connection) -> None:
    """Create the thread tables and guards inside the runner's transaction."""
    for statement in STATEMENTS:
        connection.execute(statement)


MIGRATION = Migration(
    version="0020_study_threads",
    name="study_threads",
    apply=apply,
)
