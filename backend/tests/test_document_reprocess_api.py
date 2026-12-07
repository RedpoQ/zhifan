from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest

from tests.model_support import use_stub_model
from fastapi.testclient import TestClient

from app.main import app
from app.services import document_ingestion
from app.storage import database
from app.storage.history import sidecar_directory

@pytest.fixture(autouse=True)
def _stub_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests are about persistence/answer flow, not model availability."""
    use_stub_model(monkeypatch)


client = TestClient(app)


@pytest.fixture(autouse=True)
def _patch_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    database.init_database(db_path)


def _xml_escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _docx_bytes(*, heading_style: str = "Heading1", heading_text: str, body_text: str) -> bytes:
    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:body>'
        f'<w:p><w:pPr><w:pStyle w:val="{heading_style}"/></w:pPr><w:r><w:t>{_xml_escape(heading_text)}</w:t></w:r></w:p>'
        f'<w:p><w:r><w:t>{_xml_escape(body_text)}</w:t></w:r></w:p>'
        '<w:sectPr/>'
        "</w:body>"
        "</w:document>"
    )
    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/></w:style>'
        "</w:styles>"
    )
    core_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/">'
        "<dc:title></dc:title>"
        "</cp:coreProperties>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles.main+xml"/>'
        '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
        "</Types>"
    )
    rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
        "</Relationships>"
    )

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", rels_xml)
        archive.writestr("docProps/core.xml", core_xml)
        archive.writestr("word/document.xml", document_xml)
        archive.writestr("word/styles.xml", styles_xml)
    return buffer.getvalue()


def _upload_docx(
    file_name: str,
    heading_text: str,
    body_text: str,
    *,
    title: str | None = None,
) -> str:
    response = client.post(
        "/api/documents/upload",
        files={
            "file": (
                file_name,
                _docx_bytes(heading_text=heading_text, body_text=body_text),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
        data={"title": title if title is not None else Path(file_name).stem},
    )
    assert response.status_code == 200
    return str(response.json()["documentId"])


def _upload_markdown(file_name: str, title: str) -> str:
    response = client.post(
        "/api/documents/upload",
        files={
            "file": (
                file_name,
                b"# Reprocess identity\n\nThis note has enough text to create a chunk.",
                "text/markdown",
            )
        },
        data={"title": title},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["fileName"] == file_name
    assert body["title"] == title
    return str(body["documentId"])


def _document_identity(document_id: str) -> tuple[str, str, str]:
    db_path = database.get_default_database_path()
    with database.get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT id, title, file_name FROM documents WHERE id = ?;",
            (document_id,),
        ).fetchone()

    assert row is not None
    return str(row["id"]), str(row["title"]), str(row["file_name"])


def _learning_state_snapshot(document_id: str) -> dict[str, object]:
    db_path = database.get_default_database_path()
    with database.get_connection(db_path) as conn:
        document = conn.execute(
            "SELECT id, title, file_name, status, page_count, current_content_revision_id FROM documents WHERE id = ?;",
            (document_id,),
        ).fetchone()
        units = conn.execute(
            "SELECT id, title, status FROM learning_units WHERE document_id = ? ORDER BY id;",
            (document_id,),
        ).fetchall()
        questions = conn.execute(
            """
            SELECT q.id, q.learning_unit_id, q.stem
            FROM questions q
            JOIN learning_units lu ON lu.id = q.learning_unit_id
            WHERE lu.document_id = ?
            ORDER BY q.id;
            """,
            (document_id,),
        ).fetchall()
        attempts = conn.execute(
            """
            SELECT a.id, a.question_id, a.result
            FROM answer_attempts a
            JOIN questions q ON q.id = a.question_id
            JOIN learning_units lu ON lu.id = q.learning_unit_id
            WHERE lu.document_id = ?
            ORDER BY a.id;
            """,
            (document_id,),
        ).fetchall()
        weaknesses = conn.execute(
            "SELECT id, learning_unit_id, question_id, attempt_id, review_status FROM weakness_items WHERE document_id = ? ORDER BY id;",
            (document_id,),
        ).fetchall()
        reviews = conn.execute(
            "SELECT id, weakness_item_id, learning_unit_id, question_id, source_attempt_id, status FROM review_tasks WHERE document_id = ? ORDER BY id;",
            (document_id,),
        ).fetchall()
        review_validation_attempts = conn.execute(
            """
            SELECT rva.answer_attempt_id, rva.review_task_id, rva.idempotency_key,
                   rva.result, rva.created_at
            FROM review_validation_attempts rva
            JOIN review_tasks rt ON rt.id = rva.review_task_id
            WHERE rt.document_id = ?
            ORDER BY rva.answer_attempt_id;
            """,
            (document_id,),
        ).fetchall()
        chunks = conn.execute(
            "SELECT id, page_start, page_end, content FROM chunks WHERE document_id = ? ORDER BY id;",
            (document_id,),
        ).fetchall()

    def _rows(rows: list) -> list[tuple[object, ...]]:
        return [tuple(row) for row in rows]

    return {
        "document": tuple(document) if document is not None else None,
        "units": _rows(units),
        "questions": _rows(questions),
        "attempts": _rows(attempts),
        "weaknesses": _rows(weaknesses),
        "reviews": _rows(reviews),
        "reviewValidationAttempts": _rows(review_validation_attempts),
        "chunks": _rows(chunks),
    }


def _sidecar_bytes(document_id: str) -> dict[str, bytes]:
    document_dir = database.get_default_data_dir() / "documents" / document_id
    with database.get_connection(database.get_default_database_path()) as conn:
        revision = conn.execute("SELECT current_content_revision_id FROM documents WHERE id = ?", (document_id,)).fetchone()[0]
    directory = sidecar_directory(document_dir, revision)
    return {
        name: (directory / name).read_bytes()
        for name in ("metadata.json", "pages.jsonl", "chunks.jsonl")
    }


def _generate_units(document_id: str) -> list[dict[str, object]]:
    response = client.post(f"/api/documents/{document_id}/generate-learning-units")
    assert response.status_code == 200
    return list(response.json()["units"])


def _generate_questions(learning_unit_id: str) -> list[dict[str, object]]:
    response = client.post(f"/api/learning-units/{learning_unit_id}/generate-questions")
    assert response.status_code == 200
    return list(response.json()["questions"])


def _answer_wrong(question_id: str) -> None:
    """Seed old persisted failure for history-retention tests, not current grading.

    The fixture writes Attempt/WeaknessItem facts directly, so the ReviewTask it
    would own in production is materialized explicitly here (reads no longer
    repair missing tasks).
    """
    from app.services.review_task_service import get_or_create_review_task
    from tests.historical_performance import seed_historical_performance

    seeded = seed_historical_performance(
        question_id, "错误答案", db_path=database.get_default_database_path()
    )
    assert seeded.weakness_item_id
    # 重处理验证历史保留；队列退役后需显式插入旧任务。
    from tests.legacy_review_fixtures import seed_task
    with database.get_connection(database.get_default_database_path()) as conn:
        task_id = seed_task(conn, seeded.weakness_item_id)
        conn.commit()
    task = get_or_create_review_task(
        seeded.weakness_item_id, db_path=database.get_default_database_path()
    )
    assert task is not None
    assert task.id == task_id


def test_reprocess_leaves_pending_startup_work_alone() -> None:
    db_path = database.get_default_database_path()
    document_id = _upload_markdown("reprocess.md", "Titles stay stable")
    # A missing checksum is valid legacy ledger data. Only startup backfills it.
    with database.connection(db_path) as conn:
        conn.execute("UPDATE schema_migrations SET checksum = NULL WHERE version = '0001_baseline'")

    response = client.post(f"/api/documents/{document_id}/reprocess")

    assert response.status_code == 200, response.text
    with database.readonly_connection(db_path) as conn:
        row = conn.execute("SELECT checksum FROM schema_migrations WHERE version = '0001_baseline'").fetchone()
        assert row["checksum"] is None


def test_reprocess_never_creates_learning_units() -> None:
    """#414 / #396: reprocessing rebuilds readable text only.

    Import produces material without teaching state, so a reprocess of an
    unorganized document must not invent chapters for it either. The import and
    the reprocess path answer the same way.
    """

    document_id = _upload_markdown("unorganized.md", "未组织的资料")
    assert client.get(f"/api/documents/{document_id}/learning-units").json()["total"] == 0

    response = client.post(f"/api/documents/{document_id}/reprocess")

    assert response.status_code == 200
    body = response.json()
    assert body["chunksCount"] >= 1
    assert body["learningUnitsCount"] == 0
    assert body["learningUnitTitles"] == []
    assert client.get(f"/api/documents/{document_id}/learning-units").json()["total"] == 0
    with database.get_connection(database.get_default_database_path()) as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM learning_units WHERE document_id = ?;",
                (document_id,),
            ).fetchone()[0]
            == 0
        )


def test_reprocess_keeps_the_readers_chapters_as_they_are() -> None:
    """#414: an organized document keeps its chapters, count, order and wording.

    The chapter rows are not regenerated, rewritten or re-anchored; they keep the
    revision they were built from, which is retained, so they stay readable.
    """

    document_id = _upload_docx(
        "granularity.docx",
        "一、总体复习策略",
        "先梳理章节，再按重点概念完成回忆训练。" * 3,
    )
    organized = _generate_units(document_id)
    assert organized
    before = [(str(unit["id"]), str(unit["title"])) for unit in organized]

    response = client.post(f"/api/documents/{document_id}/reprocess")

    assert response.status_code == 200
    body = response.json()
    assert body["learningUnitsCount"] == len(before)
    assert body["learningUnitTitles"] == [title for _unit_id, title in before]
    assert body["retainedCounts"]["learningUnits"] == len(before)
    with database.get_connection(database.get_default_database_path()) as conn:
        rows = conn.execute(
            "SELECT id, title FROM learning_units WHERE document_id = ? ORDER BY id;",
            (document_id,),
        ).fetchall()
    assert [(str(row["id"]), str(row["title"])) for row in rows] == before
    # The chapter still reads from the revision it was built from.
    reading = client.get(f"/api/documents/{document_id}/learning-units/{before[0][0]}/reading")
    assert reading.status_code == 200, reading.text
    assert reading.json()["status"] == "RESOLVED"


def test_reprocess_preserves_markdown_identity_and_regenerates_learning_units() -> None:
    document_id = _upload_markdown("notes.md", "自定义 Markdown 标题")
    original_identity = _document_identity(document_id)
    _generate_units(document_id)

    response = client.post(f"/api/documents/{document_id}/reprocess")

    assert response.status_code == 200
    body = response.json()
    assert body["documentId"] == document_id
    assert body["chunksCount"] >= 1
    assert body["learningUnitsCount"] >= 1
    assert body["deletedCounts"]["chunks"] >= 1
    assert body["deletedCounts"]["learningUnits"] == 0
    assert body["retainedCounts"]["learningUnits"] >= 1
    assert _document_identity(document_id) == original_identity
    assert original_identity == (document_id, "自定义 Markdown 标题", "notes.md")


def test_reprocess_rebuilds_current_content_and_keeps_the_readers_chapters() -> None:
    """#414: the dirty title of an existing chapter is *kept*, not regenerated.

    Before #414 a reprocess threw the chapters away and generated fresh ones, so a
    bad title silently disappeared. Reprocessing now rebuilds readable material
    only: the chapter, its title and its history survive, and the corrected title
    is the reader's job, not the reprocess's.
    """
    document_id = _upload_docx(
        "dirty-outline.docx",
        "一、总体复习策略",
        "先梳理章节，再按重点概念完成回忆训练。",
        title="保留的 DOCX 标题",
    )
    original_identity = _document_identity(document_id)
    units = _generate_units(document_id)
    questions = _generate_questions(str(units[0]["id"]))
    _answer_wrong(str(questions[0]["id"]))
    review_tasks_response = client.get(f"/api/documents/{document_id}/review-tasks")
    assert review_tasks_response.status_code == 200
    assert review_tasks_response.json()["total"] >= 1

    db_path = database.get_default_database_path()
    with database.get_connection(db_path) as conn:
        conn.execute(
            "UPDATE learning_units SET title = ? WHERE id = ?;",
            ("CHAIN_APPROX_SIMPLE", str(units[0]["id"])),
        )
        conn.commit()

    response = client.post(f"/api/documents/{document_id}/reprocess")

    assert response.status_code == 200
    body = response.json()
    assert body["documentId"] == document_id
    assert body["chunksCount"] >= 1
    assert body["learningUnitsCount"] >= 1
    assert body["deletedCounts"]["learningUnits"] == 0
    assert body["retainedCounts"]["learningUnits"] >= 1
    assert body["deletedCounts"]["questions"] == 0
    assert body["retainedCounts"]["questions"] >= 1
    assert body["deletedCounts"]["answerAttempts"] == 0
    assert body["retainedCounts"]["answerAttempts"] >= 1
    assert body["deletedCounts"]["weaknessItems"] == 0
    assert body["retainedCounts"]["weaknessItems"] >= 1
    assert body["deletedCounts"]["reviewTasks"] == 0
    assert body["retainedCounts"]["reviewTasks"] >= 1
    # The chapter keeps the title the reader's document has, never a rebuild.
    assert body["learningUnitTitles"] == ["CHAIN_APPROX_SIMPLE"]
    assert _document_identity(document_id) == original_identity
    assert original_identity == (document_id, "保留的 DOCX 标题", "dirty-outline.docx")

    with database.get_connection(db_path) as conn:
        unit_titles = [
            # #414: chapters keep the revision they were built from (reprocessing
            # no longer regenerates them), so they are read without that filter.
            row["title"]
            for row in conn.execute(
                "SELECT title FROM learning_units WHERE document_id = ? ORDER BY id;",
                (document_id,),
            ).fetchall()
        ]
        question_count = conn.execute(
            """
            SELECT COUNT(*) AS cnt
            FROM questions q
            JOIN learning_units lu ON lu.id = q.learning_unit_id
            WHERE lu.document_id = ?;
            """,
            (document_id,),
        ).fetchone()["cnt"]
        attempt_count = conn.execute(
            """
            SELECT COUNT(*) AS cnt
            FROM answer_attempts a
            JOIN questions q ON q.id = a.question_id
            JOIN learning_units lu ON lu.id = q.learning_unit_id
            WHERE lu.document_id = ?;
            """,
            (document_id,),
        ).fetchone()["cnt"]
        weakness_count = conn.execute(
            "SELECT COUNT(*) AS cnt FROM weakness_items WHERE document_id = ?;",
            (document_id,),
        ).fetchone()["cnt"]
        review_task_count = conn.execute(
            "SELECT COUNT(*) AS cnt FROM review_tasks WHERE document_id = ?;",
            (document_id,),
        ).fetchone()["cnt"]

    assert unit_titles == body["learningUnitTitles"]
    assert question_count == len(questions)
    assert attempt_count == 1
    assert weakness_count >= 1
    assert review_task_count >= 1
    # #414 keeps the chapter rows untouched, so they still carry the revision they
    # were built from. The current-revision views are unchanged by that: they list
    # the chapters of the document's current revision, and reprocessing created none.
    assert client.get(f"/api/documents/{document_id}/weakness-items").json()["total"] == 0
    assert client.get(f"/api/documents/{document_id}/review-tasks").json()["total"] == 0
    assert client.post(f"/api/questions/{questions[0]['id']}/answer", json={"answer": "新答案"}).status_code == 409
    with database.get_connection(db_path) as conn:
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert unit_titles == ["CHAIN_APPROX_SIMPLE"]


def test_reprocess_sidecar_failure_preserves_learning_chain_and_can_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document_id = _upload_docx(
        "sidecar-retry.docx",
        "一、状态一致性",
        "重新处理失败时，旧学习数据必须保持可恢复。" * 4,
    )
    units = _generate_units(document_id)
    questions = _generate_questions(str(units[0]["id"]))
    _answer_wrong(str(questions[0]["id"]))
    review_tasks_response = client.get(f"/api/documents/{document_id}/review-tasks")
    assert review_tasks_response.status_code == 200
    assert review_tasks_response.json()["total"] >= 1

    before_state = _learning_state_snapshot(document_id)
    before_sidecars = _sidecar_bytes(document_id)
    original_writer = document_ingestion._write_document_sidecars

    def fail_sidecar_write(*args: object, **kwargs: object) -> None:
        raise OSError("模拟 sidecar 写入失败")

    monkeypatch.setattr(document_ingestion, "_write_document_sidecars", fail_sidecar_write)
    failed = client.post(f"/api/documents/{document_id}/reprocess")

    assert failed.status_code == 422
    assert failed.json()["detail"]["code"] == "REPROCESS_FAILED"
    assert _learning_state_snapshot(document_id) == before_state
    assert _sidecar_bytes(document_id) == before_sidecars
    assert before_state["reviews"]

    document_dir = database.get_default_data_dir() / "documents" / document_id
    assert list(document_dir.glob(".*.tmp")) == []
    assert list(document_dir.glob(".*.bak")) == []

    monkeypatch.setattr(document_ingestion, "_write_document_sidecars", original_writer)
    retried = client.post(f"/api/documents/{document_id}/reprocess")

    assert retried.status_code == 200
    assert retried.json()["documentId"] == document_id
    assert retried.json()["learningUnitsCount"] >= 1


def test_reprocess_late_write_failure_rolls_back_old_learning_chain_and_can_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document_id = _upload_docx(
        "learning-unit-retry.docx",
        "二、短事务",
        "LearningUnit 保存失败时，SQLite 必须回滚到旧学习链。" * 4,
    )
    units = _generate_units(document_id)
    questions = _generate_questions(str(units[0]["id"]))
    _answer_wrong(str(questions[0]["id"]))
    review_tasks_response = client.get(f"/api/documents/{document_id}/review-tasks")
    assert review_tasks_response.status_code == 200
    assert review_tasks_response.json()["total"] >= 1
    task = review_tasks_response.json()["tasks"][0]
    task_id = str(task["id"])
    # 冻结前验证记录用种子构造，以保留原来的完整学习链回滚断言。
    from tests.legacy_review_fixtures import seed_validation
    seed_validation(database.get_default_database_path(), task_id,
                    answer="真实流程概念包含完整定义和适用条件",
                    key="reprocess-rollback-validation-001")
    validated = client.post(
        f"/api/review-tasks/{task_id}/validate",
        json={
            "answer": "真实流程概念包含完整定义和适用条件",
            "idempotencyKey": "reprocess-rollback-validation-001",
        },
    )
    assert validated.status_code == 200
    assert validated.json()["replayed"] is True
    assert validated.json()["attemptId"] == f"{task_id}-reprocess-rollback-validation-001"

    before_state = _learning_state_snapshot(document_id)
    before_sidecars = _sidecar_bytes(document_id)
    assert before_state["reviews"]
    assert before_state["reviewValidationAttempts"]
    original_save_learning_units = document_ingestion.learning_unit_service.save_learning_units
    original_write_fts = document_ingestion.insert_chunks_fts

    def fail_late_write(*args: object, **kwargs: object) -> None:
        raise RuntimeError("模拟重解析事务末段写入失败")

    # #414: the reprocess no longer writes chapters, so the late write that must
    # stay atomic with the rebuilt chunks is the search index. Same assertion: a
    # failure there rolls the whole operation back and a retry works.
    monkeypatch.setattr(document_ingestion, "insert_chunks_fts", fail_late_write)
    failed = client.post(f"/api/documents/{document_id}/reprocess")

    assert failed.status_code == 422
    assert failed.json()["detail"]["code"] == "REPROCESS_FAILED"
    assert _learning_state_snapshot(document_id) == before_state

    assert _sidecar_bytes(document_id) == before_sidecars

    monkeypatch.setattr(
        document_ingestion.learning_unit_service,
        "save_learning_units",
        original_save_learning_units,
    )
    monkeypatch.setattr(document_ingestion, "insert_chunks_fts", original_write_fts)
    retried = client.post(f"/api/documents/{document_id}/reprocess")

    assert retried.status_code == 200
    assert retried.json()["documentId"] == document_id
    assert retried.json()["learningUnitsCount"] >= 1


def test_reprocess_sidecar_publish_failure_restores_original_files(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document_id = _upload_docx(
        "sidecar-publish-retry.docx",
        "三、发布恢复",
        "sidecar 发布中途失败时必须恢复原文件。" * 4,
    )
    units = _generate_units(document_id)
    questions = _generate_questions(str(units[0]["id"]))
    _answer_wrong(str(questions[0]["id"]))
    review_tasks_response = client.get(f"/api/documents/{document_id}/review-tasks")
    assert review_tasks_response.status_code == 200
    assert review_tasks_response.json()["total"] >= 1

    before_state = _learning_state_snapshot(document_id)
    assert before_state["reviews"]
    before_sidecars = _sidecar_bytes(document_id)
    original_replace = document_ingestion.os.replace
    temp_publish_count = 0

    def fail_candidate_publish(source: object, destination: object) -> None:
        nonlocal temp_publish_count
        if Path(source).suffix == ".tmp":
            temp_publish_count += 1
            if temp_publish_count == 1:
                raise OSError("模拟 sidecar 发布失败")
        original_replace(source, destination)

    monkeypatch.setattr(document_ingestion.os, "replace", fail_candidate_publish)
    failed = client.post(f"/api/documents/{document_id}/reprocess")

    assert failed.status_code == 422
    assert failed.json()["detail"]["code"] == "REPROCESS_FAILED"
    assert temp_publish_count == 1
    assert _learning_state_snapshot(document_id) == before_state
    assert _sidecar_bytes(document_id) == before_sidecars

    document_dir = database.get_default_data_dir() / "documents" / document_id
    assert list(document_dir.glob(".*.tmp")) == []
    assert list(document_dir.glob(".*.bak")) == []

    monkeypatch.setattr(document_ingestion.os, "replace", original_replace)
    retried = client.post(f"/api/documents/{document_id}/reprocess")

    assert retried.status_code == 200
    assert retried.json()["documentId"] == document_id
    assert retried.json()["learningUnitsCount"] >= 1


def test_reprocess_no_chunks_preserves_existing_state_and_sidecars(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document_id = _upload_docx(
        "no-chunks-retry.docx",
        "四、无 chunk 回退",
        "没有可学习 chunk 时不能破坏已有学习数据。" * 4,
    )
    units = _generate_units(document_id)
    questions = _generate_questions(str(units[0]["id"]))
    _answer_wrong(str(questions[0]["id"]))
    review_tasks_response = client.get(f"/api/documents/{document_id}/review-tasks")
    assert review_tasks_response.status_code == 200
    assert review_tasks_response.json()["total"] >= 1

    before_state = _learning_state_snapshot(document_id)
    before_sidecars = _sidecar_bytes(document_id)
    original_chunk_builder = document_ingestion._build_chunk_rows

    monkeypatch.setattr(
        document_ingestion,
        "_build_chunk_rows",
        lambda *args: [],
    )
    failed = client.post(f"/api/documents/{document_id}/reprocess")

    assert failed.status_code == 422
    assert failed.json()["detail"]["code"] == "NO_CHUNKS"
    assert _learning_state_snapshot(document_id) == before_state
    assert _sidecar_bytes(document_id) == before_sidecars

    document_dir = database.get_default_data_dir() / "documents" / document_id
    assert list(document_dir.glob(".*.tmp")) == []
    assert list(document_dir.glob(".*.bak")) == []

    monkeypatch.setattr(document_ingestion, "_build_chunk_rows", original_chunk_builder)
    retried = client.post(f"/api/documents/{document_id}/reprocess")

    assert retried.status_code == 200
    assert retried.json()["documentId"] == document_id
    assert retried.json()["learningUnitsCount"] >= 1


def test_reprocess_does_not_change_other_documents() -> None:
    first_document_id = _upload_docx(
        "first.docx",
        "第一章 图像处理基础",
        "图像由像素组成。",
    )
    second_document_id = _upload_docx(
        "second.docx",
        "第二章 网络基础",
        "HTTP 与 DNS 都会出现在正文中。",
    )

    _generate_units(first_document_id)
    second_units = _generate_units(second_document_id)

    db_path = database.get_default_database_path()
    with database.get_connection(db_path) as conn:
        before_titles = [
            row["title"]
            for row in conn.execute(
                "SELECT title FROM learning_units WHERE document_id = ? ORDER BY id ASC;",
                (second_document_id,),
            ).fetchall()
        ]

    response = client.post(f"/api/documents/{first_document_id}/reprocess")

    assert response.status_code == 200
    with database.get_connection(db_path) as conn:
        after_titles = [
            row["title"]
            for row in conn.execute(
                "SELECT title FROM learning_units WHERE document_id = ? ORDER BY id ASC;",
                (second_document_id,),
            ).fetchall()
        ]

    assert before_titles == after_titles
    assert before_titles == [str(unit["title"]) for unit in second_units]


def test_reprocess_returns_clear_error_when_source_file_missing() -> None:
    document_id = _upload_docx(
        "missing-source.docx",
        "第三章 特征提取",
        "SIFT 特征点检测使用高斯差分金字塔。",
    )

    db_path = database.get_default_database_path()
    with database.get_connection(db_path) as conn:
        document_row = conn.execute(
            "SELECT file_path FROM documents WHERE id = ?;",
            (document_id,),
        ).fetchone()

    assert document_row is not None
    Path(document_row["file_path"]).unlink()

    response = client.post(f"/api/documents/{document_id}/reprocess")

    assert response.status_code == 409
    body = response.json()
    assert body["detail"]["code"] == "SOURCE_FILE_MISSING"
    assert "原始上传文件不存在" in body["detail"]["message"]
