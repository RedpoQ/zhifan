"""HTTP shape of the free-exploration Objective and evidence endpoints (#288 P2).

The router is mounted directly here; registration lives in ``app/api/router.py``.
These tests pin the wire contract and the frozen failure shapes. The full
journey with its table deltas lives in ``test_objectives_journey_api.py``.

``app/api/objectives.py`` may not import ``app.storage`` (gate G10), which is why
it resolves the database path through
``goal_objective_service.default_db_path()``.
"""
from __future__ import annotations

import json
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


def test_reading_one_version_opens_only_read_only_connections(
    api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = create_objective(api)
    opened: list[str] = []
    connect = sqlite3.connect

    def observed_connect(database_target, *args, **kwargs):
        opened.append(str(database_target))
        assert kwargs.get("uri") is True, "a GET must not open a writable connection"
        assert str(database_target).endswith("?mode=ro")
        return connect(database_target, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(sqlite3, "connect", observed_connect)
        fetched = api.get(f"/api/objectives/{created['id']}")

    assert fetched.status_code == 200, fetched.text
    assert opened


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


# --- the delivery condition has one owner (#304) ------------------------------
#
# ``retrieval_contract.APP_CONDITION`` is the only definition of the condition the
# app itself delivers. The desktop client used to carry a copy of it; the copy is
# gone, so creation must mean the canonical contract when the field is absent.
#
# The predicate has exactly one implementation, and the two readers use it for
# different questions on purpose: aggregation keeps a *subset* scope (Slice 2A,
# ``test_supported_condition_subset_retains_slice_2a_scope``), while instrument
# generation only executes the condition the app actually delivers. That
# asymmetry predates this change and is pinned below so nobody "fixes" it into
# agreement without a product decision.


from app.services.evidence_aggregation_service import _bounded_scope  # noqa: E402
from app.services.retrieval_contract import condition_mismatches, is_app_condition  # noqa: E402


def stored_condition(db_path: Path, objective_version_id: str) -> str:
    with closing(sqlite3.connect(db_path)) as conn:
        row = conn.execute(
            "SELECT condition_json FROM objective_versions WHERE id = ?;",
            (objective_version_id,),
        ).fetchone()
    assert row is not None
    return row[0]


def test_predicate_names_every_unsupported_key() -> None:
    assert condition_mismatches(APP_CONDITION) == []
    assert is_app_condition(APP_CONDITION) is True
    assert condition_mismatches({"foo": "bar"}) == sorted(["foo", *APP_CONDITION])
    assert condition_mismatches(
        {"appDeliverySourceExposure": "none_before_submission"}
    ) == ["appDeliveryAssistance"]
    assert condition_mismatches(None) == sorted(APP_CONDITION)


def test_omitted_condition_seals_the_delivery_contract(
    api: TestClient, db_path: Path
) -> None:
    """The client does not have to carry a copy of the contract to be correct."""
    body = objective_body()
    del body["condition"]

    response = api.post("/api/objectives", json=body)

    assert response.status_code == 201, response.text
    assert json.loads(stored_condition(db_path, response.json()["id"])) == APP_CONDITION


def test_a_supplied_condition_is_still_stored_as_given(
    api: TestClient, db_path: Path
) -> None:
    """Removing the client mirror must not narrow what the domain accepts."""
    subset = {"appDeliverySourceExposure": "none_before_submission"}

    response = api.post("/api/objectives", json=objective_body(condition=subset))

    assert response.status_code == 201, response.text
    assert json.loads(stored_condition(db_path, response.json()["id"])) == subset


def test_subset_scope_is_kept_but_generation_needs_the_delivered_condition() -> None:
    """Pins the intended asymmetry: aggregation keeps a subset, generation refuses it."""
    subset = {"appDeliverySourceExposure": "none_before_submission"}
    objective = {
        "id": "objective_version_probe",
        "construct_family": "retrieval_access",
        "action_text": "回忆并写出",
        "content_text": "函数定义的三个必要条件",
        "condition_json": json.dumps(subset),
        "criterion_json": json.dumps(criterion()),
        "grounding_snapshot_json": json.dumps({"sourceMode": "no_material", "sources": []}),
    }

    scope, reasons = _bounded_scope(objective)

    # Aggregation reads a subset as the weaker delivery contract it is, not a defect.
    assert reasons == []
    assert scope is not None
    assert scope["condition"] == subset
    # Generation is the stricter reader: it can only execute the app's own delivery.
    assert is_app_condition(subset) is False
