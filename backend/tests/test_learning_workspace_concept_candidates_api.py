"""Read-only API and workspace boundary for Concept / Relation candidates."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.notes import router as notes_router
from app.api.study_threads import router
from app.storage import database
from tests.support.database_bytes import checkpointed_bytes

TIMESTAMP = "2026-01-01T00:00:00+00:00"

SOURCE_TABLES = (
    "documents",
    "learning_units",
    "notes",
    "note_revisions",
    "study_threads",
    "study_thread_checkpoints",
    "study_thread_receipts",
    "artifacts",
)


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
    application.include_router(notes_router, prefix="/api")
    return TestClient(application)


def _counts(db_path: Path) -> dict[str, int]:
    with closing(sqlite3.connect(db_path)) as conn:
        return {
            table: int(
                conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            )
            for table in SOURCE_TABLES
        }


def _seed_material(db_path: Path) -> dict:
    with database.get_connection(db_path) as conn:
        conn.execute(
            "INSERT INTO documents (id, title, file_name, file_path, page_count,"
            " status, created_at, updated_at, current_content_revision_id)"
            " VALUES ('doc-1', '实验报告', 'report.md', 'report.md', 1,"
            " 'ready', ?, ?, 'rev-1')",
            (TIMESTAMP, TIMESTAMP),
        )
        conn.execute(
            "INSERT INTO learning_units (id, document_id, title, summary,"
            " key_points_json, difficulties_json, source_refs_json,"
            " content_revision_id, status, created_at, updated_at)"
            " VALUES ('unit-1', 'doc-1', '图 3', '摘要',"
            " '[\"摘要\", \"重点\"]', '[\"易错点\"]',"
            " '[{\"page\": 1, \"excerpt\": \"图 3 摘要\", \"chunkId\": \"chunk-1\"}]',"
            " 'rev-1', 'active', ?, ?)",
            (TIMESTAMP, TIMESTAMP),
        )
        conn.commit()
    return {"documentId": "doc-1", "learningUnitId": "unit-1"}


def _create_workspace(
    api: TestClient,
    key: str,
    *,
    statement: str = "整理实验报告",
    title: str | None = "图 3",
    source_ref: dict | None = None,
) -> dict:
    payload: dict = {
        "confirmed": True,
        "decision": "create",
        "idempotencyKey": key,
        "problemStatement": statement,
    }
    if title is not None:
        payload["title"] = title
    if source_ref is not None:
        payload["sourceRef"] = source_ref
    response = api.post("/api/study-threads/confirm", json=payload)
    assert response.status_code == 201, response.text
    return response.json()["bundle"]


def _concept(projection: dict, label: str) -> dict:
    matches = [item for item in projection["concepts"] if item["label"] == label]
    assert len(matches) == 1, [item["label"] for item in projection["concepts"]]
    return matches[0]


def test_concept_candidate_projection_reads_workspace_provenance_without_writes(
    api: TestClient, db_path: Path
) -> None:
    source = _seed_material(db_path)
    bundle = _create_workspace(api, "workspace-1", source_ref=source)
    thread_id = bundle["thread"]["id"]
    note_id = bundle["thread"]["noteId"]

    updated_note = api.put(
        f"/api/notes/{note_id}",
        json={
            "expectedRevision": 1,
            "idempotencyKey": "note-1",
            "bodyMarkdown": "# 摘要\n- 图 3 的说明\n## 易错点\n",
        },
    )
    assert updated_note.status_code == 200, updated_note.text
    checkpoint = api.post(
        f"/api/study-threads/{thread_id}/checkpoints",
        json={
            "idempotencyKey": "checkpoint-1",
            "expectedThreadRevision": 1,
            "entryKind": "learning_record",
            "learnerQuote": "摘要",
            "checkpointSummary": "复盘摘要",
        },
    )
    assert checkpoint.status_code == 200, checkpoint.text
    reopened = api.get(f"/api/study-threads/{thread_id}")
    assert reopened.status_code == 200, reopened.text
    thread_revision = reopened.json()["thread"]["revision"]

    before_counts = _counts(db_path)
    before_bytes = checkpointed_bytes(db_path)
    response = api.get(f"/api/study-threads/{thread_id}/concept-candidates")
    assert response.status_code == 200, response.text
    projection = response.json()
    assert _counts(db_path) == before_counts
    assert checkpointed_bytes(db_path) == before_bytes

    assert projection["projectionVersion"] == "concept_candidate_projection_v1"
    assert projection["workspace"] == {
        "id": thread_id,
        "revision": thread_revision,
    }
    assert projection["stamp"].startswith("sha256:")
    assert projection["readOnly"] is True
    assert projection["writesFormalFacts"] is False

    shared = _concept(projection, "图 3")
    assert shared["status"] == "unconfirmed"
    assert shared["confirmed"] is False
    assert shared["uncertainty"]["state"] == "unconfirmed"
    assert {item["sourceType"] for item in shared["sources"]} == {
        "study_thread",
        "learning_unit",
        "note",
    }
    for item in shared["sources"]:
        assert set(item) == {"sourceType", "revision", "locator"}
    assert next(
        item for item in shared["sources"] if item["sourceType"] == "learning_unit"
    ) == {
        "sourceType": "learning_unit",
        "revision": "rev-1",
        "locator": {
            "documentId": "doc-1",
            "learningUnitId": "unit-1",
            "chunkIds": ["chunk-1"],
        },
    }
    assert next(
        item for item in shared["sources"] if item["sourceType"] == "note"
    ) == {
        "sourceType": "note",
        "revision": 2,
        "locator": {"noteId": note_id, "field": "title"},
    }

    summary = _concept(projection, "摘要")
    assert {item["sourceType"] for item in summary["sources"]} == {
        "learning_unit",
        "note",
        "checkpoint",
    }
    assert next(
        item for item in summary["sources"] if item["sourceType"] == "checkpoint"
    )["revision"] == 1

    relations = [
        item
        for item in projection["relations"]
        if {item["fromConceptId"], item["toConceptId"]}
        == {shared["id"], summary["id"]}
    ]
    assert len(relations) == 1
    relation = relations[0]
    assert relation["relationType"] == "co_occurs_in_source"
    assert relation["expression"]
    assert relation["status"] == "unconfirmed"
    assert relation["confirmed"] is False
    assert relation["uncertainty"]["state"] == "unconfirmed"
    assert {item["sourceType"] for item in relation["sources"]} == {
        "learning_unit",
        "note",
    }

    repeated = api.get(f"/api/study-threads/{thread_id}/concept-candidates")
    assert repeated.status_code == 200, repeated.text
    assert repeated.json() == projection
    assert _counts(db_path) == before_counts
    assert checkpointed_bytes(db_path) == before_bytes


def test_proposed_candidates_stay_unconfirmed_and_read_only(
    api: TestClient, db_path: Path
) -> None:
    bundle = _create_workspace(
        api,
        "workspace-material-free",
        statement="无资料课题",
        title=None,
    )
    thread_id = bundle["thread"]["id"]
    before_counts = _counts(db_path)
    before_bytes = checkpointed_bytes(db_path)

    response = api.post(
        f"/api/study-threads/{thread_id}/concept-candidates/preview",
        json={
            "proposedConcepts": [
                {"label": "模型概念", "proposedBy": "model"},
                {
                    "label": "带来源概念",
                    "proposedBy": "model",
                    "sources": [
                        {
                            "sourceType": "model_inference",
                            "revision": "prompt-v1",
                            "locator": {"model": "test-model"},
                        }
                    ],
                },
            ],
            "proposedRelations": [
                {
                    "fromLabel": "模型概念",
                    "toLabel": "带来源概念",
                    "relationType": "prerequisite_for",
                    "expression": "先理解模型概念",
                    "proposedBy": "model",
                }
            ],
        },
    )
    assert response.status_code == 200, response.text
    projection = response.json()
    assert _counts(db_path) == before_counts
    assert checkpointed_bytes(db_path) == before_bytes
    assert projection["readOnly"] is True
    assert projection["writesFormalFacts"] is False
    assert projection["workspace"] == {"id": thread_id, "revision": 1}

    proposed = _concept(projection, "模型概念")
    assert proposed["status"] == "unconfirmed"
    assert proposed["confirmed"] is False
    assert proposed["origin"] == "proposed"
    assert proposed["sources"] == []
    assert proposed["proposedBy"] == ["model"]

    sourced = _concept(projection, "带来源概念")
    assert sourced["sources"] == [
        {
            "sourceType": "model_inference",
            "revision": "prompt-v1",
            "locator": {"model": "test-model"},
        }
    ]

    assert len(projection["relations"]) == 1
    relation = projection["relations"][0]
    assert relation["relationType"] == "prerequisite_for"
    assert relation["expression"] == "先理解模型概念"
    assert relation["status"] == "unconfirmed"
    assert relation["confirmed"] is False
    assert relation["uncertainty"]["state"] == "unconfirmed"
    assert relation["sources"] == []
    assert relation["origin"] == "proposed"

    derived = _concept(projection, "无资料课题")
    assert derived["sources"]
    assert {item["sourceType"] for item in derived["sources"]} == {
        "study_thread",
        "note",
    }


def test_stamp_changes_with_workspace_revision_and_errors_are_mapped(
    api: TestClient, db_path: Path
) -> None:
    bundle = _create_workspace(api, "workspace-stamp")
    thread_id = bundle["thread"]["id"]
    first = api.get(f"/api/study-threads/{thread_id}/concept-candidates")
    assert first.status_code == 200, first.text
    first_body = first.json()

    updated = api.patch(
        f"/api/study-threads/{thread_id}",
        json={
            "idempotencyKey": "update-1",
            "expectedThreadRevision": 1,
            "nextAction": "继续整理",
        },
    )
    assert updated.status_code == 200, updated.text
    second = api.get(f"/api/study-threads/{thread_id}/concept-candidates")
    assert second.status_code == 200, second.text
    second_body = second.json()
    assert second_body["workspace"] == {"id": thread_id, "revision": 2}
    assert second_body["stamp"] != first_body["stamp"]

    missing = api.get("/api/study-threads/thread-missing/concept-candidates")
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"

    invalid = api.post(
        f"/api/study-threads/{thread_id}/concept-candidates/preview",
        json={
            "proposedConcepts": [{"label": "甲"}],
            "proposedRelations": [
                {"fromLabel": "甲", "toLabel": "不存在", "relationType": "related_to"}
            ],
        },
    )
    assert invalid.status_code == 422
    assert invalid.json()["detail"]["code"] == "INVALID_CONCEPT_CANDIDATE_INPUT"
