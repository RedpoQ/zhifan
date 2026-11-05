import json
import shutil
from pathlib import Path

import fitz

from app.services import process_pdf_document
from app.services.document_ingestion import IngestedDocument
from app.storage import get_connection, init_database


def _create_pdf(
    file_path: Path,
    page_texts: list[str],
    *,
    title: str | None = None,
) -> Path:
    document = fitz.open()
    if title is not None:
        document.set_metadata({"title": title})

    for text in page_texts:
        page = document.new_page()
        if text:
            page.insert_text((72, 72), text)

    document.save(file_path)
    document.close()
    return file_path


def test_process_pdf_document_succeeds_and_marks_document_ready(tmp_path: Path) -> None:
    pdf_path = _create_pdf(
        tmp_path / "process.pdf",
        [
            "第一页内容。",
            "第二页内容。" + ("用于切块的文本" * 60),
        ],
        title="原始标题",
    )
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"

    result = process_pdf_document(
        pdf_path,
        db_path=db_path,
        data_dir=data_dir,
        title="覆盖标题",
    )

    assert result.status == "ready"
    assert result.document_id is not None
    assert result.title == "覆盖标题"
    assert result.file_name == "process.pdf"
    assert result.page_count == 2
    assert result.chunk_count > 0
    assert result.error_message is None

    with get_connection(db_path) as connection:
        document_row = connection.execute(
            "SELECT id, title, status FROM documents WHERE id = ?;",
            (result.document_id,),
        ).fetchone()
        chunk_count_row = connection.execute(
            "SELECT COUNT(*) AS count FROM chunks WHERE document_id = ?;",
            (result.document_id,),
        ).fetchone()

    assert document_row is not None
    assert document_row["title"] == "覆盖标题"
    assert document_row["status"] == "ready"
    assert chunk_count_row is not None
    assert chunk_count_row["count"] == result.chunk_count

    metadata_path = data_dir / "documents" / result.document_id / "metadata.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    assert metadata["status"] == "ready"
    assert data_dir.is_relative_to(tmp_path)


def test_process_pdf_document_returns_failed_for_missing_file(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"

    result = process_pdf_document(
        tmp_path / "missing.pdf",
        db_path=db_path,
        data_dir=data_dir,
    )

    assert result.status == "failed"
    assert result.document_id is None
    assert result.chunk_count == 0
    assert result.error_message is not None
    assert not db_path.exists()


def test_process_pdf_document_returns_failed_for_non_pdf_suffix(tmp_path: Path) -> None:
    text_path = tmp_path / "notes.txt"
    text_path.write_text("not a pdf", encoding="utf-8", newline="\n")
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"

    result = process_pdf_document(
        text_path,
        db_path=db_path,
        data_dir=data_dir,
    )

    assert result.status == "failed"
    assert result.document_id is None
    assert result.file_name == "notes.txt"
    assert "不支持的文件格式" in (result.error_message or "")
    assert not db_path.exists()


def test_process_pdf_document_returns_failed_for_empty_text_pdf(tmp_path: Path) -> None:
    pdf_path = _create_pdf(tmp_path / "empty.pdf", ["", ""])
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"

    result = process_pdf_document(
        pdf_path,
        db_path=db_path,
        data_dir=data_dir,
    )

    assert result.status == "failed"
    assert result.document_id is None
    assert "没有可提取文本" in (result.error_message or "")
    assert not db_path.exists()


def test_process_pdf_document_cleans_up_when_ingestion_returns_no_chunks(
    tmp_path: Path,
    monkeypatch,
) -> None:
    from app.services import document_processor

    pdf_path = _create_pdf(tmp_path / "edge.pdf", ["这里其实有文本。"])
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    init_database(db_path)

    def fake_ingest(parsed_doc, source_pdf_path, db_path=None, data_dir=None):
        document_id = "doc_fake"
        document_dir = Path(data_dir) / "documents" / document_id
        document_dir.mkdir(parents=True, exist_ok=False)
        (document_dir / "metadata.json").write_text(
            json.dumps(
                {
                    "documentId": document_id,
                    "title": parsed_doc.title,
                    "fileName": parsed_doc.fileName,
                    "pageCount": parsed_doc.pageCount,
                    "status": "parsed",
                },
                ensure_ascii=False,
            ),
            encoding="utf-8", newline="\n",
        )

        with get_connection(Path(db_path)) as connection:
            connection.execute(
                """
                INSERT INTO documents (
                  id, title, file_name, file_path, page_count, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    document_id,
                    parsed_doc.title,
                    parsed_doc.fileName,
                    str(source_pdf_path),
                    parsed_doc.pageCount,
                    "parsed",
                    "2026-06-07T00:00:00+00:00",
                    "2026-06-07T00:00:00+00:00",
                ),
            )
            connection.commit()

        return IngestedDocument(
            documentId=document_id,
            title=parsed_doc.title,
            fileName=parsed_doc.fileName,
            pageCount=parsed_doc.pageCount,
            pageCountWritten=parsed_doc.pageCount,
            chunkCount=0,
            status="parsed",
        )

    monkeypatch.setattr(document_processor, "ingest_parsed_document", fake_ingest)

    result = process_pdf_document(
        pdf_path,
        db_path=db_path,
        data_dir=data_dir,
    )

    assert result.status == "failed"
    assert result.document_id is None
    assert result.chunk_count == 0
    assert "未生成任何可入库 chunk" in (result.error_message or "")

    with get_connection(db_path) as connection:
        row = connection.execute(
            "SELECT COUNT(*) AS count FROM documents WHERE id = ?;",
            ("doc_fake",),
        ).fetchone()

    assert row is not None
    assert row["count"] == 0
    assert not (data_dir / "documents" / "doc_fake").exists()


def test_process_pdf_document_returns_failed_when_ingest_raises_midway(
    tmp_path: Path,
    monkeypatch,
) -> None:
    """当 ingest_parsed_document 在中途抛异常时，process_pdf_document 应返回 failed，
    且数据库和文件系统不应留下本次处理的半写入残留，已有文档目录不受影响。"""
    from app.services import document_processor

    pdf_path = _create_pdf(tmp_path / "crash.pdf", ["一些内容。"])
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    init_database(db_path)

    # 预置一个已有文档，验证不会被误删
    existing_doc_id = "doc_existing"
    existing_dir = data_dir / "documents" / existing_doc_id
    existing_dir.mkdir(parents=True)
    (existing_dir / "metadata.json").write_text('{"status":"ready"}', encoding="utf-8", newline="\n")
    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO documents (id, title, file_name, file_path, page_count, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (existing_doc_id, "已有文档", "existing.pdf", "/tmp/existing.pdf", 1, "ready",
             "2026-06-07T00:00:00+00:00", "2026-06-07T00:00:00+00:00"),
        )
        conn.commit()

    # 模拟 ingest_parsed_document 中途异常。
    # 真实的 ingest_parsed_document 会在 except 中先清理文件和 DB，然后 re-raise。
    # 这里模拟相同行为：创建部分状态后自行清理，再抛异常。
    partial_doc_id = "doc_partial_ingest"

    def fake_ingest_crash(parsed_doc, source_pdf_path, db_path=None, data_dir=None):
        d = Path(data_dir)
        document_dir = d / "documents" / partial_doc_id
        document_dir.mkdir(parents=True, exist_ok=False)
        (document_dir / "metadata.json").write_text(
            json.dumps({"documentId": partial_doc_id, "status": "parsed"}, ensure_ascii=False),
            encoding="utf-8", newline="\n",
        )
        resolved_db = Path(db_path)
        with get_connection(resolved_db) as conn:
            conn.execute(
                """
                INSERT INTO documents (id, title, file_name, file_path, page_count, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (partial_doc_id, parsed_doc.title, parsed_doc.fileName,
                 str(source_pdf_path), parsed_doc.pageCount, "parsed",
                 "2026-06-07T00:00:00+00:00", "2026-06-07T00:00:00+00:00"),
            )
            conn.commit()

        # 模拟写入 chunks 阶段失败：先自行清理（与真实 ingest_parsed_document 一致），
        # 再 re-raise 异常
        with get_connection(resolved_db) as conn:
            conn.execute("DELETE FROM documents WHERE id = ?;", (partial_doc_id,))
            conn.commit()
        if document_dir.exists():
            shutil.rmtree(document_dir)

        raise RuntimeError("模拟写入 chunks 时磁盘满")

    monkeypatch.setattr(document_processor, "ingest_parsed_document", fake_ingest_crash)

    result = process_pdf_document(
        pdf_path,
        db_path=db_path,
        data_dir=data_dir,
    )

    # 1. 返回 failed，error_message 非空
    assert result.status == "failed"
    assert result.error_message is not None
    assert len(result.error_message) > 0

    # 2. 数据库中不应有 partial_doc_id 的记录
    with get_connection(db_path) as conn:
        doc_count = conn.execute(
            "SELECT COUNT(*) AS c FROM documents WHERE id = ?;",
            (partial_doc_id,),
        ).fetchone()["c"]
        page_count = conn.execute(
            "SELECT COUNT(*) AS c FROM pages WHERE document_id = ?;",
            (partial_doc_id,),
        ).fetchone()["c"]
        chunk_count = conn.execute(
            "SELECT COUNT(*) AS c FROM chunks WHERE document_id = ?;",
            (partial_doc_id,),
        ).fetchone()["c"]

    assert doc_count == 0, "documents 表应无半写入记录"
    assert page_count == 0, "pages 表应无半写入记录"
    assert chunk_count == 0, "chunks 表应无半写入记录"

    # 3. 文件系统中不应有本次异常产生的残留目录
    assert not (data_dir / "documents" / partial_doc_id).exists()

    # 4. 已有文档目录不应被删除
    assert existing_dir.exists(), "已有文档目录不应被删除"
    assert (existing_dir / "metadata.json").exists()


def test_process_pdf_document_cleans_up_when_ready_finalization_fails(
    tmp_path: Path,
    monkeypatch,
) -> None:
    from app.services import document_processor

    pdf_path = _create_pdf(tmp_path / "finalize.pdf", ["这里有足够的文本。" * 120], title="原始标题")
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"

    existing_doc_id = "doc_existing_ready"
    existing_dir = data_dir / "documents" / existing_doc_id
    existing_dir.mkdir(parents=True)
    (existing_dir / "metadata.json").write_text('{"status":"ready"}', encoding="utf-8", newline="\n")
    init_database(db_path)
    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO documents (id, title, file_name, file_path, page_count, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                existing_doc_id,
                "已有文档",
                "existing.pdf",
                "/tmp/existing.pdf",
                1,
                "ready",
                "2026-06-07T00:00:00+00:00",
                "2026-06-07T00:00:00+00:00",
            ),
        )
        conn.commit()

    def fake_set_ready(*, db_path, data_dir, ingested):
        with get_connection(Path(db_path)) as connection:
            connection.execute("BEGIN;")
            connection.execute(
                """
                UPDATE documents
                SET status = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?;
                """,
                ("ready", ingested.documentId),
            )
            connection.commit()
        raise RuntimeError("metadata write failed")

    monkeypatch.setattr(document_processor, "_set_document_ready", fake_set_ready)

    result = process_pdf_document(
        pdf_path,
        db_path=db_path,
        data_dir=data_dir,
    )

    assert result.status == "failed"
    assert result.document_id is None
    assert "metadata write failed" in (result.error_message or "")

    with get_connection(db_path) as conn:
        failed_rows = conn.execute(
            "SELECT id, status FROM documents WHERE file_name = ?;",
            ("finalize.pdf",),
        ).fetchall()
        existing_row = conn.execute(
            "SELECT status FROM documents WHERE id = ?;",
            (existing_doc_id,),
        ).fetchone()
        remaining_pages = conn.execute(
            """
            SELECT COUNT(*) AS count FROM pages
            WHERE document_id NOT IN (?);
            """,
            (existing_doc_id,),
        ).fetchone()
        remaining_chunks = conn.execute(
            """
            SELECT COUNT(*) AS count FROM chunks
            WHERE document_id NOT IN (?);
            """,
            (existing_doc_id,),
        ).fetchone()

    assert failed_rows == []
    assert existing_row is not None
    assert existing_row["status"] == "ready"
    assert remaining_pages["count"] == 0
    assert remaining_chunks["count"] == 0
    assert existing_dir.exists()
    assert (existing_dir / "metadata.json").exists()
