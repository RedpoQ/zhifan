"""R1-004 stage 1: executable evidence for the document-domain GET endpoints.

Stage 1 added tests only and pinned two facts so stage 2 had a control. Stage 2
applied the migration in ``app/api/documents.py``: the seven read-only GETs now
open ``readonly_connection`` (``mode=ro``) and the seven write-path POSTs open
``connection``. The facts below are pinned as they now stand:

1. **No GET writes business state.** All nine endpoints in
   ``app/api/documents.py`` only SELECT. For the seven audited GETs, row
   contents and file bytes are compared before and after the call.
2. **A GET no longer creates a missing database file.** Stage 1 pinned the
   opposite for the writable connection; ``mode=ro`` refuses to open a missing
   file, so the file stays absent. That inversion is deliberate and is marked
   inline; the stage-1 "writes no business state" assertions are unchanged.

The reading endpoint (already ``mode=ro``) is the control: a missing file is
*not* recreated and the driver refuses to open it. The audited GETs must fail in
exactly the same way; ``test_missing_database_failure_matches_the_reading_endpoint``
compares the two sets. ``GET /api/version`` never opens a connection at all.

Every test uses a tmp_path database through the same monkeypatch fixture the
other API tests use; the real ``data/`` directory is never touched.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from tests.support.database_bytes import checkpointed_bytes
from app.storage import (
    database,
    init_database,
    insert_answer_attempt,
    insert_chunks,
    insert_document,
    insert_learning_unit,
    insert_question,
    insert_review_task,
    insert_weakness_item,
)

client = TestClient(app)

DOC = "doc-get-001"
UNIT = "lu-get-001"
QUESTION = "question-get-001"
ATTEMPT = "attempt-get-001"
WEAKNESS = "weakness-get-001"
REVIEW_TASK = "review-task-get-001"

TABLES = (
    "pages",
    "documents",
    "chunks",
    "learning_units",
    "questions",
    "answer_attempts",
    "weakness_items",
    "review_tasks",
    "review_validation_attempts",
)

READING_PATH = f"/api/documents/{DOC}/learning-units/{UNIT}/reading"


@pytest.fixture(autouse=True)
def _isolated_storage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the app at a tmp database; the fixture does NOT create it."""
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    return db_path


def _seed_chain(db_path: Path) -> None:
    """Persist one consistent document → unit → question → weakness chain."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    init_database(db_path)
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    refs = json.dumps([{"page": 1, "excerpt": "原文内容", "chunkId": f"{DOC}-chunk-0001"}])

    with database.get_connection(db_path) as conn:
        insert_document(
            conn,
            id=DOC,
            title="只读证据资料",
            file_name="evidence.md",
            # Sidecar metadata is intentionally absent: the reading endpoint then
            # answers 200/UNLOCATABLE instead of needing a real revision tree.
            file_path=str(db_path.parent.parent / "documents" / DOC / "evidence.md"),
            page_count=1,
            status="ready",
            created_at=timestamp,
            updated_at=timestamp,
        )
        insert_chunks(
            conn,
            [
                {
                    "id": f"{DOC}-chunk-0001",
                    "document_id": DOC,
                    "page_start": 1,
                    "page_end": 1,
                    "section": "",
                    "content": "原文内容",
                    "token_count": 4,
                    "created_at": timestamp,
                }
            ],
        )
        insert_learning_unit(
            conn,
            id=UNIT,
            document_id=DOC,
            title="只读证据单元",
            summary="摘要",
            key_points_json="[]",
            difficulties_json="[]",
            source_refs_json=refs,
            status="active",
            created_at=timestamp,
            updated_at=timestamp,
        )
        insert_question(
            conn,
            id=QUESTION,
            learning_unit_id=UNIT,
            type="concept_recall",
            stem="什么是原文内容？",
            answer="原文内容",
            explanation="解释",
            source_refs_json=refs,
            difficulty=None,
            created_at=timestamp,
        )
        insert_answer_attempt(
            conn,
            id=ATTEMPT,
            question_id=QUESTION,
            user_answer="错误答案",
            result="wrong",
            missing_points_json='["缺少定义"]',
            error_reason="没有说明定义。",
            source_refs_json=refs,
            created_at=timestamp,
        )
        insert_weakness_item(
            conn,
            id=WEAKNESS,
            document_id=DOC,
            learning_unit_id=UNIT,
            question_id=QUESTION,
            attempt_id=ATTEMPT,
            concept="原文内容",
            missing_point="缺少定义",
            error_reason="没有说明定义。",
            source_refs_json=refs,
            review_status="pending",
            created_at=timestamp,
            updated_at=timestamp,
        )
        insert_review_task(
            conn,
            id=REVIEW_TASK,
            weakness_item_id=WEAKNESS,
            document_id=DOC,
            learning_unit_id=UNIT,
            question_id=QUESTION,
            source_attempt_id=ATTEMPT,
            action_type="review_learning_unit",
            status="pending",
            created_at=timestamp,
        )
        conn.commit()


def _dump_tables(db_path: Path) -> dict[str, list[dict[str, object]]]:
    with database.get_connection(db_path) as conn:
        return {
            table: [dict(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY rowid")]
            for table in TABLES
        }


def _resolve(field: str, body: dict[str, object]) -> object:
    """Resolve a dotted field, where a numeric part indexes a list."""
    value: object = body
    for part in field.split("."):
        if part.isdigit():
            assert isinstance(value, list), f"{field}: {part!r} indexes a non-list"
            value = value[int(part)]
        else:
            assert isinstance(value, dict), f"{field}: {part!r} missing in {body!r}"
            value = value[part]
    return value


def _assert_body(field: str, expected: object, body: dict[str, object]) -> None:
    assert _resolve(field, body) == expected, f"{field}: {body!r}"


# Every GET that opens the writable ``database.get_connection`` today. Each case
# also pins a few response fields, so the "nothing changed" assertion below
# cannot pass vacuously on an empty body.
WRITABLE_CONNECTION_GETS = [
    pytest.param(
        "/api/documents",
        (("total", 1), ("documents.0.id", DOC), ("documents.0.chunkCount", 1)),
        id="documents-list",
    ),
    pytest.param(
        f"/api/documents/{DOC}",
        (("id", DOC), ("chunkCount", 1), ("status", "ready")),
        id="document-detail",
    ),
    pytest.param(
        f"/api/documents/{DOC}/learning-units",
        (("total", 1), ("units.0.id", UNIT)),
        id="learning-units",
    ),
    pytest.param(
        f"/api/learning-units/{UNIT}/questions",
        (("total", 1), ("questions.0.id", QUESTION)),
        id="questions",
    ),
    pytest.param(
        f"/api/learning-units/{UNIT}/practice/next",
        # The seeded Attempt has no observation context, so the handler selects the
        # answered question as retry_unobserved (not unseen, not retry_wrong).
        (("selectionReason", "retry_unobserved"), ("total", 1), ("question.id", QUESTION)),
        id="practice-next",
    ),
    pytest.param(
        f"/api/documents/{DOC}/weakness-items",
        (("total", 1), ("items.0.id", WEAKNESS)),
        id="weakness-items",
    ),
    pytest.param(
        f"/api/weakness-items/{WEAKNESS}",
        (("id", WEAKNESS), ("concept", "原文内容")),
        id="weakness-detail",
    ),
]


def _resolve(field: str, body: dict[str, object]) -> object:
    """Resolve a dotted field, where a numeric part indexes a list."""
    value: object = body
    for part in field.split("."):
        if part.isdigit():
            assert isinstance(value, list), f"{field}: {part!r} indexes a non-list"
            value = value[int(part)]
        else:
            assert isinstance(value, dict), f"{field}: {part!r} missing in {body!r}"
            value = value[part]
    return value


def _assert_body(field: str, expected: object, body: dict[str, object]) -> None:
    assert _resolve(field, body) == expected, f"{field}: {body!r}"


# ---------------------------------------------------------------------------
# (a) The writable-connection GETs do not write business state
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("path", "expected"), WRITABLE_CONNECTION_GETS)
def test_get_leaves_every_table_unchanged(
    _isolated_storage: Path,
    path: str,
    expected: tuple[tuple[str, object], ...],
) -> None:
    db_path = _isolated_storage
    _seed_chain(db_path)
    tables_before = _dump_tables(db_path)
    bytes_before = checkpointed_bytes(db_path)

    response = client.get(path)

    assert response.status_code == 200, response.text
    body = response.json()
    for field, value in expected:
        _assert_body(field, value, body)

    assert _dump_tables(db_path) == tables_before
    # Stronger than row comparison: the request did not write the file at all
    # (#421: the snapshot folds the write-ahead log in, so it does not depend on
    # when another connection happens to checkpoint).
    assert checkpointed_bytes(db_path) == bytes_before


# ---------------------------------------------------------------------------
# (b) GETs no longer create a missing database file (stage 2 inversion)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("path", "expected"), WRITABLE_CONNECTION_GETS)
def test_get_does_not_create_a_missing_database(
    _isolated_storage: Path,
    path: str,
    expected: tuple[tuple[str, object], ...],
) -> None:
    """Stage 2 inversion of the stage-1 fact, on purpose.

    Stage 1 pinned the writable connection's implicit file creation. The seven
    audited GETs now open ``readonly_connection`` (``mode=ro``), so a missing
    file is an error from the driver and nothing is created. The stage-1
    "GET writes no business state" assertions above are untouched.
    """
    del expected  # the endpoint cannot answer without a schema
    db_path = _isolated_storage
    db_path.parent.mkdir(parents=True, exist_ok=True)
    assert not db_path.exists()

    with pytest.raises(sqlite3.OperationalError, match="unable to open database file"):
        client.get(path)

    assert not db_path.exists()


@pytest.mark.parametrize(("path", "expected"), WRITABLE_CONNECTION_GETS)
def test_get_never_opens_a_writable_connection(
    _isolated_storage: Path,
    path: str,
    expected: tuple[tuple[str, object], ...],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A migrated GET must not fall back to the writable factory, even indirectly.

    The writable factory is replaced with a tripwire, so any remaining writable
    connection on the GET path (handler or a service it calls) fails loudly
    instead of silently reintroducing writes or implicit database creation.
    """
    db_path = _isolated_storage
    _seed_chain(db_path)

    def forbid(*args: object, **kwargs: object) -> None:
        raise AssertionError("GET opened a writable connection")

    monkeypatch.setattr(database, "get_connection", forbid)

    response = client.get(path)

    assert response.status_code == 200, response.text
    for field, value in expected:
        _assert_body(field, value, response.json())


def test_missing_database_failure_matches_the_reading_endpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """All seven GETs fail exactly like the already read-only reading endpoint.

    Same driver failure and the same filesystem result. If a GET still reached a
    service that opens a writable connection, either the error or the created
    file would differ and this test would say so.
    """

    def probe(path: str, label: str) -> tuple[type[BaseException], str]:
        root = tmp_path / label
        data_dir = root / "data"
        db_path = data_dir / "index" / "zhifan.sqlite3"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
        monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
        assert not db_path.exists()

        with pytest.raises(sqlite3.OperationalError) as caught:
            client.get(path)

        assert not db_path.exists(), f"{path} recreated {db_path}"
        return type(caught.value), str(caught.value)

    reference = probe(READING_PATH, "reading")
    assert reference == (sqlite3.OperationalError, "unable to open database file")

    for index, param in enumerate(WRITABLE_CONNECTION_GETS):
        path = param.values[0]
        assert probe(path, f"get-{index}") == reference, param.id


# ---------------------------------------------------------------------------
# Control: the already read-only reading endpoint does not create the file
# ---------------------------------------------------------------------------


def test_reading_get_does_not_create_a_missing_database(_isolated_storage: Path) -> None:
    """``mode=ro`` refuses to open a missing file, so nothing is created."""
    db_path = _isolated_storage
    db_path.parent.mkdir(parents=True, exist_ok=True)
    assert not db_path.exists()

    with pytest.raises(sqlite3.OperationalError, match="unable to open database file"):
        client.get(READING_PATH)

    assert not db_path.exists()


def test_reading_get_leaves_every_table_unchanged(_isolated_storage: Path) -> None:
    db_path = _isolated_storage
    _seed_chain(db_path)
    tables_before = _dump_tables(db_path)
    bytes_before = checkpointed_bytes(db_path)

    response = client.get(READING_PATH)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["documentId"] == DOC
    assert body["learningUnitId"] == UNIT
    # No sidecar metadata in this fixture: the endpoint reports a located unit
    # with unresolvable revision rather than inventing content.
    assert body["status"] == "UNLOCATABLE"

    assert _dump_tables(db_path) == tables_before
    assert checkpointed_bytes(db_path) == bytes_before


# ---------------------------------------------------------------------------
# Control: GET /api/version never opens a connection
# ---------------------------------------------------------------------------


def test_version_get_never_opens_a_connection(_isolated_storage: Path) -> None:
    db_path = _isolated_storage
    db_path.parent.mkdir(parents=True, exist_ok=True)

    response = client.get("/api/version")

    assert response.status_code == 200
    assert "backendVersion" in response.json()
    assert not db_path.exists()


# ---------------------------------------------------------------------------
# The audited set itself: seven writable, one read-only, one connectionless
# ---------------------------------------------------------------------------


def test_the_audited_endpoint_sets_are_covered() -> None:
    """Guard against silently dropping an endpoint from the evidence set."""
    paths = [param.values[0] for param in WRITABLE_CONNECTION_GETS]

    assert len(paths) == 7
    assert len(set(paths)) == 7
    assert READING_PATH not in paths
    assert "/api/version" not in paths


# ---------------------------------------------------------------------------
# The other eight database-backed GETs: same tripwire, same expectation
# ---------------------------------------------------------------------------

# Paths that read the database but live outside the documents-domain set above.
# The status (and error code where the fixture makes the endpoint fail) pins what
# this seeded chain actually produces, so the tripwire cannot pass by
# short-circuiting before the handler reaches its read path.
OTHER_DATABASE_GETS = [
    pytest.param(READING_PATH, 200, None, id="reading"),
    pytest.param(f"/api/documents/{DOC}/review-tasks", 200, None, id="review-tasks"),
    pytest.param(f"/api/review-tasks/{REVIEW_TASK}", 200, None, id="review-task-detail"),
    # The seeded task is pending, so validation delivery refuses with 409 after
    # it has already opened its read-only connection.
    pytest.param(
        f"/api/review-tasks/{REVIEW_TASK}/validation-question",
        409,
        "INVALID_REVIEW_TASK_VALIDATION_STATE",
        id="validation-question",
    ),
    # The seeded question is not a source-bound recall instrument.
    pytest.param(
        f"/api/recall/questions/{QUESTION}",
        409,
        "NOT_SOURCE_BOUND_RECALL",
        id="recall-question",
    ),
    # The seeded task is WeaknessItem-backed, so it is not a recall review.
    pytest.param(
        f"/api/recall/reviews/{REVIEW_TASK}",
        404,
        "INVALID_REVIEW",
        id="recall-review",
    ),
    pytest.param(f"/api/documents/{DOC}/history", 200, None, id="history-list"),
    pytest.param(f"/api/documents/{DOC}/history/{ATTEMPT}", 200, None, id="history-detail"),
]


@pytest.mark.parametrize(("path", "expected_status", "expected_code"), OTHER_DATABASE_GETS)
def test_other_database_gets_refuse_a_writable_connection(
    _isolated_storage: Path,
    path: str,
    expected_status: int,
    expected_code: str | None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The remaining DB-backed GETs must not open the writable factory either.

    Same tripwire as ``test_get_never_opens_a_writable_connection``: the
    writable factory raises, so any GET path - handler or the service it calls -
    that still opens it fails loudly instead of silently reintroducing writes or
    implicit database creation.
    """
    db_path = _isolated_storage
    _seed_chain(db_path)

    def forbid(*args: object, **kwargs: object) -> None:
        raise AssertionError("GET opened a writable connection")

    monkeypatch.setattr(database, "get_connection", forbid)

    response = client.get(path)

    assert response.status_code == expected_status, response.text
    if expected_code is not None:
        assert response.json()["detail"]["code"] == expected_code


def test_the_full_database_get_set_is_covered() -> None:
    """Seven documents-domain GETs plus these eight: fifteen database reads."""
    documents_domain = [param.values[0] for param in WRITABLE_CONNECTION_GETS]
    others = [param.values[0] for param in OTHER_DATABASE_GETS]

    assert len(documents_domain) == 7
    assert len(others) == 8
    assert len(set(documents_domain) | set(others)) == 15
    assert not set(documents_domain) & set(others)
