import json
import subprocess
import sys
from pathlib import Path

import fitz
import pytest

from app.services import ingest_parsed_document, parse_pdf
from app.storage import get_connection, get_document, init_database, list_chunks, list_pages, readonly_connection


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
    init_database(db_path)

    ingested = ingest_parsed_document(parsed, pdf_path, db_path=db_path, data_dir=data_dir)

    assert ingested.title == "入库测试文档"
    assert ingested.fileName == "ingest-source.pdf"
    assert ingested.pageCount == 2
    assert ingested.pageCountWritten == 2
    assert ingested.chunkCount >= 1
    assert ingested.status == "ready"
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
    assert document_row["status"] == "ready"
    assert Path(document_row["file_path"]).read_bytes() == pdf_path.read_bytes()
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
    assert metadata["status"] == "ready"
    assert metadata["contentRevisionId"] == document_row["current_content_revision_id"]
    assert list((data_dir / "documents").iterdir()) == [document_dir]
    assert len(pages_jsonl) == 2
    assert [row["pageNumber"] for row in pages_jsonl] == [1, 2]
    assert len(chunks_jsonl) == len(chunk_rows)
    assert all(row["documentId"] == ingested.documentId for row in pages_jsonl)
    assert all(row["documentId"] == ingested.documentId for row in chunks_jsonl)
    assert data_dir.is_relative_to(tmp_path)


@pytest.mark.parametrize("commit_first", [False, True])
def test_process_exit_at_first_commit_leaves_no_partial_document(tmp_path: Path, commit_first: bool) -> None:
    data_dir = tmp_path / "data"
    db_path = init_database(data_dir / "index" / "zhifan.sqlite3")
    source = tmp_path / "restart.md"
    source.write_text("# Crash boundary\n\nA learnable paragraph.\n", encoding="utf-8")
    child = subprocess.run(
        [sys.executable, "-c", """
from contextlib import contextmanager
from pathlib import Path
import os
import sys

from app.services import document_ingestion, parse_markdown
from app.storage import connection

class ExitAtCommit:
    def __init__(self, conn):
        self.conn = conn

    def __getattr__(self, name):
        return getattr(self.conn, name)

    def commit(self):
        if sys.argv[4] == 'True':
            self.conn.commit()
        os._exit(61)

@contextmanager
def exit_at_commit(db_path, **kwargs):
    with connection(db_path, **kwargs) as conn:
        yield ExitAtCommit(conn)

source, db_path, data_dir = map(Path, sys.argv[1:4])
document_ingestion.storage_connection = exit_at_commit
document_ingestion.ingest_parsed_document(parse_markdown(source), source, db_path, data_dir)
""", str(source), str(db_path), str(data_dir), str(commit_first)],
        cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=15,
    )
    assert child.returncode == 61, child.stderr

    with readonly_connection(db_path) as conn:
        rows = conn.execute("SELECT id, status, file_path FROM documents").fetchall()
        assert [row["status"] for row in rows] == (["ready"] if commit_first else [])
        for table in ("pages", "chunks", "chunks_fts"):
            assert [row[0] for row in conn.execute(f"SELECT document_id FROM {table}")] == [
                row["id"] for row in rows
            ]
    if commit_first:
        stored = Path(rows[0]["file_path"])
        assert stored.read_bytes() == source.read_bytes()
        assert json.loads((stored.parent / "metadata.json").read_text(encoding="utf-8"))["status"] == "ready"
        for name in ("source-evidence.md", "pages.jsonl", "chunks.jsonl"):
            assert (stored.parent / name).stat().st_size > 0
