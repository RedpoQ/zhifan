from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
import sqlite3
from contextlib import closing

import pytest

from app.services import fsrs_card_service as service
from app.services.fsrs_inference import FSRS7_PARAMETERS, MODEL_VERSION
from app.storage import database, migrations


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    database.init_database(path)
    with closing(database.get_connection(path)) as conn:
        conn.execute(
            "INSERT INTO documents (id, title, file_name, file_path, status, created_at, updated_at) "
            "VALUES ('doc', 'Doc', 'doc.md', 'doc.md', 'ready', 't', 't')"
        )
        for unit in ("unit-a", "unit-b"):
            conn.execute(
                "INSERT INTO learning_units (id, document_id, title, created_at, updated_at) "
                "VALUES (?, 'doc', ?, 't', 't')",
                (unit, unit),
            )
        conn.commit()
    return path


def test_migration_registers_exactly_two_fsrs_tables(db_path: Path) -> None:
    assert "0017_fsrs_cards" in {step.version for step in migrations.registered()}
    assert {"fsrs_cards", "fsrs_review_history"} <= migrations.created_tables()
    with closing(database.get_connection(db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM fsrs_cards").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM fsrs_review_history").fetchone()[0] == 0
        for table in ("fsrs_cards", "fsrs_review_history"):
            foreign_tables = {
                row["table"] for row in conn.execute(f"PRAGMA foreign_key_list({table})")
            }
            assert not any("schedule" in name for name in foreign_tables)


def test_rating_roundtrip_preserves_rating_versions_snapshots_and_utc(db_path: Path) -> None:
    card = service.create_card("unit-a", db_path=db_path, card_id="card-1")
    reviewed = datetime(2026, 11, 15, 10, 30, tzinfo=UTC)
    updated = service.record_rating("card-1", 1, db_path=db_path, now=reviewed)
    history = service.list_reviews("card-1", db_path=db_path)
    assert updated["review_count"] == 1
    assert updated["state"] == "review"
    assert updated["last_review_at"] == reviewed.isoformat()
    assert datetime.fromisoformat(str(updated["due_at"])).tzinfo == UTC
    assert history[0]["rating"] == 1
    assert history[0]["previous_stability"] is None
    assert history[0]["previous_difficulty"] is None
    assert history[0]["model_version"] == MODEL_VERSION
    assert history[0]["params_hash"] == FSRS7_PARAMETERS.sha256
    assert history[0]["rating_map_version"] == service.RATING_MAP_VERSION
    assert service.get_card("card-1", db_path=db_path) == updated
    assert card["id"] == "card-1"


@pytest.mark.parametrize("rating", [1, 2, 3, 4])
def test_all_four_ratings_are_stored_verbatim(db_path: Path, rating: int) -> None:
    card_id = f"card-{rating}"
    service.create_card("unit-a", db_path=db_path, card_id=card_id)
    service.record_rating(card_id, rating, db_path=db_path)
    assert service.list_reviews(card_id, db_path=db_path)[0]["rating"] == rating


@pytest.mark.parametrize(
    ("version_kwargs", "message"),
    [
        ({"model_version": "FSRS-6"}, "model version"),
        ({"params_hash": "0" * 64}, "parameter hash"),
        ({"rating_map_version": "legacy-v0"}, "rating map version"),
    ],
)
def test_unsupported_version_triple_is_rejected_without_writes(
    db_path: Path, version_kwargs: dict[str, str], message: str
) -> None:
    with pytest.raises(service.FsrsCardError, match=message):
        service.create_card("unit-a", db_path=db_path, card_id="bad", **version_kwargs)
    with closing(database.get_connection(db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM fsrs_cards").fetchone()[0] == 0


@pytest.mark.parametrize("rating", [0, 5, True, 1.0, "1"])
def test_invalid_rating_values_are_rejected_without_writes(db_path: Path, rating: object) -> None:
    service.create_card("unit-a", db_path=db_path, card_id="invalid-rating")
    with pytest.raises(service.FsrsCardError, match="rating must be an integer"):
        service.record_rating("invalid-rating", rating, db_path=db_path)  # type: ignore[arg-type]
    assert service.get_card("invalid-rating", db_path=db_path)["review_count"] == 0
    assert service.list_reviews("invalid-rating", db_path=db_path) == []


def test_one_learning_unit_can_have_independent_cards(db_path: Path) -> None:
    service.create_card("unit-a", db_path=db_path, card_id="a")
    service.create_card("unit-a", db_path=db_path, card_id="b")
    service.record_rating("a", 2, db_path=db_path)
    card_a = service.get_card("a", db_path=db_path)
    card_b = service.get_card("b", db_path=db_path)
    assert card_a is not None and card_b is not None
    assert card_a["learning_unit_id"] == card_b["learning_unit_id"] == "unit-a"
    assert card_a["review_count"] == 1
    assert card_b["review_count"] == 0
    assert card_b["state"] == "new"


def test_existing_card_checks_its_full_parameter_version(db_path: Path) -> None:
    service.create_card("unit-a", db_path=db_path, card_id="bad-map")
    with closing(database.get_connection(db_path)) as conn:
        conn.execute("UPDATE fsrs_cards SET params_hash = ? WHERE id = ?", ("f" * 64, "bad-map"))
        conn.commit()
    with pytest.raises(service.FsrsCardError, match="parameter hash"):
        service.record_rating("bad-map", 3, db_path=db_path)
    assert service.list_reviews("bad-map", db_path=db_path) == []


def test_review_insert_failure_rolls_back_card_update(monkeypatch, db_path: Path) -> None:
    service.create_card("unit-a", db_path=db_path, card_id="atomic")
    before = service.get_card("atomic", db_path=db_path)

    def fail(*args, **kwargs):
        raise sqlite3.IntegrityError("forced history failure")

    monkeypatch.setattr(service.fsrs_repository, "insert_review", fail)
    with pytest.raises(sqlite3.IntegrityError, match="forced history failure"):
        service.record_rating("atomic", 4, db_path=db_path)
    assert service.get_card("atomic", db_path=db_path) == before
    assert service.list_reviews("atomic", db_path=db_path) == []


def test_review_time_uses_elapsed_utc_and_rejects_naive_time(db_path: Path) -> None:
    service.create_card("unit-b", db_path=db_path, card_id="utc")
    first = datetime(2026, 11, 15, 12, tzinfo=UTC)
    service.record_rating("utc", 3, db_path=db_path, now=first)
    next_in_other_zone = datetime(2026, 11, 17, 20, tzinfo=timezone(timedelta(hours=8)))
    service.record_rating("utc", 4, db_path=db_path, now=next_in_other_zone)
    assert [row["rating"] for row in service.list_reviews("utc", db_path=db_path)] == [3, 4]
    assert all(datetime.fromisoformat(row["reviewed_at"]).tzinfo == UTC
               for row in service.list_reviews("utc", db_path=db_path))
    with pytest.raises(service.FsrsCardError, match="timezone"):
        service.record_rating("utc", 2, db_path=db_path, now=datetime(2026, 11, 20))


def test_one_attempt_cannot_advance_the_same_card_twice(db_path: Path) -> None:
    """#577 acceptance 3: the same ``(answer_attempt, rating)`` is one fact.

    A retried submission repays nothing: the card, its plan and its history stay
    exactly as the first commit left them. A *different* Attempt is a different
    fact and still rates the card.
    """
    service.create_card("unit-a", db_path=db_path, card_id="one-attempt")
    first_at = datetime(2026, 11, 15, 10, 30, tzinfo=UTC)
    committed = service.record_rating(
        "one-attempt", 1, db_path=db_path, now=first_at, attempt_id="attempt-1"
    )

    replayed = service.record_rating(
        "one-attempt", 1, db_path=db_path,
        now=first_at + timedelta(hours=4), attempt_id="attempt-1",
    )
    assert replayed == committed
    assert replayed["review_count"] == 1
    assert replayed["due_at"] == committed["due_at"]
    history = service.list_reviews("one-attempt", db_path=db_path)
    assert [row["rating"] for row in history] == [1]
    assert [row["attempt_id"] for row in history] == ["attempt-1"]

    later = service.record_rating(
        "one-attempt", 3, db_path=db_path,
        now=first_at + timedelta(days=1), attempt_id="attempt-2",
    )
    assert later["review_count"] == 2
    assert [row["rating"] for row in service.list_reviews("one-attempt", db_path=db_path)] == [1, 3]
