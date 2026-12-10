from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from app.storage import readonly_connection
from app.storage.history import SupersededScopeError
from app.storage.repositories import list_current_learning_units

from . import teaching_organization
from .document_ingestion import (
    NoChunksError,
    find_document_with_same_source,
    ingest_parsed_document,
    replace_document_content,
    source_sha256,
)
from .document_parsers import ParsedDocument, ParseError, get_parser

logger = logging.getLogger(__name__)

#: One import accepts files up to this size. The upload route copies into a temp
#: file with the same bound, so the limit has one definition.
MAX_IMPORT_FILE_BYTES = 10 * 1024 * 1024

#: Stable failure codes of one file in a batch import. They are the contract the
#: API maps onto a status code and the client maps onto copy, so no side parses a
#: message. ``NO_TEXT_EXTRACTED`` is the recoverable "this file has no text"
#: answer; every other processing failure is the generic one.
NO_TEXT_EXTRACTED = "NO_TEXT_EXTRACTED"
DOCUMENT_PROCESSING_FAILED = "DOCUMENT_PROCESSING_FAILED"
UNSUPPORTED_FILE_TYPE = "UNSUPPORTED_FILE_TYPE"
FILE_TOO_LARGE = "FILE_TOO_LARGE"
SOURCE_NOT_FOUND = "SOURCE_NOT_FOUND"
SOURCE_NOT_READABLE = "SOURCE_NOT_READABLE"
SOURCE_NOT_A_FILE = "SOURCE_NOT_A_FILE"
IMPORT_FAILED = "IMPORT_FAILED"
TEACHING_ORGANIZATION_FAILED = "TEACHING_ORGANIZATION_FAILED"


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


class DocumentNotFoundError(FileNotFoundError):
    """The requested document does not exist in the local index."""


def _to_path(value: Path | str) -> Path:
    return Path(value)


class _BatchSourceError(Exception):
    """A per-file refusal that the batch reports instead of raising."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def classify_failure_code(error_message: str | None) -> str:
    """Which stable code answers a failed parse/ingest.

    One definition, used by the single upload route and by batch import, so the
    two entries cannot disagree about which failures are "no text".
    """

    message = error_message or ""
    if "没有可提取文本" in message or "未生成任何可入库 chunk" in message:
        return NO_TEXT_EXTRACTED
    return DOCUMENT_PROCESSING_FAILED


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
            orig_name = Path(original_filename.replace("\\", "/")).name
            orig_stem = Path(orig_name).stem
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
        return DocumentProcessResult(
            document_id=ingested.documentId,
            title=ingested.title,
            file_name=ingested.fileName,
            status=ingested.status,
            page_count=ingested.pageCount,
            chunk_count=ingested.chunkCount,
            error_message=None,
        )
    except (ParseError, NoChunksError) as exc:
        return _build_failed_result(
            file_path=source_path,
            title=title or "",
            error_message=str(exc),
        )
    except Exception as exc:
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

    with readonly_connection(resolved_db_path) as conn:
        doc_row = conn.execute(
            "SELECT * FROM documents WHERE id = ?;",
            (document_id,),
        ).fetchone()

    if doc_row is None:
        raise DocumentNotFoundError("文档不存在。")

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


# ---------------------------------------------------------------------------
# Batch import: one request, many materials, one material per file
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class BatchImportedMaterial:
    """One file that became (or already was) exactly one material.

    ``status`` says whether this request created the material (``created``) or
    found the same content already imported (``existing``); ``organization`` says
    what the teaching-organization step of this same request did, so a failure
    there stays visible without hiding the material that did land.
    """

    file_name: str
    source_path: str | None
    document_id: str
    title: str
    status: str
    chunk_count: int
    unit_count: int
    unit_titles: list[str]
    organization: str
    organization_code: str | None = None
    organization_message: str | None = None


@dataclass(slots=True)
class BatchImportFailure:
    """One file that produced nothing, with the reason the caller can act on."""

    file_name: str
    source_path: str | None
    code: str
    message: str


@dataclass(slots=True)
class BatchImportResult:
    imported: list[BatchImportedMaterial] = field(default_factory=list)
    failed: list[BatchImportFailure] = field(default_factory=list)


def _current_units(document_id: str, *, db_path: Path | str) -> tuple[int, list[str]]:
    """Read the chapters this material currently shows. Read-only, no generation."""

    with readonly_connection(Path(db_path)) as connection:
        rows = list_current_learning_units(connection, document_id)
    return len(rows), [str(row["title"]) for row in rows]


def _organize_material(
    document_id: str, *, db_path: Path | str, organize_units: bool
) -> tuple[int, list[str], str, str | None, str | None]:
    """Run the explicit organization step for one imported material.

    The grouping and wording stay with ``teaching_organization`` (which in turn
    calls the chapter owner); this function only decides that this request asked
    for organization and translates its failure into a per-file result. A failed
    organization never rolls back the material: the file is imported either way.
    """

    if not organize_units:
        unit_count, titles = _current_units(document_id, db_path=db_path)
        return unit_count, titles, "skipped", None, None
    try:
        result = teaching_organization.organize_document(document_id, db_path=db_path)
    except teaching_organization.TeachingOrganizationError as exc:
        unit_count, titles = _current_units(document_id, db_path=db_path)
        return unit_count, titles, "failed", exc.code, exc.message
    except Exception as exc:  # noqa: BLE001 - one file must not end the batch
        unit_count, titles = _current_units(document_id, db_path=db_path)
        return (
            unit_count,
            titles,
            "failed",
            TEACHING_ORGANIZATION_FAILED,
            f"教学组织失败: {exc}",
        )
    units = result["units"]
    return len(units), [str(unit["title"]) for unit in units], "organized", None, None


def import_materials(
    sources: Sequence[Path | str],
    *,
    db_path: Path | str,
    data_dir: Path | str,
    organize_units: bool = True,
    original_filenames: Mapping[Path, str] | None = None,
) -> BatchImportResult:
    """Import many files as many materials, one material per file.

    Shape (decided for #424): one file is one material, so the material list can
    search, delete and re-import each note on its own; a note's chapters are the
    units #414 already derives from its outermost headings, and a note without
    headings is exactly one unit named after the material.

    Two rules this function owns, and nothing else does:

    * **Isolation** - a file that cannot be read, parsed or stored lands in
      ``failed`` with a stable code, and the rest of the batch continues. Nothing
      is swallowed: every source appears in exactly one of the two lists.
    * **Idempotency** - material identity is the content fingerprint of the
      stored source (see ``document_ingestion.find_document_with_same_source``).
      Importing the same bytes again reports the existing material instead of
      creating a copy, and says so through ``status="existing"``.

    Organization is not a side effect of parsing: it happens only when this
    explicit request asks for it (``organize_units``), and it goes through the
    single owner ``teaching_organization.organize_document``.
    """

    resolved_db_path = _to_path(db_path)
    resolved_data_dir = _to_path(data_dir)
    result = BatchImportResult()

    for source in sources:
        source_path = _to_path(source)
        original_name = original_filenames.get(source_path) if original_filenames is not None else None
        display_name = original_name or source_path.name
        try:
            if not source_path.exists():
                raise _BatchSourceError(SOURCE_NOT_FOUND, f"文件不存在: {source_path}")
            if not source_path.is_file():
                raise _BatchSourceError(SOURCE_NOT_A_FILE, f"不是文件: {source_path}")
            try:
                get_parser(source_path)
            except ParseError as exc:
                raise _BatchSourceError(UNSUPPORTED_FILE_TYPE, str(exc)) from exc
            size = source_path.stat().st_size
            if size > MAX_IMPORT_FILE_BYTES:
                raise _BatchSourceError(
                    FILE_TOO_LARGE,
                    f"文件过大，当前最大支持 {MAX_IMPORT_FILE_BYTES // (1024 * 1024)}MB",
                )
            fingerprint = source_sha256(source_path)
        except _BatchSourceError as exc:
            result.failed.append(
                BatchImportFailure(
                    file_name=display_name,
                    source_path=str(source_path),
                    code=exc.code,
                    message=exc.message,
                )
            )
            continue
        except OSError as exc:
            result.failed.append(
                BatchImportFailure(
                    file_name=display_name,
                    source_path=str(source_path),
                    code=SOURCE_NOT_READABLE,
                    message=f"文件不可读: {exc}",
                )
            )
            continue

        try:
            existing = find_document_with_same_source(
                fingerprint, size, db_path=resolved_db_path
            )
            if existing is not None:
                document_id = existing.documentId
                title = existing.title
                chunk_count = existing.chunkCount
                status = "existing"
            else:
                processed = process_document(
                    source_path,
                    db_path=resolved_db_path,
                    data_dir=resolved_data_dir,
                    original_filename=original_name,
                )
                if processed.status != "ready" or processed.document_id is None:
                    code = classify_failure_code(processed.error_message)
                    result.failed.append(
                        BatchImportFailure(
                            file_name=display_name,
                            source_path=str(source_path),
                            code=code,
                            message=processed.error_message or "文档处理失败。",
                        )
                    )
                    continue
                document_id = processed.document_id
                title = processed.title
                chunk_count = processed.chunk_count
                status = "created"

            unit_count, titles, organization, code, message = _organize_material(
                document_id,
                db_path=resolved_db_path,
                organize_units=organize_units,
            )
            result.imported.append(
                BatchImportedMaterial(
                    file_name=display_name,
                    source_path=str(source_path),
                    document_id=document_id,
                    title=title,
                    status=status,
                    chunk_count=chunk_count,
                    unit_count=unit_count,
                    unit_titles=titles,
                    organization=organization,
                    organization_code=code,
                    organization_message=message,
                )
            )
        except Exception as exc:  # noqa: BLE001 - one file must not end the batch
            logger.warning("batch import failed for %s: %s", source_path, exc)
            result.failed.append(
                BatchImportFailure(
                    file_name=display_name,
                    source_path=str(source_path),
                    code=IMPORT_FAILED,
                    message=f"文档入库失败: {exc}",
                )
            )

    return result

