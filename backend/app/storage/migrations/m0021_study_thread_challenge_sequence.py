"""0021: give each thread's challenges a real order (forward-only).

Why this exists: ``0020`` ordered a thread's challenges by ``created_at`` and then
by the random challenge id. Timestamps are second-precision, so two challenges
started in the same tick had **no** real order, and "the latest saved answer"
(``latestSubmission``) could keep serving the older answer after the second
submit. ``0020`` is already recorded in pilot databases by its checksum and must
not be edited, so the fix ships as the next forward step:

* add ``sequence`` (1-based, per thread);
* backfill legacy rows in their **stable initial order** — ``created_at`` then
  ``id`` — never by the row's physical position, so the same pilot data always
  numbers the same way;
* a unique index makes ``(thread_id, sequence)`` the ordering key, and guard
  triggers keep ``sequence`` a positive integer on insert and update (SQLite
  cannot add a ``NOT NULL``/``CHECK`` column to an existing table).

Existing rows keep every other column untouched; nothing is deleted, renamed or
rewritten. All statements run inside the runner's single ``BEGIN IMMEDIATE``.
"""
from __future__ import annotations

import sqlite3

from . import Migration

TABLE = "study_thread_challenges"
SEQUENCE_INDEX = "idx_study_thread_challenges_sequence"

#: Read the legacy rows in their stable initial order (``created_at`` then ``id``)
#: so the same pilot data always numbers the same way. The numbering itself runs in
#: Python: a correlated ``UPDATE`` reading the table it writes can see its own
#: half-applied rows and drift (SQLite makes no ordering promise there).
_SELECT_LEGACY = f"""
SELECT id, thread_id, sequence FROM {TABLE}
ORDER BY thread_id, created_at, id;
"""


def _backfill_sequences(connection: sqlite3.Connection) -> None:
    """Give every unordered row the next number of its thread, in initial order."""
    base: dict[str, int] = {}
    updates: list[tuple[int, str]] = []
    for row in connection.execute(_SELECT_LEGACY).fetchall():
        challenge_id = str(row[0])
        thread_id = str(row[1])
        current = row[2]
        if current is None:
            base[thread_id] = base.get(thread_id, 0) + 1
            updates.append((base[thread_id], challenge_id))
        else:
            base[thread_id] = max(base.get(thread_id, 0), int(current))
    if updates:
        connection.executemany(
            f"UPDATE {TABLE} SET sequence = ? WHERE id = ?;", updates
        )


_STATEMENTS: tuple[str, ...] = (
    f"""
    CREATE UNIQUE INDEX IF NOT EXISTS {SEQUENCE_INDEX}
    ON {TABLE}(thread_id, sequence)
    """,
    f"""
    CREATE TRIGGER IF NOT EXISTS {TABLE}_sequence_guard_insert
    BEFORE INSERT ON {TABLE}
    WHEN NEW.sequence IS NULL
      OR typeof(NEW.sequence) != 'integer'
      OR NEW.sequence < 1
    BEGIN SELECT RAISE(ABORT, 'study thread challenge sequence must be a positive integer'); END
    """,
    f"""
    CREATE TRIGGER IF NOT EXISTS {TABLE}_sequence_guard_update
    BEFORE UPDATE OF sequence ON {TABLE}
    WHEN NEW.sequence IS NULL
      OR typeof(NEW.sequence) != 'integer'
      OR NEW.sequence < 1
    BEGIN SELECT RAISE(ABORT, 'study thread challenge sequence must be a positive integer'); END
    """,
)


def _columns(connection: sqlite3.Connection) -> set[str]:
    return {
        str(row[1])
        for row in connection.execute(f"PRAGMA table_info({TABLE})").fetchall()
    }


def apply(connection: sqlite3.Connection) -> None:
    """Add, backfill and guard the challenge sequence (no table rewrite)."""
    if "sequence" not in _columns(connection):
        connection.execute(f"ALTER TABLE {TABLE} ADD COLUMN sequence INTEGER")
    _backfill_sequences(connection)
    for statement in _STATEMENTS:
        connection.execute(statement)


MIGRATION = Migration(
    version="0021_study_thread_challenge_sequence",
    name="study_thread_challenge_sequence",
    apply=apply,
)
