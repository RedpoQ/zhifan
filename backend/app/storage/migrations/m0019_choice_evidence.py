"""0019: what a weakness row is evidence *of*, and what a bound card may show.

Two nullable columns, one slice, one step: both are additive metadata for the
same decision ("a choice answer can only be judged against the options this
server actually bound to the question"), and neither table is rewritten,
backfilled or re-keyed.

``weakness_items.evidence_type``
    A question has one weakness row, and that row can hold one of two different
    statements: "a criterion failed" (``failed_criterion``) or "the learner used
    a hint before answering" (``hint_dependency``). Until now the class was
    inferred by comparing ``missing_point`` with the one hint sentence the answer
    service writes, which is a string convention rather than a fact: editing the
    sentence, or any future writer, silently re-classifies old rows. The column
    records the class once, at write time.

    * ``NULL`` means "written before this column existed"; readers fall back to
      the historical sentence rule for exactly those rows, so nothing is
      re-classified by guesswork and no history is rewritten.
    * the ``CHECK`` keeps the set closed, so a third class cannot appear by
      accident. ``NULL`` passes it (SQLite treats a NULL check as satisfied).
    * **no backfill**: writing a class into a legacy row would assert something
      that row never recorded. The fallback reader is the migration.

``artifacts.practice_choice_json``
    The verified option binding of an interactive card that practices one stored
    question: ``{"interactionMode": ..., "options": [{"key", "text"}, ...]}``,
    derived by ``artifact_service`` from the question row at creation.

    * it is **not** a copy of the OpenUI document: the backend must not
      deconstruct ``document_json`` (``DESKTOP_V1_CONTRACTS`` §6.2), so the
      option set a submission may name has to be its own stored fact;
    * it contains **no correctness information** - the option texts and the
      interaction mode are already visible to the learner, and the key set is
      what an answer service needs to verify a selection against;
    * ``NULL`` means "this card shows no verified option set" (unbound card, a
      text question, or an artifact written before this column existed). Such a
      card can still be answered, but a choice submission cannot be judged.

Nothing here writes ``weakness_items``, ``review_tasks``, ``review_sessions`` or
``review_schedules``; this step only adds two nullable columns. The runner owns
the single ``BEGIN IMMEDIATE`` and the ``PRAGMA foreign_key_check``, and both
ALTERs are idempotent so a manual re-apply cannot fail on a duplicate column.
"""
from __future__ import annotations

import sqlite3

from . import Migration

#: The closed set of weakness evidence classes.
EVIDENCE_TYPES: tuple[str, ...] = ("failed_criterion", "hint_dependency")

#: The optional verified option binding on a practice card.
CHOICE_COLUMN = "practice_choice_json"

TABLES: tuple[str, ...] = ()


def _column_exists(conn: sqlite3.Connection, table: str, column: str) -> bool:
    return any(str(row[1]) == column for row in conn.execute(f"PRAGMA table_info({table})"))


def apply(connection: sqlite3.Connection) -> None:
    """Add both nullable columns. Runs inside the runner's transaction."""
    if not _column_exists(connection, "weakness_items", "evidence_type"):
        allowed = ", ".join(f"'{value}'" for value in EVIDENCE_TYPES)
        connection.execute(
            "ALTER TABLE weakness_items ADD COLUMN evidence_type TEXT"
            f" CHECK (evidence_type IS NULL OR evidence_type IN ({allowed}))"
        )
    if not _column_exists(connection, "artifacts", CHOICE_COLUMN):
        connection.execute(f"ALTER TABLE artifacts ADD COLUMN {CHOICE_COLUMN} TEXT")


MIGRATION = Migration(
    version="0019_choice_evidence",
    name="choice_evidence",
    apply=apply,
)
