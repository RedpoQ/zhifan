import json
from pathlib import Path

import fitz

from app.services import document_ingestion, process_document, process_pdf_document
from app.storage import connection, get_connection, init_database, readonly_connection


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
    init_database(db_path)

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


def test_process_document_rejects_no_chunks_without_creating_a_directory(tmp_path: Path) -> None:
    source = tmp_path / "heading-only.md"
    source.write_text("# Heading only\n", encoding="utf-8")
    data_dir = tmp_path / "data"
    db_path = init_database(data_dir / "index" / "zhifan.sqlite3")

    result = process_document(source, db_path=db_path, data_dir=data_dir)

    assert result.status == "failed"
    assert result.document_id is None
    assert result.chunk_count == 0
    assert "未生成任何可入库 chunk" in (result.error_message or "")
    with readonly_connection(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 0
    assert list((data_dir / "documents").iterdir()) == []


def test_ingestion_sidecar_failure_keeps_existing_document_and_cleans_staging(tmp_path: Path, monkeypatch) -> None:
    data_dir = tmp_path / "data"
    db_path = init_database(data_dir / "index" / "zhifan.sqlite3")
    source = tmp_path / "sample.md"
    source.write_text("# Sample\n\nA learnable paragraph.\n", encoding="utf-8")
    existing = process_document(source, db_path=db_path, data_dir=data_dir)
    assert existing.status == "ready"
    documents = data_dir / "documents"
    existing_dir = documents / existing.document_id
    before = {path.name: path.read_bytes() for path in existing_dir.iterdir()}
    write_sidecars = document_ingestion._write_document_sidecars

    def fail_after_writing_sidecars(staging, **kwargs):
        write_sidecars(staging, **kwargs)
        assert staging.name.startswith(".")
        assert not (documents / kwargs["document_id"]).exists()
        raise OSError("metadata write failed")

    monkeypatch.setattr(document_ingestion, "_write_document_sidecars", fail_after_writing_sidecars)
    result = process_document(source, db_path=db_path, data_dir=data_dir)

    assert result.status == "failed"
    assert result.document_id is None
    assert "metadata write failed" in (result.error_message or "")
    assert list(documents.iterdir()) == [existing_dir]
    assert {path.name: path.read_bytes() for path in existing_dir.iterdir()} == before
    with readonly_connection(db_path) as conn:
        assert [row[0] for row in conn.execute("SELECT id FROM documents")] == [existing.document_id]
        for table in ("pages", "chunks", "chunks_fts"):
            assert {row[0] for row in conn.execute(f"SELECT document_id FROM {table}")} == {existing.document_id}


def test_ingestion_chunk_write_failure_rolls_back_and_cleans_published_candidate(tmp_path: Path) -> None:
    source = tmp_path / "rollback.md"
    source.write_text("# Sample\n\nA learnable paragraph.\n", encoding="utf-8")
    data_dir = tmp_path / "data"
    db_path = init_database(data_dir / "index" / "zhifan.sqlite3")
    with connection(db_path) as conn:
        conn.execute("""
            CREATE TRIGGER fail_ingestion BEFORE INSERT ON chunks
            BEGIN SELECT RAISE(ABORT, 'injected chunk insert failure'); END
        """)

    result = process_document(source, db_path=db_path, data_dir=data_dir)

    assert result.status == "failed"
    assert result.document_id is None
    assert "injected chunk insert failure" in (result.error_message or "")
    with readonly_connection(db_path) as conn:
        for table in ("documents", "pages", "chunks", "chunks_fts"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
    assert list((data_dir / "documents").iterdir()) == []
