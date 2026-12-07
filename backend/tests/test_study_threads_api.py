"""HTTP shape of the study-thread API.

The router is mounted directly (registration also lives in ``app/api/router.py``).
These tests check the wire contract and the frozen error mapping; the transaction
semantics live in ``test_study_thread_service.py``.
"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.study_threads import router
from app.storage import database

TIMESTAMP = "2026-01-01T00:00:00+00:00"


@pytest.fixture()
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_database_path", lambda: path)
    database.init_database(path)
    return path


@pytest.fixture()
def app(db_path: Path) -> FastAPI:
    # ``db_path`` must be resolved first: it is what points the service at the
    # temporary database, and building the app would otherwise not depend on it.
    application = FastAPI()
    application.include_router(router, prefix="/api")
    return application


@pytest.fixture()
def api(app: FastAPI) -> TestClient:
    return TestClient(app)


def _create(api: TestClient, **overrides) -> dict:
    payload = {
        "idempotencyKey": "create-1",
        "problemStatement": "准备实验报告汇报",
    }
    payload.update(overrides)
    response = api.post("/api/study-threads", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_create_read_and_patch_round_trip(api: TestClient) -> None:
    created = _create(api, title="实验报告")
    bundle = created["bundle"]
    thread = bundle["thread"]

    assert created["status"] == "applied"
    assert thread["title"] == "实验报告"
    assert bundle["artifactNoteState"]["status"] == "ready"
    assert bundle["sourceState"]["status"] == "none"

    fetched = api.get(f"/api/study-threads/{thread['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["thread"]["revision"] == 1
    assert fetched.json()["checkpoints"] == []

    replay = api.post(
        "/api/study-threads",
        json={"idempotencyKey": "create-1", "problemStatement": "准备实验报告汇报", "title": "实验报告"},
    )
    assert replay.status_code == 200, replay.text
    assert replay.json()["status"] == "already_applied"

    listed = api.get("/api/study-threads")
    assert listed.status_code == 200
    assert listed.json()["threads"][0]["id"] == thread["id"]

    updated = api.patch(
        f"/api/study-threads/{thread['id']}",
        json={
            "idempotencyKey": "update-1",
            "expectedThreadRevision": 1,
            "checkpointSummary": "讲稿写完了",
            "nextAction": "拿图 3 再讲一次",
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["thread"]["revision"] == 2
    assert updated.json()["thread"]["checkpointSummary"] == "讲稿写完了"

    cleared = api.patch(
        f"/api/study-threads/{thread['id']}",
        json={
            "idempotencyKey": "update-2",
            "expectedThreadRevision": 2,
            "nextAction": None,
        },
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["thread"]["nextAction"] is None
    assert cleared.json()["thread"]["checkpointSummary"] == "讲稿写完了"


def test_stale_thread_revision_is_a_409_with_current_revision(api: TestClient) -> None:
    thread = _create(api)["bundle"]["thread"]
    api.patch(
        f"/api/study-threads/{thread['id']}",
        json={
            "idempotencyKey": "update-1",
            "expectedThreadRevision": 1,
            "checkpointSummary": "断点",
        },
    )

    response = api.patch(
        f"/api/study-threads/{thread['id']}",
        json={
            "idempotencyKey": "update-2",
            "expectedThreadRevision": 1,
            "checkpointSummary": "另一个断点",
        },
    )
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "REVISION_CONFLICT"
    assert detail["details"]["currentRevision"] == 2


def test_missing_thread_is_a_404(api: TestClient) -> None:
    response = api.get("/api/study-threads/thread-missing")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"


def test_unknown_source_field_is_a_422(api: TestClient) -> None:
    response = api.post(
        "/api/study-threads",
        json={
            "idempotencyKey": "create-bad-source",
            "problemStatement": "课题",
            "sourceRef": {"documentId": "doc", "wrong": "x"},
        },
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "INVALID_SOURCE_REF"


def test_checkpoint_and_challenge_wire_shape(api: TestClient) -> None:
    bundle = _create(api)["bundle"]
    thread = bundle["thread"]
    note = bundle["artifactNoteState"]["note"]

    checkpoint = api.post(
        f"/api/study-threads/{thread['id']}/checkpoints",
        json={
            "idempotencyKey": "checkpoint-1",
            "expectedThreadRevision": 1,
            "entryKind": "learning_record",
            "learnerQuote": "先讲图 3 的因果链",
            "checkpointSummary": "讲稿已到因果链",
            "note": {
                "confirmed": True,
                "expectedRevision": note["revision"],
                "appendMarkdown": "- 下次先讲图 3",
            },
        },
    )
    assert checkpoint.status_code == 200, checkpoint.text
    assert checkpoint.json()["checkpoint"]["noteRevision"] == 2
    assert checkpoint.json()["thread"]["revision"] == 2

    challenge = api.post(
        f"/api/study-threads/{thread['id']}/challenges",
        json={
            "idempotencyKey": "challenge-1",
            "expectedThreadRevision": 2,
            "mode": "manual",
            "promptBody": "解释图 3 的因果链。",
        },
    )
    assert challenge.status_code == 200, challenge.text
    body = challenge.json()
    assert body["challenge"]["state"] == "active"
    assert body["challenge"]["promptBody"] == "解释图 3 的因果链。"
    assert body["thread"]["revision"] == 3

    submitted = api.post(
        f"/api/study-threads/{thread['id']}/challenges/"
        f"{body['challenge']['promptId']}/submit",
        json={"idempotencyKey": "submit-1", "answerText": "图 3 有两个变量。"},
    )
    assert submitted.status_code == 200, submitted.text
    submission = submitted.json()["submission"]
    assert submission["hintUsed"] is False
    assert submission["formalJudgement"]["result"] == "unknown"
    assert submission["formalJudgement"]["source"] == "not_judged"
    assert submission["formalJudgement"]["reason"] == "no_frozen_rubric"
    assert submission["formalJudgement"]["capabilityStatus"] == "unverified"

    # Same key + same answer is a replay, not a second response.
    replay = api.post(
        f"/api/study-threads/{thread['id']}/challenges/"
        f"{body['challenge']['promptId']}/submit",
        json={"idempotencyKey": "submit-1", "answerText": "图 3 有两个变量。"},
    )
    assert replay.status_code == 200
    assert replay.json()["status"] == "already_applied"
    assert (
        replay.json()["submission"]["response"]["id"]
        == submission["response"]["id"]
    )

    second = api.post(
        f"/api/study-threads/{thread['id']}/challenges/"
        f"{body['challenge']['promptId']}/submit",
        json={"idempotencyKey": "submit-2", "answerText": "再交一次"},
    )
    assert second.status_code == 409
    assert second.json()["detail"]["code"] == "CHALLENGE_ALREADY_SUBMITTED"


def _seed_conversation(db_path: Path, conversation_id: str = "conversation-1") -> str:
    with database.get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO conversations (id, title, created_at, updated_at)
            VALUES (?, '为什么会有潮汐锁定', '2026-01-01T00:00:00+00:00',
                    '2026-01-01T00:00:00+00:00')
            """,
            (conversation_id,),
        )
        conn.commit()
    return conversation_id


def _thread_rows(db_path: Path) -> int:
    with database.get_connection(db_path) as conn:
        return int(conn.execute("SELECT COUNT(*) FROM study_threads").fetchone()[0])


def _table_rows(db_path: Path, table: str) -> int:
    with database.readonly_connection(db_path) as conn:
        return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])


def _seed_material(
    db_path: Path,
    *,
    document_id: str = "doc-1",
    unit_id: str = "unit-1",
    revision: str = "rev-1",
) -> None:
    """One ready document with one learning unit, frozen to ``revision``."""
    with database.get_connection(db_path) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO documents (id, title, file_name, file_path,"
            " page_count, status, created_at, updated_at, current_content_revision_id)"
            " VALUES (?, '实验报告', 'report.md', 'report.md', 1, 'ready', ?, ?, ?)",
            (document_id, TIMESTAMP, TIMESTAMP, revision),
        )
        conn.execute(
            "INSERT INTO learning_units (id, document_id, title, summary,"
            " key_points_json, difficulties_json, source_refs_json,"
            " content_revision_id, status, created_at, updated_at)"
            " VALUES (?, ?, '图 3', '摘要', '[]', '[]', '[]', ?, 'active', ?, ?)",
            (unit_id, document_id, revision, TIMESTAMP, TIMESTAMP),
        )
        conn.commit()


def _open_unit_payload(
    key: str, *, document_id: str = "doc-1", unit_id: str = "unit-1"
) -> dict:
    return {
        "idempotencyKey": key,
        "problemStatement": "摘要",
        "title": "图 3",
        "sourceRef": {"documentId": document_id, "learningUnitId": unit_id},
    }


def _open_unit(
    api: TestClient, key: str, *, document_id: str = "doc-1", unit_id: str = "unit-1"
) -> dict:
    response = api.post(
        "/api/study-threads/open-unit",
        json=_open_unit_payload(key, document_id=document_id, unit_id=unit_id),
    )
    assert response.status_code in (200, 201), response.text
    return response.json()


def _bindings(db_path: Path) -> list[tuple[str, str, str]]:
    with database.get_connection(db_path) as conn:
        return [
            tuple(row)
            for row in conn.execute(
                "SELECT document_id, learning_unit_id, thread_id"
                " FROM study_thread_current_bindings"
            )
        ]


def _reprocess(db_path: Path, revision: str) -> None:
    """The state ``document_ingestion.replace_document`` leaves behind (#414).

    The document publishes a new revision and replaces every chunk and page row;
    the chapters the reader already has keep their own revision and their own
    retained sidecars, so their stored paragraphs are no longer in ``chunks``.
    """
    with database.get_connection(db_path) as conn:
        conn.execute("DELETE FROM chunks_fts WHERE document_id = 'doc-1'")
        conn.execute("DELETE FROM chunks WHERE document_id = 'doc-1'")
        conn.execute("DELETE FROM pages WHERE document_id = 'doc-1'")
        conn.execute(
            "INSERT INTO chunks (id, document_id, page_start, page_end, section,"
            " content, token_count, created_at) VALUES (?, 'doc-1', 1, 1, '图 3',"
            " '新正文', 3, ?)",
            (f"{revision}-chunk-1", TIMESTAMP),
        )
        conn.execute(
            "UPDATE documents SET current_content_revision_id = ? WHERE id = 'doc-1'",
            (revision,),
        )
        conn.commit()


def test_open_unit_after_reprocessing_opens_the_retained_revision(
    api: TestClient, db_path: Path
) -> None:
    """#611: a chapter keeps its revision, so its thread still opens."""
    _seed_material(db_path)
    original = _open_unit(api, "open-unit-1")
    thread_id = original["bundle"]["thread"]["id"]
    # The frontend sends no contentRevisionId; the server freezes what the unit reads.
    assert original["bundle"]["thread"]["sourceRef"] == {
        "documentId": "doc-1",
        "learningUnitId": "unit-1",
        "contentRevisionId": "rev-1",
    }

    _reprocess(db_path, "revision_2")

    reopened = _open_unit(api, "open-unit-2")
    assert reopened["status"] == "reused"
    assert reopened["bundle"]["thread"]["id"] == thread_id
    assert reopened["bundle"]["sourceState"]["status"] == "ready"
    # Still the revision actually read, not the document's newest one.
    assert reopened["bundle"]["thread"]["sourceRef"]["contentRevisionId"] == "rev-1"
    assert _thread_rows(db_path) == 1
    assert _bindings(db_path) == [("doc-1", "unit-1", thread_id)]

    # One unit still owns exactly one current binding after the reprocess.
    again = _open_unit(api, "open-unit-3")
    assert again["status"] == "reused"
    assert again["bundle"]["thread"]["id"] == thread_id
    assert _thread_rows(db_path) == 1


def test_open_unit_still_refuses_a_paragraph_the_reprocess_deleted(
    api: TestClient, db_path: Path
) -> None:
    """The paragraph dimension is untouched by #611: a gone chunk stays unlocatable."""
    _seed_material(db_path)
    with database.get_connection(db_path) as conn:
        conn.execute(
            "UPDATE learning_units SET source_refs_json = '[{\"chunkId\":\"chunk-1\"}]'"
            " WHERE id = 'unit-1'"
        )
        conn.execute(
            "INSERT INTO chunks (id, document_id, page_start, page_end, section,"
            " content, token_count, created_at) VALUES ('chunk-1', 'doc-1', 1, 1,"
            " '图 3', '旧正文', 3, ?)",
            (TIMESTAMP,),
        )
        conn.commit()
    unit_thread = _open_unit(api, "open-unit-1")

    paragraph = api.post(
        "/api/study-threads/open-unit",
        json={
            "idempotencyKey": "open-unit-paragraph",
            "problemStatement": "摘要",
            "title": "图 3",
            "sourceRef": {
                "documentId": "doc-1",
                "learningUnitId": "unit-1",
                "chunkId": "chunk-1",
            },
        },
    )
    assert paragraph.status_code in (200, 201), paragraph.text
    assert paragraph.json()["bundle"]["sourceState"]["status"] == "ready"

    _reprocess(db_path, "revision_2")

    # The chunk row the pointer named was replaced with the new revision's.
    refused = api.post(
        "/api/study-threads/open-unit",
        json={
            "idempotencyKey": "open-unit-paragraph-after-reprocess",
            "problemStatement": "摘要",
            "title": "图 3",
            "sourceRef": {
                "documentId": "doc-1",
                "learningUnitId": "unit-1",
                "chunkId": "chunk-1",
            },
        },
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["details"] == {
        "status": "unlocatable",
        "detail": "chunk_not_in_document",
    }
    # The unit-level thread is unaffected and still opens.
    assert _open_unit(api, "open-unit-2")["bundle"]["thread"]["id"] == (
        unit_thread["bundle"]["thread"]["id"]
    )


def test_open_unit_refuses_a_deleted_unit_and_a_foreign_document(
    api: TestClient, db_path: Path
) -> None:
    """The refusal shapes #611 must not absorb stay refusals."""
    _seed_material(db_path)
    original = _open_unit(api, "open-unit-1")
    frozen = original["bundle"]["thread"]["sourceRef"]

    foreign = api.post(
        "/api/study-threads/open-unit",
        json=_open_unit_payload("open-unit-foreign", document_id="doc-missing"),
    )
    assert foreign.status_code == 404, foreign.text
    assert foreign.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"

    with database.get_connection(db_path) as conn:
        conn.execute("DELETE FROM learning_units WHERE id = 'unit-1'")
        conn.commit()
    deleted = api.post(
        "/api/study-threads/open-unit", json=_open_unit_payload("open-unit-deleted")
    )
    assert deleted.status_code == 404, deleted.text
    assert deleted.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"
    gone = api.get(f"/api/study-threads/{original['bundle']['thread']['id']}")
    assert gone.json()["sourceState"] == {
        "status": "unlocatable",
        "source": frozen,
        "detail": "learning_unit_not_in_document",
    }
    assert _thread_rows(db_path) == 1


def test_conversation_context_is_the_third_source_shape(
    api: TestClient, db_path: Path
) -> None:
    conversation_id = _seed_conversation(db_path)

    created = _create(api, sourceRef={"conversationId": conversation_id})
    thread = created["bundle"]["thread"]

    assert thread["sourceRef"] == {"conversationId": conversation_id}
    assert thread["conversationId"] == conversation_id
    assert created["bundle"]["sourceState"] == {
        "status": "none",
        "source": {"conversationId": conversation_id},
        "detail": "conversation_context",
    }

    replay = api.post(
        "/api/study-threads",
        json={
            "idempotencyKey": "create-1",
            "problemStatement": "准备实验报告汇报",
            "sourceRef": {"conversationId": conversation_id},
        },
    )
    assert replay.status_code == 200, replay.text
    assert replay.json()["status"] == "already_applied"
    assert _thread_rows(db_path) == 1


def test_unknown_conversation_context_is_a_404(api: TestClient) -> None:
    response = api.post(
        "/api/study-threads",
        json={
            "idempotencyKey": "create-no-conversation",
            "problemStatement": "从一段对话开始",
            "sourceRef": {"conversationId": "conversation-missing"},
        },
    )

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "RESOURCE_NOT_FOUND"
    assert "教练对话" in response.json()["detail"]["message"]


def test_mixed_source_ref_is_a_422(api: TestClient) -> None:
    response = api.post(
        "/api/study-threads",
        json={
            "idempotencyKey": "create-mixed-source",
            "problemStatement": "课题",
            "sourceRef": {
                "conversationId": "conversation-1",
                "documentId": "doc-1",
                "learningUnitId": "unit-1",
            },
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "INVALID_SOURCE_REF"


def test_read_endpoints_never_create_a_thread(api: TestClient, db_path: Path) -> None:
    assert api.get("/api/study-threads").status_code == 200
    assert api.get("/api/study-threads/thread-missing").status_code == 404
    assert _thread_rows(db_path) == 0

    created = _create(api)["bundle"]["thread"]
    for _ in range(3):
        assert api.get(f"/api/study-threads/{created['id']}").status_code == 200
        assert api.get("/api/study-threads").status_code == 200
        questions = f"/api/study-threads/{created['id']}/practice-questions"
        assert api.get(questions).status_code == 200
        assert (
            api.get(f"/api/study-threads/{created['id']}/practice-pack").status_code
            == 200
        )

    assert _thread_rows(db_path) == 1


def test_two_concurrent_opens_of_one_unit_share_thread_note_and_conversation(
    app: FastAPI, db_path: Path
) -> None:
    """Two clients opening the same unit at once must land on one identity.

    The client-side list-then-create was not atomic: both requests read an empty
    list, both created, and one unit ended up with two threads, two artifact
    notes and two coach conversations. The server owns the decision now, so this
    drives two separate clients through one barrier.
    """
    _seed_material(db_path)
    ready = threading.Barrier(2, timeout=15)

    def open_unit(key: str):
        with closing(TestClient(app)) as client:
            ready.wait()
            return client.post(
                "/api/study-threads/open-unit", json=_open_unit_payload(key)
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(open_unit, f"open-unit-{n}") for n in (1, 2)]
        first, second = [future.result(timeout=30) for future in futures]

    assert first.status_code in (200, 201), first.text
    assert second.status_code in (200, 201), second.text
    assert {first.json()["status"], second.json()["status"]} == {"applied", "reused"}
    assert {first.status_code, second.status_code} == {200, 201}

    left = first.json()["bundle"]["thread"]
    right = second.json()["bundle"]["thread"]
    assert left == right
    assert _thread_rows(db_path) == 1
    assert _table_rows(db_path, "notes") == 1
    assert _table_rows(db_path, "conversations") == 1


def test_open_unit_reuses_the_thread_the_unit_already_has(api: TestClient, db_path: Path) -> None:
    _seed_material(db_path)

    created = _open_unit(api, "open-unit-1")
    reopened = _open_unit(api, "open-unit-2")

    assert created["status"] == "applied"
    assert reopened["status"] == "reused"
    assert reopened["bundle"]["thread"] == created["bundle"]["thread"]
    assert reopened["bundle"]["artifactNoteState"] == created["bundle"]["artifactNoteState"]
    assert _thread_rows(db_path) == 1
    assert _table_rows(db_path, "notes") == 1
    assert _table_rows(db_path, "conversations") == 1

    replay = api.post("/api/study-threads/open-unit", json=_open_unit_payload("open-unit-1"))
    assert replay.status_code == 200, replay.text
    assert replay.json()["status"] == "already_applied"
    assert replay.json()["bundle"]["thread"] == created["bundle"]["thread"]
    assert _thread_rows(db_path) == 1


def test_open_unit_keeps_other_units_documents_and_starting_points_apart(
    api: TestClient, db_path: Path
) -> None:
    _seed_material(db_path)
    _seed_material(db_path, unit_id="unit-2")
    _seed_material(db_path, document_id="doc-2", unit_id="unit-doc-2")

    unit_one = _open_unit(api, "open-unit-1")
    other_unit = _open_unit(api, "open-unit-2", unit_id="unit-2")
    other_document = _open_unit(
        api, "open-unit-3", document_id="doc-2", unit_id="unit-doc-2"
    )
    identifiers = {
        unit_one["bundle"]["thread"]["id"],
        other_unit["bundle"]["thread"]["id"],
        other_document["bundle"]["thread"]["id"],
    }
    assert len(identifiers) == 3

    # Another open of the first unit is the reuse path, not a fourth thread.
    reopened = _open_unit(api, "open-unit-4")
    assert reopened["status"] == "reused"
    assert reopened["bundle"]["thread"]["id"] == unit_one["bundle"]["thread"]["id"]
    assert _thread_rows(db_path) == 3

    # An explicit create keeps its own contract: a new key is a new thread, even
    # for the same source. Only the ordinary open reuses.
    explicit = _create(
        api,
        idempotencyKey="explicit-1",
        title="图 3",
        problemStatement="摘要",
        sourceRef={"documentId": "doc-1", "learningUnitId": "unit-1"},
    )
    assert explicit["status"] == "applied"
    explicit_id = explicit["bundle"]["thread"]["id"]
    assert explicit_id not in identifiers
    assert _thread_rows(db_path) == 4

    # A real duplicate is always created in a later second than the thread it
    # duplicates; state that here because this test runs faster than the
    # second-resolution clock the thread rows carry.
    with database.get_connection(db_path) as conn:
        conn.execute(
            "UPDATE study_threads SET created_at = '2027-01-01T00:00:00+00:00'"
            " WHERE id = ?",
            (explicit_id,),
        )
        conn.commit()

    # Even with a second ready duplicate, the open keeps choosing the same one,
    # so a legacy unit converges on one thread instead of flipping between them.
    settled = _open_unit(api, "open-unit-5")
    assert settled["status"] == "reused"
    assert settled["bundle"]["thread"]["id"] == reopened["bundle"]["thread"]["id"]

    # Free exploration carries no material and is never folded into a unit thread.
    free = _create(api, idempotencyKey="free-1", problemStatement="随便学点什么")
    assert free["bundle"]["thread"]["sourceRef"] is None
    assert free["bundle"]["thread"]["id"] not in identifiers | {explicit_id}

    # Conversation context is a different starting point; the unit entry refuses it.
    conversation_id = _seed_conversation(db_path)
    refused = api.post(
        "/api/study-threads/open-unit",
        json={
            "idempotencyKey": "open-unit-conversation",
            "problemStatement": "从一段对话开始",
            "sourceRef": {"conversationId": conversation_id},
        },
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["code"] == "INVALID_SOURCE_REF"


def test_open_unit_after_a_real_revision_change_starts_a_new_thread(
    api: TestClient, db_path: Path
) -> None:
    _seed_material(db_path)
    original = _open_unit(api, "open-unit-1")
    old_thread_id = original["bundle"]["thread"]["id"]

    with database.get_connection(db_path) as conn:
        conn.execute(
            "UPDATE documents SET current_content_revision_id = 'rev-2' WHERE id = 'doc-1'"
        )
        conn.execute(
            "UPDATE learning_units SET content_revision_id = 'rev-2' WHERE id = 'unit-1'"
        )
        conn.commit()

    reopened = _open_unit(api, "open-unit-2")

    # An old revision is never silently attached to the reprocessed document.
    assert reopened["status"] == "applied"
    assert reopened["bundle"]["thread"]["id"] != old_thread_id
    assert reopened["bundle"]["sourceState"]["status"] == "ready"
    assert (
        reopened["bundle"]["thread"]["sourceRef"]["contentRevisionId"] == "rev-2"
    )

    # The old thread is still readable, and says its material moved on.
    old = api.get(f"/api/study-threads/{old_thread_id}")
    assert old.status_code == 200, old.text
    assert old.json()["sourceState"]["status"] == "unlocatable"
    assert old.json()["sourceState"]["detail"] == "document_revision_changed"
    assert _thread_rows(db_path) == 2

    # And a further open lands on the new thread, not on the dead one.
    assert _open_unit(api, "open-unit-3")["bundle"]["thread"]["id"] == (
        reopened["bundle"]["thread"]["id"]
    )


def test_a_failed_open_leaves_no_thread_note_conversation_or_receipt(
    app: FastAPI, db_path: Path
) -> None:
    """A failure after the note and conversation exist must roll all of it back."""
    _seed_material(db_path)
    with database.get_connection(db_path) as conn:
        conn.execute(
            "CREATE TRIGGER fail_open_thread BEFORE INSERT ON study_threads"
            " BEGIN SELECT RAISE(ABORT, 'forced failure'); END"
        )
        conn.commit()

    with closing(TestClient(app, raise_server_exceptions=False)) as client:
        failed = client.post(
            "/api/study-threads/open-unit", json=_open_unit_payload("open-unit-fail")
        )
    assert failed.status_code == 500, failed.text
    for table in ("study_threads", "notes", "conversations", "study_thread_receipts"):
        assert _table_rows(db_path, table) == 0, table

    # The failed command left no receipt, so the same key is not a poisoned replay.
    with database.get_connection(db_path) as conn:
        conn.execute("DROP TRIGGER fail_open_thread")
        conn.commit()
    with closing(TestClient(app)) as client:
        recovered = _open_unit(api=client, key="open-unit-fail")
    assert recovered["status"] == "applied"
    assert _thread_rows(db_path) == 1
    assert _table_rows(db_path, "notes") == 1
    assert _table_rows(db_path, "conversations") == 1
