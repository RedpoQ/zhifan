import json
from pathlib import Path

import fitz

from app.services import ingest_parsed_document, parse_pdf
from app.storage import get_connection, get_document, list_chunks, list_pages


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


def test_ingest_parsed_document_writes_sqlite_and_jsonl_sidecars(tmp_path: Path) -> None:
    pdf_path = _create_pdf(
        tmp_path / "ingest-source.pdf",
        [
            "第一页内容，用于写入 pages。",
            "第二页内容比较长。" + ("测试文本" * 80),
        ],
        title="入库测试文档",
    )
    parsed = parse_pdf(pdf_path)
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"

    ingested = ingest_parsed_document(parsed, pdf_path, db_path=db_path, data_dir=data_dir)

    assert ingested.title == "入库测试文档"
    assert ingested.fileName == "ingest-source.pdf"
    assert ingested.pageCount == 2
    assert ingested.pageCountWritten == 2
    assert ingested.chunkCount >= 1
    assert ingested.status == "parsed"
    assert db_path.is_file()

    with get_connection(db_path) as connection:
        document_row = get_document(connection, ingested.documentId)
        page_rows = list_pages(connection, ingested.documentId)
        chunk_rows = list_chunks(connection, ingested.documentId)
        chunks_fts_count = connection.execute(
            "SELECT COUNT(*) AS count FROM chunks_fts WHERE document_id = ?;",
            (ingested.documentId,),
        ).fetchone()

    assert document_row is not None
    assert document_row["title"] == "入库测试文档"
    assert document_row["file_name"] == "ingest-source.pdf"
    assert document_row["page_count"] == 2
    assert document_row["status"] == "parsed"
    assert len(page_rows) == 2
    assert [row["page_number"] for row in page_rows] == [1, 2]
    assert len(chunk_rows) >= 1
    assert chunks_fts_count is not None
    assert chunks_fts_count["count"] >= 1

    document_dir = data_dir / "documents" / ingested.documentId
    metadata_path = document_dir / "metadata.json"
    pages_jsonl_path = document_dir / "pages.jsonl"
    chunks_jsonl_path = document_dir / "chunks.jsonl"

    assert metadata_path.is_file()
    assert pages_jsonl_path.is_file()
    assert chunks_jsonl_path.is_file()

    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    pages_jsonl = [
        json.loads(line)
        for line in pages_jsonl_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    chunks_jsonl = [
        json.loads(line)
        for line in chunks_jsonl_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    assert metadata["documentId"] == ingested.documentId
    assert metadata["title"] == "入库测试文档"
    assert metadata["fileName"] == "ingest-source.pdf"
    assert metadata["pageCount"] == 2
    assert metadata["status"] == "parsed"
    assert len(pages_jsonl) == 2
    assert [row["pageNumber"] for row in pages_jsonl] == [1, 2]
    assert len(chunks_jsonl) == len(chunk_rows)
    assert all(row["documentId"] == ingested.documentId for row in pages_jsonl)
    assert all(row["documentId"] == ingested.documentId for row in chunks_jsonl)
    assert data_dir.is_relative_to(tmp_path)
