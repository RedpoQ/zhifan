"""0577: one card per review target — the pack's parallel cards converge.

Until #577 a structured practice pack gave every item its own card
(``pack-card-<pack>-q-<n>``), while everything else answered the one card of the
review *target* (``release:<unit>`` or ``release:objective:<version>``, the rule
in :mod:`app.services.release_projection_service`). Both namespaces lived in
``fsrs_cards``, so one LearningUnit could hold a release card plus one card per
pack item, each advancing its own FSRS plan, and the queue could show a card the
answering path refused.

Two changes, both additive to rows that already exist:

1. ``fsrs_review_history.attempt_id`` records which Attempt produced a rating,
   with a partial unique index on ``(card_id, attempt_id)``. The same Attempt
   replayed therefore cannot advance a card twice (#577 acceptance 3); the first
   committed rating stays the fact, exactly like ``release_review_attempts``.
   Historical rows keep ``NULL``: their Attempt is not recoverable from the row
   itself, and inventing one would be a guess.

2. Every ``pack-card-*`` card is merged into the release-identity card of its own
   target, which is what the current code would have used for the same Question
   (``PracticePackItem.cardId`` no longer exists). The history rows are
   re-pointed, never deleted: ``fsrs_review_history`` keeps every row, and the
   merged card keeps the *later* schedule plus the sum of both review counts.
   ``release_review_attempts`` rows follow their card for the same reason.

A ``pack-card-*`` row that names neither a LearningUnit nor an Objective version
cannot be attributed; the storage CHECK forbids one, so the step refuses instead
of inventing an owner. The step is re-runnable: the column and the index use
``IF NOT EXISTS`` and a database without pack cards only skips the merge.

3. Deleting a card row is only honest if the retired id still names an answer.
   Every merged pair is written to ``fsrs_card_id_aliases`` before its card row
   goes away, together with the step that recorded it, so the merge is a
   *convergence*: a historical ``pack-card-*`` id resolves to the card that
   inherited its history
   (:func:`app.storage.fsrs_repository.resolve_card_id`). The table is created on
   every database, so an id that was never merged resolves to itself.
"""
from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

from . import Migration

VERSION = "0577_pack_card_release_identity"
TABLES = ("fsrs_card_id_aliases",)
HISTORY_TABLE = "fsrs_review_history"
ALIAS_TABLE = "fsrs_card_id_aliases"
CARD_TABLE = "fsrs_cards"
ATTEMPTS_TABLE = "release_review_attempts"
ATTEMPT_COLUMN = "attempt_id"
ATTEMPT_INDEX = "idx_fsrs_review_history_attempt"

#: The retired pack namespace. Only this step may still name it at run time.
LEGACY_PREFIX = "pack-card-"
#: The release identity prefixes, mirroring ``release_projection_service``.
UNIT_PREFIX = "release:"
OBJECTIVE_PREFIX = "release:objective:"

CARD_COLUMNS = (
    "id, learning_unit_id, objective_version_id, model_version, params_hash,"
    " rating_map_version, difficulty, stability, stability_fast, state, due_at,"
    " last_review_at, review_count, created_at, updated_at"
)


class LegacyPackCardError(ValueError):
    """A historical pack card names no review target, so it has no owner."""


def _create_alias_table(connection: sqlite3.Connection) -> None:
    """The one place a retired card id survives its row.

    ``old_card_id`` is not a foreign key on purpose: the row it named is gone. The
    target is, so an alias cannot outlive the card that inherited the history.
    """
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {ALIAS_TABLE} (
          old_card_id TEXT PRIMARY KEY NOT NULL,
          card_id TEXT NOT NULL,
          source_migration TEXT NOT NULL,
          migrated_at TEXT NOT NULL,
          FOREIGN KEY(card_id) REFERENCES {CARD_TABLE}(id)
            ON DELETE RESTRICT ON UPDATE RESTRICT
        )
        """
    )


def _record_alias(
    connection: sqlite3.Connection, *, old_card_id: str, card_id: str
) -> None:
    """Remember that ``old_card_id`` is now ``card_id``; a replay keeps the first."""
    connection.execute(
        f"INSERT OR IGNORE INTO {ALIAS_TABLE}"
        " (old_card_id, card_id, source_migration, migrated_at) VALUES (?, ?, ?, ?)",
        (old_card_id, card_id, VERSION, datetime.now(UTC).isoformat()),
    )


def _add_attempt_column(connection: sqlite3.Connection) -> None:
    columns = {
        str(row["name"])
        for row in connection.execute(f"PRAGMA table_info({HISTORY_TABLE})")
    }
    if ATTEMPT_COLUMN not in columns:
        connection.execute(
            f"ALTER TABLE {HISTORY_TABLE} ADD COLUMN {ATTEMPT_COLUMN} TEXT"
        )
    connection.execute(
        f"CREATE UNIQUE INDEX IF NOT EXISTS {ATTEMPT_INDEX}"
        f" ON {HISTORY_TABLE}(card_id, {ATTEMPT_COLUMN})"
        f" WHERE {ATTEMPT_COLUMN} IS NOT NULL"
    )


def release_identity(row: sqlite3.Row) -> str | None:
    """The card id this row's target owns, or ``None`` when it names no target."""
    objective_version_id = row["objective_version_id"]
    if objective_version_id is not None:
        return f"{OBJECTIVE_PREFIX}{objective_version_id}"
    learning_unit_id = row["learning_unit_id"]
    if learning_unit_id is None:
        return None
    return f"{UNIT_PREFIX}{learning_unit_id}"


def _merge_later_schedule(
    connection: sqlite3.Connection, target: sqlite3.Row, source: sqlite3.Row
) -> None:
    """Keep the later schedule of the two cards and the sum of their review counts.

    "Later" compares ``last_review_at`` (a card that was never reviewed sorts
    before one that was); the ties a replay produces leave the target untouched.
    ``created_at`` stays the target's, so the merged card keeps the age of the
    card that was already there.
    """
    later = target if (target["last_review_at"] or "") >= (source["last_review_at"] or "") else source
    connection.execute(
        f"""
        UPDATE {CARD_TABLE}
        SET difficulty = ?, stability = ?, stability_fast = ?, state = ?, due_at = ?,
            last_review_at = ?, review_count = ?, updated_at = ?
        WHERE id = ?
        """,
        (
            later["difficulty"], later["stability"], later["stability_fast"],
            later["state"], later["due_at"], later["last_review_at"],
            int(target["review_count"]) + int(source["review_count"]),
            max(str(target["updated_at"]), str(source["updated_at"])),
            str(target["id"]),
        ),
    )


def _converge_legacy_pack_cards(connection: sqlite3.Connection) -> None:
    legacy = list(connection.execute(
        f"SELECT {CARD_COLUMNS} FROM {CARD_TABLE}"
        f" WHERE id GLOB '{LEGACY_PREFIX}*' ORDER BY id"
    ))
    for row in legacy:
        target_id = release_identity(row)
        if target_id is None:
            raise LegacyPackCardError(
                f"historical card {row['id']!r} names no LearningUnit or Objective version"
            )
        target = connection.execute(
            f"SELECT {CARD_COLUMNS} FROM {CARD_TABLE} WHERE id = ?", (target_id,)
        ).fetchone()
        if target is None:
            connection.execute(
                f"INSERT INTO {CARD_TABLE} ({CARD_COLUMNS})"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    target_id, row["learning_unit_id"], row["objective_version_id"],
                    row["model_version"], row["params_hash"], row["rating_map_version"],
                    row["difficulty"], row["stability"], row["stability_fast"],
                    row["state"], row["due_at"], row["last_review_at"],
                    row["review_count"], row["created_at"], row["updated_at"],
                ),
            )
        else:
            _merge_later_schedule(connection, target, row)
        connection.execute(
            f"UPDATE {HISTORY_TABLE} SET card_id = ? WHERE card_id = ?",
            (target_id, str(row["id"])),
        )
        connection.execute(
            f"UPDATE {ATTEMPTS_TABLE} SET card_id = ? WHERE card_id = ?",
            (target_id, str(row["id"])),
        )
        _record_alias(connection, old_card_id=str(row["id"]), card_id=target_id)
        connection.execute(f"DELETE FROM {CARD_TABLE} WHERE id = ?", (str(row["id"]),))


def apply(connection: sqlite3.Connection) -> None:
    """Add the rating's Attempt identity, then merge the retired pack cards."""
    _add_attempt_column(connection)
    _create_alias_table(connection)
    _converge_legacy_pack_cards(connection)


MIGRATION = Migration(
    version=VERSION, name="pack_card_release_identity", apply=apply
)
