from __future__ import annotations

import json
import logging
import shutil
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from app.storage.history import SupersededScopeError
# Several call sites bind the connection to a local named `connection`; importing
# the context manager under that same name would shadow it and raise
# UnboundLocalError at the `with` expression, so it is aliased instead.
from app.storage import connection as storage_connection

from .document_ingestion import (
    IngestedDocument,
    NoChunksError,
    ingest_parsed_document,
    replace_document_content,
)
from .document_parsers import ParseError, ParsedDocument, get_parser

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class DocumentProcessResult:
    document_id: str | None
    title: str
    file_name: str
    status: str
    page_count: int
    chunk_count: int
    error_message: str | None


@dataclass(slots=True)
class DocumentReprocessResult:
    document_id: str
    title: str
    file_name: str
    page_count: int
    chunk_count: int
    deleted_counts: dict[str, int]
    retained_counts: dict[str, int] = field(default_factory=dict)
    content_revision_id: str | None = None
    learning_unit_titles: list[str] = field(default_factory=list)
    error_message: str | None = None
    error_code: str | None = None


@dataclass(slots=True)
class DocumentRecoverySummary:
    """Counts for one startup pass over documents stuck at ``parsed``."""

    scanned: int = 0
    advanced: int = 0
    skipped: int = 0
    failed: int = 0
    issues: list[str] = field(default_factory=list)


def _to_path(value: Path | str) -> Path:
    return Path(value)


def _build_failed_result(
    *,
    file_path: Path,
    title: str = "",
    error_message: str,
) -> DocumentProcessResult:
    return DocumentProcessResult(
        document_id=None,
        title=title,
        file_name=file_path.name,
        status="failed",
        page_count=0,
        chunk_count=0,
        error_message=error_message,
    )


def _set_document_ready(
    *,
    db_path: Path,
    data_dir: Path,
    ingested: IngestedDocument,
) -> None:
    metadata_path = data_dir / "documents" / ingested.documentId / "metadata.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    metadata["status"] = "ready"
    metadata_path.write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    with storage_connection(db_path) as connection:
        try:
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
        except Exception:
            connection.rollback()
            raise


def _parsed_document_evidence_issue(
    *, row: sqlite3.Row, data_dir: Path
) -> str | None:
    """Describe why a ``parsed`` row cannot be published, or ``None``.

    D1 scope is deliberately narrow: the content file named by
    ``documents.file_path`` must exist and be readable, and the document's
    ``metadata.json`` must parse and carry that document's id. The root
    metadata.json stays at the initial version after a reprocess, so revision,
    sidecar row counts and optional keys are NOT compared with the DB here.
    """
    document_id = str(row["id"])
    file_path = Path(str(row["file_path"]))

    if not file_path.is_file():
        return f"content file is missing: {file_path}"
    try:
        # Probe readability with one small chunk. read_bytes() would load every
        # stuck document's whole content into memory during startup recovery.
        with file_path.open("rb") as content_file:
            content_file.read(4096)
    except OSError as exc:
        return f"content file is unreadable: {exc}"

    metadata_path = data_dir / "documents" / document_id / "metadata.json"
    if not metadata_path.is_file():
        return f"metadata.json is missing: {metadata_path}"
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return f"metadata.json is unreadable or invalid JSON: {exc}"
    if not isinstance(metadata, dict):
        return "metadata.json is not a JSON object"
    if metadata.get("documentId") != document_id:
        return (
            f"metadata.documentId {metadata.get('documentId')!r} "
            f"does not match row id {document_id!r}"
        )
    return None


def recover_parsed_documents(
    *, db_path: Path | str, data_dir: Path | str
) -> DocumentRecoverySummary:
    """Advance ``parsed`` rows whose on-disk evidence is already complete.

    Startup-only repair for the old two-connection finalization window: files
    and metadata.json were written, but the separate UPDATE that flips
    ``documents.status`` never committed. Must not be called from a read path.
    This pass only reads the filesystem, writes only ``documents.status`` and
    never deletes or rewrites any file or directory. A global failure (e.g. an
    unreachable database) propagates; a failure on a single document is
    recorded and does not stop the others.
    """
    resolved_db_path = _to_path(db_path)
    resolved_data_dir = _to_path(data_dir)

    # Outside the per-document guard on purpose: a database we cannot open is
    # a global error and must surface to the caller, not be swallowed here.
    with storage_connection(resolved_db_path) as connection:
        rows = list(
            connection.execute(
                "SELECT id, file_path FROM documents "
                "WHERE status = 'parsed' ORDER BY id;"
            ).fetchall()
        )

    summary = DocumentRecoverySummary(scanned=len(rows))
    for row in rows:
        document_id = str(row["id"])
        try:
            issue = _parsed_document_evidence_issue(
                row=row, data_dir=resolved_data_dir
            )
            if issue is not None:
                summary.skipped += 1
                message = (
                    f"{document_id}: evidence incomplete ({issue}); left as 'parsed'"
                )
                summary.issues.append(message)
                logger.warning("document startup recovery skipped %s", message)
                continue

            with storage_connection(resolved_db_path) as connection:
                cursor = connection.execute(
                    "UPDATE documents SET status = 'ready' "
                    "WHERE id = ? AND status = 'parsed';",
                    (document_id,),
                )
                advanced = cursor.rowcount
            if advanced == 1:
                summary.advanced += 1
                logger.info(
                    "document startup recovery advanced %s from parsed to ready",
                    document_id,
                )
            else:
                # Another writer already changed the row; that is not an error.
                summary.skipped += 1
                message = (
                    f"{document_id}: CAS matched 0 rows; status already changed "
                    "by another writer; no update performed"
                )
                summary.issues.append(message)
                logger.info("document startup recovery %s", message)
        except Exception as exc:  # noqa: BLE001 - one bad document must not block startup
            summary.failed += 1
            message = f"{document_id}: {type(exc).__name__}: {exc}"
            summary.issues.append(message)
            logger.warning("document startup recovery failed for %s", message)
    return summary


def _cleanup_ingested_document(*, db_path: Path, data_dir: Path, document_id: str) -> None:
    with storage_connection(db_path) as connection:
        connection.execute("BEGIN;")
        connection.execute("DELETE FROM chunks_fts WHERE document_id = ?;", (document_id,))
        connection.execute("DELETE FROM chunks WHERE document_id = ?;", (document_id,))
        connection.execute("DELETE FROM pages WHERE document_id = ?;", (document_id,))
        connection.execute("DELETE FROM documents WHERE id = ?;", (document_id,))
        connection.commit()

    document_dir = data_dir / "documents" / document_id
    if document_dir.exists():
        shutil.rmtree(document_dir)


def _apply_title_override(
    parsed_doc: ParsedDocument,
    title: str | None,
) -> ParsedDocument:
    if title is None:
        return parsed_doc

    normalized = title.strip()
    if not normalized:
        return parsed_doc

    parsed_doc.title = normalized
    return parsed_doc


def process_document(
    file_path: Path | str,
    *,
    db_path: Path | str,
    data_dir: Path | str,
    title: str | None = None,
    original_filename: str | None = None,
) -> DocumentProcessResult:
    source_path = _to_path(file_path)
    resolved_db_path = _to_path(db_path)
    resolved_data_dir = _to_path(data_dir)

    if not source_path.exists():
        return _build_failed_result(
            file_path=source_path,
            error_message=f"文件不存在: {source_path}",
        )

    try:
        parser = get_parser(source_path)
    except ParseError as exc:
        return _build_failed_result(
            file_path=source_path,
            error_message=str(exc),
        )

    try:
        parsed_doc = parser(source_path)

        # Use original filename for title/fileName when the source file is a
        # temp file with a UUID name (parsers fall back to target_path.stem).
        if original_filename:
            orig_stem = Path(original_filename).stem
            orig_name = Path(original_filename).name
            # Only override if parser produced a UUID-like fallback
            if parsed_doc.fileName == source_path.name:
                parsed_doc.fileName = orig_name
            if parsed_doc.title == source_path.stem:
                parsed_doc.title = orig_stem

        parsed_doc = _apply_title_override(parsed_doc, title)
        ingested = ingest_parsed_document(
            parsed_doc,
            source_path,
            db_path=resolved_db_path,
            data_dir=resolved_data_dir,
        )
        if ingested.chunkCount <= 0:
            _cleanup_ingested_document(
                db_path=resolved_db_path,
                data_dir=resolved_data_dir,
                document_id=ingested.documentId,
            )
            return DocumentProcessResult(
                document_id=None,
                title=ingested.title,
                file_name=ingested.fileName,
                status="failed",
                page_count=ingested.pageCount,
                chunk_count=ingested.chunkCount,
                error_message="文档解析结果未生成任何可入库 chunk。",
            )

        _set_document_ready(
            db_path=resolved_db_path,
            data_dir=resolved_data_dir,
            ingested=ingested,
        )
        return DocumentProcessResult(
            document_id=ingested.documentId,
            title=ingested.title,
            file_name=ingested.fileName,
            status="ready",
            page_count=ingested.pageCount,
            chunk_count=ingested.chunkCount,
            error_message=None,
        )
    except ParseError as exc:
        return _build_failed_result(
            file_path=source_path,
            title=title or "",
            error_message=str(exc),
        )
    except Exception as exc:
        if "ingested" in locals():
            _cleanup_ingested_document(
                db_path=resolved_db_path,
                data_dir=resolved_data_dir,
                document_id=ingested.documentId,
            )
        return _build_failed_result(
            file_path=source_path,
            title=title or "",
            error_message=f"文档入库失败: {exc}",
        )


# Backward-compatible alias
process_pdf_document = process_document


def reprocess_document(
    document_id: str,
    *,
    db_path: Path | str,
    data_dir: Path | str,
) -> DocumentReprocessResult:
    resolved_db_path = _to_path(db_path)
    resolved_data_dir = _to_path(data_dir)

    with storage_connection(resolved_db_path) as conn:
        doc_row = conn.execute(
            "SELECT * FROM documents WHERE id = ?;",
            (document_id,),
        ).fetchone()

    if doc_row is None:
        raise FileNotFoundError("文档不存在。")

    source_path = Path(doc_row["file_path"])
    if not source_path.exists():
        raise FileNotFoundError("无法重新解析：原始上传文件不存在，请重新上传该资料。")

    try:
        parser = get_parser(source_path)
        parsed_doc = parser(source_path)
        parsed_doc.title = str(doc_row["title"])
        parsed_doc.fileName = str(doc_row["file_name"])
        replaced = replace_document_content(
            document_id,
            parsed_doc,
            source_path,
            db_path=resolved_db_path,
            data_dir=resolved_data_dir,
            expected_revision=str(doc_row["current_content_revision_id"]),
        )
        return DocumentReprocessResult(
            document_id=replaced.documentId,
            title=replaced.title,
            file_name=replaced.fileName,
            page_count=replaced.pageCount,
            chunk_count=replaced.chunkCount,
            deleted_counts=replaced.deletedCounts,
            retained_counts=replaced.retainedCounts,
            content_revision_id=replaced.contentRevisionId,
            learning_unit_titles=replaced.learningUnitTitles,
        )
    except SupersededScopeError:
        raise
    except ParseError as exc:
        return DocumentReprocessResult(
            document_id=document_id,
            title=str(doc_row["title"]),
            file_name=str(doc_row["file_name"]),
            page_count=int(doc_row["page_count"]),
            chunk_count=0,
            deleted_counts={},
            error_message=str(exc),
        )
    except NoChunksError as exc:
        return DocumentReprocessResult(
            document_id=document_id,
            title=str(doc_row["title"]),
            file_name=str(doc_row["file_name"]),
            page_count=int(doc_row["page_count"]),
            chunk_count=0,
            deleted_counts={},
            error_message=str(exc),
            error_code="NO_CHUNKS",
        )
    except Exception as exc:
        return DocumentReprocessResult(
            document_id=document_id,
            title=str(doc_row["title"]),
            file_name=str(doc_row["file_name"]),
            page_count=int(doc_row["page_count"]),
            chunk_count=0,
            deleted_counts={},
            error_message=f"文档重新处理失败: {exc}",
            error_code="REPROCESS_FAILED",
        )
