"""0577: pack cards converge into the release identity, history keeps its rows.

The acceptance of #577 item 4 is a pair of upgrades: an empty database and a
database that already holds ``pack-card-*`` cards and their review history both
reach the current ledger, and no review row is lost on the way. This file owns
that pair; the fresh-install ledger ordering is
``test_migrations_versioned``/``test_migration_ledger`` and the service contract
is ``test_fsrs_card_service``.

The retired namespace is written here on purpose: it is the shape a pre-#577
build left behind, and the step has to read it.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app.services import fsrs_card_service
from app.services.fsrs_card_service import RATING_MAP_VERSION
from app.services.fsrs_inference import FSRS7_PARAMETERS, MODEL_VERSION
from app.storage import database, fsrs_repository, migrations

STEP = "0577_pack_card_release_identity"
STOP_AFTER = "0574_study_thread_receipt_guards"
STAMP = "2026-01-01T00:00:00+00:00"
EARLIER = "2026-02-01T00:00:00+00:00"
LATER = "2026-03-01T00:00:00+00:00"
NEXT_DUE = "2026-04-01T00:00:00+00:00"
LEGACY_CARDS = ("pack-card-practice-pack-a-q-1", "pack-card-practice-pack-a-q-2")
RELEASE_CARD = "release:unit-1"


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    return path


def _ledger(path: Path) -> list[str]:
    with closing(database.get_connection(path)) as conn:
        return [
            str(row["version"])
            for row in conn.execute("SELECT version FROM schema_migrations ORDER BY version")
        ]


def _history_columns(path: Path) -> dict[str, sqlite3.Row]:
    with closing(database.get_connection(path)) as conn:
        return {
            str(row["name"]): row
            for row in conn.execute("PRAGMA table_info(fsrs_review_history)")
        }


def _rows(path: Path, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
    with closing(database.get_connection(path)) as conn:
        return list(conn.execute(sql, params))


def _aliases(path: Path) -> dict[str, str]:
    return {
        str(row["old_card_id"]): str(row["card_id"])
        for row in _rows(path, "SELECT * FROM fsrs_card_id_aliases ORDER BY old_card_id")
    }


def _insert_card(conn: sqlite3.Connection, card_id: str, *, unit_id: str, state: str,
                 review_count: int, last_review_at: str | None, due_at: str | None) -> None:
    """One card row in either of the two states the storage CHECK allows."""
    if state == "new":
        conn.execute(
            """INSERT INTO fsrs_cards
               (id, learning_unit_id, model_version, params_hash, rating_map_version,
                state, review_count, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, 'new', 0, ?, ?)""",
            (card_id, unit_id, MODEL_VERSION, FSRS7_PARAMETERS.sha256,
             RATING_MAP_VERSION, STAMP, STAMP),
        )
        return
    conn.execute(
        """INSERT INTO fsrs_cards
           (id, learning_unit_id, model_version, params_hash, rating_map_version,
            difficulty, stability, stability_fast, state, due_at, last_review_at,
            review_count, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, 5.0, 2.0, 3.0, 'review', ?, ?, ?, ?, ?)""",
        (card_id, unit_id, MODEL_VERSION, FSRS7_PARAMETERS.sha256,
         RATING_MAP_VERSION, due_at, last_review_at, review_count, STAMP, STAMP),
    )


def _insert_history(conn: sqlite3.Connection, history_id: str, card_id: str) -> None:
    conn.execute(
        """INSERT INTO fsrs_review_history
           (id, card_id, rating, reviewed_at, next_stability, next_difficulty,
            model_version, params_hash, rating_map_version)
           VALUES (?, ?, 1, ?, 2.0, 5.0, ?, ?, ?)""",
        (history_id, card_id, STAMP, MODEL_VERSION, FSRS7_PARAMETERS.sha256,
         RATING_MAP_VERSION),
    )


def _seed_legacy_pack_cards(path: Path) -> None:
    """A unit answered from both paths, plus the rows that point at each card."""
    with closing(database.get_connection(path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "INSERT INTO documents (id, title, file_name, file_path, status,"
            " current_content_revision_id, created_at, updated_at)"
            f" VALUES ('doc-1','资料','a.md','/tmp/a.md','ready','rev-1','{STAMP}','{STAMP}')"
        )
        conn.execute(
            "INSERT INTO learning_units (id, document_id, title, content_revision_id,"
            " status, created_at, updated_at)"
            f" VALUES ('unit-1','doc-1','图 3','rev-1','active','{STAMP}','{STAMP}')"
        )
        conn.execute(
            "INSERT INTO questions (id, learning_unit_id, type, stem, answer, explanation,"
            f" created_at) VALUES ('q-1','unit-1','judgment','命题','正确','','{STAMP}')"
        )
        conn.execute(
            "INSERT INTO answer_attempts (id, question_id, user_answer, result,"
            f" created_at) VALUES ('attempt-1','q-1','错误','wrong','{STAMP}')"
        )
        # The release card was reviewed first; a pack card was reviewed later, and
        # a second pack card is still new. Both pack cards belong to unit-1.
        _insert_card(conn, "release:unit-1", unit_id="unit-1", state="review",
                     review_count=1, last_review_at=EARLIER, due_at=EARLIER)
        _insert_card(conn, "pack-card-practice-pack-a-q-1", unit_id="unit-1",
                     state="review", review_count=2, last_review_at=LATER, due_at=NEXT_DUE)
        _insert_card(conn, "pack-card-practice-pack-a-q-2", unit_id="unit-1",
                     state="new", review_count=0, last_review_at=None, due_at=None)
        _insert_history(conn, "history-release", "release:unit-1")
        _insert_history(conn, "history-pack-1", "pack-card-practice-pack-a-q-1")
        _insert_history(conn, "history-pack-2", "pack-card-practice-pack-a-q-1")
        conn.execute(
            "INSERT INTO release_review_attempts (attempt_id, card_id,"
            " counts_toward_daily_limit) VALUES ('attempt-1','release:unit-1',1)"
        )
        conn.commit()


def _upgrade_holding_legacy_cards(tmp_path: Path,
                                  monkeypatch: pytest.MonkeyPatch
                                  ) -> tuple[Path, list[sqlite3.Row]]:
    """A pre-#577 database that holds pack cards, then the upgrade under test.

    Returns the upgraded path and the review rows as they were just before the
    upgrade, so a caller can weigh the two ledgers against each other.
    """
    path = tmp_path / "index" / "zhifan.sqlite3"
    real_registered = migrations.registered
    legacy = tuple(m for m in real_registered() if m.version <= STOP_AFTER)
    assert STEP not in {m.version for m in legacy}

    monkeypatch.setattr(migrations, "registered", lambda: legacy)
    database.init_database(path)
    assert _ledger(path)[-1] == STOP_AFTER
    _seed_legacy_pack_cards(path)
    before = _rows(path, "SELECT id, card_id FROM fsrs_review_history ORDER BY id")

    monkeypatch.setattr(migrations, "registered", real_registered)
    database.init_database(path)
    return path, before


def test_fresh_database_has_the_attempt_column_and_no_legacy_card(db_path: Path) -> None:
    assert STEP in _ledger(db_path)
    assert "attempt_id" in _history_columns(db_path)
    assert _history_columns(db_path)["attempt_id"]["notnull"] == 0, (
        "a pre-0577 row keeps NULL: its Attempt is not recoverable from the row"
    )
    assert _rows(db_path, "SELECT id FROM fsrs_cards WHERE id LIKE 'pack-card-%'") == []
    assert _aliases(db_path) == {}, (
        "the alias table exists on a fresh database, so an old id need not be merged to resolve"
    )


def test_the_same_attempt_cannot_rate_one_card_twice(db_path: Path) -> None:
    """The partial unique index is the invariant behind the service's replay."""
    with closing(database.get_connection(db_path)) as conn:
        conn.execute(
            "INSERT INTO documents (id, title, file_name, file_path, status, created_at,"
            f" updated_at) VALUES ('doc-2','资料','b.md','/tmp/b.md','ready','{STAMP}','{STAMP}')"
        )
        conn.execute(
            "INSERT INTO learning_units (id, document_id, title, status, created_at,"
            f" updated_at) VALUES ('unit-2','doc-2','图 4','active','{STAMP}','{STAMP}')"
        )
        _insert_card(conn, "release:unit-2", unit_id="unit-2", state="new",
                     review_count=0, last_review_at=None, due_at=None)
        conn.commit()
        conn.execute(
            "UPDATE fsrs_review_history SET attempt_id = 'attempt-x'"
            " WHERE card_id = 'release:unit-2'"
        )
        _insert_history(conn, "history-dupe-1", "release:unit-2")
        conn.execute(
            "UPDATE fsrs_review_history SET attempt_id = 'attempt-x' WHERE id = 'history-dupe-1'"
        )
        _insert_history(conn, "history-dupe-2", "release:unit-2")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "UPDATE fsrs_review_history SET attempt_id = 'attempt-x'"
                " WHERE id = 'history-dupe-2'"
            )
        conn.rollback()


def test_upgrade_converges_pack_cards_and_keeps_every_review_row(tmp_path: Path,
                                                                monkeypatch: pytest.MonkeyPatch) -> None:
    path, before = _upgrade_holding_legacy_cards(tmp_path, monkeypatch)
    assert len(before) == 3

    assert _ledger(path).count(STEP) == 1
    # Every review row survives; the pack ones now name the release card.
    after = _rows(path, "SELECT id, card_id FROM fsrs_review_history ORDER BY id")
    assert [tuple(row) for row in after] == [
        ("history-pack-1", "release:unit-1"),
        ("history-pack-2", "release:unit-1"),
        ("history-release", "release:unit-1"),
    ]
    assert len(after) == len(before)

    cards = _rows(path, "SELECT * FROM fsrs_cards ORDER BY id")
    assert [row["id"] for row in cards] == ["release:unit-1"]
    merged = cards[0]
    # The later schedule wins, the review counts add up, the age is the target's.
    assert merged["last_review_at"] == LATER
    assert merged["due_at"] == NEXT_DUE
    assert merged["review_count"] == 3
    assert merged["created_at"] == STAMP
    attempts = _rows(path, "SELECT card_id FROM release_review_attempts")
    assert [row["card_id"] for row in attempts] == ["release:unit-1"]
    with closing(database.get_connection(path)) as conn:
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"

    # A repeated start changes nothing, the alias rows included.
    settled = (
        _rows(path, "SELECT * FROM fsrs_cards"),
        _rows(path, "SELECT * FROM fsrs_review_history"),
        _rows(path, "SELECT * FROM release_review_attempts"),
        _rows(path, "SELECT * FROM fsrs_card_id_aliases"),
    )
    database.init_database(path)
    assert (
        _rows(path, "SELECT * FROM fsrs_cards"),
        _rows(path, "SELECT * FROM fsrs_review_history"),
        _rows(path, "SELECT * FROM release_review_attempts"),
        _rows(path, "SELECT * FROM fsrs_card_id_aliases"),
    ) == settled


def test_a_merged_card_id_still_names_its_card(tmp_path: Path,
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    """Convergence, not deletion: the retired id answers with the merged card.

    The merge drops the old card row on purpose, so the only thing that keeps the
    old id meaningful is the alias it wrote. Both names have to reach one card
    through the one entry point, on reads and on writes.
    """
    path, _ = _upgrade_holding_legacy_cards(tmp_path, monkeypatch)

    assert _aliases(path) == {card: RELEASE_CARD for card in LEGACY_CARDS}
    written = _rows(path, "SELECT * FROM fsrs_card_id_aliases")
    assert {str(row["source_migration"]) for row in written} == {STEP}, (
        "an alias has to name the step that merged it"
    )
    assert all(str(row["migrated_at"]) for row in written)

    with closing(database.get_connection(path)) as conn:
        for old_card_id in LEGACY_CARDS:
            assert fsrs_repository.resolve_card_id(conn, old_card_id) == RELEASE_CARD
            merged = fsrs_repository.get_card(conn, old_card_id)
            current = fsrs_repository.get_card(conn, RELEASE_CARD)
            assert merged is not None and current is not None
            assert dict(merged) == dict(current)
        # Every review row the two cards ever committed is readable under either name.
        assert len(fsrs_repository.list_reviews(conn, LEGACY_CARDS[0])) == 3
        assert len(fsrs_repository.list_reviews(conn, RELEASE_CARD)) == 3

    # The service read path reaches the same card through either name.
    assert fsrs_card_service.get_card(LEGACY_CARDS[0], db_path=path) == (
        fsrs_card_service.get_card(RELEASE_CARD, db_path=path)
    )
    assert len(fsrs_card_service.list_reviews(LEGACY_CARDS[1], db_path=path)) == 3

    # A write through an old id advances the merged card instead of inventing one.
    rated = fsrs_card_service.record_rating(LEGACY_CARDS[1], 3, db_path=path)
    assert rated["id"] == RELEASE_CARD
    assert rated["review_count"] == 4
    assert _rows(path, "SELECT id FROM fsrs_cards WHERE id LIKE 'pack-card-%'") == []
    assert len(fsrs_card_service.list_reviews(LEGACY_CARDS[1], db_path=path)) == 4


def test_resolution_reads_the_alias_table_and_nothing_else(tmp_path: Path,
                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    """The table decides, so a lost or misdirected row is visible, not papered over.

    This is the negative control of the test above: it fails the moment the answer
    stops coming from ``fsrs_card_id_aliases``.
    """
    path, _ = _upgrade_holding_legacy_cards(tmp_path, monkeypatch)
    dropped, misdirected = LEGACY_CARDS

    with closing(database.get_connection(path)) as conn:
        conn.execute(
            "DELETE FROM fsrs_card_id_aliases WHERE old_card_id = ?", (dropped,)
        )
        conn.commit()
        assert fsrs_repository.resolve_card_id(conn, dropped) == dropped
        assert fsrs_repository.get_card(conn, dropped) is None, (
            "without its alias a merged id resolves to nothing, not to a guess"
        )

        conn.execute(
            "INSERT INTO learning_units (id, document_id, title, status, created_at,"
            f" updated_at) VALUES ('unit-2','doc-1','图 5','active','{STAMP}','{STAMP}')"
        )
        _insert_card(conn, "release:unit-2", unit_id="unit-2", state="new",
                     review_count=0, last_review_at=None, due_at=None)
        conn.execute(
            "UPDATE fsrs_card_id_aliases SET card_id = 'release:unit-2'"
            " WHERE old_card_id = ?",
            (misdirected,),
        )
        conn.commit()
        assert fsrs_repository.resolve_card_id(conn, misdirected) == "release:unit-2"
        assert fsrs_repository.get_card(conn, misdirected)["id"] == "release:unit-2"
