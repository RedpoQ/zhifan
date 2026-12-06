"""What a refused write entry leaves behind: nothing.

A write that names a source material, an external record or a conversation is
refused when that thing is missing or not the caller's. The answer must match
the database: the documented error code and no rows, including no orphan of the
half that was about to be written first - a thread without its note, a note
without its source, a revision without its pointer
(``docs/ARCHITECTURE_CONTRACT.md`` §6 "失败即回滚", §6.1 cross-resource order).

Driven through the real desktop IPC worker on an isolated data root, then read
back from the same database file the worker wrote.
"""

from __future__ import annotations

import base64
import json
import os
import stat
from itertools import count
from pathlib import Path

import pytest

from tests.ipc_write_support import (
    call,
    call_any,
    database_for,
    detail_of,
    note_facts,
    open_worker,
    row_counts,
)

SAMPLE = b"""# Active recall

Spacing and retrieval practice are the two levers this workspace exercises.

## Why it works

Retrieving an answer strengthens the path used to retrieve it next time.
"""


def _upload(worker, ids, name: str) -> str:
    frame = call(
        worker,
        ids,
        "POST",
        "/api/documents/upload",
        form={
            "fields": {},
            "file": {
                "name": name,
                "contentType": "text/markdown",
                "base64": base64.b64encode(SAMPLE).decode(),
            },
        },
    )
    return json.loads(frame["body"])["documentId"]


def _organize(worker, ids, document_id: str) -> str:
    frame = call(
        worker,
        ids,
        "POST",
        f"/api/documents/{document_id}/generate-learning-units",
        json={},
    )
    return json.loads(frame["body"])["units"][0]["id"]


@pytest.fixture
def stocked(tmp_path: Path):
    """A worker with two documents, one unit each, and one note at revision 1."""

    worker = open_worker(tmp_path)
    ids = count()
    database = database_for(tmp_path)
    try:
        first = _upload(worker, ids, "a.md")
        first_unit = _organize(worker, ids, first)
        second = _upload(worker, ids, "b.md")
        second_unit = _organize(worker, ids, second)
        call(
            worker,
            ids,
            "POST",
            "/api/notes",
            json={
                "noteId": "note-refused-update",
                "title": "基线笔记",
                "bodyMarkdown": "基线正文。",
                "idempotencyKey": "refused-baseline",
            },
        )
        yield worker, ids, database, {
            "documentA": first,
            "unitA": first_unit,
            "documentB": second,
            "unitB": second_unit,
        }
    finally:
        worker.close()


def _refused(worker, ids, database, *, method: str, path: str, status: int, **payload) -> dict:
    before = row_counts(database)
    frame = call(worker, ids, method, path, status=status, **payload)
    after = row_counts(database)
    assert after == before, f"{method} {path} left rows behind: {after} vs {before}"
    return frame


def test_missing_document_refuses_the_thread_and_writes_nothing(stocked) -> None:
    worker, ids, database, fixtures = stocked

    frame = _refused(
        worker,
        ids,
        database,
        method="POST",
        path="/api/study-threads",
        status=404,
        json={
            "idempotencyKey": "refused-thread-missing-document",
            "problemStatement": "复述主动回忆",
            "sourceRef": {
                "documentId": "doc-does-not-exist",
                "learningUnitId": fixtures["unitA"],
            },
            "noteId": "note-for-missing-document",
        },
    )

    assert detail_of(frame)["code"] == "RESOURCE_NOT_FOUND", frame
    # The refusal names the source, so the user can act on it.
    assert detail_of(frame)["message"] == "资料不存在。"


def test_unit_from_another_document_refuses_the_thread(stocked) -> None:
    worker, ids, database, fixtures = stocked

    frame = _refused(
        worker,
        ids,
        database,
        method="POST",
        path="/api/study-threads",
        status=404,
        json={
            "idempotencyKey": "refused-thread-foreign-unit",
            "problemStatement": "复述主动回忆",
            "sourceRef": {
                "documentId": fixtures["documentA"],
                "learningUnitId": fixtures["unitB"],
            },
            "noteId": "note-for-foreign-unit",
        },
    )

    assert detail_of(frame)["code"] == "RESOURCE_NOT_FOUND", frame
    assert detail_of(frame)["message"] == "学习单元不属于该资料。"


def test_missing_conversation_refuses_the_thread(stocked) -> None:
    worker, ids, database, _fixtures = stocked

    frame = _refused(
        worker,
        ids,
        database,
        method="POST",
        path="/api/study-threads",
        status=404,
        json={
            "idempotencyKey": "refused-thread-missing-conversation",
            "problemStatement": "继续上一段教练对话",
            "sourceRef": {"conversationId": "conversation-does-not-exist"},
            "noteId": "note-for-missing-conversation",
        },
    )

    assert detail_of(frame)["code"] == "RESOURCE_NOT_FOUND", frame


def test_chunk_outside_the_unit_is_an_input_error_not_a_missing_resource(stocked) -> None:
    worker, ids, database, fixtures = stocked

    frame = _refused(
        worker,
        ids,
        database,
        method="POST",
        path="/api/study-threads",
        status=422,
        json={
            "idempotencyKey": "refused-thread-outside-chunk",
            "problemStatement": "复述主动回忆",
            "sourceRef": {
                "documentId": fixtures["documentA"],
                "learningUnitId": fixtures["unitA"],
                "chunkId": f"{fixtures['documentB']}-chunk-0001",
            },
            "noteId": "note-for-outside-chunk",
        },
    )

    assert detail_of(frame)["code"] == "INVALID_SOURCE_REF", frame
    assert detail_of(frame)["details"]["detail"] == "chunk_not_in_learning_unit", frame


def test_missing_external_record_refuses_the_new_note(stocked) -> None:
    worker, ids, database, _fixtures = stocked

    frame = _refused(
        worker,
        ids,
        database,
        method="POST",
        path="/api/notes",
        status=404,
        json={
            "noteId": "note-refused-create",
            "title": "确认来源的笔记",
            "bodyMarkdown": "这条笔记只有在来源可解析时才应该出现。",
            "idempotencyKey": "refused-note-create",
            "externalRecordId": "record-does-not-exist",
        },
    )

    assert detail_of(frame)["code"] == "RESOURCE_NOT_FOUND", frame
    # No note row and no revision row: the create never became half a note.
    assert note_facts(database, "note-refused-create") == {
        "currentRevision": None,
        "revisions": [],
    }


def test_missing_external_record_rolls_back_the_whole_revision(stocked) -> None:
    """The revision is inserted before the source is attached; a refusal must
    take that insert back with it, or the note holds a body nobody confirmed."""

    worker, ids, database, _fixtures = stocked

    frame = _refused(
        worker,
        ids,
        database,
        method="PUT",
        path="/api/notes/note-refused-update",
        status=404,
        json={
            "expectedRevision": 1,
            "idempotencyKey": "refused-note-update",
            "title": "改过的标题",
            "bodyMarkdown": "改过的正文：来源缺失时必须整条回滚。",
            "externalRecordId": "record-does-not-exist",
        },
    )

    assert detail_of(frame)["code"] == "RESOURCE_NOT_FOUND", frame
    assert note_facts(database, "note-refused-update") == {
        "currentRevision": 1,
        "revisions": [(1, "refused-baseline")],
    }


@pytest.mark.skipif(
    os.geteuid() == 0, reason="root ignores the file mode this check relies on"
)
def test_unwritable_database_refuses_every_write_and_cleans_up(stocked, tmp_path: Path) -> None:
    """A permission failure is refused too: no rows, no orphan document folder.

    The status today is an unmapped 500, which the client shows as a generic
    failure. What the contract pins is that it is a failure and that the
    database and the resource directories agree with it.
    """

    worker, ids, database, _fixtures = stocked
    documents_dir = tmp_path / "data" / "documents"
    folders_before = sorted(p.name for p in documents_dir.glob("doc_*"))
    original = stat.S_IMODE(database.stat().st_mode)
    try:
        os.chmod(database, 0o444)
        before = row_counts(database)
        note = call_any(
            worker,
            ids,
            "POST",
            "/api/notes",
            json={
                "noteId": "note-permission-denied",
                "title": "只读数据根上的写入",
                "bodyMarkdown": "权限不足时不应该落下任何行。",
                "idempotencyKey": "refused-permission",
            },
        )
        upload = call_any(
            worker,
            ids,
            "POST",
            "/api/documents/upload",
            form={
                "fields": {},
                "file": {
                    "name": "readonly.md",
                    "contentType": "text/markdown",
                    "base64": base64.b64encode(SAMPLE).decode(),
                },
            },
        )
        assert row_counts(database) == before, "an unwritable database must not gain rows"
    finally:
        os.chmod(database, original)

    assert note["status"] >= 400, note
    assert upload["status"] >= 400, upload
    assert note_facts(database, "note-permission-denied") == {
        "currentRevision": None,
        "revisions": [],
    }
    assert sorted(p.name for p in documents_dir.glob("doc_*")) == folders_before, (
        "a refused upload must not leave its document folder behind"
    )
