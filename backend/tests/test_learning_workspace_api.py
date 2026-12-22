"""Learning Workspace identity, explicit confirmation and deterministic candidates."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.study_threads import router
from app.storage import database

TIMESTAMP = "2026-01-01T00:00:00+00:00"

OBJECTIVE_BODY = {
    "idempotencyKey": "seal-1",
    "actionText": "回忆并写出",
    "contentText": "函数定义的三个必要条件",
    "criterion": {
        "type": "retrieval_text_set_v1",
        "responseMode": "text",
        "completion": "all_required",
        "requiredElements": [{"id": "r1", "acceptedTexts": ["定义域、对应法则、值域"]}],
    },
}


@pytest.fixture()
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    return path


@pytest.fixture()
def api(db_path: Path) -> TestClient:
    application = FastAPI()
    application.include_router(router, prefix="/api")
    return TestClient(application)


def _counts(db_path: Path, tables: tuple[str, ...]) -> dict[str, int]:
    with closing(sqlite3.connect(db_path)) as conn:
        return {
            table: int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            for table in tables
        }


def _workspace_counts(db_path: Path) -> dict[str, int]:
    return _counts(
        db_path,
        (
            "study_threads",
            "notes",
            "conversations",
            "study_thread_receipts",
            "study_thread_checkpoints",
        ),
    )


def _candidates(api: TestClient, **overrides) -> dict:
    payload = {
        "problemStatement": "准备线性代数期中",
    }
    payload.update(overrides)
    response = api.post("/api/study-threads/candidates", json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def _confirm(api: TestClient, **payload):
    return api.post("/api/study-threads/confirm", json=payload)


def _create_confirmed(
    api: TestClient,
    key: str,
    *,
    statement: str = "准备线性代数期中",
    **overrides,
) -> dict:
    payload = {
        "confirmed": True,
        "decision": "create",
        "idempotencyKey": key,
        "problemStatement": statement,
    }
    payload.update(overrides)
    response = _confirm(api, **payload)
    assert response.status_code == 201, response.text
    return response.json()


def _seed_material(db_path: Path) -> dict:
    with database.get_connection(db_path) as conn:
        conn.execute(
            "INSERT INTO documents (id, title, file_name, file_path, page_count,"
            " status, created_at, updated_at, current_content_revision_id)"
            " VALUES ('doc-1', '实验报告', 'report.md', 'report.md', 1, 'ready', ?, ?, ?)",
            (TIMESTAMP, TIMESTAMP, "rev-1"),
        )
        conn.execute(
            "INSERT INTO learning_units (id, document_id, title, summary,"
            " key_points_json, difficulties_json, source_refs_json,"
            " content_revision_id, status, created_at, updated_at)"
            " VALUES ('unit-1', 'doc-1', '图 3', '摘要', '[]', '[]', '[]',"
            " ?, 'active', ?, ?)",
            ("rev-1", TIMESTAMP, TIMESTAMP),
        )
        conn.commit()
    return {"documentId": "doc-1", "learningUnitId": "unit-1"}


def test_workspace_can_be_created_without_material_and_reentered_stably(
    api: TestClient, db_path: Path
) -> None:
    created = _create_confirmed(api, "workspace-1")
    bundle = created["bundle"]
    thread_id = bundle["thread"]["id"]
    workspace = bundle["workspace"]

    assert created["decision"] == "create"
    assert created["status"] == "applied"
    assert workspace["identity"] == {"id": thread_id, "revision": 1}
    assert workspace["title"] is None
    assert workspace["problemStatement"] == "准备线性代数期中"
    assert workspace["mounts"] == {
        "learningUnits": [],
        "objectiveVersionId": None,
        "activities": {
            "noteId": bundle["thread"]["noteId"],
            "conversationId": bundle["thread"]["conversationId"],
            "reviewSessionId": None,
            "activeChallengeId": None,
            "checkpointCount": 0,
        },
        "sources": [],
    }

    reopened = api.get(f"/api/study-threads/{thread_id}")
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["workspace"] == workspace
    assert _workspace_counts(db_path) == {
        "study_threads": 1,
        "notes": 1,
        "conversations": 1,
        "study_thread_receipts": 1,
        "study_thread_checkpoints": 0,
    }

    replay = _confirm(
        api,
        confirmed=True,
        decision="create",
        idempotencyKey="workspace-1",
        problemStatement="准备线性代数期中",
    )
    assert replay.status_code == 200, replay.text
    assert replay.json()["status"] == "already_applied"
    assert replay.json()["bundle"]["thread"]["id"] == thread_id
    assert _counts(db_path, ("study_threads",))["study_threads"] == 1


def test_confirmation_is_required_for_create_and_enter_and_writes_nothing(
    api: TestClient, db_path: Path
) -> None:
    before = _workspace_counts(db_path)

    refused_create = _confirm(
        api,
        confirmed=False,
        decision="create",
        idempotencyKey="workspace-1",
        problemStatement="准备线性代数期中",
    )
    assert refused_create.status_code == 422
    assert refused_create.json()["detail"]["code"] == "CONFIRMATION_REQUIRED"

    existing = _create_confirmed(api, "workspace-existing")
    thread_id = existing["bundle"]["thread"]["id"]
    after_create = _workspace_counts(db_path)

    refused_enter = _confirm(
        api,
        confirmed=False,
        decision="enter",
        threadId=thread_id,
    )
    assert refused_enter.status_code == 422
    assert refused_enter.json()["detail"]["code"] == "CONFIRMATION_REQUIRED"

    _confirm(
        api,
        confirmed=True,
        decision="enter",
        threadId=thread_id,
    )
    assert _workspace_counts(db_path) == after_create
    assert before["study_threads"] == 0


def test_candidate_reads_are_deterministic_read_only_and_never_auto_merge(
    api: TestClient, db_path: Path
) -> None:
    first = _create_confirmed(
        api,
        "workspace-1",
        title="  线性代数！ ",
        statement="整理特征值",
    )["bundle"]
    before = _workspace_counts(db_path)

    matched = _candidates(
        api,
        title="线性代数",
        problemStatement="换一个说法",
    )
    assert matched["normalizedTitle"] == "线性代数"
    assert matched["requiresConfirmation"] is True
    assert matched["autoMerge"] is False
    assert matched["autoReuse"] is False
    assert matched["intent"] == {
        "title": "线性代数",
        "problemStatement": "换一个说法",
        "sourceRef": None,
    }
    assert [item["threadId"] for item in matched["candidates"]] == [
        first["thread"]["id"]
    ]
    assert matched["candidates"][0]["matchBasis"] == [
        {"kind": "normalized_title", "value": "线性代数"}
    ]
    assert _workspace_counts(db_path) == before

    no_fuzzy = _candidates(api, title="线性代数的应用", problemStatement="换一个说法")
    assert no_fuzzy["candidates"] == []
    assert no_fuzzy["requiresConfirmation"] is False
    assert _workspace_counts(db_path) == before

    second = _create_confirmed(
        api,
        "workspace-2",
        title="线性代数",
        statement="新建另一个空间",
    )["bundle"]
    assert second["thread"]["id"] != first["thread"]["id"]
    assert _counts(db_path, ("study_threads",))["study_threads"] == 2

    both = _candidates(api, title="线性代数", problemStatement="整理特征值")
    assert {item["threadId"] for item in both["candidates"]} == {
        first["thread"]["id"],
        second["thread"]["id"],
    }
    assert _counts(db_path, ("study_threads",))["study_threads"] == 2


def test_source_anchor_candidate_matches_material_workspace_and_mounts_it(
    api: TestClient, db_path: Path
) -> None:
    source = _seed_material(db_path)
    created = _create_confirmed(
        api,
        "workspace-material",
        title="图 3 汇报",
        statement="摘要",
        sourceRef=source,
    )["bundle"]
    thread_id = created["thread"]["id"]
    assert created["workspace"]["mounts"]["learningUnits"] == [
        {
            "documentId": "doc-1",
            "learningUnitId": "unit-1",
            "contentRevisionId": "rev-1",
        }
    ]
    assert created["workspace"]["mounts"]["sources"] == [
        {
            "documentId": "doc-1",
            "learningUnitId": "unit-1",
            "contentRevisionId": "rev-1",
        }
    ]

    before = _workspace_counts(db_path)
    matched = _candidates(
        api,
        title="完全不同的标题",
        problemStatement="另一个课题",
        sourceRef=source,
    )
    assert [item["threadId"] for item in matched["candidates"]] == [thread_id]
    assert matched["candidates"][0]["matchBasis"] == [
        {
            "kind": "source_anchor",
            "anchor": {
                "kind": "document_unit",
                "documentId": "doc-1",
                "learningUnitId": "unit-1",
            },
        }
    ]
    assert _workspace_counts(db_path) == before


def test_confirm_enter_reuses_existing_identity_and_refuses_ambiguous_writes(
    api: TestClient, db_path: Path
) -> None:
    created = _create_confirmed(api, "workspace-1", title="线性代数")["bundle"]
    thread_id = created["thread"]["id"]
    before = _workspace_counts(db_path)

    entered = _confirm(
        api,
        confirmed=True,
        decision="enter",
        threadId=thread_id,
    )
    assert entered.status_code == 200, entered.text
    assert entered.json()["decision"] == "enter"
    assert entered.json()["status"] == "reused"
    assert entered.json()["bundle"]["thread"]["id"] == thread_id
    assert entered.json()["bundle"]["workspace"]["identity"] == {
        "id": thread_id,
        "revision": 1,
    }
    assert _workspace_counts(db_path) == before

    extra = _confirm(
        api,
        confirmed=True,
        decision="enter",
        threadId=thread_id,
        title="另一个标题",
    )
    assert extra.status_code == 422
    assert extra.json()["detail"]["code"] == "INVALID_STUDY_THREAD_INPUT"

    missing = _confirm(
        api,
        confirmed=True,
        decision="enter",
        threadId="thread-missing",
    )
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"

    conflicting = _confirm(
        api,
        confirmed=True,
        decision="create",
        idempotencyKey="workspace-conflict",
        problemStatement="课题",
        threadId=thread_id,
    )
    assert conflicting.status_code == 422
    assert conflicting.json()["detail"]["code"] == "INVALID_STUDY_THREAD_INPUT"
    assert _workspace_counts(db_path) == before


def test_legacy_document_source_without_unit_reads_without_breaking_bundle(
    api: TestClient, db_path: Path
) -> None:
    with database.get_connection(db_path) as conn:
        conn.execute(
            "INSERT INTO study_threads (id, title, problem_statement, revision,"
            " source_json, created_at, updated_at)"
            " VALUES ('thread-legacy', NULL, '旧课题', 1, '{\"documentId\":\"doc-1\"}', ?, ?)",
            (TIMESTAMP, TIMESTAMP),
        )
        conn.commit()

    response = api.get("/api/study-threads/thread-legacy")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["thread"]["sourceRef"] == {"documentId": "doc-1"}
    assert body["workspace"]["mounts"]["learningUnits"] == []


def test_objective_and_activity_mounts_are_visible_on_the_same_workspace(
    api: TestClient, db_path: Path
) -> None:
    created = _create_confirmed(api, "workspace-1")["bundle"]
    thread_id = created["thread"]["id"]

    sealed = api.post(
        f"/api/study-threads/{thread_id}/objectives", json=OBJECTIVE_BODY
    )
    assert sealed.status_code in (200, 201), sealed.text
    version_id = sealed.json()["objectiveVersion"]["id"]

    checkpoint = api.post(
        f"/api/study-threads/{thread_id}/checkpoints",
        json={
            "idempotencyKey": "checkpoint-1",
            "expectedThreadRevision": 1,
            "entryKind": "learning_record",
            "learnerQuote": "先复习特征值定义",
            "checkpointSummary": "已复习定义",
        },
    )
    assert checkpoint.status_code == 200, checkpoint.text

    reopened = api.get(f"/api/study-threads/{thread_id}")
    assert reopened.status_code == 200, reopened.text
    workspace = reopened.json()["workspace"]
    assert workspace["identity"] == {"id": thread_id, "revision": 2}
    assert workspace["mounts"]["objectiveVersionId"] == version_id
    assert workspace["mounts"]["activities"]["checkpointCount"] == 1
    assert workspace["mounts"]["learningUnits"] == []
    assert workspace["mounts"]["sources"] == []
