"""#153: a thread remembers the Objective version sealed in it.

Behaviour contract:

* sealing an Objective in a thread writes the sealed version, the thread's
  pointer and the command receipt in **one** transaction;
* the normal entry (the thread bundle that ``/threads`` opens) reports that
  version, so the learner is not sent back to an empty seal form;
* the pointer is per thread: another thread's version is never reported, and the
  thread's own older versions stay readable through their exact URL;
* the pointer does not participate in the thread's editable revision, so an
  editor holding a revision read before the seal still saves;
* a replay of the same idempotency key returns the committed version instead of
  sealing a second one, and the same key with a different definition is a
  conflict;
* nothing here creates a Document, a LearningUnit or a provider call, and no
  Attempt or frozen definition is rewritten.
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
from app.storage import database

FROZEN_TEXT = "三个必要条件：定义域、对应法则、值域。"
WRONG_TEXT = "与冻结判据无关的一句话。"
OTHER_TEXT = "另一条并列判据：单调性。"


def count_rows(db_path: Path, table: str) -> int:
    with closing(sqlite3.connect(db_path)) as conn:
        return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])


def objective_body(**overrides) -> dict:
    body = {
        "idempotencyKey": "seal-1",
        "actionText": "回忆并写出",
        "contentText": "函数定义的三个必要条件",
        "criterion": {
            "type": "retrieval_text_set_v1",
            "responseMode": "text",
            "completion": "all_required",
            "requiredElements": [{"id": "r1", "acceptedTexts": [FROZEN_TEXT]}],
        },
    }
    body.update(overrides)
    return body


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


def create_thread(api: TestClient, key: str, statement: str = "函数为什么需要定义域？") -> str:
    response = api.post(
        "/api/study-threads",
        json={"idempotencyKey": key, "problemStatement": statement, "sourceRef": None},
    )
    assert response.status_code == 201, response.text
    return response.json()["bundle"]["thread"]["id"]


def seal(api: TestClient, thread_id: str, **overrides) -> dict:
    response = api.post(
        f"/api/study-threads/{thread_id}/objectives", json=objective_body(**overrides)
    )
    assert response.status_code in (200, 201), response.text
    return response.json()


def bundle(api: TestClient, thread_id: str) -> dict:
    response = api.get(f"/api/study-threads/{thread_id}")
    assert response.status_code == 200, response.text
    return response.json()


def test_sealing_binds_one_version_to_its_thread(api: TestClient, db_path: Path) -> None:
    thread_id = create_thread(api, "thread-1")
    assert bundle(api, thread_id)["thread"]["objectiveVersionId"] is None

    sealed = seal(api, thread_id)
    version = sealed["objectiveVersion"]
    assert sealed["status"] == "applied"
    # Same representation ``GET /api/objectives/{id}`` returns: no second shape.
    assert version["grounding"]["sourceMode"] == "no_material"
    assert version["freshness"]["overall"] == "not_applicable"

    reopened = bundle(api, thread_id)["thread"]
    assert reopened["objectiveVersionId"] == version["id"]
    # The pointer is the id; the definition is still read from its owner.
    assert api.get(f"/api/objectives/{version['id']}").status_code == 200

    assert count_rows(db_path, "objective_versions") == 1
    assert count_rows(db_path, "study_threads") == 1
    for table in ("documents", "learning_units", "provider_calls", "answer_attempts"):
        assert count_rows(db_path, table) == 0, table


def test_two_threads_never_report_each_others_version(api: TestClient) -> None:
    first = create_thread(api, "thread-1")
    second = create_thread(api, "thread-2", statement="函数为什么需要值域？")

    first_version = seal(api, first, idempotencyKey="seal-1")["objectiveVersion"]["id"]
    second_body = objective_body(
        idempotencyKey="seal-2",
        contentText="函数值域的写法",
        criterion={
            "type": "retrieval_text_set_v1",
            "responseMode": "text",
            "completion": "all_required",
            "requiredElements": [{"id": "r1", "acceptedTexts": [OTHER_TEXT]}],
        },
    )
    sealed_second = api.post(f"/api/study-threads/{second}/objectives", json=second_body)
    assert sealed_second.status_code == 201, sealed_second.text
    second_version = sealed_second.json()["objectiveVersion"]["id"]
    assert second_version != first_version

    assert bundle(api, first)["thread"]["objectiveVersionId"] == first_version
    assert bundle(api, second)["thread"]["objectiveVersionId"] == second_version
    # Each version keeps its own definition; nothing was copied between threads.
    assert (
        api.get(f"/api/objectives/{first_version}").json()["content_text"]
        != api.get(f"/api/objectives/{second_version}").json()["content_text"]
    )


def test_an_older_version_stays_readable_by_its_url_after_rebinding(
    api: TestClient,
) -> None:
    thread_id = create_thread(api, "thread-1")
    first_version = seal(api, thread_id, idempotencyKey="seal-1")["objectiveVersion"]["id"]

    instrument = api.post(
        f"/api/objectives/{first_version}/instruments", json={"maxQuestions": 1}
    )
    assert instrument.status_code == 200, instrument.text
    question_id = instrument.json()["questions"][0]["id"]
    for text in (FROZEN_TEXT, WRONG_TEXT):
        answered = api.post(
            f"/api/questions/{question_id}/answer",
            json={
                "answer": text,
                "idempotencyKey": f"answer-{text[:4]}",
                "hintUsed": False,
            },
        )
        assert answered.status_code == 200, answered.text
    before = api.get(f"/api/objectives/{first_version}/evidence").json()["records"]
    assert [record["contribution"] for record in before] == ["supporting", "counter"]

    second_version = seal(
        api,
        thread_id,
        idempotencyKey="seal-2",
        contentText="函数定义的另外两个必要条件",
        criterion={
            "type": "retrieval_text_set_v1",
            "responseMode": "text",
            "completion": "all_required",
            "requiredElements": [
                {"id": "r1", "acceptedTexts": [FROZEN_TEXT]},
                {"id": "r2", "acceptedTexts": [OTHER_TEXT]},
            ],
        },
    )["objectiveVersion"]["id"]
    assert second_version != first_version
    # The thread now reopens the version sealed last...
    assert bundle(api, thread_id)["thread"]["objectiveVersionId"] == second_version
    # ...and the answered one is untouched and still readable by its exact URL.
    after = api.get(f"/api/objectives/{first_version}/evidence").json()["records"]
    assert [record["attemptId"] for record in after] == [
        record["attemptId"] for record in before
    ]
    assert [record["contribution"] for record in after] == ["supporting", "counter"]
    profile = api.get(f"/api/objectives/{first_version}/claim-profile").json()
    assert (profile["supported"], profile["contested"]) == (True, True)


def test_the_binding_does_not_move_the_threads_editable_revision(
    api: TestClient,
) -> None:
    thread_id = create_thread(api, "thread-1")
    revision = bundle(api, thread_id)["thread"]["revision"]

    seal(api, thread_id)

    assert bundle(api, thread_id)["thread"]["revision"] == revision
    # An editor that read the revision before the seal still saves: sealing a
    # goal is not an edit of the thread's title/source/note.
    updated = api.patch(
        f"/api/study-threads/{thread_id}",
        json={
            "idempotencyKey": "patch-1",
            "expectedThreadRevision": revision,
            "nextAction": "复习定义域",
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["thread"]["nextAction"] == "复习定义域"
    assert updated.json()["thread"]["objectiveVersionId"] is not None


def test_a_replayed_seal_returns_the_committed_version(
    api: TestClient, db_path: Path
) -> None:
    thread_id = create_thread(api, "thread-1")
    first = seal(api, thread_id)
    replay = seal(api, thread_id)

    assert replay["status"] == "already_applied"
    assert replay["objectiveVersion"]["id"] == first["objectiveVersion"]["id"]
    assert count_rows(db_path, "objective_versions") == 1
    assert bundle(api, thread_id)["thread"]["objectiveVersionId"] == first["objectiveVersion"]["id"]


def test_the_same_key_with_a_different_definition_is_a_conflict(
    api: TestClient, db_path: Path
) -> None:
    thread_id = create_thread(api, "thread-1")
    seal(api, thread_id)

    conflict = api.post(
        f"/api/study-threads/{thread_id}/objectives",
        json=objective_body(contentText="另一个目标内容"),
    )

    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["detail"]["code"] == "IDEMPOTENCY_CONFLICT"
    assert count_rows(db_path, "objective_versions") == 1


def test_an_invalid_definition_writes_nothing(api: TestClient, db_path: Path) -> None:
    thread_id = create_thread(api, "thread-1")

    # ``prepare_objective`` owns what may be sealed; criterion *executability* is
    # #286's separate judgement at instrument time, so a definition it refuses is
    # the one with an unsupported construct family or empty text.
    refused = api.post(
        f"/api/study-threads/{thread_id}/objectives",
        json=objective_body(constructFamily="nonsense_family"),
    )

    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["code"] == "INVALID_OBJECTIVE"
    assert count_rows(db_path, "objective_versions") == 0
    assert bundle(api, thread_id)["thread"]["objectiveVersionId"] is None


def test_a_material_selection_is_refused_by_name(
    api: TestClient, db_path: Path
) -> None:
    thread_id = create_thread(api, "thread-1")

    refused = api.post(
        f"/api/study-threads/{thread_id}/objectives",
        json=objective_body(
            sources=[
                {
                    "documentId": "doc-1",
                    "contentRevisionId": "rev-1",
                    "learningUnitId": "unit-1",
                    "chunkIds": ["chunk-1"],
                }
            ]
        ),
    )

    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["code"] == "INVALID_OBJECTIVE"
    # Refused before the write lock: no version, no pointer, no receipt.
    assert count_rows(db_path, "objective_versions") == 0
    assert bundle(api, thread_id)["thread"]["objectiveVersionId"] is None


def test_an_unknown_thread_seals_nothing(api: TestClient, db_path: Path) -> None:
    missing = api.post("/api/study-threads/thread-missing/objectives", json=objective_body())

    assert missing.status_code == 404, missing.text
    assert missing.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"
    assert count_rows(db_path, "objective_versions") == 0


def _seed_document_unit(db_path: Path) -> tuple[str, str]:
    """The minimum a document-sourced thread needs to be created."""
    from app.storage.repositories import insert_document, insert_learning_unit

    timestamp = "2026-12-02T00:00:00+00:00"
    with closing(database.get_connection(db_path)) as conn:
        insert_document(
            conn,
            id="doc-material",
            title="函数的定义",
            file_name="functions.pdf",
            file_path="/tmp/functions.pdf",
            page_count=1,
            status="ready",
            created_at=timestamp,
            updated_at=timestamp,
        )
        insert_learning_unit(
            conn,
            id="unit-material",
            document_id="doc-material",
            title="定义域、对应法则、值域",
            summary="函数定义的三要素。",
            key_points_json="[]",
            difficulties_json="[]",
            source_refs_json="[]",
            status="active",
            created_at=timestamp,
            updated_at=timestamp,
        )
        conn.commit()
    return "doc-material", "unit-material"


def test_a_thread_with_material_refuses_the_objective_entry(
    api: TestClient, db_path: Path
) -> None:
    document_id, unit_id = _seed_document_unit(db_path)
    created = api.post(
        "/api/study-threads",
        json={
            "idempotencyKey": "thread-material",
            "problemStatement": "把函数定义讲清楚",
            "sourceRef": {"documentId": document_id, "learningUnitId": unit_id},
        },
    )
    assert created.status_code == 201, created.text
    thread_id = created.json()["bundle"]["thread"]["id"]
    # The command's condition is the bundle's own projection, not a second rule:
    # the workbench does not render the Objective section for this thread either.
    assert created.json()["bundle"]["sourceState"]["status"] != "none"
    receipts_before = count_rows(db_path, "study_thread_receipts")

    refused = api.post(
        f"/api/study-threads/{thread_id}/objectives", json=objective_body()
    )

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "THREAD_HAS_SOURCE"
    # Nothing sealed, nothing bound, nothing recorded as a committed command.
    assert count_rows(db_path, "objective_versions") == 0
    assert count_rows(db_path, "study_thread_receipts") == receipts_before
    assert bundle(api, thread_id)["thread"]["objectiveVersionId"] is None


def test_a_source_free_thread_may_seal(api: TestClient) -> None:
    thread_id = create_thread(api, "thread-1")
    assert bundle(api, thread_id)["sourceState"]["status"] == "none"

    sealed = seal(api, thread_id)

    assert sealed["status"] == "applied"
    assert bundle(api, thread_id)["thread"]["objectiveVersionId"] == sealed["objectiveVersion"]["id"]
