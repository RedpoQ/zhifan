"""0022: bind a thread challenge to one stored question and keep its verdict.

Why this exists: a V1 thread challenge is a Review prompt, and a Review prompt
carries no frozen standard. Such an answer can only be reported as
``not_judged``. A thread whose source unit already has a real ``Question`` row
*does* have a standard, so the challenge needs somewhere to say which question it
exercises and what the app decided about the answer.

Shape decisions (the same ones ``0018`` made for artifacts):

* ``practice_question_id`` is one nullable column on
  ``study_thread_challenges``: a challenge exercises at most one question, and
  "no bound question" stays the truthful value for the existing free-text
  challenges (no backfill - guessing a question would invent evidence);
* ``practice_instrument_json`` freezes what the learner was shown *before* the
  answer: the question's declared options and interaction mode. It carries no
  correct key (``instrument_metadata`` writes options only). Freezing it makes a
  late question edit refuse the selection instead of judging the old display
  against a new answer set;
* ``judgement_json`` is the one formal verdict written *with* the submission, in
  the same transaction. Reads project it instead of re-judging, so a reload, the
  workspace, the OpenUI card and the exported HTML cannot disagree. It is
  write-once: a later update cannot re-label yesterday's answer;
* no foreign key to ``questions``: the challenge row is read on a read-only
  connection, and the answer path re-resolves the question and degrades with a
  stated reason when it has moved. A FK would make an old thread undeletable
  when a question is replaced, without making any verdict more true.

All statements run inside the runner's single ``BEGIN IMMEDIATE``. Nothing here
touches ``weakness_items``, ``review_tasks``, ``review_sessions`` or any existing
row; ``0020``/``0021`` stay byte-identical.
"""
from __future__ import annotations

import sqlite3

from . import Migration

TABLE = "study_thread_challenges"

#: ``ALTER TABLE`` cannot add a ``CHECK``, so the guards are triggers for the new
#: columns (the same reason ``0021`` used triggers for ``sequence``).
_STATEMENTS: tuple[str, ...] = (
    # The binding is fixed at creation, like the prompt/session pair in 0020.
    f"""
    CREATE TRIGGER IF NOT EXISTS {TABLE}_practice_binding_immutable
    BEFORE UPDATE ON {TABLE}
    WHEN OLD.practice_question_id IS NOT NEW.practice_question_id
      OR OLD.practice_instrument_json IS NOT NEW.practice_instrument_json
    BEGIN SELECT RAISE(ABORT, 'challenge practice binding is immutable'); END
    """,
    # The verdict is written once, with the answer. NULL -> object only.
    f"""
    CREATE TRIGGER IF NOT EXISTS {TABLE}_judgement_write_once
    BEFORE UPDATE OF judgement_json ON {TABLE}
    WHEN OLD.judgement_json IS NOT NULL
      AND OLD.judgement_json IS NOT NEW.judgement_json
    BEGIN SELECT RAISE(ABORT, 'challenge judgement is write-once'); END
    """,
    # Whatever the service writes, a stored verdict is a JSON object or NULL.
    f"""
    CREATE TRIGGER IF NOT EXISTS {TABLE}_judgement_shape
    BEFORE INSERT ON {TABLE}
    WHEN NEW.judgement_json IS NOT NULL
      AND NOT (json_valid(NEW.judgement_json)
               AND json_type(NEW.judgement_json) = 'object')
    BEGIN SELECT RAISE(ABORT, 'challenge judgement must be a JSON object'); END
    """,
    f"""
    CREATE TRIGGER IF NOT EXISTS {TABLE}_practice_instrument_shape
    BEFORE INSERT ON {TABLE}
    WHEN NEW.practice_instrument_json IS NOT NULL
      AND NOT (json_valid(NEW.practice_instrument_json)
               AND json_type(NEW.practice_instrument_json) = 'object')
    BEGIN SELECT RAISE(ABORT, 'practice instrument must be a JSON object'); END
    """,
)


def _columns(connection: sqlite3.Connection) -> set[str]:
    return {
        str(row[1])
        for row in connection.execute(f"PRAGMA table_info({TABLE})").fetchall()
    }


def apply(connection: sqlite3.Connection) -> None:
    """Add the three nullable columns and their guards (no table rewrite)."""
    existing = _columns(connection)
    if "practice_question_id" not in existing:
        connection.execute(f"ALTER TABLE {TABLE} ADD COLUMN practice_question_id TEXT")
    if "practice_instrument_json" not in existing:
        connection.execute(
            f"ALTER TABLE {TABLE} ADD COLUMN practice_instrument_json TEXT"
        )
    if "judgement_json" not in existing:
        connection.execute(f"ALTER TABLE {TABLE} ADD COLUMN judgement_json TEXT")
    for statement in _STATEMENTS:
        connection.execute(statement)


MIGRATION = Migration(
    version="0022_study_thread_bound_challenge",
    name="study_thread_bound_challenge",
    apply=apply,
)
