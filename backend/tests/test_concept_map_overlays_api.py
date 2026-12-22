"""Read-only API acceptance for the Concept Map overlay projection."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.activities import router as activities_router
from app.api.notes import router as notes_router
from app.api.study_threads import router as study_threads_router
from app.storage import database
from tests.support.database_bytes import checkpointed_bytes

TIMESTAMP = "2026-01-01T00:00:00+00:00"

OVERLAY_TABLES = (
    "study_threads",
    "notes",
    "note_revisions",
    "study_thread_checkpoints",
    "study_thread_receipts",
    "learning_activities",
    "activity_resources",
    "activity_goals",
    "learning_observations",
    "external_learning_records",
    "objective_versions",
)


@pytest.fixture()
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    return path


@pytest.fixture()
def api(db_path: Path) -> TestClient:
    assert db_path.exists()
    application = FastAPI()
    application.include_router(study_threads_router, prefix="/api")
    application.include_router(notes_router, prefix="/api")
    application.include_router(activities_router, prefix="/api")
    return TestClient(application)


def _counts(db_path: Path) -> dict[str, int]:
    with closing(sqlite3.connect(db_path)) as conn:
        return {
            table: int(
                conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            )
            for table in OVERLAY_TABLES
        }


def _create_workspace(api: TestClient) -> dict:
    response = api.post(
        "/api/study-threads/confirm",
        json={
            "confirmed": True,
            "decision": "create",
            "idempotencyKey": "workspace-overlays",
            "problemStatement": "梳理线性代数",
            "title": "线性代数",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["bundle"]


def _seal_objective(api: TestClient, thread_id: str) -> str:
    response = api.post(
        f"/api/study-threads/{thread_id}/objectives",
        json={
            "idempotencyKey": "overlay-objective",
            "actionText": "回忆特征值定义",
            "contentText": "掌握特征值",
            "criterion": {
                "type": "retrieval_text_set_v1",
                "responseMode": "text",
                "completion": "all_required",
                "requiredElements": [
                    {"id": "r1", "acceptedTexts": ["特征值定义"]}
                ],
            },
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["objectiveVersion"]["id"]


def _create_activity(
    api: TestClient,
    *,
    kind: str,
    title: str,
    resources: list[dict],
    status: str = "active",
    complete: bool = False,
) -> dict:
    response = api.post(
        "/api/activities",
        json={
            "activityKind": kind,
            "title": title,
            "status": status,
            "resources": resources,
        },
    )
    assert response.status_code == 200, response.text
    activity = response.json()
    if complete:
        closed = api.post(
            f"/api/activities/{activity['id']}/complete",
            json={"status": "completed"},
        )
        assert closed.status_code == 200, closed.text
        activity = closed.json()
    return activity


def _record_observation(
    api: TestClient,
    activity: dict,
    *,
    resource: dict,
    dedupe_key: str,
    details: dict,
    hint_used: bool,
    body: str,
) -> None:
    response = api.post(
        f"/api/activities/{activity['id']}/observations",
        json={
            "resourceRef": resource,
            "sourceType": "app_observed",
            "method": "self_check",
            "dedupeKey": dedupe_key,
            "hintUsed": hint_used,
            "body": body,
            "details": details,
        },
    )
    assert response.status_code == 200, response.text


def _concept(result: dict, label: str) -> dict:
    matches = [item for item in result["concepts"] if item["label"] == label]
    assert len(matches) == 1, [item["label"] for item in result["concepts"]]
    return matches[0]


def _seed_overlay_scenario(api: TestClient) -> tuple[str, str, str]:
    bundle = _create_workspace(api)
    thread_id = bundle["thread"]["id"]
    note_id = bundle["thread"]["noteId"]
    updated = api.put(
        f"/api/notes/{note_id}",
        json={
            "expectedRevision": 1,
            "idempotencyKey": "overlay-note",
            "bodyMarkdown": "# 特征值\n# 特征向量\n# 相似对角化\n# 待学概念\n",
        },
    )
    assert updated.status_code == 200, updated.text
    objective_id = _seal_objective(api, thread_id)

    note_link = {"kind": "note", "id": note_id}
    for kind, title, resources, complete in (
        (
            "teaching",
            "讲解特征向量",
            [note_link, {"kind": "document", "id": "doc-guide"}],
            True,
        ),
        (
            "reading",
            "图解特征向量",
            [note_link, {"kind": "openui", "id": "openui-guide"}],
            True,
        ),
        (
            "practice",
            "题目特征向量",
            [note_link, {"kind": "practice", "id": "pack-eigenvector"}],
            True,
        ),
        (
            "review",
            "复习特征向量",
            [note_link, {"kind": "review", "id": "review-eigenvector"}],
            True,
        ),
    ):
        activity = _create_activity(
            api,
            kind=kind,
            title=title,
            resources=resources,
            complete=complete,
        )
        if kind == "practice":
            _record_observation(
                api,
                activity,
                resource=resources[0],
                dedupe_key="obs-eigenvector",
                details={
                    "threadId": thread_id,
                    "objectiveVersionId": objective_id,
                    "prompt": "写出特征向量的定义",
                    "result": "correct",
                    "judged": True,
                },
                hint_used=False,
                body="特征向量 作答正确",
            )

    eigenvalue_activity = _create_activity(
        api,
        kind="practice",
        title="练习特征值",
        resources=[{"kind": "practice", "id": "pack-eigenvalue"}],
        complete=True,
    )
    _record_observation(
        api,
        eigenvalue_activity,
        resource={"kind": "practice", "id": "pack-eigenvalue"},
        dedupe_key="obs-eigenvalue",
        details={
            "threadId": thread_id,
            "objectiveVersionId": objective_id,
            "prompt": "判断特征值的定义",
            "result": "wrong",
            "judged": True,
        },
        hint_used=True,
        body="特征值 作答错误",
    )

    diagonal_activity = _create_activity(
        api,
        kind="reading",
        title="正在学习相似对角化",
        resources=[{"kind": "lesson", "id": "lesson-diagonal"}],
        complete=False,
    )
    _record_observation(
        api,
        diagonal_activity,
        resource={"kind": "lesson", "id": "lesson-diagonal"},
        dedupe_key="obs-diagonal",
        details={
            "threadId": thread_id,
            "objectiveVersionId": objective_id,
            "prompt": "相似对角化 学习记录",
            "result": "correct",
            "judged": False,
        },
        hint_used=False,
        body="正在理解相似对角化",
    )
    return thread_id, note_id, objective_id


def test_concept_map_overlays_cover_states_objective_activity_and_evidence(
    api: TestClient, db_path: Path
) -> None:
    thread_id, note_id, objective_id = _seed_overlay_scenario(api)
    candidates = api.get(f"/api/study-threads/{thread_id}/concept-candidates")
    assert candidates.status_code == 200, candidates.text
    labels = {item["label"] for item in candidates.json()["concepts"]}
    assert {"特征值", "特征向量", "相似对角化", "待学概念"} <= labels

    before_counts = _counts(db_path)
    before_bytes = checkpointed_bytes(db_path)
    response = api.get(f"/api/study-threads/{thread_id}/concept-map-overlays")
    assert response.status_code == 200, response.text
    result = response.json()
    assert _counts(db_path) == before_counts
    assert checkpointed_bytes(db_path) == before_bytes

    assert result["projectionVersion"] == "concept_overlay_projection_v1"
    assert result["readOnly"] is True
    assert result["writesFormalFacts"] is False
    assert result["stamp"].startswith("sha256:")
    assert result["workspace"]["id"] == thread_id
    assert result["limitations"]
    assert result["objective"] == {
        "objectiveVersionId": objective_id,
        "available": True,
        "actionText": "回忆特征值定义",
        "contentText": "掌握特征值",
        "criterionAcceptedTexts": ["特征值定义"],
        "basis": "thread.objectiveVersionId",
    }

    expected_states = {
        "特征值": ("difficulty", "存在困难"),
        "特征向量": ("touched", "已接触"),
        "相似对角化": ("learning", "正在学习"),
        "待学概念": ("untouched", "待学习"),
    }
    for label, (state, state_label) in expected_states.items():
        concept = _concept(result, label)
        assert concept["state"] == state
        assert concept["stateLabel"] == state_label
        assert concept["stateBasis"]["basis"]
        assert concept["stateBasis"]["limitations"]
        assert concept["nextActivity"]["objectiveVersionId"] == objective_id
        assert concept["nextActivity"]["objectiveAligned"] is True
        assert concept["objective"]["objectiveVersionId"] == objective_id
        assert concept["objective"]["associated"] is True

    eigenvalue = _concept(result, "特征值")
    assert eigenvalue["objective"]["match"] == "definition"
    assert "contentText" in eigenvalue["objective"]["matchedFields"]
    evidence = eigenvalue["recentEvidence"]
    assert len(evidence) == 1
    assert evidence[0]["observationId"]
    assert evidence[0]["result"] == "wrong"
    assert evidence[0]["hintUsed"] is True
    assert evidence[0]["capabilityConclusion"] is None
    for key in evidence[0]:
        assert "master" not in key.casefold()
        assert "score" not in key.casefold()

    eigenvector = _concept(result, "特征向量")
    activities = eigenvector["activities"]
    assert {item["activityKind"] for item in activities} == {
        "teaching",
        "reading",
        "practice",
        "review",
    }
    assert {item["activityType"] for item in activities} == {
        "explanation",
        "diagram",
        "question",
        "review",
    }
    assert {item["activityTypeLabel"] for item in activities} == {
        "讲解",
        "图解",
        "题目",
        "复习",
    }
    assert all(item["matchBasis"] for item in activities)
    eigenvector_facts = eigenvector["recentEvidence"]
    assert len(eigenvector_facts) == 1
    assert eigenvector_facts[0]["result"] == "correct"
    assert eigenvector_facts[0]["hintUsed"] is False
    assert eigenvector_facts[0]["capabilityConclusion"] is None
    assert eigenvector["nextActivity"]["resource"] == {
        "kind": "note",
        "id": note_id,
        "revision": "2",
    }

    assert _concept(result, "相似对角化")["activities"][0]["status"] == "active"
    assert _concept(result, "待学概念")["activities"] == []
    assert _concept(result, "待学概念")["recentEvidence"] == []
    assert _concept(result, "待学概念")["objective"]["match"] == "workspace_pointer"

    repeated = api.get(f"/api/study-threads/{thread_id}/concept-map-overlays")
    assert repeated.status_code == 200, repeated.text
    assert repeated.json() == result
    assert _counts(db_path) == before_counts
    assert checkpointed_bytes(db_path) == before_bytes


def test_concept_map_overlays_handle_missing_objective_and_missing_thread(
    api: TestClient,
) -> None:
    bundle = _create_workspace(api)
    thread_id = bundle["thread"]["id"]
    response = api.get(f"/api/study-threads/{thread_id}/concept-map-overlays")
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["objective"] == {
        "objectiveVersionId": None,
        "available": False,
        "actionText": None,
        "contentText": None,
        "criterionAcceptedTexts": [],
        "basis": "workspace_has_no_objective_version",
    }
    for concept in result["concepts"]:
        assert concept["objective"]["associated"] is False
        assert concept["objective"]["match"] == "none"
        assert concept["nextActivity"]["objectiveVersionId"] is None
        assert concept["nextActivity"]["objectiveAligned"] is False
        assert concept["state"] == "untouched"

    missing = api.get("/api/study-threads/thread-missing/concept-map-overlays")
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"
