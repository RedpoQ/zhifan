"""#288 P2: the free-exploration journey over real HTTP.

Behaviour contract: one question-led session reaches Evidence without creating a
Document or a LearningUnit. A thread starts with ``sourceRef: null``, a
zero-material Objective is sealed (#285), its Instrument is generated and saved
(#286), one correct and one incorrect answer produce ``supporting`` and
``counter`` contributions, and the derived ledger and Claim Profile read them
back. ``documents``, ``learning_units`` and ``provider_calls`` gain no rows: no
adapter fakes material and no read path calls a model.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.objectives import router as objectives_router
from app.api.questions import router as questions_router
from app.api.study_threads import router as study_threads_router
from app.services.retrieval_contract import APP_CONDITION
from app.storage import database

FROZEN_TEXT = "三个必要条件：定义域、对应法则、值域。"
WRONG_TEXT = "与冻结判据无关的一句话。"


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
    app.include_router(study_threads_router, prefix="/api")
    app.include_router(objectives_router, prefix="/api")
    app.include_router(questions_router, prefix="/api")
    return TestClient(app)


def test_question_led_journey_reaches_evidence_without_material(
    api: TestClient, db_path: Path
) -> None:
    before = {
        table: count_rows(db_path, table)
        for table in (
            "documents",
            "learning_units",
            "provider_calls",
            "study_threads",
            "objective_versions",
            "questions",
            "answer_attempts",
        )
    }

    # 1. The session starts from a question, not from a document.
    thread = api.post(
        "/api/study-threads",
        json={
            "idempotencyKey": "journey-1",
            "problemStatement": "函数为什么需要定义域？",
            "sourceRef": None,
        },
    )
    assert thread.status_code == 201, thread.text
    thread_body = thread.json()
    assert thread_body["bundle"]["sourceState"]["status"] == "none"

    # 2. A zero-material Objective is sealed; no material is claimed.
    created = api.post(
        "/api/objectives",
        json={
            "actionText": "回忆并写出",
            "contentText": "函数定义的三个必要条件",
            "condition": APP_CONDITION,
            "criterion": {
                "type": "retrieval_text_set_v1",
                "responseMode": "text",
                "requiredElements": [{"id": "r1", "acceptedTexts": [FROZEN_TEXT]}],
                "completion": "all_required",
            },
            "sources": [],
        },
    )
    assert created.status_code == 201, created.text
    objective = created.json()
    assert objective["grounding"]["sourceMode"] == "no_material"

    # 3. One executable Instrument for that exact version.
    instrument = api.post(f"/api/objectives/{objective['id']}/instruments", json={})
    assert instrument.status_code == 200, instrument.text
    (question,) = instrument.json()["questions"]
    assert question["learningUnitId"] is None

    # 4. One correct and one incorrect answer to the same Instrument.
    correct = api.post(
        f"/api/questions/{question['id']}/answer",
        json={"answer": FROZEN_TEXT, "hintUsed": False},
    )
    assert correct.status_code == 200, correct.text
    wrong = api.post(
        f"/api/questions/{question['id']}/answer",
        json={"answer": WRONG_TEXT, "hintUsed": False},
    )
    assert wrong.status_code == 200, wrong.text
    assert wrong.json()["attemptId"] != correct.json()["attemptId"]

    # 5. The ledger keeps both Attempts; neither overwrites the other.
    ledger = api.get(f"/api/objectives/{objective['id']}/evidence")
    assert ledger.status_code == 200, ledger.text
    records = ledger.json()["records"]
    assert [record["mappingStatus"] for record in records] == [
        "exact_bound_v3",
        "exact_bound_v3",
    ]
    assert [record["conditionStatus"] for record in records] == ["matched", "matched"]
    assert [record["contribution"] for record in records] == ["supporting", "counter"]
    assert [record["attemptId"] for record in records] == [
        correct.json()["attemptId"],
        wrong.json()["attemptId"],
    ]

    # 6. The Claim Profile declares one observed dimension, not mastery.
    profile = api.get(f"/api/objectives/{objective['id']}/claim-profile")
    assert profile.status_code == 200, profile.text
    claim = profile.json()
    assert claim["objectiveVersionId"] == objective["id"]
    assert claim["supported"] is True and claim["contested"] is True
    assert claim["coverageStatus"] == "observed"
    assert claim["requiredDimensions"] == ["criterion_text_contract"]
    assert claim["unobservedDimensions"] == []
    assert claim["coverageReasonCodes"] == []
    assert claim["supportingAttemptIds"] == [correct.json()["attemptId"]]
    assert claim["counterAttemptIds"] == [wrong.json()["attemptId"]]

    after = {
        table: count_rows(db_path, table)
        for table in (
            "documents",
            "learning_units",
            "provider_calls",
            "study_threads",
            "objective_versions",
            "questions",
            "answer_attempts",
        )
    }
    # The whole journey is material-free and model-free.
    assert after["documents"] - before["documents"] == 0
    assert after["learning_units"] - before["learning_units"] == 0
    assert after["provider_calls"] - before["provider_calls"] == 0
    # ...and it still produced real facts.
    assert after["study_threads"] - before["study_threads"] == 1
    assert after["objective_versions"] - before["objective_versions"] == 1
    assert after["questions"] - before["questions"] == 1
    assert after["answer_attempts"] - before["answer_attempts"] == 2


def test_reads_are_idempotent_and_write_nothing(api: TestClient, db_path: Path) -> None:
    created = api.post(
        "/api/objectives",
        json={
            "actionText": "回忆并写出",
            "contentText": "函数定义的三个必要条件",
            "condition": APP_CONDITION,
            "criterion": {
                "type": "retrieval_text_set_v1",
                "responseMode": "text",
                "requiredElements": [{"id": "r1", "acceptedTexts": [FROZEN_TEXT]}],
                "completion": "all_required",
            },
            "sources": [],
        },
    )
    assert created.status_code == 201, created.text
    objective_id = created.json()["id"]

    def snapshot() -> dict[str, int]:
        return {
            table: count_rows(db_path, table)
            for table in ("objective_versions", "questions", "answer_attempts", "provider_calls")
        }

    before = snapshot()
    for _ in range(3):
        assert api.get(f"/api/objectives/{objective_id}").status_code == 200
        assert api.get(f"/api/objectives/{objective_id}/evidence").status_code == 200
        assert api.get(f"/api/objectives/{objective_id}/claim-profile").status_code == 200
    assert snapshot() == before
