"""R1-004 stage 1: executable evidence for the document-domain GET endpoints.

Stage 1 adds tests only; ``backend/app/**`` is untouched. Two current facts are
pinned so stage 2 (switching the connections to ``mode=ro``) has a control:

1. **No GET writes business state.** All nine endpoints in
   ``app/api/documents.py`` only SELECT. For the seven that still open the
   *writable* ``database.get_connection``, row contents and file bytes are
   compared before and after the call.
2. **The writable connection creates the database file when it is missing.**
   A Get whose database file is absent therefore leaves behind an empty SQLite
   file before failing. That implicit side effect is asserted on purpose and is
   marked inline as the assertion stage 3 will invert.

The reading endpoint (already ``mode=ro``) is the control: a missing file is
*not* recreated and the driver refuses to open it. ``GET /api/version`` never
opens a connection at all.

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
    bytes_before = db_path.read_bytes()

    response = client.get(path)

    assert response.status_code == 200, response.text
    body = response.json()
    for field, value in expected:
        _assert_body(field, value, body)

    assert _dump_tables(db_path) == tables_before
    # Stronger than row comparison: the request did not write the file at all.
    assert db_path.read_bytes() == bytes_before


# ---------------------------------------------------------------------------
# (b) The writable connection implicitly creates a missing database file
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("path", "expected"), WRITABLE_CONNECTION_GETS)
def test_get_creates_an_empty_database_when_the_file_is_missing(
    _isolated_storage: Path,
    path: str,
    expected: tuple[tuple[str, object], ...],
) -> None:
    """Pins the CURRENT implicit side effect, not the intended contract.

    Stage 3 (``mode=ro`` connections) must INVERT this test: the file must stay
    absent and the failure must come from the read-only driver. It may only be
    rewritten when that production change lands; do not weaken it to go green.
    """
    del expected  # the endpoint cannot answer without a schema
    db_path = _isolated_storage
    db_path.parent.mkdir(parents=True, exist_ok=True)
    assert not db_path.exists()

    with pytest.raises(sqlite3.OperationalError, match="no such table"):
        client.get(path)

    # The side effect under test: a writable connect() created an empty file.
    assert db_path.exists()
    assert db_path.stat().st_size == 0
    assert db_path.read_bytes()[:16] != b"SQLite format 3\x00"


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
    bytes_before = db_path.read_bytes()

    response = client.get(READING_PATH)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["documentId"] == DOC
    assert body["learningUnitId"] == UNIT
    # No sidecar metadata in this fixture: the endpoint reports a located unit
    # with unresolvable revision rather than inventing content.
    assert body["status"] == "UNLOCATABLE"

    assert _dump_tables(db_path) == tables_before
    assert db_path.read_bytes() == bytes_before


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
