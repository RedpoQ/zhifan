"""Document resource endpoints: upload, list, detail, ask, reading, reprocess, version."""

from __future__ import annotations

import base64
import binascii
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field

from app.services import document_processor, get_parser, model_access
from app.services.question_answering import ask_document_question
from app.storage import connection, database, readonly_connection
from app.storage.repositories import get_document
from app.version import get_version

router = APIRouter()

MAX_FILE_SIZE = document_processor.MAX_IMPORT_FILE_BYTES
UPLOAD_READ_SIZE = 64 * 1024
DOCUMENT_PROCESSING_FAILED_MESSAGE = "document processing failed"
LLM_FAILED_MESSAGE = "failed to generate answer"

#: One batch import request: how many files it accepts, and how much decoded
#: inline content it accepts. Both are request-shape bounds, not business rules.
MAX_BATCH_FILES = 200
MAX_BATCH_INLINE_BYTES = 32 * 1024 * 1024

_UNNAMED_FALLBACK = "未命名资料"
VERSION_INFO = get_version()
SUPPORTED_EXTENSIONS = [".pdf", ".md", ".markdown", ".pptx", ".docx"]


def _sanitize_display_title(title: str, file_name: str | None = None) -> str:
    """Return a human-readable display title.

    If the stored title looks like a hex hash (legacy data), fall back to the
    original file name stem or a generic placeholder.
    """
    import re

    stripped = title.strip()
    # Detect 32-char hex strings (MD5 / UUID-without-dashes)
    if stripped and re.fullmatch(r"[0-9a-fA-F]{32}", stripped):
        if file_name:
            stem = Path(file_name).stem
            if stem and not re.fullmatch(r"[0-9a-fA-F]{32}", stem):
                return stem
        return _UNNAMED_FALLBACK
    return stripped or _UNNAMED_FALLBACK


class UploadResponse(BaseModel):
    documentId: str | None
    title: str
    fileName: str
    status: str
    pageCount: int
    chunkCount: int
    errorMessage: str | None


def _get_tmp_dir() -> Path:
    tmp_dir = database.get_default_data_dir() / "uploads" / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    return tmp_dir


@router.post("/documents/upload", response_model=UploadResponse)
def upload_document(
    file: UploadFile,
    title: str | None = Form(default=None),
) -> UploadResponse:
    if not file.filename:
        raise HTTPException(
            status_code=400,
            detail={"code": "UNSUPPORTED_FILE_TYPE", "message": "未提供文件名。"},
        )

    suffix = Path(file.filename).suffix.lower()
    try:
        get_parser(Path(file.filename))
    except Exception:
        if suffix == ".ppt":
            raise HTTPException(
                status_code=400,
                detail={
                    "code": "UNSUPPORTED_FILE_TYPE",
                    "message": "旧版 .ppt 暂不支持，请转换为 .pptx 后上传。",
                },
            )
        if suffix == ".doc":
            raise HTTPException(
                status_code=400,
                detail={
                    "code": "UNSUPPORTED_FILE_TYPE",
                    "message": "暂不支持 .doc，请转换为 .docx 后上传。",
                },
            )
        raise HTTPException(
            status_code=400,
            detail={
                "code": "UNSUPPORTED_FILE_TYPE",
                "message": f"不支持的文件格式: {suffix}。当前支持: .pdf, .md, .markdown, .pptx, .docx",
            },
        )

    tmp_dir = _get_tmp_dir()
    tmp_filename = f"{uuid.uuid4().hex}{suffix}"
    tmp_path = tmp_dir / tmp_filename

    try:
        # FastAPI dispatches this synchronous route through its bounded worker
        # pool. File copying, parsing and SQLite work stay off the event loop;
        # each processor creates its connections in that same worker thread.
        # Multipart parsing has already spooled the upload before this route:
        # this bounds our copy/read, not the entire HTTP request body.
        remaining = MAX_FILE_SIZE
        with tmp_path.open("xb") as target:
            while content := file.file.read(min(UPLOAD_READ_SIZE, remaining + 1)):
                remaining -= len(content)
                if remaining < 0:
                    raise HTTPException(
                        status_code=413,
                        detail={"code": "FILE_TOO_LARGE", "message": "文件大小超过 10MB 限制。"},
                    )
                target.write(content)

        db_path = database.get_default_database_path()
        data_dir = database.get_default_data_dir()

        result = document_processor.process_document(
            tmp_path,
            db_path=db_path,
            data_dir=data_dir,
            title=title,
            original_filename=file.filename,
        )

        if result.status == "failed":
            error_msg = result.error_message or "文档处理失败。"
            if document_processor.classify_failure_code(result.error_message) == document_processor.NO_TEXT_EXTRACTED:
                raise HTTPException(
                    status_code=422,
                    detail={"code": document_processor.NO_TEXT_EXTRACTED, "message": error_msg},
                )
            raise HTTPException(
                status_code=500,
                detail={
                    "code": document_processor.DOCUMENT_PROCESSING_FAILED,
                    "message": DOCUMENT_PROCESSING_FAILED_MESSAGE,
                },
            )

        return UploadResponse(
            documentId=result.document_id,
            title=_sanitize_display_title(result.title, result.file_name),
            fileName=result.file_name,
            status=result.status,
            pageCount=result.page_count,
            chunkCount=result.chunk_count,
            errorMessage=result.error_message,
        )
    finally:
        if tmp_path.exists():
            tmp_path.unlink()


# ---------------------------------------------------------------------------
# POST /api/documents/import-batch
# ---------------------------------------------------------------------------


class BatchImportInlineFile(BaseModel):
    """One browser-selected file: the client always has bytes, never a path."""

    fileName: str = Field(min_length=1, max_length=512)
    relativePath: str | None = Field(default=None, max_length=2048)
    contentBase64: str


class BatchImportRequest(BaseModel):
    """Exactly one source: a folder, a list of local paths, or inline files.

    ``directory``/``paths`` are the local-first shape: the backend is the user's
    own process (loopback HTTP or desktop IPC), and the notes are on the same
    machine, so a path is the honest way to say which files to import. ``files``
    is what a browser can send, because it has contents and no paths. All three
    end in the same Application entry, so there is one import rule, not three.
    """

    directory: str | None = Field(default=None, max_length=4096)
    paths: list[str] | None = Field(default=None, max_length=MAX_BATCH_FILES)
    files: list[BatchImportInlineFile] | None = Field(default=None, max_length=MAX_BATCH_FILES)
    organizeUnits: bool = True


class BatchImportOrganization(BaseModel):
    status: Literal["organized", "skipped", "failed"]
    code: str | None
    message: str | None


class BatchImportItem(BaseModel):
    fileName: str
    relativePath: str | None
    sourcePath: str | None
    documentId: str
    title: str
    #: ``created``: this request made the material. ``existing``: the same bytes
    #: were already imported and no copy was made.
    status: Literal["created", "existing"]
    chunkCount: int
    unitCount: int
    unitTitles: list[str]
    organization: BatchImportOrganization


class BatchImportFailureItem(BaseModel):
    fileName: str
    relativePath: str | None
    sourcePath: str | None
    code: str
    message: str


class BatchImportResponse(BaseModel):
    """Both lists are always present: nothing is swallowed and nothing is faked.

    A partially failed batch is a 200: the files in ``imported`` really landed and
    must stay usable, so the client shows both lists instead of one verdict.
    """

    imported: list[BatchImportItem]
    failed: list[BatchImportFailureItem]
    importedCount: int
    createdCount: int
    existingCount: int
    failedCount: int
    unitCount: int


def _batch_sources_from_directory(directory: str) -> list[Path]:
    root = Path(directory).expanduser()
    if not root.is_dir():
        raise HTTPException(
            status_code=404,
            detail={"code": "DIRECTORY_NOT_FOUND", "message": f"目录不存在: {directory}"},
        )
    sources: list[Path] = []
    for candidate in sorted(root.rglob("*")):
        if not candidate.is_file():
            continue
        if any(part.startswith(".") for part in candidate.relative_to(root).parts):
            continue
        if candidate.suffix.lower() in SUPPORTED_EXTENSIONS:
            sources.append(candidate)
    if not sources:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "NO_IMPORTABLE_FILES",
                "message": "这个目录下没有可导入的 PDF / Markdown / PPTX / DOCX 文件。",
            },
        )
    if len(sources) > MAX_BATCH_FILES:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "TOO_MANY_FILES",
                "message": f"一次最多导入 {MAX_BATCH_FILES} 个文件，请选择更小的目录。",
            },
        )
    return sources


def _materialize_inline_files(
    files: list[BatchImportInlineFile],
) -> tuple[dict[Path, BatchImportInlineFile], list[BatchImportFailureItem], list[Path]]:
    """Write uploaded file contents into the upload temp dir."""
    tmp_files: dict[Path, BatchImportInlineFile] = {}
    failures: list[BatchImportFailureItem] = []
    written: list[Path] = []
    total = sum(len(item.contentBase64) for item in files) * 3 // 4
    if total > MAX_BATCH_INLINE_BYTES:
        raise HTTPException(
            status_code=413,
            detail={
                "code": "BATCH_TOO_LARGE",
                "message": f"一次最多上传 {MAX_BATCH_INLINE_BYTES // (1024 * 1024)}MB 内容，请分批导入。",
            },
        )
    tmp_dir = _get_tmp_dir()
    for item in files:
        suffix = Path(item.fileName).suffix.lower()
        if suffix not in SUPPORTED_EXTENSIONS:
            failures.append(
                BatchImportFailureItem(
                    fileName=item.fileName,
                    relativePath=item.relativePath,
                    sourcePath=None,
                    code=document_processor.UNSUPPORTED_FILE_TYPE,
                    message=f"不支持的文件格式: {suffix or '(无扩展名)'}。当前支持: {', '.join(SUPPORTED_EXTENSIONS)}",
                )
            )
            continue
        try:
            content = base64.b64decode(item.contentBase64, validate=True)
        except (ValueError, binascii.Error):
            failures.append(
                BatchImportFailureItem(
                    fileName=item.fileName,
                    relativePath=item.relativePath,
                    sourcePath=None,
                    code="INVALID_FILE_CONTENT",
                    message="文件内容无法解码，请重试。",
                )
            )
            continue
        if len(content) > MAX_FILE_SIZE:
            failures.append(
                BatchImportFailureItem(
                    fileName=item.fileName,
                    relativePath=item.relativePath,
                    sourcePath=None,
                    code=document_processor.FILE_TOO_LARGE,
                    message=f"文件过大，当前最大支持 {MAX_FILE_SIZE // (1024 * 1024)}MB",
                )
            )
            continue
        tmp_path = tmp_dir / f"{uuid.uuid4().hex}{suffix}"
        tmp_path.write_bytes(content)
        written.append(tmp_path)
        tmp_files[tmp_path] = item
    return tmp_files, failures, written


@router.post("/documents/import-batch", response_model=BatchImportResponse)
def import_documents_batch(body: BatchImportRequest) -> BatchImportResponse:
    """Import many files in one request: one material per file, units per material.

    The business rules stay where they already live: material identity and
    publishing in ``document_ingestion``/``document_processor``, chapter grouping
    in ``teaching_organization``. This handler only adapts the three request
    shapes onto that one Application entry and maps its per-file results onto the
    response, so a partially failed batch is still a 200 with both lists.
    """

    provided = [source is not None for source in (body.directory, body.paths, body.files)]
    if sum(provided) != 1:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "IMPORT_SOURCE_INVALID",
                "message": "请且只请提供一种来源：目录、文件路径列表或文件内容。",
            },
        )

    db_path = database.get_default_database_path()
    data_dir = database.get_default_data_dir()
    is_inline = body.files is not None
    inline_files: dict[Path, BatchImportInlineFile] = {}
    labels: dict[Path, str | None] = {}
    written: list[Path] = []
    inline_failures: list[BatchImportFailureItem] = []
    try:
        if body.directory is not None:
            sources = _batch_sources_from_directory(body.directory)
        elif body.paths is not None:
            if not body.paths:
                raise HTTPException(
                    status_code=422,
                    detail={"code": "IMPORT_SOURCE_INVALID", "message": "文件列表为空。"},
                )
            sources = [Path(value).expanduser() for value in body.paths]
        else:
            inline_files, inline_failures, written = _materialize_inline_files(body.files or [])
            sources = list(inline_files)
            labels = {path: item.relativePath for path, item in inline_files.items()}

        result = document_processor.import_materials(
            sources,
            db_path=db_path,
            data_dir=data_dir,
            organize_units=body.organizeUnits,
            original_filenames={path: item.fileName for path, item in inline_files.items()},
        )
    finally:
        for path in written:
            if path.exists():
                path.unlink()

    imported = [
        BatchImportItem(
            fileName=item.file_name,
            relativePath=labels.get(Path(item.source_path)) if is_inline and item.source_path else None,
            sourcePath=None if is_inline else item.source_path,
            documentId=item.document_id,
            title=_sanitize_display_title(item.title, item.file_name),
            status=item.status,
            chunkCount=item.chunk_count,
            unitCount=item.unit_count,
            unitTitles=item.unit_titles,
            organization=BatchImportOrganization(
                status=item.organization,
                code=item.organization_code,
                message=item.organization_message,
            ),
        )
        for item in result.imported
    ]
    failed = [
        BatchImportFailureItem(
            fileName=item.file_name,
            relativePath=labels.get(Path(item.source_path)) if is_inline and item.source_path else None,
            sourcePath=None if is_inline else item.source_path,
            code=item.code,
            message=item.message,
        )
        for item in result.failed
    ] + inline_failures

    return BatchImportResponse(
        imported=imported,
        failed=failed,
        importedCount=len(imported),
        createdCount=sum(1 for item in imported if item.status == "created"),
        existingCount=sum(1 for item in imported if item.status == "existing"),
        failedCount=len(failed),
        unitCount=sum(item.unitCount for item in imported),
    )


# ---------------------------------------------------------------------------
# GET /api/documents
# ---------------------------------------------------------------------------


class DocumentListItem(BaseModel):
    id: str
    title: str
    fileName: str
    pageCount: int
    chunkCount: int
    status: str
    createdAt: str


class DocumentListResponse(BaseModel):
    documents: list[DocumentListItem]
    total: int


@router.get("/documents", response_model=DocumentListResponse)
def list_all_documents() -> DocumentListResponse:
    db_path = database.get_default_database_path()
    with readonly_connection(db_path) as conn:
        conn.execute("BEGIN;")
        rows = conn.execute(
            """
            SELECT d.*,
                   COALESCE(c.cnt, 0) AS chunk_count
            FROM documents d
            LEFT JOIN (
                SELECT document_id, COUNT(*) AS cnt
                FROM chunks
                GROUP BY document_id
            ) c ON c.document_id = d.id
            ORDER BY d.created_at DESC;
            """
        ).fetchall()

    documents = [
        DocumentListItem(
            id=row["id"],
            title=_sanitize_display_title(row["title"], row["file_name"]),
            fileName=row["file_name"],
            pageCount=row["page_count"],
            chunkCount=row["chunk_count"],
            status=row["status"],
            createdAt=row["created_at"],
        )
        for row in rows
    ]

    return DocumentListResponse(documents=documents, total=len(documents))


# ---------------------------------------------------------------------------
# GET /api/documents/{document_id}
# ---------------------------------------------------------------------------


class DocumentDetailResponse(BaseModel):
    id: str
    title: str
    fileName: str
    pageCount: int
    chunkCount: int
    status: str
    createdAt: str


@router.get("/documents/{document_id}", response_model=DocumentDetailResponse)
def get_document_detail(document_id: str) -> DocumentDetailResponse:
    db_path = database.get_default_database_path()
    with readonly_connection(db_path) as conn:
        conn.execute("BEGIN;")
        doc = get_document(conn, document_id)
        chunk_count = conn.execute("SELECT COUNT(*) FROM chunks WHERE document_id = ?", (document_id,)).fetchone()[0]

    if doc is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "DOCUMENT_NOT_FOUND", "message": "文档不存在。"},
        )

    return DocumentDetailResponse(
        id=doc["id"],
        title=_sanitize_display_title(doc["title"], doc["file_name"]),
        fileName=doc["file_name"],
        pageCount=doc["page_count"],
        chunkCount=chunk_count,
        status=doc["status"],
        createdAt=doc["created_at"],
    )


# ---------------------------------------------------------------------------
# POST /api/documents/{document_id}/ask
# ---------------------------------------------------------------------------


class AskRequest(BaseModel):
    question: str
    topK: int = Field(default=5, ge=1, le=10)


class CitationItem(BaseModel):
    pageNumber: int
    chunkId: str
    quote: str


class AskResponse(BaseModel):
    documentId: str
    question: str
    answer: str
    citations: list[CitationItem]
    status: str
    errorMessage: str | None


@router.post("/documents/{document_id}/ask", response_model=AskResponse)
async def ask_document(
    document_id: str,
    body: AskRequest,
) -> AskResponse:
    # 校验 question
    question = body.question.strip()
    if not question:
        raise HTTPException(
            status_code=422,
            detail={"code": "INVALID_QUESTION", "message": "问题不能为空。"},
        )

    top_k = body.topK

    # 查询 document
    db_path = database.get_default_database_path()
    with connection(db_path) as conn:
        doc = get_document(conn, document_id)

    if doc is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "DOCUMENT_NOT_FOUND", "message": "文档不存在。"},
        )

    if doc["status"] != "ready":
        raise HTTPException(
            status_code=409,
            detail={"code": "DOCUMENT_NOT_READY", "message": "文档尚未就绪。"},
        )

    # The client comes from the one owner of "is there a model"; without one it
    # raises ``ModelUnavailable`` and the app-level handler answers 503 with the
    # same code/reason/message as question generation and grounded AI tasks.
    # No session id: document Q&A is one question over a document, not part of a
    # dialogue, so there is no conversation to follow and the client keeps
    # ``provider_headers``' process-wide id (#520).
    access = model_access.require_access()
    llm_client = access.client

    started = datetime.now(UTC)
    try:
        result = ask_document_question(
            document_id=document_id,
            question=question,
            db_path=db_path,
            top_k=top_k,
            llm_client=llm_client,
        )
    except Exception:
        model_access.record_call(
            access=access,
            started_at=started,
            status="error",
            source="document_ask",
            usage=model_access.response_usage(llm_client),
        )
        raise
    if result.status in ("answered", "llm_failed"):
        model_access.record_call(
            access=access,
            started_at=started,
            status="ok" if result.status == "answered" else "error",
            source="document_ask",
            usage=model_access.response_usage(llm_client),
        )

    if result.status == "llm_failed":
        raise HTTPException(
            status_code=502,
            detail={"code": "LLM_FAILED", "message": LLM_FAILED_MESSAGE},
        )

    # 构建响应
    citations = [
        CitationItem(
            pageNumber=c.page_number,
            chunkId=c.chunk_id,
            quote=c.quote,
        )
        for c in result.citations
    ]

    # no_context 时覆盖 answer
    answer = result.answer
    if result.status == "no_context":
        answer = "资料中没有检索到足够相关内容，无法基于当前资料回答。"

    return AskResponse(
        documentId=result.document_id,
        question=result.question,
        answer=answer,
        citations=citations,
        status=result.status,
        errorMessage=result.error_message,
    )


# ---------------------------------------------------------------------------
# Learning Units API
# ---------------------------------------------------------------------------


class ReadingBlock(BaseModel):
    id: str
    text: str
    section: str | None
    chunkIds: list[str]
    locationType: Literal["logical", "page", "slide"]
    number: int | None = None
    sources: list[dict[str, Any]]


class LearningUnitReadingResponse(BaseModel):
    documentId: str
    learningUnitId: str
    contentRevisionId: str | None
    documentTitle: str
    unitTitle: str
    status: Literal["RESOLVED", "PAGE_SCOPE", "UNLOCATABLE"]
    blocks: list[ReadingBlock]
    limitations: list[str]


class DocumentSectionReadingResponse(BaseModel):
    """One structural section of the material, read without a learning unit.

    Same text/source/revision semantics as ``LearningUnitReadingResponse``; the
    identity is the document's own section anchor instead of a unit id, because
    reading must exist before teaching organization (#387).
    """

    documentId: str
    sectionKey: str
    sectionTitle: str
    contentRevisionId: str | None
    documentTitle: str
    status: Literal["RESOLVED", "PAGE_SCOPE", "UNLOCATABLE"]
    blocks: list[ReadingBlock]
    limitations: list[str]


@router.get("/documents/{document_id}/reading", response_model=DocumentSectionReadingResponse)
def get_document_section_reading(document_id: str, section: str = Query(min_length=1)) -> dict:
    """Read one section anchor the outline already shows. Read-only, no model."""

    from app.services.document_reading import read_document_section

    try:
        return read_document_section(document_id, section, db_path=database.get_default_database_path())
    except LookupError as exc:
        raise HTTPException(status_code=404, detail={"code": "READING_ANCHOR_NOT_FOUND", "message": str(exc)}) from exc


@router.get("/documents/{document_id}/learning-units/{learning_unit_id}/reading", response_model=LearningUnitReadingResponse)
def get_learning_unit_reading(document_id: str, learning_unit_id: str) -> dict:
    from app.services.document_reading import read_learning_unit

    try:
        return read_learning_unit(document_id, learning_unit_id, db_path=database.get_default_database_path())
    except LookupError as exc:
        raise HTTPException(status_code=404, detail={"code": "LEARNING_UNIT_NOT_FOUND", "message": str(exc)}) from exc

class ReprocessResponse(BaseModel):
    documentId: str
    chunksCount: int
    learningUnitsCount: int
    learningUnitTitles: list[str]
    deletedCounts: dict[str, int]
    retainedCounts: dict[str, int]
    contentRevisionId: str
    warning: str | None = None


class VersionResponse(BaseModel):
    backendVersion: str
    displayVersion: str
    appModulePath: str
    backendCwd: str
    databasePath: str
    supportedExtensions: list[str]
    supportsDocx: bool
    hasParseDocx: bool


@router.post("/documents/{document_id}/reprocess", response_model=ReprocessResponse)
def reprocess_document(document_id: str) -> ReprocessResponse:
    db_path = database.get_default_database_path()
    data_dir = database.get_default_data_dir()

    try:
        result = document_processor.reprocess_document(
            document_id,
            db_path=db_path,
            data_dir=data_dir,
        )
    except document_processor.DocumentNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail={"code": "DOCUMENT_NOT_FOUND", "message": str(exc)},
        ) from exc
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=409,
            detail={"code": "SOURCE_FILE_MISSING", "message": str(exc)},
        ) from exc

    if result.error_message:
        raise HTTPException(
            status_code=422,
            detail={
                "code": result.error_code or "REPROCESS_FAILED",
                "message": result.error_message,
            },
        )

    return ReprocessResponse(
        documentId=document_id,
        chunksCount=result.chunk_count,
        learningUnitsCount=len(result.learning_unit_titles),
        learningUnitTitles=result.learning_unit_titles,
        deletedCounts=result.deleted_counts,
        retainedCounts=result.retained_counts,
        contentRevisionId=result.content_revision_id,
        warning=None,
    )


@router.get("/version", response_model=VersionResponse)
def get_version() -> VersionResponse:
    return VersionResponse(
        backendVersion=VERSION_INFO["version"],
        displayVersion=VERSION_INFO["display_version"],
        appModulePath=str(Path(__file__).resolve().parents[1] / "main.py"),
        backendCwd=os.getcwd(),
        databasePath=str(database.get_default_database_path()),
        supportedExtensions=SUPPORTED_EXTENSIONS,
        supportsDocx=".docx" in SUPPORTED_EXTENSIONS,
        hasParseDocx=".docx" in SUPPORTED_EXTENSIONS,
    )
