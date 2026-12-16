"""HTTP shape of the artifact read API (contract §6.2).

`app/api/artifacts.py` must stay thin: validate the path parameter, call the
application layer, map the frozen code. It may not import `app.storage` (gate
G10), so it resolves the database path through
`artifact_service.default_db_path()`.

Router registration in `app/api/router.py` belongs to W0, so these tests mount
the router on a local app instead of going through `app.main:app`.

The response is the *only* thing the frontend sees before
`decodeOpenUIArtifact`, so the field-name assertion here is the guard against a
silent camelCase drift: a renamed key turns into "交互内容缺少合法的 artifactId"
in the UI, not into a failed request.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.artifacts import router
from app.services import artifact_service
from app.storage import database, init_database

DOCUMENT = {
    "root": {
        "components": [
            {"id": "intro", "component": "markdown", "props": {"text": "先看正文"}},
        ]
    }
}

VIEW_FIELDS = {
    "artifactId",
    "kind",
    "title",
    "rendererKind",
    "schemaVersion",
    "catalogVersion",
    "raw",
    "document",
    "sources",
    "ephemeral",
    "revision",
    "runId",
    # 0018: the optional practice binding is part of the stored envelope now.
    "practiceQuestionId",
    # 0019: the verified option binding of a practice card (never the answer).
    "practiceChoice",
    "createdAt",
    "updatedAt",
}


@pytest.fixture()
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, Path]:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    init_database(db_path)
    app = FastAPI()
    app.include_router(router, prefix="/api")
    return TestClient(app), db_path


def _create(db_path: Path) -> dict:
    return artifact_service.create_artifact(
        kind="openui",
        title="教我二分查找",
        document=DOCUMENT,
        raw='{"root":{"components":[]}}',
        sources=[{"kind": "document", "id": "doc_1"}],
        catalog_version=1,
        schema_version=1,
        run_id="run_1",
        db_path=db_path,
    )


def test_get_returns_the_contract_envelope(api: tuple[TestClient, Path]) -> None:
    client, db_path = api
    created = _create(db_path)

    response = client.get(f"/api/artifacts/{created['artifactId']}")

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == VIEW_FIELDS
    assert body == created
    assert body["document"] == DOCUMENT
    assert body["revision"] == 1
    assert body["runId"] == "run_1"


def _explainer_document(summary: str) -> dict:
    return {
        "complexity": "static_card",
        "materialScope": "material",
        "summaryMarkdown": summary,
        "html": "",
        "fallbackBlocks": [
            {"id": "el_summary", "component": "markdown", "props": {"text": summary}},
        ],
        "stateSnapshotTemplate": "{step}/{total}",
        "provenance": "model",
    }


def test_pinned_explainer_read_returns_projected_revisions(api: tuple[TestClient, Path]) -> None:
    client, db_path = api
    original = artifact_service.create_artifact(
        kind="interactive_html", title="旧讲解", document=_explainer_document("旧内容"),
        raw="旧内容", sources=[{"kind": "study_thread", "id": "thread_a"}],
        catalog_version=2, schema_version=1, db_path=db_path,
    )
    artifact_id = original["artifactId"]
    latest = artifact_service.update_artifact(
        artifact_id=artifact_id, title="新讲解", document=_explainer_document("新内容"),
        raw="新内容", sources=[{"kind": "study_thread", "id": "thread_b"}],
        db_path=db_path,
    )
    path = f"/api/artifacts/{artifact_id}"
    first = client.get(path, params={"revision": 1}).json()
    second = client.get(path, params={"revision": 2}).json()
    assert first["revision"] == 1 and first["title"] == "旧讲解"
    assert first["document"]["summaryMarkdown"] == "旧内容"
    assert first["document"]["fallbackBlocks"][0]["kind"] == "markdown"
    assert first["document"]["fallbackBlocks"][0]["text"] == "旧内容"
    assert second["revision"] == 2 and second["title"] == "新讲解"
    assert second["document"]["summaryMarkdown"] == "新内容"
    assert second["artifactId"] == artifact_id
    assert client.get(path).json() == second
    assert client.get(path, params={"revision": 3}).status_code == 404
    assert client.get(path, params={"revision": 0}).status_code == 422
    assert client.get(f"{path}@1").status_code == 404
    archived = artifact_service.get_artifact(artifact_id, revision=1, db_path=db_path)
    assert archived["document"] == original["document"]


def test_get_projects_stored_openui_fallback_blocks(api: tuple[TestClient, Path]) -> None:
    client, db_path = api
    document = {
        "complexity": "static_card",
        "materialScope": "material",
        "summaryMarkdown": "## 摘要\n\n正文。",
        "html": "",
        "fallbackBlocks": [
            {"id": "el_summary", "component": "markdown", "props": {"text": "正文。"}},
            {
                "id": "el_steps",
                "component": "steps",
                "props": {
                    "title": "要点",
                    "steps": [
                        {"label": "一", "text": "第一步。", "page": None},
                        {"label": "二", "text": "第二步。", "page": None},
                    ],
                },
            },
        ],
        "stateSnapshotTemplate": "{step}/{total}",
        "provenance": "model",
    }
    created = artifact_service.create_artifact(
        kind="interactive_html", title="旧版讲解", document=document, raw=document["summaryMarkdown"],
        sources=[], catalog_version=2, schema_version=1, db_path=db_path,
    )

    body = client.get(f"/api/artifacts/{created['artifactId']}").json()

    doc = body["document"]
    assert doc["title"] == "旧版讲解"
    assert doc["kind"] == "interactive_html"
    assert [(b["kind"], b["text"]) for b in doc["fallbackBlocks"]] == [
        ("markdown", "正文。"),
        ("steps", "第一步。\n第二步。"),
    ]
    assert doc["fallbackBlocks"][1]["component"] == "steps"
    stored = artifact_service.get_artifact(created["artifactId"], db_path=db_path)["document"]
    assert "kind" not in stored["fallbackBlocks"][0]
    assert "text" not in stored["fallbackBlocks"][0]


def test_get_downgrades_untrusted_explainer_html(api: tuple[TestClient, Path]) -> None:
    client, db_path = api
    document = {
        "complexity": "interactive",
        "materialScope": "material",
        "summaryMarkdown": "仍可读的摘要。",
        "html": "<html><body><script>alert(1)</script></body></html>",
        "fallbackBlocks": [
            {"id": "el_summary", "component": "markdown", "props": {"text": "仍可读的摘要。"}},
        ],
        "stateSnapshotTemplate": "{step}/{total}",
        "provenance": "model",
        "demoShape": "param",
        "demoFamily": "quadratic",
        "demoShapeVersion": 4,
    }
    created = artifact_service.create_artifact(
        kind="interactive_html", title="不可信讲解", document=document, raw=document["summaryMarkdown"],
        sources=[], catalog_version=2, schema_version=1, db_path=db_path,
    )

    body = client.get(f"/api/artifacts/{created['artifactId']}").json()

    doc = body["document"]
    assert doc["html"] == ""
    assert doc["complexity"] == "static_card"
    assert doc["demoShape"] == "steps"
    assert doc["demoFamily"] is None
    assert doc["demoFallbackReason"] == "html:untrusted"
    assert doc["summaryMarkdown"] == "仍可读的摘要。"
    assert doc["fallbackBlocks"][0]["text"] == "仍可读的摘要。"


def test_unknown_id_is_a_404_with_the_frozen_code(api: tuple[TestClient, Path]) -> None:
    client, _db_path = api

    response = client.get("/api/artifacts/art_" + "0" * 32)

    assert response.status_code == 404
    detail = response.json()["detail"]
    assert detail["code"] == "RESOURCE_NOT_FOUND"
    assert detail["message"]


def test_get_does_not_write_the_database(api: tuple[TestClient, Path]) -> None:
    client, db_path = api
    created = _create(db_path)
    before = db_path.read_bytes()

    assert client.get(f"/api/artifacts/{created['artifactId']}").status_code == 200
    assert client.get("/api/artifacts/art_" + "0" * 32).status_code == 404

    assert db_path.read_bytes() == before
