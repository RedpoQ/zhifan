"""HTTP shape of the free-exploration Objective and evidence endpoints (#288 P2).

The router is mounted directly here; registration lives in ``app/api/router.py``.
These tests pin the wire contract and the frozen failure shapes. The full
journey with its table deltas lives in ``test_objectives_journey_api.py``.

``app/api/objectives.py`` may not import ``app.storage`` (gate G10), which is why
it resolves the database path through
``goal_objective_service.default_db_path()``.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.objectives import router
from app.services.retrieval_contract import APP_CONDITION
from app.storage import database

FROZEN_TEXT = "三个必要条件：定义域、对应法则、值域。"


def criterion(text: str = FROZEN_TEXT) -> dict:
    return {
        "type": "retrieval_text_set_v1",
        "responseMode": "text",
        "requiredElements": [{"id": "r1", "acceptedTexts": [text]}],
        "completion": "all_required",
    }


def objective_body(**overrides) -> dict:
    body = {
        "actionText": "回忆并写出",
        "contentText": "函数定义的三个必要条件",
        "condition": APP_CONDITION,
        "criterion": criterion(),
        "sources": [],
    }
    body.update(overrides)
    return body


def count_rows(db_path: Path, table: str) -> int:
    with closing(sqlite3.connect(db_path)) as conn:
        return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])


@pytest.fixture()
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    return path


@pytest.fixture()
def api(db_path: Path) -> TestClient:
    app = FastAPI()
    app.include_router(router, prefix="/api")
    return TestClient(app)


def create_objective(api: TestClient, **overrides) -> dict:
    response = api.post("/api/objectives", json=objective_body(**overrides))
    assert response.status_code == 201, response.text
    return response.json()


def test_zero_material_objective_is_sealed_and_readable(
    api: TestClient, db_path: Path
) -> None:
    created = create_objective(api)

    assert created["id"].startswith("objective_version_")
    assert created["version_no"] == 1
    assert created["sealed_at"]
    # No material is a definition, not a degraded scope (#285).
    assert created["grounding"]["sourceMode"] == "no_material"
    assert created["grounding"]["sources"] == []
    assert created["freshness"] == {"sources": [], "overall": "not_applicable"}
    assert created["learningUnitBindings"] == []

    fetched = api.get(f"/api/objectives/{created['id']}")
    assert fetched.status_code == 200
    assert fetched.json() == created

    # A definitional write never fabricates reading material.
    assert count_rows(db_path, "documents") == 0
    assert count_rows(db_path, "learning_units") == 0


def test_invalid_objective_is_refused_without_writing(
    api: TestClient, db_path: Path
) -> None:
    response = api.post("/api/objectives", json=objective_body(condition={}))

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "INVALID_OBJECTIVE"
    assert "condition" in detail["message"]
    assert count_rows(db_path, "objective_versions") == 0
    assert count_rows(db_path, "objectives") == 0


def test_unresolvable_material_is_refused_without_writing(
    api: TestClient, db_path: Path
) -> None:
    response = api.post(
        "/api/objectives",
        json=objective_body(
            sources=[
                {
                    "documentId": "doc_missing",
                    "contentRevisionId": "revision_missing",
                    "learningUnitId": "unit_missing",
                    "chunkIds": ["chunk_missing"],
                }
            ]
        ),
    )

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "INVALID_OBJECTIVE"
    # Sealing re-resolves the range under the write lock and rolls back.
    assert count_rows(db_path, "objective_versions") == 0


def test_unknown_version_answers_404_everywhere(api: TestClient) -> None:
    missing = "objective_version_missing"

    for response in (
        api.get(f"/api/objectives/{missing}"),
        api.get(f"/api/objectives/{missing}/evidence"),
        api.get(f"/api/objectives/{missing}/claim-profile"),
        api.post(f"/api/objectives/{missing}/instruments", json={}),
    ):
        assert response.status_code == 404, response.text
        assert response.json()["detail"]["code"] == "OBJECTIVE_VERSION_NOT_FOUND"


def test_instrument_names_no_material_and_leaks_no_answer(
    api: TestClient, db_path: Path
) -> None:
    created = create_objective(api)

    response = api.post(f"/api/objectives/{created['id']}/instruments", json={})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["objectiveVersionId"] == created["id"]
    assert body["generated"] == 1
    (question,) = body["questions"]
    assert set(question) == {
        "id",
        "objectiveVersionId",
        "learningUnitId",
        "type",
        "interactionMode",
        "stem",
        "options",
        "difficulty",
    }
    # #286's material-free Instrument names no Document, LearningUnit or chunk.
    assert question["learningUnitId"] is None
    assert question["interactionMode"] == "text"
    assert question["options"] == []
    assert FROZEN_TEXT not in question["stem"]
    assert count_rows(db_path, "questions") == 1
    assert count_rows(db_path, "documents") == 0
    assert count_rows(db_path, "learning_units") == 0


def test_non_executable_objective_fails_explicitly_and_saves_nothing(
    api: TestClient, db_path: Path
) -> None:
    # ``理解`` is not one of #286's retrieval actions, so the frozen contract
    # cannot compile an Instrument. Sealing still succeeds; silence must not.
    created = create_objective(api, actionText="理解")

    response = api.post(f"/api/objectives/{created['id']}/instruments", json={})

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "no_executable_instrument"
    assert detail["reason"] == "unsupported retrieval task scope"
    assert count_rows(db_path, "questions") == 0

    profile = api.get(f"/api/objectives/{created['id']}/claim-profile")
    assert profile.status_code == 200, profile.text
    body = profile.json()
    assert body["coverageStatus"] == "unknown"
    assert body["coverageReasonCodes"] == ["no_executable_instrument"]
    assert body["requiredDimensions"] is None
    assert body["supported"] is False and body["contested"] is False

    ledger = api.get(f"/api/objectives/{created['id']}/evidence")
    assert ledger.status_code == 200
    assert ledger.json() == {"objectiveVersionId": created["id"], "records": []}
