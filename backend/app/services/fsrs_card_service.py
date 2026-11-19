"""Persistence entry points for FSRS-7 cards; no schedule ownership."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
import uuid

from app.services.fsrs_inference import (
    FSRS7_PARAMETERS,
    MODEL_VERSION,
    MemoryState,
    next_states,
)
from app.storage.database import connection, readonly_connection
from app.storage import fsrs_repository

RATING_MAP_VERSION = "again-hard-good-easy-v1"
_RATING_NAMES = {1: "again", 2: "hard", 3: "good", 4: "easy"}


class FsrsCardError(ValueError):
    """A card or review request violates its persisted model contract."""


def _utc(value: datetime | None = None) -> datetime:
    now = value or datetime.now(UTC)
    if now.tzinfo is None:
        raise FsrsCardError("timestamp must include a timezone")
    return now.astimezone(UTC)


def _text(value: datetime) -> str:
    return value.isoformat()


def create_card(
    learning_unit_id: str,
    *,
    db_path: Path | str,
    card_id: str | None = None,
    model_version: str = MODEL_VERSION,
    params_hash: str = FSRS7_PARAMETERS.sha256,
    rating_map_version: str = RATING_MAP_VERSION,
    now: datetime | None = None,
) -> dict[str, object]:
    """Create an independent stable-ID card attached to a learning unit."""
    with connection(Path(db_path)) as conn:
        try:
            conn.execute("BEGIN IMMEDIATE")
            result = create_card_in_connection(
                conn,
                learning_unit_id,
                card_id=card_id,
                model_version=model_version,
                params_hash=params_hash,
                rating_map_version=rating_map_version,
                now=now,
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    return result


def create_card_in_connection(
    conn: sqlite3.Connection,
    learning_unit_id: str,
    *,
    card_id: str | None = None,
    model_version: str = MODEL_VERSION,
    params_hash: str = FSRS7_PARAMETERS.sha256,
    rating_map_version: str = RATING_MAP_VERSION,
    now: datetime | None = None,
) -> dict[str, object]:
    """Validate and insert one card on the caller's transaction."""
    identifier = str(card_id or uuid.uuid4())
    if not learning_unit_id.strip() or not identifier.strip():
        raise FsrsCardError("card and learning unit identifiers are required")
    _require_supported_versions(model_version, params_hash, rating_map_version)
    timestamp = _text(_utc(now))
    fsrs_repository.create_card(
        conn, card_id=identifier, learning_unit_id=learning_unit_id,
        model_version=model_version, params_hash=params_hash,
        rating_map_version=rating_map_version, created_at=timestamp,
    )
    return dict(fsrs_repository.get_card(conn, identifier))


def record_rating(
    card_id: str,
    rating: int,
    *,
    db_path: Path | str,
    now: datetime | None = None,
    desired_retention: float = 0.9,
) -> dict[str, object]:
    """Persist one exact Again/Hard/Good/Easy rating and update its card atomically."""
    with connection(Path(db_path)) as conn:
        try:
            conn.execute("BEGIN IMMEDIATE")
            result = record_rating_in_connection(
                conn,
                card_id,
                rating,
                now=now,
                desired_retention=desired_retention,
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    return result


def record_rating_in_connection(
    conn: sqlite3.Connection,
    card_id: str,
    rating: int,
    *,
    now: datetime | None = None,
    desired_retention: float = 0.9,
) -> dict[str, object]:
    """Validate, rate and update one card on the caller's transaction."""
    if isinstance(rating, bool) or not isinstance(rating, int) or rating not in _RATING_NAMES:
        raise FsrsCardError("rating must be an integer from 1 (Again) through 4 (Easy)")
    reviewed = _utc(now)
    reviewed_text = _text(reviewed)
    card = fsrs_repository.get_card(conn, card_id)
    if card is None:
        raise FsrsCardError("FSRS card does not exist")
    _require_supported_versions(
        card["model_version"], card["params_hash"], card["rating_map_version"]
    )
    previous = None
    elapsed = 0.0
    if card["state"] == "review":
        previous = MemoryState(
            stability=float(card["stability"]),
            difficulty=float(card["difficulty"]),
            stability_fast=float(card["stability_fast"]),
        )
        last_review = datetime.fromisoformat(card["last_review_at"])
        if last_review.tzinfo is None:
            raise FsrsCardError("stored review timestamp must be timezone-aware")
        elapsed = max(0.0, (reviewed - last_review.astimezone(UTC)).total_seconds() / 86400)
    outcomes = next_states(previous, elapsed, desired_retention, model_version=card["model_version"])
    item = (outcomes.again, outcomes.hard, outcomes.good, outcomes.easy)[rating - 1]
    due = _text(reviewed + timedelta(days=item.interval_days))
    history_id = str(uuid.uuid4())
    fsrs_repository.update_card_after_review(
        conn, card_id=card_id,
        memory={
            "stability": item.memory.stability,
            "difficulty": item.memory.difficulty,
            "stability_fast": item.memory.stability_fast,
        },
        due_at=due, reviewed_at=reviewed_text,
    )
    fsrs_repository.insert_review(conn, values={
        "id": history_id,
        "card_id": card_id,
        "rating": rating,
        "reviewed_at": reviewed_text,
        "previous_stability": previous.stability if previous else None,
        "previous_difficulty": previous.difficulty if previous else None,
        "next_stability": item.memory.stability,
        "next_difficulty": item.memory.difficulty,
        "model_version": card["model_version"],
        "params_hash": card["params_hash"],
        "rating_map_version": card["rating_map_version"],
    })
    return dict(fsrs_repository.get_card(conn, card_id))


def get_card(card_id: str, *, db_path: Path | str) -> dict[str, object] | None:
    """Read a card without changing persistent state."""
    with readonly_connection(Path(db_path)) as conn:
        row = fsrs_repository.get_card(conn, card_id)
        return None if row is None else dict(row)


def get_card_in_connection(
    conn: sqlite3.Connection, card_id: str
) -> dict[str, object] | None:
    """Read one card on the caller's connection (no transaction here)."""
    row = fsrs_repository.get_card(conn, card_id)
    return None if row is None else dict(row)


def list_reviews(card_id: str, *, db_path: Path | str) -> list[dict[str, object]]:
    """Read the immutable review history for one card."""
    with readonly_connection(Path(db_path)) as conn:
        return [dict(row) for row in fsrs_repository.list_reviews(conn, card_id)]


def _require_supported_versions(model_version: str, params_hash: str, rating_map_version: str) -> None:
    if model_version != MODEL_VERSION:
        raise FsrsCardError(f"unsupported FSRS model version: {model_version!r}")
    if params_hash != FSRS7_PARAMETERS.sha256:
        raise FsrsCardError("FSRS parameter hash does not match the active parameter set")
    if rating_map_version != RATING_MAP_VERSION:
        raise FsrsCardError(f"unsupported rating map version: {rating_map_version!r}")
