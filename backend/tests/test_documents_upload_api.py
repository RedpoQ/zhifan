from __future__ import annotations

from pathlib import Path

import pytest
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

    def fake_process(file_path, db_path=None, data_dir=None, title=None):
        captured_titles.append(title)
        return _success_result(title="test-doc")

    monkeypatch.setattr(
        document_processor,
        "process_pdf_document",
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
        "process_pdf_document",
        lambda file_path, db_path=None, data_dir=None, title=None: _failed_result(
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
        "process_pdf_document",
        lambda file_path, db_path=None, data_dir=None, title=None: _failed_result(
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
        "process_pdf_document",
        lambda file_path, db_path=None, data_dir=None, title=None: _failed_result(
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
        "process_pdf_document",
        lambda file_path, db_path=None, data_dir=None, title=None: _failed_result(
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

    def capture_process(file_path, db_path=None, data_dir=None, title=None):
        captured_paths.append(Path(file_path))
        return _success_result()

    monkeypatch.setattr(document_processor, "process_pdf_document", capture_process)

    response = client.post(
        "/api/documents/upload",
        files={"file": ("cleanup.pdf", _make_pdf_bytes(), "application/pdf")},
    )

    assert response.status_code == 200
    assert len(captured_paths) == 1
    assert not captured_paths[0].exists(), "temp file should be cleaned after success"


def test_temp_file_cleaned_on_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    captured_paths: list[Path] = []

    def failing_process(file_path, db_path=None, data_dir=None, title=None):
        captured_paths.append(Path(file_path))
        return _failed_result("simulated failure")

    monkeypatch.setattr(document_processor, "process_pdf_document", failing_process)

    response = client.post(
        "/api/documents/upload",
        files={"file": ("fail.pdf", _make_pdf_bytes(), "application/pdf")},
    )

    assert response.status_code == 500
    assert len(captured_paths) == 1
    assert not captured_paths[0].exists(), "temp file should be cleaned after failure"
