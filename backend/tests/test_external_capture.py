"""The one command that saves an external excerpt together with its note."""
from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import note_service
from app.storage import database

SAVE = "/api/notes/with-external-record"
RECORDS = "/api/external-learning-records"
EXCERPT = "\n学习者：为什么先回忆？\r\nAI：因为提取本身就是练习 🧠\n "


@pytest.fixture()
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data_dir = tmp_path / "data"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    return database.get_default_database_path()


@pytest.fixture()
def api(db_path: Path):
    database.init_database(db_path)
    with closing(TestClient(app, raise_server_exceptions=False)) as client:
        yield client


def _payload(**overrides) -> dict:
    return {
        "rawText": EXCERPT,
        "idempotencyKey": "capture-1",
        "title": "外部学习笔记",
        **overrides,
    }


def _counts_for(db_path: Path) -> dict[str, int]:
    tables = (
        "learning_activities",
        "learning_observations",
        "external_learning_records",
        "notes",
        "note_revisions",
        "note_external_sources",
        "answer_attempts",
        "review_tasks",
        "fsrs_cards",
    )
    with database.readonly_connection(db_path) as conn:
        return {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in tables
        }


def test_one_command_saves_the_record_and_a_linked_confirmed_note(
    api: TestClient, db_path: Path
):
    response = api.post(SAVE, json=_payload(platform="  ", sourceUrl=""))

    assert response.status_code == 200, response.text
    saved = response.json()
    assert saved["status"] == "applied"
    assert saved["record"]["rawText"] == EXCERPT
    assert saved["record"]["sourceType"] == "user_report"
    assert saved["record"]["verification"] == "not_verified"
    assert saved["record"]["platform"] is None
    assert saved["record"]["sourceUrl"] is None
    note = saved["note"]
    assert note["title"] == "外部学习笔记"
    assert note["bodyMarkdown"] == EXCERPT
    assert note["revision"] == 1

    detail = api.get(f"/api/notes/{note['id']}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["bodyMarkdown"] == EXCERPT
    assert detail.json()["externalSources"] == [
        {"recordId": saved["record"]["id"], "status": "available"}
    ]
    stored = api.get(f"{RECORDS}/{saved['record']['id']}")
    assert stored.status_code == 200, stored.text
    assert stored.json()["rawText"] == EXCERPT
    counts = _counts_for(db_path)
    assert counts["external_learning_records"] == 1
    assert counts["notes"] == 1
    assert counts["note_revisions"] == 1
    assert counts["note_external_sources"] == 1


def test_the_command_produces_no_learning_facts_beyond_the_external_activity(
    api: TestClient, db_path: Path
):
    assert api.post(SAVE, json=_payload()).status_code == 200

    assert _counts_for(db_path) == {
        "learning_activities": 1,
        "learning_observations": 0,
        "external_learning_records": 1,
        "notes": 1,
        "note_revisions": 1,
        "note_external_sources": 1,
        "answer_attempts": 0,
        "review_tasks": 0,
        "fsrs_cards": 0,
    }


def test_replaying_the_key_returns_the_same_record_and_note(api: TestClient, db_path: Path):
    first = api.post(SAVE, json=_payload())
    replay = api.post(SAVE, json=_payload())

    assert first.status_code == 200, first.text
    assert replay.status_code == 200, replay.text
    saved, again = first.json(), replay.json()
    assert again["status"] == "already_applied"
    assert again["record"] == saved["record"]
    assert again["note"] == saved["note"]
    counts = _counts_for(db_path)
    assert counts["external_learning_records"] == 1
    assert counts["notes"] == 1
    assert counts["note_external_sources"] == 1


def test_a_different_excerpt_under_the_same_key_is_a_conflict(api: TestClient, db_path: Path):
    assert api.post(SAVE, json=_payload()).status_code == 200

    conflicting = api.post(SAVE, json=_payload(rawText="另一段原文"))

    assert conflicting.status_code == 409, conflicting.text
    assert conflicting.json()["detail"]["code"] == "IDEMPOTENCY_CONFLICT"
    counts = _counts_for(db_path)
    assert counts["external_learning_records"] == 1
    assert counts["notes"] == 1


def test_a_new_key_saves_a_second_copy_of_the_same_excerpt(api: TestClient, db_path: Path):
    first = api.post(SAVE, json=_payload())
    second = api.post(SAVE, json=_payload(idempotencyKey="capture-2"))

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert second.json()["record"]["id"] != first.json()["record"]["id"]
    counts = _counts_for(db_path)
    assert counts["external_learning_records"] == 2
    assert counts["notes"] == 2


def test_a_failing_note_write_rolls_the_record_back(
    api: TestClient, db_path: Path, monkeypatch: pytest.MonkeyPatch
):
    def explode(*args, **kwargs):
        raise RuntimeError("note write failed")

    original = note_service.create_note_in_tx
    monkeypatch.setattr(note_service, "create_note_in_tx", explode)
    response = api.post(SAVE, json=_payload())

    assert response.status_code == 500, response.text
    assert _counts_for(db_path) == {
        "learning_activities": 0,
        "learning_observations": 0,
        "external_learning_records": 0,
        "notes": 0,
        "note_revisions": 0,
        "note_external_sources": 0,
        "answer_attempts": 0,
        "review_tasks": 0,
        "fsrs_cards": 0,
    }

    monkeypatch.setattr(note_service, "create_note_in_tx", original)
    retry = api.post(SAVE, json=_payload())
    assert retry.status_code == 200, retry.text
    assert retry.json()["status"] == "applied"
    assert _counts_for(db_path)["external_learning_records"] == 1
    assert _counts_for(db_path)["notes"] == 1


def test_a_blank_excerpt_is_refused_with_a_readable_reason(api: TestClient, db_path: Path):
    blank = api.post(SAVE, json=_payload(rawText="   "))

    assert blank.status_code == 422, blank.text
    assert blank.json()["detail"]["code"] == "INVALID_EXTERNAL_RECORD"
    assert api.post(SAVE, json=_payload(rawText="")).status_code == 422
    assert _counts_for(db_path)["external_learning_records"] == 0
    assert _counts_for(db_path)["notes"] == 0


def test_saving_the_excerpt_alone_writes_no_note(api: TestClient, db_path: Path):
    response = api.post(RECORDS, json={"rawText": EXCERPT, "dedupeKey": "excerpt-only"})

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "applied"
    counts = _counts_for(db_path)
    assert counts["external_learning_records"] == 1
    assert counts["notes"] == 0
    assert counts["note_external_sources"] == 0


def test_an_excerpt_over_the_note_body_bound_fails_instead_of_being_truncated(
    api: TestClient, db_path: Path
):
    too_long = "长" * (note_service.MAX_BODY_LENGTH + 1)

    response = api.post(SAVE, json=_payload(rawText=too_long))

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "INVALID_NOTE_INPUT"
    assert "上限" in response.json()["detail"]["message"]
    counts = _counts_for(db_path)
    assert counts["external_learning_records"] == 0
    assert counts["notes"] == 0
    assert counts["note_external_sources"] == 0
