"""1229: one durable row per practice-pack generation attempt.

Why a table instead of the pane's in-memory phase: the pack's model call is the
expensive part of "生成巩固测验", and a reloaded page, a second window or a
restarted backend cannot see a phase that only exists in one React tree. The row
is what makes "重复点击和刷新不会产生重复活动会话" a database fact instead of a
UI hope (#1229).

``request_key`` names the request (one thread plus the two client-visible flags)
and the partial unique index keeps at most one *running* row per key, so a second
click joins the attempt already running instead of paying for a second model
call. A key whose rows are all terminal is free: a retry after a failure must not
be blocked by history.

``idempotency_key`` is the caller's own name for one request and
``request_fingerprint`` is what that key asked for; a lost answer replays the key
and gets the committed pack, while the same key asking something else is a
conflict rather than a silent substitution. Both are nullable because a request
without a key is legal, and the idempotency index is partial so terminal rows of
one key stay historical facts.

``pack_id`` is written only when the attempt published, and it is deliberately
not a foreign key: the row must outlive a pack receipt it names. ``error_reason``
carries the model owner's own reason for ``MODEL_NOT_CONFIGURED`` so a client can
show the guidance the learner needs instead of a bare code.
"""
from __future__ import annotations

import sqlite3

from . import Migration

TABLES = ("practice_pack_generation_sessions",)

STATES = ("running", "completed", "interrupted", "cancelled", "failed")

STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS practice_pack_generation_sessions (
      id TEXT PRIMARY KEY NOT NULL CHECK(length(trim(id)) > 0),
      request_key TEXT NOT NULL CHECK(length(trim(request_key)) > 0),
      idempotency_key TEXT CHECK(
        idempotency_key IS NULL OR length(trim(idempotency_key)) > 0),
      request_fingerprint TEXT CHECK(
        request_fingerprint IS NULL OR length(trim(request_fingerprint)) > 0),
      thread_id TEXT NOT NULL CHECK(length(trim(thread_id)) > 0),
      regenerate INTEGER NOT NULL CHECK(regenerate IN (0, 1)),
      focus_hint TEXT,
      state TEXT NOT NULL
        CHECK(state IN ('running', 'completed', 'interrupted', 'cancelled', 'failed')),
      pack_id TEXT CHECK(pack_id IS NULL OR length(trim(pack_id)) > 0),
      error_code TEXT CHECK(error_code IS NULL OR length(trim(error_code)) > 0),
      error_reason TEXT,
      error_message TEXT,
      created_at TEXT NOT NULL CHECK(length(trim(created_at)) > 0),
      updated_at TEXT NOT NULL CHECK(length(trim(updated_at)) > 0),
      finished_at TEXT,
      CHECK((state = 'running') = (finished_at IS NULL)),
      CHECK(state <> 'completed' OR pack_id IS NOT NULL)
    )
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_practice_pack_sessions_running
    ON practice_pack_generation_sessions(request_key)
    WHERE state = 'running'
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_practice_pack_sessions_idempotency
    ON practice_pack_generation_sessions(idempotency_key)
    WHERE idempotency_key IS NOT NULL
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_practice_pack_sessions_thread
    ON practice_pack_generation_sessions(thread_id, created_at DESC)
    """,
)


def apply(connection: sqlite3.Connection) -> None:
    """Create the session table. Runs inside the runner's transaction."""
    for statement in STATEMENTS:
        connection.execute(statement)


MIGRATION = Migration(
    version="1229_practice_pack_generation_sessions",
    name="practice_pack_generation_sessions",
    apply=apply,
)
