"""Read-only acceptance for the unified Learning Workspace projection."""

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
from app.services import (
    concept_candidate_projection as candidate_projection,
    concept_overlay_projection as overlay_projection,
    learning_workspace_projection as unified_projection,
)
from app.services.study_thread_common import StudyThreadError
from app.storage import database
from tests.support.database_bytes import checkpointed_bytes

WORKSPACE_TABLES = (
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
            for table in WORKSPACE_TABLES
        }


def _create_workspace(
    api: TestClient,
    key: str,
    *,
    statement: str = "梳理线性代数",
    title: str | None = "线性代数",
) -> dict:
    payload: dict = {
        "confirmed": True,
        "decision": "create",
        "idempotencyKey": key,
        "problemStatement": statement,
    }
    if title is not None:
        payload["title"] = title
    response = api.post("/api/study-threads/confirm", json=payload)
    assert response.status_code == 201, response.text
    return response.json()["bundle"]


def _seal_objective(api: TestClient, thread_id: str) -> str:
    response = api.post(
        f"/api/study-threads/{thread_id}/objectives",
        json={
            "idempotencyKey": "unified-objective",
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
) -> dict:
    response = api.post(
        "/api/activities",
        json={
            "activityKind": kind,
            "title": title,
            "status": "active",
            "resources": resources,
        },
    )
    assert response.status_code == 200, response.text
    activity = response.json()
    closed = api.post(
        f"/api/activities/{activity['id']}/complete",
        json={"status": "completed"},
    )
    assert closed.status_code == 200, closed.text
    return closed.json()


def _record_observation(
    api: TestClient,
    activity: dict,
    *,
    resource: dict,
    thread_id: str,
    objective_id: str,
    dedupe_key: str,
    body: str,
) -> None:
    response = api.post(
        f"/api/activities/{activity['id']}/observations",
        json={
            "resourceRef": resource,
            "sourceType": "app_observed",
            "method": "self_check",
            "dedupeKey": dedupe_key,
            "hintUsed": True,
            "body": body,
            "details": {
                "threadId": thread_id,
                "objectiveVersionId": objective_id,
                "prompt": "判断特征值的定义",
                "result": "wrong",
                "judged": True,
            },
        },
    )
    assert response.status_code == 200, response.text


def _seed_workspace(api: TestClient) -> tuple[str, str, str]:
    bundle = _create_workspace(api, "workspace-unified")
    thread_id = bundle["thread"]["id"]
    note_id = bundle["thread"]["noteId"]
    updated = api.put(
        f"/api/notes/{note_id}",
        json={
            "expectedRevision": 1,
            "idempotencyKey": "unified-note",
            "bodyMarkdown": "# 特征值\n# 特征向量\n",
        },
    )
    assert updated.status_code == 200, updated.text
    objective_id = _seal_objective(api, thread_id)
    note_link = {"kind": "note", "id": note_id}
    activity = _create_activity(
        api,
        kind="practice",
        title="练习特征值",
        resources=[note_link, {"kind": "practice", "id": "pack-eigenvalue"}],
    )
    _record_observation(
        api,
        activity,
        resource=note_link,
        thread_id=thread_id,
        objective_id=objective_id,
        dedupe_key="unified-observation",
        body="特征值 作答错误",
    )
    return thread_id, note_id, objective_id


def test_unified_projection_reads_every_section_without_writing(
    api: TestClient, db_path: Path
) -> None:
    thread_id, note_id, objective_id = _seed_workspace(api)
    before_counts = _counts(db_path)
    before_bytes = checkpointed_bytes(db_path)
    response = api.get(f"/api/study-threads/{thread_id}/workspace-projection")
    assert response.status_code == 200, response.text
    projection = response.json()
    assert _counts(db_path) == before_counts
    assert checkpointed_bytes(db_path) == before_bytes

    assert projection["projectionVersion"] == "learning_workspace_projection_v1"
    assert projection["readOnly"] is True
    assert projection["writesFormalFacts"] is False
    assert projection["stamp"].startswith("sha256:")
    assert projection["workspace"]["id"] == thread_id
    assert projection["workspace"]["revision"] == 1
    assert projection["workspace"]["identity"] == {
        "id": thread_id,
        "revision": 1,
    }
    assert projection["revision"] == 1
    assert projection["workspace"]["title"] == "线性代数"
    assert projection["workspace"]["problemStatement"] == "梳理线性代数"
    assert projection["workspace"]["objectiveVersionId"] == objective_id
    assert projection["workspace"]["mounts"]["activities"]["noteId"] == note_id
    assert projection["focusQuestion"] == {
        "text": "梳理线性代数",
        "source": "来自学习工作区 · 核心问题",
        "basis": "problemStatement",
        "alternatives": {
            "problemStatement": "梳理线性代数",
            "title": "线性代数",
        },
    }
    labels = [concept["label"] for concept in projection["concepts"]]
    assert {"特征值", "特征向量"} <= set(labels)
    assert projection["relations"]
    assert projection["sources"]
    assert projection["objective"]["objectiveVersionId"] == objective_id
    assert projection["objective"]["available"] is True
    assert projection["activities"]
    assert {item["activityId"] for item in projection["activities"]}
    assert projection["evidenceOverlays"]
    eigen = [
        item for item in projection["evidenceOverlays"] if item["label"] == "特征值"
    ]
    assert len(eigen) == 1
    assert eigen[0]["state"] == "difficulty"
    assert eigen[0]["recentEvidence"][0]["result"] == "wrong"
    assert eigen[0]["recentEvidence"][0]["capabilityConclusion"] is None
    assert projection["recordSummary"]["state"] == "no_records"
    assert projection["nextAction"]
    assert projection["checkpointSummary"]
    assert projection["limitations"][0] == unified_projection.BASE_LIMITATION
    assert projection["overlayLimitations"]

    repeated = api.get(f"/api/study-threads/{thread_id}/workspace-projection")
    assert repeated.status_code == 200, repeated.text
    assert repeated.json() == projection
    assert _counts(db_path) == before_counts
    assert checkpointed_bytes(db_path) == before_bytes


def test_unified_projection_shares_identity_revision_and_child_stamps(
    api: TestClient,
) -> None:
    thread_id, _note_id, _objective_id = _seed_workspace(api)
    unified = api.get(
        f"/api/study-threads/{thread_id}/workspace-projection"
    )
    candidates = api.get(f"/api/study-threads/{thread_id}/concept-candidates")
    overlays = api.get(f"/api/study-threads/{thread_id}/concept-map-overlays")
    bundle = api.get(f"/api/study-threads/{thread_id}")
    assert unified.status_code == 200, unified.text
    assert candidates.status_code == 200, candidates.text
    assert overlays.status_code == 200, overlays.text
    assert bundle.status_code == 200, bundle.text
    result = unified.json()
    candidate_payload = candidates.json()
    overlay_payload = overlays.json()
    bundle_payload = bundle.json()

    assert result["workspace"]["id"] == candidate_payload["workspace"]["id"]
    assert result["workspace"]["revision"] == candidate_payload["workspace"]["revision"]
    assert result["workspace"]["id"] == overlay_payload["workspace"]["id"]
    assert result["workspace"]["revision"] == overlay_payload["workspace"]["revision"]
    assert result["workspace"]["identity"] == bundle_payload["workspace"]["identity"]
    assert result["workspace"]["mounts"] == bundle_payload["workspace"]["mounts"]
    assert result["subProjections"]["conceptCandidates"] == {
        "projectionVersion": candidate_payload["projectionVersion"],
        "stamp": candidate_payload["stamp"],
    }
    assert result["subProjections"]["conceptOverlays"] == {
        "projectionVersion": overlay_payload["projectionVersion"],
        "stamp": overlay_payload["stamp"],
    }
    assert result["concepts"] == candidate_payload["concepts"]
    assert result["relations"] == candidate_payload["relations"]
    assert result["objective"] == overlay_payload["objective"]
    assert result["evidenceOverlays"] == overlay_payload["concepts"]
    assert result["overlayLimitations"] == overlay_payload["limitations"]


def test_unified_projection_handles_empty_workspace_and_missing_thread(
    api: TestClient,
) -> None:
    bundle = _create_workspace(
        api,
        "workspace-unified-empty",
        statement="只有问题没有标题",
        title=None,
    )
    thread_id = bundle["thread"]["id"]
    response = api.get(f"/api/study-threads/{thread_id}/workspace-projection")
    assert response.status_code == 200, response.text
    projection = response.json()
    assert projection["workspace"]["title"] is None
    assert projection["workspace"]["problemStatement"] == "只有问题没有标题"
    assert projection["focusQuestion"]["text"] == "只有问题没有标题"
    assert projection["focusQuestion"]["source"] == "来自学习工作区 · 核心问题"
    assert projection["concepts"]
    assert projection["recordSummary"]["state"] == "no_records"
    assert projection["workspace"]["sourceState"]["status"] == "none"

    missing = api.get("/api/study-threads/thread-missing/workspace-projection")
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"


def test_pure_builder_rolls_up_child_stamps_deterministically() -> None:
    workspace = {
        "identity": {"id": "t-1", "revision": 2},
        "title": None,
        "problemStatement": "",
        "mounts": {
            "learningUnits": [],
            "objectiveVersionId": None,
            "activities": {
                "noteId": None,
                "conversationId": None,
                "reviewSessionId": None,
                "activeChallengeId": None,
                "checkpointCount": 0,
            },
            "sources": [],
        },
    }
    candidates = candidate_projection.build_concept_candidate_projection(
        workspace={"id": "t-1", "revision": 2},
        notes=[{"noteId": "note-1", "revision": 1, "title": "# 概念甲"}],
    )
    overlays = overlay_projection.build_concept_overlay_projection(
        workspace={"id": "t-1", "revision": 2},
        concepts=candidates["concepts"],
    )
    first = unified_projection.build_learning_workspace_projection(
        workspace=workspace,
        source_state={"status": "none", "source": None, "detail": None},
        candidate_projection=candidates,
        overlay_projection=overlays,
        recovery_projection={"checkpointSummary": "断点", "nextAction": "下一步"},
        record_summary_projection={
            "version": "thread_record_summary_v1",
            "threadId": "t-1",
            "state": "no_records",
            "items": [],
            "progress": [],
            "needsHelp": [],
            "toVerify": [],
            "withdrawnCount": 0,
            "counts": {"progress": 0, "needsHelp": 0, "toVerify": 0},
            "limitations": ["只展示已有记录"],
        },
    )
    second = unified_projection.build_learning_workspace_projection(
        workspace=workspace,
        source_state={"status": "none", "source": None, "detail": None},
        candidate_projection=candidates,
        overlay_projection=overlays,
        recovery_projection={"checkpointSummary": "断点", "nextAction": "下一步"},
        record_summary_projection={
            "version": "thread_record_summary_v1",
            "threadId": "t-1",
            "state": "no_records",
            "items": [],
            "progress": [],
            "needsHelp": [],
            "toVerify": [],
            "withdrawnCount": 0,
            "counts": {"progress": 0, "needsHelp": 0, "toVerify": 0},
            "limitations": ["只展示已有记录"],
        },
    )
    assert first == second
    assert first["focusQuestion"]["text"] == "尚未设置聚焦问题"
    assert first["focusQuestion"]["source"] == "来源未指定"
    assert first["focusQuestion"]["basis"] == "none"
    assert first["checkpointSummary"] == "断点"
    assert first["nextAction"] == "下一步"
    assert first["subProjections"]["conceptCandidates"]["stamp"] == candidates["stamp"]
    assert first["subProjections"]["conceptOverlays"]["stamp"] == overlays["stamp"]
    assert first["sources"]
    changed_overlay = overlay_projection.build_concept_overlay_projection(
        workspace={"id": "t-1", "revision": 2},
        concepts=candidates["concepts"],
        objective_version_id="objective-1",
    )
    changed = unified_projection.build_learning_workspace_projection(
        workspace=workspace,
        source_state={"status": "none", "source": None, "detail": None},
        candidate_projection=candidates,
        overlay_projection=changed_overlay,
        recovery_projection={"checkpointSummary": "断点", "nextAction": "下一步"},
        record_summary_projection=None,
    )
    assert changed["stamp"] != first["stamp"]

    mismatched = overlay_projection.build_concept_overlay_projection(
        workspace={"id": "t-2", "revision": 2},
        concepts=candidates["concepts"],
    )
    with pytest.raises(StudyThreadError) as excinfo:
        unified_projection.build_learning_workspace_projection(
            workspace=workspace,
            source_state=None,
            candidate_projection=candidates,
            overlay_projection=mismatched,
        )
    assert excinfo.value.code == "WORKSPACE_PROJECTION_CONFLICT"


def test_a_checkpoint_between_reads_is_a_conflict_not_a_mixed_workspace(
    api: TestClient,
    db_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every section has its own read; the last one decides the revision.

    A checkpoint recorded after the overlay read leaves section stamps from
    revision 1 next to a record summary from revision 2. The projection must
    refuse that interleaving instead of stamping the whole thing as revision 1.
    """

    from app.services import learning_workspace_service as workspace_service

    thread_id, _note_id, _objective_id = _seed_workspace(api)
    real_overlays = workspace_service.read_workspace_concept_overlays
    counter = {"appended": 0}

    def _append_checkpoint() -> None:
        current = api.get(f"/api/study-threads/{thread_id}")
        assert current.status_code == 200, current.text
        revision = current.json()["workspace"]["identity"]["revision"]
        counter["appended"] += 1
        appended = api.post(
            f"/api/study-threads/{thread_id}/checkpoints",
            json={
                "idempotencyKey": f"interleaved-checkpoint-{counter['appended']}",
                "expectedThreadRevision": revision,
                "entryKind": "learning_record",
                "learnerQuote": "读到一半记一笔",
            },
        )
        assert appended.status_code == 200, appended.text

    def _overlays_then_checkpoint(
        thread_id: str, *, db_path: Path | str
    ) -> dict:
        payload = real_overlays(thread_id, db_path=db_path)
        _append_checkpoint()
        return payload

    monkeypatch.setattr(
        workspace_service,
        "read_workspace_concept_overlays",
        _overlays_then_checkpoint,
    )
    with pytest.raises(StudyThreadError) as raised:
        unified_projection.read_learning_workspace_projection(
            thread_id, db_path=db_path
        )
    assert raised.value.code == "WORKSPACE_PROJECTION_CONFLICT"
    assert raised.value.status == 409
    assert counter["appended"] == 1

    conflicting = api.get(f"/api/study-threads/{thread_id}/workspace-projection")
    assert conflicting.status_code == 409, conflicting.text
    assert counter["appended"] == 2

    monkeypatch.setattr(
        workspace_service,
        "read_workspace_concept_overlays",
        real_overlays,
    )
    consistent = api.get(f"/api/study-threads/{thread_id}/workspace-projection")
    assert consistent.status_code == 200, consistent.text
    revision = consistent.json()["workspace"]["identity"]["revision"]
    assert revision == 3
    assert consistent.json()["revision"] == revision
    assert consistent.json()["subProjections"]["workspace"]["revision"] == revision
    counts = consistent.json()["recordSummary"]["counts"]
    assert counts["toVerify"] == 2
