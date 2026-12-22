"""HTTP shape of the reading excerpt command (#1186).

The notes API stays thin: it declares the wire shape, calls the application
layer and maps frozen codes. The selection's own refusals keep their codes
(``VALIDATION_FAILED`` / ``STALE_CONTEXT``) so the reading view can show the
reason the selection owner gave instead of a generic request error.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.notes import router
from app.services import document_reading
from app.services.document_ingestion import ingest_parsed_document
from app.services.document_parsers import parse_markdown
from app.services.learning_unit_service import (
    generate_learning_units_for_document,
    save_learning_units,
)
from app.storage import database

SOURCE = (
    "# 第三章 推理\n\n"
    "## 第一节 相关性\n\n"
    "相关性不等于因果性，这是本段要记住的判断。\n"
)
QUOTE = "相关性不等于因果性"


@pytest.fixture()
def material(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, dict]:
    data_dir = tmp_path / "api-data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    database.init_database(db_path)
    source_path = tmp_path / "api.md"
    source_path.write_text(SOURCE, encoding="utf-8", newline="\n")
    ingested = ingest_parsed_document(
        parse_markdown(source_path), source_path, db_path=db_path, data_dir=data_dir
    )
    units = generate_learning_units_for_document(ingested.documentId, db_path=db_path)
    save_learning_units(ingested.documentId, units, db_path=db_path)
    reading = document_reading.read_learning_unit(
        ingested.documentId, units[0].id, db_path=db_path
    )
    return db_path, reading


@pytest.fixture()
def api() -> TestClient:
    app = FastAPI()
    app.include_router(router, prefix="/api")
    return TestClient(app)


def _selection(reading: dict) -> dict:
    block = next(item for item in reading["blocks"] if QUOTE in item["text"])
    start = block["text"].index(QUOTE)
    return {
        "documentId": reading["documentId"],
        "learningUnitId": reading["learningUnitId"],
        "contentRevisionId": reading["contentRevisionId"],
        "blockId": block["id"],
        "charStart": start,
        "charEnd": start + len(QUOTE),
        "quote": QUOTE,
    }


def _post(api: TestClient, reading: dict, **overrides):
    payload = {"idempotencyKey": "excerpt-1", "selection": _selection(reading)}
    payload.update(overrides)
    return api.post("/api/notes/from-selection", json=payload)


def test_the_excerpt_returns_the_note_with_its_source_location(
    api: TestClient, material: tuple[Path, dict]
) -> None:
    _, reading = material

    response = _post(api, reading)

    assert response.status_code == 200, response.text
    note = response.json()["note"]
    anchor = note["sourceAnchor"]
    assert response.json()["status"] == "applied"
    assert anchor["contentRevisionId"] == reading["contentRevisionId"]
    assert anchor["learningUnitId"] == reading["learningUnitId"]
    assert anchor["quote"] == QUOTE
    assert (anchor["status"], anchor["reason"]) == ("ready", None)

    fetched = api.get(f"/api/notes/{note['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["sourceAnchor"] == anchor


def test_a_selection_without_a_revision_is_a_readable_422(
    api: TestClient, material: tuple[Path, dict]
) -> None:
    _, reading = material
    selection = {**_selection(reading)}
    selection.pop("contentRevisionId")

    response = _post(api, reading, selection=selection)

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "VALIDATION_FAILED"
    assert "修订" in detail["message"]


def test_a_selection_that_moved_with_the_material_is_a_409(
    api: TestClient, material: tuple[Path, dict]
) -> None:
    _, reading = material

    response = _post(api, reading, selection={**_selection(reading), "contentRevisionId": "rev_gone"})

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "STALE_CONTEXT"


def test_an_unknown_selection_field_is_refused_by_the_wire_shape(
    api: TestClient, material: tuple[Path, dict]
) -> None:
    _, reading = material

    response = _post(api, reading, selection={**_selection(reading), "section": "第一章"})

    assert response.status_code == 422, response.text


def test_a_note_without_an_excerpt_reports_no_source_location(
    api: TestClient, material: tuple[Path, dict]
) -> None:
    _, _reading = material
    created = api.post(
        "/api/notes", json={"title": "独立笔记", "bodyMarkdown": "正文", "idempotencyKey": "plain-1"}
    )
    assert created.status_code == 200, created.text
    note_id = created.json()["note"]["id"]

    fetched = api.get(f"/api/notes/{note_id}")

    assert fetched.status_code == 200
    assert fetched.json()["sourceAnchor"] is None
