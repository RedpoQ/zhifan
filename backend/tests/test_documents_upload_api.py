from __future__ import annotations

from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
import asyncio
import io
import threading

import httpx
import pytest
from fastapi import HTTPException, UploadFile
from fastapi.testclient import TestClient

from app.api import documents
from app.main import app
from app.services import document_processor
from app.services.document_processor import DocumentProcessResult
from app.storage import database

client = TestClient(app)


@pytest.fixture(autouse=True)
def _patch_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    database.init_database(db_path)


def _make_pdf_bytes() -> bytes:
    return (
        b"%PDF-1.4\n"
        b"1 0 obj\n<< /Type /Catalog >>\nendobj\n"
        b"trailer\n<< /Root 1 0 R >>\n%%EOF\n"
    )


def _success_result(title: str = "test-doc") -> DocumentProcessResult:
    return DocumentProcessResult(
        document_id="doc_test_001",
        title=title,
        file_name="test.pdf",
        status="ready",
        page_count=3,
        chunk_count=12,
        error_message=None,
    )


def _failed_result(error_message: str) -> DocumentProcessResult:
    return DocumentProcessResult(
        document_id=None,
        title="",
        file_name="test.pdf",
        status="failed",
        page_count=0,
        chunk_count=0,
        error_message=error_message,
    )


def test_upload_success(monkeypatch: pytest.MonkeyPatch) -> None:
    captured_titles: list[str | None] = []

    def fake_process(file_path, db_path=None, data_dir=None, title=None, original_filename=None):
        captured_titles.append(title)
        return _success_result(title="test-doc")

    monkeypatch.setattr(
        document_processor,
        "process_document",
        fake_process,
    )

    response = client.post(
        "/api/documents/upload",
        files={"file": ("test.pdf", _make_pdf_bytes(), "application/pdf")},
        data={"title": "test-doc"},
    )

    assert response.status_code == 200
    assert captured_titles == ["test-doc"]
    body = response.json()
    assert body["documentId"] == "doc_test_001"
    assert body["title"] == "test-doc"
    assert body["fileName"] == "test.pdf"
    assert body["status"] == "ready"
    assert body["pageCount"] == 3
    assert body["chunkCount"] == 12
    assert body["errorMessage"] is None


def test_upload_non_pdf_returns_400() -> None:
    response = client.post(
        "/api/documents/upload",
        files={"file": ("notes.txt", b"not a pdf", "text/plain")},
    )

    assert response.status_code == 400
    body = response.json()
    assert body["detail"]["code"] == "UNSUPPORTED_FILE_TYPE"


def test_upload_too_large_returns_413() -> None:
    oversized = b"x" * (10 * 1024 * 1024 + 1)

    response = client.post(
        "/api/documents/upload",
        files={"file": ("big.pdf", oversized, "application/pdf")},
    )

    assert response.status_code == 413
    body = response.json()
    assert body["detail"]["code"] == "FILE_TOO_LARGE"


def test_upload_no_text_returns_422(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        document_processor,
        "process_document",
        lambda file_path, db_path=None, data_dir=None, title=None, original_filename=None: _failed_result(
            "PDF 解析结果没有可提取文本"
        ),
    )

    response = client.post(
        "/api/documents/upload",
        files={"file": ("empty.pdf", _make_pdf_bytes(), "application/pdf")},
    )

    assert response.status_code == 422
    body = response.json()
    assert body["detail"]["code"] == "NO_TEXT_EXTRACTED"


def test_upload_no_chunk_returns_422(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        document_processor,
        "process_document",
        lambda file_path, db_path=None, data_dir=None, title=None, original_filename=None: _failed_result(
            "PDF 解析结果未生成任何可入库 chunk。"
        ),
    )

    response = client.post(
        "/api/documents/upload",
        files={"file": ("nochunks.pdf", _make_pdf_bytes(), "application/pdf")},
    )

    assert response.status_code == 422
    body = response.json()
    assert body["detail"]["code"] == "NO_TEXT_EXTRACTED"


def test_upload_processing_failure_returns_500(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        document_processor,
        "process_document",
        lambda file_path, db_path=None, data_dir=None, title=None, original_filename=None: _failed_result(
            "PDF 文件损坏，无法打开。"
        ),
    )

    response = client.post(
        "/api/documents/upload",
        files={"file": ("broken.pdf", _make_pdf_bytes(), "application/pdf")},
    )

    assert response.status_code == 500
    body = response.json()
    assert body["detail"]["code"] == "DOCUMENT_PROCESSING_FAILED"
    assert body["detail"]["message"] == "document processing failed"
    assert "PDF 文件损坏，无法打开。" not in response.text


def test_upload_processing_failure_hides_internal_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        document_processor,
        "process_document",
        lambda file_path, db_path=None, data_dir=None, title=None, original_filename=None: _failed_result(
            "traceback: secret parser detail"
        ),
    )

    response = client.post(
        "/api/documents/upload",
        files={"file": ("broken.pdf", _make_pdf_bytes(), "application/pdf")},
    )

    assert response.status_code == 500
    body = response.json()
    assert body["detail"]["code"] == "DOCUMENT_PROCESSING_FAILED"
    assert body["detail"]["message"] == "document processing failed"
    assert "traceback: secret parser detail" not in response.text


def test_temp_file_cleaned_on_success(monkeypatch: pytest.MonkeyPatch) -> None:
    captured_paths: list[Path] = []

    def capture_process(file_path, db_path=None, data_dir=None, title=None, original_filename=None):
        captured_paths.append(Path(file_path))
        return _success_result()

    monkeypatch.setattr(document_processor, "process_document", capture_process)

    response = client.post(
        "/api/documents/upload",
        files={"file": ("cleanup.pdf", _make_pdf_bytes(), "application/pdf")},
    )

    assert response.status_code == 200
    assert len(captured_paths) == 1
    assert not captured_paths[0].exists(), "temp file should be cleaned after success"


def test_temp_file_cleaned_on_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    captured_paths: list[Path] = []

    def failing_process(file_path, db_path=None, data_dir=None, title=None, original_filename=None):
        captured_paths.append(Path(file_path))
        return _failed_result("simulated failure")

    monkeypatch.setattr(document_processor, "process_document", failing_process)

    response = client.post(
        "/api/documents/upload",
        files={"file": ("fail.pdf", _make_pdf_bytes(), "application/pdf")},
    )

    assert response.status_code == 500
    assert len(captured_paths) == 1
    assert not captured_paths[0].exists(), "temp file should be cleaned after failure"


@pytest.mark.parametrize("length", [127, 128, 129, 4096])
def test_upload_limits_actual_bytes_and_cleans_partial_copy(length, monkeypatch):
    class TrackedUpload(io.BytesIO):
        def __init__(self):
            super().__init__(b"x" * length)
            self.bytes_read = 0

        def read(self, size=-1):
            assert size > 0, "Upload must never request an unbounded read"
            block = super().read(size)
            self.bytes_read += len(block)
            return block

    stream = TrackedUpload()
    upload = UploadFile(filename="bounded.md", file=stream)
    captured = []

    def process(path, **kwargs):
        captured.append(path.read_bytes())
        return _success_result()

    monkeypatch.setattr(documents, "MAX_FILE_SIZE", 128)
    monkeypatch.setattr(documents, "UPLOAD_READ_SIZE", 32)
    monkeypatch.setattr(document_processor, "process_document", process)
    try:
        if length > 128:
            with pytest.raises(HTTPException) as exc:
                documents.upload_document(upload)
            assert exc.value.status_code == 413
            assert not captured
        else:
            assert documents.upload_document(upload).status == "ready"
            assert captured == [b"x" * length]
        assert stream.bytes_read <= 129
        assert not list(documents._get_tmp_dir().iterdir())
    finally:
        stream.close()


def test_partial_read_failure_cleans_temporary_file(monkeypatch):
    class BrokenUpload(io.BytesIO):
        def read(self, size=-1):
            if self.tell():
                raise OSError("synthetic read failure")
            return super().read(1)

    with BrokenUpload(b"body") as stream:
        with pytest.raises(OSError, match="synthetic read failure"):
            documents.upload_document(UploadFile(filename="broken.md", file=stream))
    assert not list(documents._get_tmp_dir().iterdir())


def test_slow_parse_does_not_block_health_request(monkeypatch):
    entered, release = threading.Event(), threading.Event()

    def slow_process(*args, **kwargs):
        entered.set()
        if not release.wait(timeout=5):
            raise AssertionError("Health request could not run while parsing")
        return _success_result()

    monkeypatch.setattr(document_processor, "process_document", slow_process)

    async def run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as async_client:
            upload = asyncio.create_task(async_client.post(
                "/api/documents/upload", files={"file": ("slow.md", b"# Test", "text/markdown")}))
            try:
                assert await asyncio.to_thread(entered.wait, 2)
                assert not upload.done()
                health = await asyncio.wait_for(async_client.get("/health"), timeout=2)
                assert health.status_code == 200
                assert health.json()["service"] == "zhifan-backend"
                assert not upload.done()
            finally:
                release.set()
                response = await upload
            assert response.status_code == 200

    asyncio.run(run())


def test_concurrent_pdf_uploads_parse_and_persist_distinct_content(monkeypatch):
    import fitz

    # Build fixtures on the main thread before concurrent requests begin.
    payloads = []
    for index in range(3):
        with fitz.open() as pdf:
            pdf.set_metadata({"title": f"Concurrent PDF {index}"})
            for page_number in range(1, 3):
                page = pdf.new_page()
                page.insert_text((72, 72), f"Document {index} page {page_number} unique evidence.")
            payloads.append(pdf.tobytes())

    # Unsupported native thread use need not crash on every small fixture.
    # Enforce the main-thread contract deterministically in this process; a
    # spawned parser imports its own unpatched PyMuPDF and extracts real text.
    real_open = fitz.open

    def main_thread_only_open(*args, **kwargs):
        assert threading.current_thread() is threading.main_thread(), (
            "PyMuPDF must not run in an ASGI request worker thread"
        )
        return real_open(*args, **kwargs)

    monkeypatch.setattr(fitz, "open", main_thread_only_open)

    # Synchronize entry only; parsing and ingestion use the real implementation.
    # This prevents a fast machine from accidentally testing sequential uploads.
    barrier = threading.Barrier(len(payloads), timeout=10)
    real_get_parser = document_processor.get_parser

    def concurrent_parser(path):
        parser = real_get_parser(path)

        def parse(file_path):
            barrier.wait()
            return parser(file_path)

        return parse

    monkeypatch.setattr(document_processor, "get_parser", concurrent_parser)
    database.init_database(database.get_default_database_path())

    async def run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as async_client:
            return await asyncio.wait_for(asyncio.gather(*(
                async_client.post("/api/documents/upload", files={
                    "file": (f"concurrent-{index}.pdf", payload, "application/pdf"),
                })
                for index, payload in enumerate(payloads)
            )), timeout=30)

    responses = asyncio.run(run())
    document_ids = []
    with database.get_connection(database.get_default_database_path()) as connection:
        for index, response in enumerate(responses):
            assert response.status_code == 200, response.text
            body = response.json()
            document_ids.append(body["documentId"])
            assert body["status"] == "ready"
            assert body["title"] == f"Concurrent PDF {index}"
            assert body["fileName"] == f"concurrent-{index}.pdf"
            assert body["pageCount"] == 2
            assert body["chunkCount"] > 0
            pages = connection.execute(
                "SELECT page_number, text FROM pages WHERE document_id = ? ORDER BY page_number",
                (body["documentId"],),
            ).fetchall()
            assert [(row["page_number"], row["text"]) for row in pages] == [
                (number, f"Document {index} page {number} unique evidence.")
                for number in range(1, 3)
            ]
    assert len(set(document_ids)) == len(payloads)
    assert not list(documents._get_tmp_dir().iterdir())


# ---------------------------------------------------------------------------
# Markdown upload tests
# ---------------------------------------------------------------------------


def _md_bytes() -> bytes:
    return "# 标题\n\n这是正文内容。\n".encode("utf-8")


def _xml_escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _docx_bytes() -> bytes:
    import io
    import zipfile

    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:body>'
        f'<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>{_xml_escape("一、总体复习策略")}</w:t></w:r></w:p>'
        f'<w:p><w:r><w:t>{_xml_escape("先梳理章节，再按重点概念完成回忆训练。")}</w:t></w:r></w:p>'
        '<w:tbl>'
        f'<w:tr><w:tc><w:p><w:r><w:t>{_xml_escape("概念A")}</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>{_xml_escape("概念B")}</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>{_xml_escape("关键区别")}</w:t></w:r></w:p></w:tc></w:tr>'
        f'<w:tr><w:tc><w:p><w:r><w:t>{_xml_escape("腐蚀")}</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>{_xml_escape("膨胀")}</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>{_xml_escape("腐蚀向内收缩")}</w:t></w:r></w:p></w:tc></w:tr>'
        '</w:tbl>'
        '<w:sectPr/>'
        '</w:body>'
        '</w:document>'
    )

    core_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/">'
        '<dc:title></dc:title>'
        '</cp:coreProperties>'
    )

    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
        '</Types>'
    )

    rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
        '</Relationships>'
    )

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('[Content_Types].xml', content_types)
        archive.writestr('_rels/.rels', rels_xml)
        archive.writestr('docProps/core.xml', core_xml)
        archive.writestr('word/document.xml', document_xml)

    return buffer.getvalue()


def _success_md_result() -> DocumentProcessResult:
    return DocumentProcessResult(
        document_id="doc_md_001",
        title="test-md",
        file_name="notes.md",
        status="ready",
        page_count=1,
        chunk_count=3,
        error_message=None,
    )


def _document_status_audit() -> None:
    with closing(database.get_connection(database.get_default_database_path())) as conn:
        conn.executescript("""
            CREATE TABLE document_status_audit (status TEXT NOT NULL);
            CREATE TRIGGER audit_document_insert AFTER INSERT ON documents
            BEGIN INSERT INTO document_status_audit VALUES (NEW.status); END;
            CREATE TRIGGER audit_document_update AFTER UPDATE OF status ON documents
            BEGIN INSERT INTO document_status_audit VALUES (NEW.status); END;
        """)


def test_zero_chunks_upload_leaves_no_document_write() -> None:
    _document_status_audit()

    response = client.post(
        "/api/documents/upload",
        files={"file": ("heading-only.md", b"# Heading without body\n", "text/markdown")},
    )

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "NO_TEXT_EXTRACTED"
    with database.readonly_connection() as conn:
        assert conn.execute("SELECT status FROM documents").fetchall() == []
        assert [row[0] for row in conn.execute("SELECT status FROM document_status_audit")] == []
    assert list((database.get_default_data_dir() / "documents").iterdir()) == []


def test_upload_writes_ready_without_a_parsed_row() -> None:
    _document_status_audit()

    response = client.post(
        "/api/documents/upload",
        files={"file": ("atomic.md", _md_bytes(), "text/markdown")},
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "ready"
    with database.readonly_connection() as conn:
        assert [row[0] for row in conn.execute("SELECT status FROM document_status_audit")] == ["ready"]


def test_upload_uses_utc_iso_timestamps() -> None:
    response = client.post(
        "/api/documents/upload",
        files={"file": ("timestamp.md", _md_bytes(), "text/markdown")},
    )

    assert response.status_code == 200, response.text
    with database.readonly_connection() as conn:
        row = conn.execute("SELECT created_at, updated_at FROM documents").fetchone()
    updated = datetime.fromisoformat(row["updated_at"])
    assert updated.tzinfo == UTC, row["updated_at"]
    assert row["updated_at"] == updated.isoformat(timespec="seconds")
    assert row["updated_at"] >= row["created_at"]


def test_upload_refuses_to_create_a_missing_database() -> None:
    db_path = database.get_default_database_path()
    db_path.unlink()

    response = client.post(
        "/api/documents/upload",
        files={"file": ("missing-db.md", _md_bytes(), "text/markdown")},
    )

    assert response.status_code == 500, response.text
    assert response.json()["detail"]["code"] == "DOCUMENT_PROCESSING_FAILED"
    assert not db_path.exists()
    assert list((database.get_default_data_dir() / "documents").iterdir()) == []


def test_upload_md_success(monkeypatch: pytest.MonkeyPatch) -> None:
    captured_ext: list[str] = []

    def fake_process(file_path, db_path=None, data_dir=None, title=None, original_filename=None):
        captured_ext.append(Path(file_path).suffix)
        return _success_md_result()

    monkeypatch.setattr(document_processor, "process_document", fake_process)

    response = client.post(
        "/api/documents/upload",
        files={"file": ("notes.md", _md_bytes(), "text/markdown")},
        data={"title": "test-md"},
    )

    assert response.status_code == 200
    assert captured_ext == [".md"]
    body = response.json()
    assert body["documentId"] == "doc_md_001"
    assert body["fileName"] == "notes.md"
    assert body["status"] == "ready"


def test_upload_markdown_extension_success(monkeypatch: pytest.MonkeyPatch) -> None:
    captured_ext: list[str] = []

    def fake_process(file_path, db_path=None, data_dir=None, title=None, original_filename=None):
        captured_ext.append(Path(file_path).suffix)
        return DocumentProcessResult(
            document_id="doc_markdown_001",
            title="test-markdown",
            file_name="notes.markdown",
            status="ready",
            page_count=1,
            chunk_count=2,
            error_message=None,
        )

    monkeypatch.setattr(document_processor, "process_document", fake_process)

    response = client.post(
        "/api/documents/upload",
        files={"file": ("notes.markdown", _md_bytes(), "text/markdown")},
    )

    assert response.status_code == 200
    assert captured_ext == [".markdown"]
    body = response.json()
    assert body["documentId"] == "doc_markdown_001"
    assert body["fileName"] == "notes.markdown"


def test_upload_docx_success(monkeypatch: pytest.MonkeyPatch) -> None:
    captured_ext: list[str] = []

    def fake_process(file_path, db_path=None, data_dir=None, title=None, original_filename=None):
        captured_ext.append(Path(file_path).suffix)
        return DocumentProcessResult(
            document_id="doc_docx_001",
            title="test-docx",
            file_name="outline.docx",
            status="ready",
            page_count=1,
            chunk_count=4,
            error_message=None,
        )

    monkeypatch.setattr(document_processor, "process_document", fake_process)

    response = client.post(
        "/api/documents/upload",
        files={
            "file": (
                "outline.docx",
                _docx_bytes(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
        data={"title": "test-docx"},
    )

    assert response.status_code == 200
    assert captured_ext == [".docx"]
    body = response.json()
    assert body["documentId"] == "doc_docx_001"
    assert body["fileName"] == "outline.docx"


def test_upload_unsupported_doc_returns_400() -> None:
    response = client.post(
        "/api/documents/upload",
        files={"file": ("report.doc", b"not a real doc", "application/msword")},
    )

    assert response.status_code == 400
    body = response.json()
    assert body["detail"]["code"] == "UNSUPPORTED_FILE_TYPE"
    assert ".docx" in body["detail"]["message"]
    assert "暂不支持" in body["detail"]["message"]


def test_upload_unsupported_ppt_returns_400() -> None:
    response = client.post(
        "/api/documents/upload",
        files={"file": ("slides.ppt", b"not a real ppt", "application/octet-stream")},
    )

    assert response.status_code == 400
    body = response.json()
    assert body["detail"]["code"] == "UNSUPPORTED_FILE_TYPE"
    assert "pptx" in body["detail"]["message"].lower()
    assert "旧版" in body["detail"]["message"] or "转换" in body["detail"]["message"]


# ---------------------------------------------------------------------------
# Markdown upload end-to-end tests (real pipeline, no mock)
# ---------------------------------------------------------------------------

_MD_SAMPLE = """\
# Machine Learning Basics

Machine learning is a subset of artificial intelligence that enables systems to learn.

## Key Concepts

- Supervised learning uses labeled data for training
- Unsupervised learning discovers hidden patterns in data
- Reinforcement learning optimizes through rewards and penalties
""".encode("utf-8")


def test_upload_md_end_to_end() -> None:
    """Upload a .md file through the real parse → ingest → chunk pipeline."""
    response = client.post(
        "/api/documents/upload",
        files={"file": ("ml-basics.md", _MD_SAMPLE, "text/markdown")},
        data={"title": "ML Basics"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert body["title"] == "ML Basics"
    assert body["fileName"].endswith(".md")
    assert body["pageCount"] == 1
    assert body["chunkCount"] >= 1
    assert body["documentId"] is not None
    assert body["errorMessage"] is None

    # Verify chunks in database contain expected text
    doc_id = body["documentId"]
    db_path = database.get_default_database_path()
    with database.get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT content FROM chunks WHERE document_id = ?;",
            (doc_id,),
        ).fetchall()

    assert len(rows) >= 1
    all_text = " ".join(r["content"] for r in rows)
    assert "Machine Learning Basics" in all_text
    assert "Machine learning is a subset" in all_text
    assert "Supervised learning" in all_text


def test_upload_markdown_ext_end_to_end() -> None:
    """Upload a .markdown file through the real pipeline."""
    response = client.post(
        "/api/documents/upload",
        files={"file": ("notes.markdown", _MD_SAMPLE, "text/markdown")},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert body["fileName"].endswith(".markdown")
    assert body["pageCount"] == 1
    assert body["chunkCount"] >= 1

    doc_id = body["documentId"]
    db_path = database.get_default_database_path()
    with database.get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT content FROM chunks WHERE document_id = ?;",
            (doc_id,),
        ).fetchall()

    all_text = " ".join(r["content"] for r in rows)
    assert "Reinforcement learning" in all_text


# ---------------------------------------------------------------------------
# PPTX upload end-to-end tests (real pipeline, no mock)
# ---------------------------------------------------------------------------

_PPTX_SLIDE_TITLE = "Introduction to Deep Learning"
_PPTX_SLIDE_TEXT = "Deep learning uses neural networks with multiple layers"
_PPTX_TABLE_HEADER = "Accuracy"
_PPTX_TABLE_CELL = "95.2%"


def _make_pptx_bytes() -> bytes:
    """Create a real .pptx with a text slide and a table slide."""
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()

    # Slide 1: normal text slide
    slide1 = prs.slides.add_slide(prs.slide_layouts[1])  # Title + Content layout
    slide1.shapes.title.text = _PPTX_SLIDE_TITLE
    slide1.placeholders[1].text = _PPTX_SLIDE_TEXT

    # Slide 2: table slide
    slide2 = prs.slides.add_slide(prs.slide_layouts[5])  # Blank layout
    rows, cols = 2, 2
    left, top, width, height = Inches(1), Inches(1), Inches(5), Inches(2)
    table_shape = slide2.shapes.add_table(rows, cols, left, top, width, height)
    table = table_shape.table
    table.cell(0, 0).text = "Model"
    table.cell(0, 1).text = _PPTX_TABLE_HEADER
    table.cell(1, 0).text = "ResNet"
    table.cell(1, 1).text = _PPTX_TABLE_CELL

    import io

    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def test_upload_pptx_end_to_end() -> None:
    """Upload a .pptx file through the real parse → ingest → chunk pipeline."""
    response = client.post(
        "/api/documents/upload",
        files={"file": ("slides.pptx", _make_pptx_bytes(), "application/vnd.openxmlformats-officedocument.presentationml.presentation")},
        data={"title": "Deep Learning Slides"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert body["title"] == "Deep Learning Slides"
    assert body["fileName"].endswith(".pptx")
    assert body["pageCount"] >= 2
    assert body["chunkCount"] >= 1
    assert body["documentId"] is not None
    assert body["errorMessage"] is None

    # Verify chunks in database contain expected text
    doc_id = body["documentId"]
    db_path = database.get_default_database_path()
    with database.get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT content FROM chunks WHERE document_id = ?;",
            (doc_id,),
        ).fetchall()

    assert len(rows) >= 1
    all_text = " ".join(r["content"] for r in rows)
    # Slide 1 text should be present
    assert _PPTX_SLIDE_TITLE in all_text
    assert "Deep learning uses neural networks" in all_text
    # Slide 2 table text should be present
    assert _PPTX_TABLE_HEADER in all_text
    assert _PPTX_TABLE_CELL in all_text



def test_upload_docx_end_to_end() -> None:
    response = client.post(
        "/api/documents/upload",
        files={
            "file": (
                "cv-review.docx",
                _docx_bytes(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
        data={"title": "CV Review"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert body["title"] == "CV Review"
    assert body["fileName"].endswith(".docx")
    assert body["pageCount"] == 1
    assert body["chunkCount"] >= 1
    assert body["documentId"] is not None
    assert body["errorMessage"] is None

    doc_id = body["documentId"]
    db_path = database.get_default_database_path()
    with database.get_connection(db_path) as conn:
        chunk_rows = conn.execute(
            "SELECT content FROM chunks WHERE document_id = ?;",
            (doc_id,),
        ).fetchall()
        document_row = conn.execute(
            "SELECT file_path FROM documents WHERE id = ?;",
            (doc_id,),
        ).fetchone()

    all_text = " ".join(row["content"] for row in chunk_rows)
    assert "一、总体复习策略" in all_text
    assert "先梳理章节" in all_text
    assert "概念A | 概念B | 关键区别" in all_text
    assert document_row is not None

    stored_source_path = Path(document_row["file_path"])
    assert stored_source_path.exists()
    assert stored_source_path.name == "source.docx"
    assert stored_source_path.parent.name == doc_id

    learning_units_response = client.post(f"/api/documents/{doc_id}/generate-learning-units")
    assert learning_units_response.status_code == 200
    learning_units_body = learning_units_response.json()
    assert learning_units_body["generated"] >= 1
    # The chapter title is the section heading itself: no "学习单元 NN ·" prefix.
    assert learning_units_body["units"][0]["title"] == "一、总体复习策略"


@pytest.mark.parametrize("suffix", [".pdf", ".md", ".docx", ".pptx"])
@pytest.mark.parametrize("cancel_request", [False, True])
def test_slow_real_upload_keeps_reads_available_and_finishes_cleanly(
    suffix, cancel_request, monkeypatch,
):
    import time

    if suffix == ".pdf":
        import fitz

        with fitz.open() as pdf:
            page = pdf.new_page()
            page.insert_text((72, 72), "Cancellation boundary evidence.")
            payload = pdf.tobytes()
        expected_text = "Cancellation boundary evidence."
    elif suffix == ".md":
        payload = _md_bytes()
        expected_text = "这是正文内容。"
    elif suffix == ".docx":
        payload = _docx_bytes()
        expected_text = "先梳理章节"
    else:
        payload = _make_pptx_bytes()
        expected_text = _PPTX_SLIDE_TITLE

    seed = client.post(
        "/api/documents/upload",
        files={"file": ("existing.md", b"# Existing\n\nKeep readable.")},
    )
    assert seed.status_code == 200, seed.text
    seed_id = seed.json()["documentId"]
    entered, release, finished = threading.Event(), threading.Event(), threading.Event()
    real_process = document_processor.process_document
    results = []

    def slow_process(*args, **kwargs):
        entered.set()
        try:
            assert release.wait(10), "upload was not released"
            result = real_process(*args, **kwargs)
            results.append(result)
            return result
        finally:
            finished.set()

    monkeypatch.setattr(document_processor, "process_document", slow_process)

    async def run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as session:
            upload = asyncio.create_task(session.post(
                "/api/documents/upload", files={"file": ("slow" + suffix, payload)},
            ))
            try:
                assert await asyncio.to_thread(entered.wait, 3)
                assert not upload.done()
                health, detail, listing = await asyncio.wait_for(asyncio.gather(
                    session.get("/health"),
                    session.get(f"/api/documents/{seed_id}"),
                    session.get("/api/documents"),
                ), timeout=3)
                assert health.status_code == detail.status_code == listing.status_code == 200
                assert detail.json()["id"] == seed_id
                assert listing.json()["total"] == 1
                assert not upload.done()
                if cancel_request:
                    upload.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await upload
            finally:
                release.set()
                if not cancel_request or not upload.cancelled():
                    response = await asyncio.wait_for(upload, timeout=15)
                    assert response.status_code == 200, response.text
                # Cancelling an awaiting client does not stop a synchronous worker.
                # Wait for its real ingestion and route cleanup before inspecting data.
                assert await asyncio.to_thread(finished.wait, 15)
                deadline = time.monotonic() + 3
                while list(documents._get_tmp_dir().iterdir()) and time.monotonic() < deadline:
                    await asyncio.sleep(0.01)

    asyncio.run(run())
    assert len(results) == 1
    result = results[0]
    assert result.status == "ready", result.error_message
    assert result.chunk_count > 0
    assert not list(documents._get_tmp_dir().iterdir())
    with database.get_connection(database.get_default_database_path()) as connection:
        rows = connection.execute("SELECT id, status, file_path FROM documents").fetchall()
        assert len(rows) == 2
        assert all(row["status"] == "ready" and Path(row["file_path"]).exists() for row in rows)
        chunks = connection.execute(
            "SELECT content FROM chunks WHERE document_id = ?", (result.document_id,),
        ).fetchall()
        assert expected_text in " ".join(row["content"] for row in chunks)
    assert client.get(f"/api/documents/{seed_id}").status_code == 200


@pytest.mark.parametrize("declared_length", [None, "1", "999999999"])
def test_http_upload_limit_uses_actual_bytes_not_content_length(declared_length, monkeypatch):
    monkeypatch.setattr(documents, "MAX_FILE_SIZE", 128)
    called = []
    monkeypatch.setattr(document_processor, "process_document", lambda *a, **k: called.append(a))

    async def run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as session:
            request = session.build_request(
                "POST", "/api/documents/upload", files={"file": ("large.md", b"x" * 4096)},
            )
            if declared_length is None:
                del request.headers["content-length"]
            else:
                request.headers["content-length"] = declared_length
            return await session.send(request)

    response = asyncio.run(run())
    assert response.status_code == 413, response.text
    assert response.json()["detail"]["code"] == "FILE_TOO_LARGE"
    assert not called
    assert not list(documents._get_tmp_dir().iterdir())
