"""Contract tests for the storage connection context managers.

``with get_connection(...) as conn:`` only committed or rolled back: sqlite3's
``Connection.__exit__`` never closed the connection. ``database.connection``
keeps that commit/rollback behaviour and adds ``close()``; these tests pin both
halves of the contract so a future "just wrap it in contextlib.closing" change
fails loudly.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

import pytest

from tests.model_support import use_stub_model

from app.services import (
    ai_learning_service,
    document_ingestion,
    document_processor,
    local_retrieval,
    question_service,
    review_task_service,
)
from app.services.document_parsers import ParsedDocument, ParsedPage
from app.storage import (
    database,
    init_database,
    insert_answer_attempt,
    insert_chunks,
    insert_chunks_fts,
    insert_document,
    insert_learning_unit,
    insert_question,
    insert_weakness_item,
)


@pytest.fixture(autouse=True)
def _stub_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests are about persistence/answer flow, not model availability."""
    use_stub_model(monkeypatch)


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    """A throwaway database whose schema is built without the code under test."""
    path = tmp_path / "connection.sqlite3"
    raw = sqlite3.connect(path)
    try:
        raw.execute("CREATE TABLE items (id TEXT PRIMARY KEY);")
        raw.commit()
    finally:
        raw.close()
    return path


def _ids(db_path: Path) -> list[str]:
    raw = sqlite3.connect(db_path)
    try:
        return [str(row[0]) for row in raw.execute("SELECT id FROM items ORDER BY id")]
    finally:
        raw.close()


def _is_closed(conn: sqlite3.Connection) -> bool:
    with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
        conn.execute("SELECT 1")
    return True


# ---------------------------------------------------------------------------
# Commit / rollback semantics are preserved
# ---------------------------------------------------------------------------


def test_normal_exit_commits_the_transaction(db_path: Path) -> None:
    with database.connection(db_path) as conn:
        conn.execute("INSERT INTO items (id) VALUES ('keep')")

    # A plain closing() wrapper would have rolled this back on close.
    assert _ids(db_path) == ["keep"]


def test_explicit_begin_immediate_and_commit_like_the_migrated_services(
    db_path: Path,
) -> None:
    with database.connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        conn.execute("INSERT INTO items (id) VALUES ('explicit')")
        conn.commit()

    assert _ids(db_path) == ["explicit"]


def test_body_failure_rolls_back_and_reraises_the_same_exception(db_path: Path) -> None:
    failure = RuntimeError("injected body failure")

    with pytest.raises(RuntimeError) as caught:
        with database.connection(db_path) as conn:
            conn.execute("BEGIN IMMEDIATE;")
            conn.execute("INSERT INTO items (id) VALUES ('discard')")
            raise failure

    assert caught.value is failure
    assert _ids(db_path) == []


def test_explicit_rollback_inside_the_body_is_not_undone_by_exit(db_path: Path) -> None:
    # Mirrors `conn.rollback(); return None` in the migrated services.
    with database.connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        conn.execute("INSERT INTO items (id) VALUES ('discard')")
        conn.rollback()

    assert _ids(db_path) == []


def test_early_return_commits_and_still_closes(db_path: Path) -> None:
    def submit() -> sqlite3.Connection:
        with database.connection(db_path) as conn:
            conn.execute("BEGIN IMMEDIATE;")
            conn.execute("INSERT INTO items (id) VALUES ('early')")
            conn.commit()
            return conn

    conn = submit()

    assert _ids(db_path) == ["early"]
    assert _is_closed(conn)


# ---------------------------------------------------------------------------
# The connection is always closed
# ---------------------------------------------------------------------------


def test_connection_is_closed_after_normal_exit(db_path: Path) -> None:
    with database.connection(db_path) as conn:
        pass

    assert _is_closed(conn)


def test_connection_is_closed_after_a_body_failure(db_path: Path) -> None:
    holder: dict[str, sqlite3.Connection] = {}

    with pytest.raises(RuntimeError, match="boom"):
        with database.connection(db_path) as conn:
            holder["conn"] = conn
            raise RuntimeError("boom")

    assert _is_closed(holder["conn"])


# ---------------------------------------------------------------------------
# Read-only connection
# ---------------------------------------------------------------------------


def test_readonly_connection_reads_and_refuses_writes(db_path: Path) -> None:
    with database.connection(db_path) as conn:
        conn.execute("INSERT INTO items (id) VALUES ('seed')")

    holder: dict[str, sqlite3.Connection] = {}
    with database.readonly_connection(db_path) as ro:
        holder["conn"] = ro
        assert [str(row[0]) for row in ro.execute("SELECT id FROM items")] == ["seed"]
        with pytest.raises(
            sqlite3.OperationalError, match="attempt to write a readonly database"
        ):
            ro.execute("INSERT INTO items (id) VALUES ('nope')")

    assert _ids(db_path) == ["seed"]
    assert _is_closed(holder["conn"])


def test_readonly_connection_is_closed_after_a_raised_error(db_path: Path) -> None:
    holder: dict[str, sqlite3.Connection] = {}

    with pytest.raises(sqlite3.OperationalError, match="attempt to write"):
        with database.readonly_connection(db_path) as ro:
            holder["conn"] = ro
            ro.execute("INSERT INTO items (id) VALUES ('nope')")

    assert _is_closed(holder["conn"])


# ---------------------------------------------------------------------------
# Existing fixtures monkeypatch the module-level factory
# ---------------------------------------------------------------------------


def test_connection_uses_a_monkeypatched_get_connection(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[object, ...]] = []
    real_get_connection = database.get_connection

    def fake_get_connection(*args: object, **kwargs: object) -> sqlite3.Connection:
        calls.append(args)
        return real_get_connection(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(database, "get_connection", fake_get_connection)

    with database.connection(db_path) as conn:
        conn.execute("INSERT INTO items (id) VALUES ('patched')")

    assert calls == [(db_path,)]
    assert _ids(db_path) == ["patched"]
    assert _is_closed(conn)


# ---------------------------------------------------------------------------
# Migrated call sites (slice 2): the services now go through connection()
# ---------------------------------------------------------------------------


def _parsed_document() -> ParsedDocument:
    pages = [
        ParsedPage(1, "第一页内容，用于写入 pages 表。" * 20),
        ParsedPage(2, "第二页内容，用于写入 pages 表。" * 20),
    ]
    return ParsedDocument(
        title="入库测试文档",
        fileName="source.md",
        pageCount=2,
        pages=pages,
    )


def _spy_on_connection(
    monkeypatch: pytest.MonkeyPatch, module: object, attribute: str = "connection"
) -> list[sqlite3.Connection]:
    """Record the connections a migrated call site obtains from the manager.

    ``attribute`` is the name the module imports it under; two modules alias it
    to ``storage_connection`` because they bind the connection to a local named
    ``connection``.
    """
    captured: list[sqlite3.Connection] = []

    @contextmanager
    def spy(db_path: Path | str | None = None) -> Iterator[sqlite3.Connection]:
        with database.connection(db_path) as conn:
            captured.append(conn)
            yield conn

    monkeypatch.setattr(module, attribute, spy)
    return captured


def _raw_count(db_path: Path, table: str) -> int:
    raw = sqlite3.connect(db_path)
    try:
        return int(raw.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
    finally:
        raw.close()


def test_ingest_parsed_document_commits_and_closes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    source = tmp_path / "source.md"
    source.write_text("# 主动回忆\n\n主动回忆是提取练习。", encoding="utf-8", newline="\n")
    captured = _spy_on_connection(monkeypatch, document_ingestion, "storage_connection")

    ingested = document_ingestion.ingest_parsed_document(
        _parsed_document(), source, db_path=db_path, data_dir=data_dir
    )

    # The BEGIN IMMEDIATE path committed: a fresh connection sees the rows.
    raw = sqlite3.connect(db_path)
    try:
        document = raw.execute(
            "SELECT title, status, page_count FROM documents WHERE id = ?",
            (ingested.documentId,),
        ).fetchone()
        page_count = raw.execute(
            "SELECT COUNT(*) FROM pages WHERE document_id = ?", (ingested.documentId,)
        ).fetchone()[0]
        chunk_count = raw.execute(
            "SELECT COUNT(*) FROM chunks WHERE document_id = ?", (ingested.documentId,)
        ).fetchone()[0]
    finally:
        raw.close()

    assert document == ("入库测试文档", "parsed", 2)
    assert page_count == 2
    assert chunk_count >= 1
    # The call site really uses connection(), and it closed what it opened.
    assert len(captured) == 1
    assert _is_closed(captured[0])


def test_ingest_parsed_document_rolls_back_when_the_write_path_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    source = tmp_path / "source.md"
    source.write_text("# 主动回忆\n\n主动回忆是提取练习。", encoding="utf-8", newline="\n")

    def fail_insert_pages(conn: sqlite3.Connection, rows: list[dict[str, object]]) -> None:
        raise RuntimeError("injected page insert failure")

    # insert_document already ran inside BEGIN IMMEDIATE at this point.
    monkeypatch.setattr(document_ingestion, "insert_pages", fail_insert_pages)

    with pytest.raises(RuntimeError) as caught:
        document_ingestion.ingest_parsed_document(
            _parsed_document(), source, db_path=db_path, data_dir=data_dir
        )

    assert str(caught.value) == "injected page insert failure"
    assert _raw_count(db_path, "documents") == 0
    assert _raw_count(db_path, "pages") == 0
    assert _raw_count(db_path, "chunks") == 0
    # The failure path also removes the half-written sidecars.
    assert not any((data_dir / "documents").iterdir())


def test_document_processor_cleanup_commits_and_closes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    init_database(db_path)
    raw = sqlite3.connect(db_path)
    try:
        raw.execute(
            "INSERT INTO documents (id, title, file_name, file_path, page_count,"
            " status, created_at, updated_at) VALUES ('doc-cleanup', 't', 'f.md',"
            " '/tmp/f.md', 1, 'parsed', 't', 't')"
        )
        raw.execute(
            "INSERT INTO pages (id, document_id, page_number, text, created_at)"
            " VALUES ('page-1', 'doc-cleanup', 1, 'text', 't')"
        )
        raw.execute(
            "INSERT INTO chunks (id, document_id, page_start, page_end, section,"
            " content, token_count, created_at) VALUES ('chunk-1', 'doc-cleanup',"
            " 1, 1, NULL, 'text', 1, 't')"
        )
        raw.commit()
    finally:
        raw.close()
    captured = _spy_on_connection(monkeypatch, document_processor, "storage_connection")

    document_processor._cleanup_ingested_document(
        db_path=db_path, data_dir=data_dir, document_id="doc-cleanup"
    )

    assert captured
    assert all(_is_closed(conn) for conn in captured)
    assert _raw_count(db_path, "documents") == 0
    assert _raw_count(db_path, "pages") == 0
    assert _raw_count(db_path, "chunks") == 0

def test_ai_learning_service_uses_the_closing_context_manager() -> None:
    # Its single call site binds `conn`, so it imports the manager under its own
    # name; this pins that the import is the closing context manager and not the
    # bare get_connection factory.
    from app.services import ai_learning_service

    assert ai_learning_service.connection is database.connection


# ---------------------------------------------------------------------------
# Migrated call sites (slice 3): recall/review/learning-unit/question/local
# ---------------------------------------------------------------------------

_TIMESTAMP = "2026-11-03T00:00:00+00:00"
_DOCUMENT_ID = "doc-conn"


def _fresh_database(tmp_path: Path) -> Path:
    path = tmp_path / "index" / "zhifan.sqlite3"
    init_database(path)
    return path


def _seed_pending_review_task(db_path: Path) -> str:
    """One current WeaknessItem plus its via-reconcile ReviewTask, both pending."""
    with database.get_connection(db_path) as conn:
        insert_document(
            conn,
            id=_DOCUMENT_ID,
            title="连接测试",
            file_name="conn.md",
            file_path="/tmp/conn.md",
            page_count=1,
            status="ready",
            created_at=_TIMESTAMP,
            updated_at=_TIMESTAMP,
            current_content_revision_id="rev-1",
        )
        insert_learning_unit(
            conn,
            id="lu-conn",
            document_id=_DOCUMENT_ID,
            title="单元",
            summary="摘要",
            key_points_json="[]",
            difficulties_json="[]",
            source_refs_json="[]",
            status="active",
            created_at=_TIMESTAMP,
            updated_at=_TIMESTAMP,
            content_revision_id="rev-1",
        )
        insert_question(
            conn,
            id="question-conn",
            learning_unit_id="lu-conn",
            type="concept_recall",
            stem="题目？",
            answer="答案",
            explanation="解释",
            source_refs_json="[]",
            difficulty=None,
            created_at=_TIMESTAMP,
        )
        insert_answer_attempt(
            conn,
            id="attempt-conn",
            question_id="question-conn",
            user_answer="错误答案",
            result="wrong",
            missing_points_json="[]",
            error_reason="错误原因",
            source_refs_json="[]",
            created_at=_TIMESTAMP,
        )
        insert_weakness_item(
            conn,
            id="weakness-conn",
            document_id=_DOCUMENT_ID,
            learning_unit_id="lu-conn",
            question_id="question-conn",
            attempt_id="attempt-conn",
            concept="概念",
            missing_point="遗漏点",
            error_reason="错误原因",
            source_refs_json="[]",
            review_status="pending",
            created_at=_TIMESTAMP,
            updated_at=_TIMESTAMP,
        )
        conn.commit()

    # 连接生命周期测试需要已有历史任务，不能依赖退役后的自动补建。
    from tests.legacy_review_fixtures import seed_task
    with database.get_connection(db_path) as conn:
        seed_task(conn, "weakness-conn")
        conn.commit()
    task = review_task_service.get_or_create_review_task("weakness-conn", db_path=db_path)
    assert task is not None
    return task.id


def _task_state(db_path: Path, task_id: str) -> tuple[str, object]:
    raw = sqlite3.connect(db_path)
    try:
        row = raw.execute(
            "SELECT status, started_at FROM review_tasks WHERE id = ?", (task_id,)
        ).fetchone()
    finally:
        raw.close()
    assert row is not None
    return (str(row[0]), row[1])


def test_review_task_start_commits_and_closes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = _fresh_database(tmp_path)
    task_id = _seed_pending_review_task(db_path)
    captured = _spy_on_connection(monkeypatch, review_task_service)

    # start 对历史任务拒绝，也必须释放事务和连接，逐字段保持业务行。
    from tests.legacy_review_fixtures import snapshot
    before = snapshot(db_path)
    with pytest.raises(review_task_service.LegacyWeaknessReviewTaskReadOnlyError):
        review_task_service.start_review_task(task_id, db_path=db_path)

    assert _task_state(db_path, task_id) == ("pending", None)
    assert snapshot(db_path) == before
    assert len(captured) == 1
    assert _is_closed(captured[0])


def test_review_task_start_rolls_back_when_the_body_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = _fresh_database(tmp_path)
    task_id = _seed_pending_review_task(db_path)
    captured = _spy_on_connection(monkeypatch, review_task_service)
    real_get_review_task = review_task_service.get_review_task
    calls = {"count": 0}

    def fail_after_the_update(conn, review_task_id):
        calls["count"] += 1
        # 状态更新路径已冻结；在事务内的加载点注入真实写入后异常，仍验证完整回滚。
        assert conn.in_transaction is True
        conn.execute("UPDATE review_tasks SET status='in_progress', started_at='injected' WHERE id=?", (review_task_id,))
        assert real_get_review_task(conn, review_task_id)["status"] == "in_progress"
        raise RuntimeError("injected post-write failure")

    # 加载点的真实写入必须随异常回滚，不能泄漏连接或部分状态。
    monkeypatch.setattr(review_task_service, "get_review_task", fail_after_the_update)

    with pytest.raises(RuntimeError) as caught:
        review_task_service.start_review_task(task_id, db_path=db_path)

    assert str(caught.value) == "injected post-write failure"
    assert calls["count"] == 1
    # The whole BEGIN IMMEDIATE transaction rolled back and the connection closed.
    assert _task_state(db_path, task_id) == ("pending", None)
    assert captured
    assert _is_closed(captured[0])


def test_local_retrieval_shadowed_connection_name_executes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = _fresh_database(tmp_path)
    with database.get_connection(db_path) as conn:
        insert_document(
            conn,
            id=_DOCUMENT_ID,
            title="检索测试",
            file_name="retrieval.md",
            file_path="/tmp/retrieval.md",
            page_count=1,
            status="ready",
            created_at=_TIMESTAMP,
            updated_at=_TIMESTAMP,
            current_content_revision_id="rev-1",
        )
        chunks = [
            {
                "id": f"{_DOCUMENT_ID}-chunk-1",
                "document_id": _DOCUMENT_ID,
                "page_start": 1,
                "page_end": 1,
                "section": None,
                "content": "Machine learning models learn patterns from data.",
                "token_count": 8,
                "created_at": _TIMESTAMP,
            }
        ]
        insert_chunks(conn, chunks)
        insert_chunks_fts(conn, chunks)
        conn.commit()

    # The module aliases the manager precisely because `connection` is the
    # with-target; the plain name is therefore absent from its namespace.
    assert local_retrieval.storage_connection is database.connection
    assert not hasattr(local_retrieval, "connection")

    captured = _spy_on_connection(monkeypatch, local_retrieval, "storage_connection")

    results = local_retrieval.search_chunks("machine learning", db_path=db_path)

    # The `with ... as connection:` site runs without UnboundLocalError.
    assert [result.chunk_id for result in results] == [f"{_DOCUMENT_ID}-chunk-1"]
    assert len(captured) == 1
    assert _is_closed(captured[0])


# ---------------------------------------------------------------------------
# Slice 2 audit follow-up: service-level rollback regressions
# ---------------------------------------------------------------------------


def test_document_processor_cleanup_rolls_back_when_a_delete_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    init_database(db_path)
    raw = sqlite3.connect(db_path)
    try:
        raw.execute(
            "INSERT INTO documents (id, title, file_name, file_path, page_count,"
            " status, created_at, updated_at) VALUES ('doc-cleanup', 't', 'f.md',"
            " '/tmp/f.md', 1, 'parsed', 't', 't')"
        )
        raw.execute(
            "INSERT INTO pages (id, document_id, page_number, text, created_at)"
            " VALUES ('page-1', 'doc-cleanup', 1, 'text', 't')"
        )
        raw.execute(
            "INSERT INTO chunks (id, document_id, page_start, page_end, section,"
            " content, token_count, created_at) VALUES ('chunk-1', 'doc-cleanup',"
            " 1, 1, NULL, 'text', 1, 't')"
        )
        raw.execute(
            "INSERT INTO chunks_fts (chunk_id, document_id, content)"
            " VALUES ('chunk-1', 'doc-cleanup', 'text')"
        )
        # The cleanup deletes chunks_fts, then chunks, then pages, then documents;
        # aborting on the second statement proves the first one rolls back too.
        raw.execute(
            "CREATE TRIGGER reject_chunk_delete BEFORE DELETE ON chunks"
            " BEGIN SELECT RAISE(ABORT, 'injected delete failure'); END"
        )
        raw.commit()
    finally:
        raw.close()
    captured = _spy_on_connection(monkeypatch, document_processor, "storage_connection")

    with pytest.raises(sqlite3.IntegrityError, match="injected delete failure"):
        document_processor._cleanup_ingested_document(
            db_path=db_path, data_dir=data_dir, document_id="doc-cleanup"
        )

    # A separate connection still sees the complete original data, including the
    # chunks_fts row whose DELETE already ran inside the rolled-back transaction.
    assert _raw_count(db_path, "documents") == 1
    assert _raw_count(db_path, "pages") == 1
    assert _raw_count(db_path, "chunks") == 1
    assert _raw_count(db_path, "chunks_fts") == 1
    assert captured
    assert all(_is_closed(conn) for conn in captured)


def test_ai_learning_generation_rolls_back_when_the_write_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Reuse the ai-learning fixtures without their module's autouse isolation, so
    # apply the same isolation here: otherwise the upload would target the
    # repository database instead of tmp_path.
    from tests.test_ai_learning_tasks import setup as ai_setup

    data_root = tmp_path / "data"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_root)
    monkeypatch.setattr(
        database,
        "get_default_database_path",
        lambda: data_root / "index" / "zhifan.sqlite3",
    )
    for name in (
        "DEEPSEEK_API_KEY",
        "ZHIFAN_LLM_API_KEY",
        "ZHIFAN_LLM_ENABLED",
        "ZHIFAN_DESKTOP_MODE",
    ):
        monkeypatch.delenv(name, raising=False)

    _, document_id, unit, _, _ = ai_setup(tmp_path, monkeypatch)
    db_path = database.get_default_database_path()
    questions_before = _raw_count(db_path, "questions")
    review_tasks_before = _raw_count(db_path, "review_tasks")
    captured = _spy_on_connection(monkeypatch, ai_learning_service)

    failure = RuntimeError("injected write failure")

    def fail_save_questions(conn, questions):
        raise failure

    # The only write stage after BEGIN IMMEDIATE; the candidate checks already
    # passed with the mock model, so this is the first persistence attempt.
    monkeypatch.setattr(
        question_service, "save_questions_in_connection", fail_save_questions
    )

    with pytest.raises(RuntimeError) as caught:
        ai_learning_service.generate_ai_tasks(document_id, unit.id, db_path=db_path)

    assert caught.value is failure
    assert _raw_count(db_path, "questions") == questions_before
    assert _raw_count(db_path, "review_tasks") == review_tasks_before
    assert len(captured) == 1
    assert _is_closed(captured[0])
