"""Document resource endpoints: upload, list, detail, ask, reading, reprocess, version."""

from __future__ import annotations

import os
import uuid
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

MAX_FILE_SIZE = 10 * 1024 * 1024  # 10MB
UPLOAD_READ_SIZE = 64 * 1024
DOCUMENT_PROCESSING_FAILED_MESSAGE = "document processing failed"
LLM_FAILED_MESSAGE = "failed to generate answer"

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
            if "没有可提取文本" in error_msg or "未生成任何可入库 chunk" in error_msg:
                raise HTTPException(
                    status_code=422,
                    detail={"code": "NO_TEXT_EXTRACTED", "message": error_msg},
                )
            raise HTTPException(
                status_code=500,
                detail={
                    "code": "DOCUMENT_PROCESSING_FAILED",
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
    llm_client, _provenance = model_access.require_client()

    # 调用问答 service
    result = ask_document_question(
        document_id=document_id,
        question=question,
        db_path=db_path,
        top_k=top_k,
        llm_client=llm_client,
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

    with connection(db_path) as conn:
        conn.execute("BEGIN;")
        doc = get_document(conn, document_id)
        if doc is None:
            raise HTTPException(
                status_code=404,
                detail={"code": "DOCUMENT_NOT_FOUND", "message": "文档不存在。"},
            )

    try:
        result = document_processor.reprocess_document(
            document_id,
            db_path=db_path,
            data_dir=data_dir,
        )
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
