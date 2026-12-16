"""A11: append-only artifact revisions, state binding and read-only history.

The public path under test is one same-artifact loop: create revision 1, submit
against a component, append an incremental edit, reject stale or malformed
writes without touching storage, restore an older revision by appending a new
one, and read each revision with its own submissions.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import artifacts as artifacts_api
from app.services import artifact_service
from app.storage import database, init_database
from tests.support.database_bytes import checkpointed_bytes


@pytest.fixture()
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    init_database(db_path)
    monkeypatch.setattr(artifact_service, "default_db_path", lambda: db_path)
    app = FastAPI()
    app.include_router(artifacts_api.router, prefix="/api")
    return TestClient(app), db_path


def _document(slider_value: int = 10, prompt: str = "解释参数含义") -> list[dict]:
    return [
        {
            "id": "param",
            "component": "slider",
            "props": {"label": "参数", "min": 0, "max": 100, "step": 5, "value": slider_value},
        },
        {
            "id": "q1",
            "component": "shortAnswer",
            "props": {"prompt": prompt, "maxLength": 200},
        },
    ]


def _create(db_path: Path, *, title: str = "同图修改卡", document=None) -> dict:
    return artifact_service.create_artifact(
        kind="openui",
        title=title,
        document=_document() if document is None else document,
        raw="[]",
        sources=[{"kind": "study_thread", "id": "thread-1"}],
        catalog_version=2,
        schema_version=1,
        db_path=db_path,
    )


def _count(db_path: Path, sql: str, params: tuple[object, ...] = ()) -> int:
    with database.get_connection(db_path) as conn:
        return int(conn.execute(sql, params).fetchone()[0])


def _revision_rows(db_path: Path) -> list[tuple[str, int]]:
    with database.get_connection(db_path) as conn:
        return [
            (str(row["id"]), int(row["revision"]))
            for row in conn.execute("SELECT id, revision FROM artifacts ORDER BY id;")
        ]


def test_edit_appends_revision_and_old_events_cannot_pollute_it(api) -> None:
    client, db_path = api
    created = _create(db_path)
    artifact_id = created["artifactId"]

    first = client.post(
        f"/api/artifacts/{artifact_id}/submissions",
        json={
            "revision": 1,
            "componentId": "q1",
            "answer": {"kind": "short-answer", "text": "旧版作答"},
            "hintUsed": False,
        },
    )
    assert first.status_code == 200, first.text
    first_observation = first.json()["observation"]["id"]
    assert _count(db_path, "SELECT COUNT(*) FROM learning_observations;") == 1

    edited = client.post(
        f"/api/artifacts/{artifact_id}/revisions",
        json={
            "expectedRevision": 1,
            "title": "同图修改卡 · 新修订",
            "document": _document(slider_value=35, prompt="解释新参数"),
        },
    )
    assert edited.status_code == 200, edited.text
    second = edited.json()
    assert second["artifactId"] == artifact_id
    assert second["revision"] == 2
    assert second["title"] == "同图修改卡 · 新修订"
    assert second["sources"] == [{"kind": "study_thread", "id": "thread-1"}]
    assert second["document"] == _document(slider_value=35, prompt="解释新参数")

    old = client.get(f"/api/artifacts/{artifact_id}", params={"revision": 1}).json()
    assert old["revision"] == 1
    assert old["document"] == _document()
    assert old["title"] == "同图修改卡"

    revisions = client.get(f"/api/artifacts/{artifact_id}/revisions")
    assert revisions.status_code == 200, revisions.text
    assert revisions.json()["currentRevision"] == 2
    assert [row["revision"] for row in revisions.json()["revisions"]] == [1, 2]

    old_history = client.get(
        f"/api/artifacts/{artifact_id}/submissions", params={"revision": 1}
    )
    assert old_history.status_code == 200, old_history.text
    assert [row["observationId"] for row in old_history.json()["submissions"]] == [
        first_observation
    ]
    assert old_history.json()["submissions"][0]["componentId"] == "q1"
    assert old_history.json()["submissions"][0]["body"] == "旧版作答"
    new_history = client.get(
        f"/api/artifacts/{artifact_id}/submissions", params={"revision": 2}
    )
    assert new_history.status_code == 200
    assert new_history.json()["submissions"] == []

    stale_event = client.post(
        f"/api/artifacts/{artifact_id}/submissions",
        json={
            "revision": 1,
            "componentId": "q1",
            "answer": {"kind": "short-answer", "text": "旧版事件"},
            "hintUsed": False,
        },
    )
    assert stale_event.status_code == 409
    assert stale_event.json()["detail"]["code"] == "REVISION_CONFLICT"
    assert _count(db_path, "SELECT COUNT(*) FROM learning_observations;") == 1

    current = client.post(
        f"/api/artifacts/{artifact_id}/submissions",
        json={
            "revision": 2,
            "componentId": "q1",
            "answer": {"kind": "short-answer", "text": "新版作答"},
            "hintUsed": False,
        },
    )
    assert current.status_code == 200, current.text
    assert _count(db_path, "SELECT COUNT(*) FROM learning_observations;") == 2
    old_after = client.get(
        f"/api/artifacts/{artifact_id}/submissions", params={"revision": 1}
    ).json()
    assert [row["observationId"] for row in old_after["submissions"]] == [
        first_observation
    ]


def test_edit_and_restore_refuse_bad_revision_structure_and_source_without_write(
    api,
) -> None:
    client, db_path = api
    created = _create(db_path)
    artifact_id = created["artifactId"]
    before = _revision_rows(db_path)

    stale = client.post(
        f"/api/artifacts/{artifact_id}/revisions",
        json={"expectedRevision": 2, "document": _document(slider_value=20)},
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "REVISION_CONFLICT"

    unknown_component = client.post(
        f"/api/artifacts/{artifact_id}/revisions",
        json={
            "expectedRevision": 1,
            "document": [{"id": "x", "component": "spreadsheet", "props": {}}],
        },
    )
    assert unknown_component.status_code == 422
    assert unknown_component.json()["detail"]["code"] == "INVALID_OBSERVATION"

    duplicate_id = client.post(
        f"/api/artifacts/{artifact_id}/revisions",
        json={
            "expectedRevision": 1,
            "document": [
                {"id": "q1", "component": "shortAnswer", "props": {"prompt": "一"}},
                {"id": "q1", "component": "shortAnswer", "props": {"prompt": "二"}},
            ],
        },
    )
    assert duplicate_id.status_code == 422

    source_override = client.post(
        f"/api/artifacts/{artifact_id}/revisions",
        json={
            "expectedRevision": 1,
            "document": _document(),
            "sources": [{"kind": "document", "id": "forged"}],
        },
    )
    assert source_override.status_code == 422

    bad_restore = client.post(
        f"/api/artifacts/{artifact_id}/revisions/99/restore",
        json={"expectedRevision": 1},
    )
    assert bad_restore.status_code == 404
    assert bad_restore.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"

    assert _revision_rows(db_path) == before
    assert _count(db_path, "SELECT COUNT(*) FROM learning_observations;") == 0


def test_submission_requires_a_real_submittable_component_of_the_revision(api) -> None:
    client, db_path = api
    created = _create(db_path)
    artifact_id = created["artifactId"]

    slider_as_answer = client.post(
        f"/api/artifacts/{artifact_id}/submissions",
        json={
            "revision": 1,
            "componentId": "param",
            "answer": {"kind": "short-answer", "text": "拖动不算作答"},
        },
    )
    assert slider_as_answer.status_code == 422
    assert slider_as_answer.json()["detail"]["code"] == "INVALID_OBSERVATION"

    invalid_answer = client.post(
        f"/api/artifacts/{artifact_id}/submissions",
        json={
            "revision": 1,
            "componentId": "q1",
            "answer": {"kind": "short-answer", "text": "   "},
        },
    )
    assert invalid_answer.status_code == 422

    assert _count(db_path, "SELECT COUNT(*) FROM learning_observations;") == 0
    assert _count(db_path, "SELECT COUNT(*) FROM learning_activities;") == 0


def test_restore_appends_a_new_revision_and_keeps_all_history(api) -> None:
    client, db_path = api
    created = _create(db_path, title="第一版")
    artifact_id = created["artifactId"]
    first_answer = client.post(
        f"/api/artifacts/{artifact_id}/submissions",
        json={
            "revision": 1,
            "componentId": "q1",
            "answer": {"kind": "short-answer", "text": "第一版作答"},
        },
    )
    assert first_answer.status_code == 200, first_answer.text

    edited = client.post(
        f"/api/artifacts/{artifact_id}/revisions",
        json={
            "expectedRevision": 1,
            "title": "第二版",
            "document": _document(slider_value=80, prompt="第二版题面"),
        },
    )
    assert edited.status_code == 200 and edited.json()["revision"] == 2

    restored = client.post(
        f"/api/artifacts/{artifact_id}/revisions/1/restore",
        json={"expectedRevision": 2},
    )
    assert restored.status_code == 200, restored.text
    third = restored.json()
    assert third["revision"] == 3
    assert third["title"] == "第一版"
    assert third["document"] == _document()
    assert third["sources"] == [{"kind": "study_thread", "id": "thread-1"}]

    assert set(_revision_rows(db_path)) == {
        (f"{artifact_id}@1", 1),
        (f"{artifact_id}@2", 2),
        (artifact_id, 3),
    }
    for revision, value, prompt in ((1, 10, "解释参数含义"), (2, 80, "第二版题面"), (3, 10, "解释参数含义")):
        body = client.get(
            f"/api/artifacts/{artifact_id}", params={"revision": revision}
        ).json()
        assert body["revision"] == revision
        assert body["document"][0]["props"]["value"] == value
        assert body["document"][1]["props"]["prompt"] == prompt

    revisions = client.get(f"/api/artifacts/{artifact_id}/revisions").json()
    assert revisions["currentRevision"] == 3
    assert [row["revision"] for row in revisions["revisions"]] == [1, 2, 3]

    history_first = client.get(
        f"/api/artifacts/{artifact_id}/submissions", params={"revision": 1}
    ).json()
    assert [row["body"] for row in history_first["submissions"]] == ["第一版作答"]
    for revision in (2, 3):
        history = client.get(
            f"/api/artifacts/{artifact_id}/submissions", params={"revision": revision}
        ).json()
        assert history["submissions"] == []

    stale_restore = client.post(
        f"/api/artifacts/{artifact_id}/revisions/2/restore",
        json={"expectedRevision": 2},
    )
    assert stale_restore.status_code == 409
    assert stale_restore.json()["detail"]["code"] == "REVISION_CONFLICT"
    assert len(_revision_rows(db_path)) == 3


def test_explainer_edit_reuses_the_existing_document_validator(api) -> None:
    client, db_path = api
    valid = {
        "complexity": "static_card",
        "materialScope": "material",
        "summaryMarkdown": "静态讲解第一版。",
        "html": "",
        "fallbackBlocks": [],
        "stateSnapshotTemplate": "{step}/{total}",
        "provenance": "model",
    }
    created = artifact_service.create_artifact(
        kind="interactive_html",
        title="讲解一版",
        document=valid,
        raw="静态讲解第一版。",
        sources=[],
        catalog_version=2,
        schema_version=1,
        db_path=db_path,
    )
    artifact_id = created["artifactId"]

    invalid = client.post(
        f"/api/artifacts/{artifact_id}/revisions",
        json={
            "expectedRevision": 1,
            "document": {**valid, "summaryMarkdown": "   "},
        },
    )
    assert invalid.status_code == 422
    assert invalid.json()["detail"]["code"] == "INVALID_OBSERVATION"
    assert len(_revision_rows(db_path)) == 1

    edited = client.post(
        f"/api/artifacts/{artifact_id}/revisions",
        json={
            "expectedRevision": 1,
            "document": {**valid, "summaryMarkdown": "静态讲解第二版。"},
            "raw": "静态讲解第二版。",
        },
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["revision"] == 2
    assert edited.json()["document"]["summaryMarkdown"] == "静态讲解第二版。"
    old = client.get(f"/api/artifacts/{artifact_id}", params={"revision": 1}).json()
    assert old["document"]["summaryMarkdown"] == "静态讲解第一版。"


def test_history_endpoints_do_not_write_the_database(api) -> None:
    client, db_path = api
    created = _create(db_path)
    artifact_id = created["artifactId"]
    client.post(
        f"/api/artifacts/{artifact_id}/submissions",
        json={
            "revision": 1,
            "componentId": "q1",
            "answer": {"kind": "short-answer", "text": "保存一次"},
        },
    )
    before = checkpointed_bytes(db_path)

    assert client.get(f"/api/artifacts/{artifact_id}/revisions").status_code == 200
    assert (
        client.get(
            f"/api/artifacts/{artifact_id}/submissions", params={"revision": 1}
        ).status_code
        == 200
    )
    assert client.get(f"/api/artifacts/{artifact_id}", params={"revision": 1}).status_code == 200
    assert checkpointed_bytes(db_path) == before
