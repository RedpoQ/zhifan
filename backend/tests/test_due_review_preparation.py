"""#719: a material-free due card says why it cannot prepare, before the action.

Behaviour contract: 换境题 and 闭卷自查 both read the card's LearningUnit text. An
Objective target that owns no LearningUnit therefore reports, on the read the page
already performs, that both are unavailable and why — the state bit and the
sentence travel together, so no click ends in a bare 409.
"""
from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import fsrs_card_service
from app.storage import database
from tests.test_objective_without_material import material_free_objective

DAY_1 = datetime(2026, 1, 1, 12, tzinfo=UTC)


@pytest.fixture(name="seeded_db")
def _empty_seeded_db(tmp_path):
    """A real database with no material at all: the case under test."""
    path = tmp_path / "data" / "index" / "test.sqlite3"
    database.init_database(path)
    return path


@pytest.fixture(name="api")
def _api_over_seeded_db(seeded_db, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """The real app over the fixture's database."""
    monkeypatch.setattr(database, "get_default_database_path", lambda: seeded_db)
    return TestClient(app)


def material_free_due_card(db_path):
    """A sealed material-free Objective, scheduled as today's due card."""
    version = material_free_objective(db_path)
    card = fsrs_card_service.create_card(
        None, objective_version_id=version["id"], db_path=db_path, now=DAY_1,
    )
    fsrs_card_service.record_rating(card["id"], 3, db_path=db_path, now=DAY_1)
    return version, fsrs_card_service.get_card(card["id"], db_path=db_path)


def _dump(db_path) -> list[str]:
    with database.readonly_connection(db_path) as conn:
        return list(conn.iterdump())


def test_a_material_free_card_reports_no_material_source_before_the_action(
    seeded_db, api,
):
    version, card = material_free_due_card(seeded_db)
    before = _dump(seeded_db)

    target = api.get(f"/api/review/today/{card['id']}")
    assert target.status_code == 200, target.text
    body = target.json()

    assert body["learning_unit_id"] is None
    assert body["objective_version_id"] == version["id"]
    preparation = body["preparation"]
    for kind in ("variant", "recall"):
        assert preparation[kind]["available"] is False
        assert preparation[kind]["unavailable_reason"] == "NO_MATERIAL_SOURCE"
        assert preparation[kind]["message"], "the reason precedes the click"
    assert "没有资料" in preparation["variant"]["message"]
    assert "没有资料" in preparation["recall"]["message"]
    assert _dump(seeded_db) == before, "reading the card stays read-only"


def test_the_material_free_variant_refusal_is_the_guard_behind_the_read(seeded_db, api):
    _, card = material_free_due_card(seeded_db)
    ended = _dump(seeded_db)

    refused = api.post(
        f"/api/review/today/{card['id']}/variant",
        json={"expectedReviewDueAt": card["due_at"]},
    )
    assert refused.status_code == 409
    assert _dump(seeded_db) == ended, "the refused attempt writes nothing"
