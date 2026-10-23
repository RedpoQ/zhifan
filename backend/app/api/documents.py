from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from app.services import document_processor, get_parser
from app.services.answer_service import submit_answer, InvalidObservationSubmission
from app.services.learning_unit_service import (
    generate_learning_units_for_document,
    save_learning_units,
)
from app.services.llm_client import DeepSeekClient, LLMConfigurationError
from app.services.question_answering import ask_document_question
from app.services.question_service import (
    generate_questions_for_learning_unit,
    save_questions,
)
from app.services.question_delivery import (
    LearnerTextContractError,
    learner_delivery,
    learner_delivery_stem,
)
from app.services.question_types import normalize_question_type
from app.storage.history import require_current_unit, require_revision
from app.storage import database
from app.storage.repositories import (
    get_document,
    get_question,
    get_weakness_item,
    list_current_learning_units,
    list_questions,
    list_current_weakness_items,
)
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
    with database.get_connection(db_path) as conn:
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
    with database.get_connection(db_path) as conn:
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
    with database.get_connection(db_path) as conn:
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

    # 创建 DeepSeek client
    try:
        llm_client = DeepSeekClient.from_env()
    except LLMConfigurationError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "LLM_NOT_CONFIGURED", "message": str(exc)},
        )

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


@router.get("/documents/{document_id}/learning-units/{learning_unit_id}/reading", response_model=LearningUnitReadingResponse)
def get_learning_unit_reading(document_id: str, learning_unit_id: str) -> dict:
    from app.services.document_reading import read_learning_unit

    try:
        return read_learning_unit(document_id, learning_unit_id, db_path=database.get_default_database_path())
    except LookupError as exc:
        raise HTTPException(status_code=404, detail={"code": "LEARNING_UNIT_NOT_FOUND", "message": str(exc)}) from exc


class SourceRefItem(BaseModel):
    page: int
    excerpt: str
    chunkId: str


class LearningUnitItem(BaseModel):
    id: str
    documentId: str
    title: str
    summary: str
    keyPoints: list[str]
    difficulties: list[str]
    sourceRefs: list[SourceRefItem]
    status: str


class LearningUnitListResponse(BaseModel):
    documentId: str
    units: list[LearningUnitItem]
    total: int


@router.get(
    "/documents/{document_id}/learning-units",
    response_model=LearningUnitListResponse,
)
def get_learning_units(document_id: str) -> LearningUnitListResponse:
    db_path = database.get_default_database_path()
    with database.get_connection(db_path) as conn:
        conn.execute("BEGIN;")
        doc = get_document(conn, document_id)
        if doc is None:
            raise HTTPException(
                status_code=404,
                detail={"code": "DOCUMENT_NOT_FOUND", "message": "文档不存在。"},
            )

        rows = list_current_learning_units(conn, document_id)

    units = []
    for row in rows:
        units.append(
            LearningUnitItem(
                id=row["id"],
                documentId=row["document_id"],
                title=row["title"],
                summary=row["summary"] or "",
                keyPoints=json.loads(row["key_points_json"]) if row["key_points_json"] else [],
                difficulties=json.loads(row["difficulties_json"]) if row["difficulties_json"] else [],
                sourceRefs=[
                    SourceRefItem(page=sr["page"], excerpt=sr["excerpt"], chunkId=sr["chunkId"])
                    for sr in json.loads(row["source_refs_json"])
                ]
                if row["source_refs_json"]
                else [],
                status=row["status"],
            )
        )

    return LearningUnitListResponse(
        documentId=document_id,
        units=units,
        total=len(units),
    )


class GenerateLearningUnitsResponse(BaseModel):
    documentId: str
    generated: int
    units: list[LearningUnitItem]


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


@router.post(
    "/documents/{document_id}/generate-learning-units",
    response_model=GenerateLearningUnitsResponse,
)
def generate_learning_units(document_id: str) -> GenerateLearningUnitsResponse:
    db_path = database.get_default_database_path()

    with database.get_connection(db_path) as conn:
        conn.execute("BEGIN;")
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

        # 检查是否已存在 learning units，如果存在则直接返回
        existing_rows = list_current_learning_units(conn, document_id)
        if existing_rows:
            units = []
            for row in existing_rows:
                units.append(
                    LearningUnitItem(
                        id=row["id"],
                        documentId=row["document_id"],
                        title=row["title"],
                        summary=row["summary"] or "",
                        keyPoints=json.loads(row["key_points_json"]) if row["key_points_json"] else [],
                        difficulties=json.loads(row["difficulties_json"]) if row["difficulties_json"] else [],
                        sourceRefs=[
                            SourceRefItem(page=sr["page"], excerpt=sr["excerpt"], chunkId=sr["chunkId"])
                            for sr in json.loads(row["source_refs_json"])
                        ]
                        if row["source_refs_json"]
                        else [],
                        status=row["status"],
                    )
                )

            return GenerateLearningUnitsResponse(
                documentId=document_id,
                generated=len(units),
                units=units,
            )

    # 生成 learning units
    generated = generate_learning_units_for_document(
        document_id,
        db_path=db_path,
    )

    if not generated:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "NO_CHUNKS",
                "message": "文档没有可学习的 chunk，无法生成学习单元。",
            },
        )

    save_learning_units(document_id, generated, db_path=db_path)

    # 重新读取
    with database.get_connection(db_path) as conn:
        conn.execute("BEGIN;")
        require_revision(conn, document_id, generated[0].content_revision_id)
        rows = list_current_learning_units(conn, document_id)

    units = []
    for row in rows:
        units.append(
            LearningUnitItem(
                id=row["id"],
                documentId=row["document_id"],
                title=row["title"],
                summary=row["summary"] or "",
                keyPoints=json.loads(row["key_points_json"]) if row["key_points_json"] else [],
                difficulties=json.loads(row["difficulties_json"]) if row["difficulties_json"] else [],
                sourceRefs=[
                    SourceRefItem(page=sr["page"], excerpt=sr["excerpt"], chunkId=sr["chunkId"])
                    for sr in json.loads(row["source_refs_json"])
                ]
                if row["source_refs_json"]
                else [],
                status=row["status"],
            )
        )

    return GenerateLearningUnitsResponse(
        documentId=document_id,
        generated=len(units),
        units=units,
    )


@router.post("/documents/{document_id}/reprocess", response_model=ReprocessResponse)
def reprocess_document(document_id: str) -> ReprocessResponse:
    db_path = database.get_default_database_path()
    data_dir = database.get_default_data_dir()

    with database.get_connection(db_path) as conn:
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


# ---------------------------------------------------------------------------
# Questions API
# ---------------------------------------------------------------------------


class QuestionSourceRef(BaseModel):
    page: int
    excerpt: str
    chunkId: str


class QuestionOptionItem(BaseModel):
    key: str
    text: str


class LearnerQuestionItem(BaseModel):
    """Question data that is safe to read before the learner submits an answer."""

    id: str
    learningUnitId: str
    type: str
    interactionMode: str
    stem: str
    options: list[QuestionOptionItem]
    difficulty: str | None


class QuestionListResponse(BaseModel):
    learningUnitId: str
    questions: list[LearnerQuestionItem]
    total: int


class GenerateQuestionsResponse(BaseModel):
    learningUnitId: str
    generated: int
    questions: list[LearnerQuestionItem]


def _safe_json_loads(value: object, fallback: Any) -> Any:
    if not value:
        return fallback
    try:
        return json.loads(str(value))
    except json.JSONDecodeError:
        return fallback


def _question_source_refs(row: object) -> list[QuestionSourceRef]:
    sr_json = row["source_refs_json"]
    return [
        QuestionSourceRef(page=sr["page"], excerpt=sr["excerpt"], chunkId=sr["chunkId"])
        for sr in _safe_json_loads(sr_json, [])
        if isinstance(sr, dict)
    ]


def _build_learner_question_item(
    row: object,
) -> LearnerQuestionItem:
    interaction_mode, safe_options = learner_delivery(row)
    return LearnerQuestionItem(
        id=row["id"],
        learningUnitId=row["learning_unit_id"],
        type=normalize_question_type(row["type"]),
        interactionMode=interaction_mode,
        stem=learner_delivery_stem(row),
        options=[
            QuestionOptionItem(key=str(option.get("key") or ""), text=str(option.get("text") or ""))
            for option in safe_options
        ],
        difficulty=row["difficulty"],
    )


def _build_learner_question_items(rows: list[object]) -> list[LearnerQuestionItem]:
    try:
        return [_build_learner_question_item(row) for row in rows]
    except LearnerTextContractError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "QUESTION_TEXT_CONTRACT_UNAVAILABLE",
                "message": str(exc),
            },
        ) from exc


@router.get(
    "/learning-units/{learning_unit_id}/questions",
    response_model=QuestionListResponse,
)
def get_questions(learning_unit_id: str) -> QuestionListResponse:
    db_path = database.get_default_database_path()
    with database.get_connection(db_path) as conn:
        conn.execute("BEGIN;")
        unit = require_current_unit(conn, learning_unit_id)
        if unit is None:
            raise HTTPException(
                status_code=404,
                detail={"code": "LEARNING_UNIT_NOT_FOUND", "message": "学习单元不存在。"},
            )
        rows = list_questions(conn, learning_unit_id)

    questions = _build_learner_question_items(rows)

    return QuestionListResponse(
        learningUnitId=learning_unit_id,
        questions=questions,
        total=len(questions),
    )


@router.post(
    "/learning-units/{learning_unit_id}/generate-questions",
    response_model=GenerateQuestionsResponse,
)
def generate_questions(learning_unit_id: str) -> GenerateQuestionsResponse:
    db_path = database.get_default_database_path()

    with database.get_connection(db_path) as conn:
        conn.execute("BEGIN;")
        unit = require_current_unit(conn, learning_unit_id)
        if unit is None:
            raise HTTPException(
                status_code=404,
                detail={"code": "LEARNING_UNIT_NOT_FOUND", "message": "学习单元不存在。"},
            )

        # 检查是否已存在 questions，如果存在则直接返回
        existing_rows = list_questions(conn, learning_unit_id)
        if existing_rows:
            questions = _build_learner_question_items(existing_rows)

            return GenerateQuestionsResponse(
                learningUnitId=learning_unit_id,
                generated=len(questions),
                questions=questions,
            )

    generated = generate_questions_for_learning_unit(
        learning_unit_id,
        db_path=db_path,
    )

    if not generated:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "NO_KEY_POINTS",
                "message": "学习单元没有核心要点，无法生成检查题。",
            },
        )

    save_questions(generated, db_path=db_path)

    with database.get_connection(db_path) as conn:
        conn.execute("BEGIN;")
        unit = require_current_unit(conn, learning_unit_id)
        rows = list_questions(conn, learning_unit_id)

    questions = _build_learner_question_items(rows)

    return GenerateQuestionsResponse(
        learningUnitId=learning_unit_id,
        generated=len(questions),
        questions=questions,
    )


class NextPracticeQuestionResponse(BaseModel):
    learningUnitId: str
    question: LearnerQuestionItem | None
    selectionReason: str
    answeredCount: int
    total: int


def _latest_attempts_by_question(rows: list[object]) -> dict[str, object]:
    latest: dict[str, object] = {}
    for row in rows:
        question_id = row["question_id"]
        if question_id not in latest:
            latest[question_id] = row
    return latest


@router.get(
    "/learning-units/{learning_unit_id}/practice/next",
    response_model=NextPracticeQuestionResponse,
)
def get_next_practice_question(learning_unit_id: str) -> NextPracticeQuestionResponse:
    db_path = database.get_default_database_path()
    with database.get_connection(db_path) as conn:
        conn.execute("BEGIN;")
        unit = require_current_unit(conn, learning_unit_id)
        if unit is None:
            raise HTTPException(
                status_code=404,
                detail={"code": "LEARNING_UNIT_NOT_FOUND", "message": "学习单元不存在。"},
            )
        question_rows = list_questions(conn, learning_unit_id)
        attempt_rows = conn.execute(
            """
            SELECT a.*
            FROM answer_attempts a
            INNER JOIN questions q ON q.id = a.question_id
            WHERE q.learning_unit_id = ?
            ORDER BY a.created_at DESC, a.rowid DESC;
            """,
            (learning_unit_id,),
        ).fetchall()

    latest_attempts = _latest_attempts_by_question(list(attempt_rows))
    answered_count = len(latest_attempts)

    selected = None
    reason = "empty"
    for row in question_rows:
        if row["id"] not in latest_attempts:
            selected = row
            reason = "unseen"
            break

    if selected is None:
        for row in question_rows:
            latest = latest_attempts.get(row["id"])
            if latest is not None and latest["result"] in ("wrong", "partial", "unknown"):
                selected = row
                context = json.loads(latest["observation_context_json"] or "{}")
                reason = "retry_wrong" if context.get("observationKind") == "performance" and latest["result"] in {"wrong", "partial"} else "retry_unobserved"
                break

    if selected is None and question_rows:
        selected = question_rows[0]
        reason = "completed_review"

    return NextPracticeQuestionResponse(
        learningUnitId=learning_unit_id,
        question=(
            _build_learner_question_items([selected])[0]
            if selected is not None
            else None
        ),
        selectionReason=reason,
        answeredCount=answered_count,
        total=len(question_rows),
    )

# ---------------------------------------------------------------------------
# Answer API
# ---------------------------------------------------------------------------


class AnswerRequest(BaseModel):
    action: Literal["answer", "skip"] = "answer"
    answer: str | None = None
    answerPayload: dict[str, Any] | None = None


class AnswerResponse(BaseModel):
    observation: dict[str, Any]
    attemptId: str
    result: str
    missingPoints: list[str]
    errorReason: str
    weaknessItemId: str | None
    evaluation: dict[str, Any]
    explanation: str
    sourceRefs: list[QuestionSourceRef]


@router.post("/questions/{question_id}/answer", response_model=AnswerResponse)
def answer_question(question_id: str, body: AnswerRequest) -> AnswerResponse:
    answer_text = body.answer or ""
    answer_payload = body.answerPayload or {}

    db_path = database.get_default_database_path()
    try:
        result = submit_answer(
            question_id,
            answer_text,
            db_path=db_path,
            answer_payload=answer_payload,
            action=body.action,
        )
    except InvalidObservationSubmission as exc:
        raise HTTPException(status_code=422, detail={"code": "INVALID_OBSERVATION_SUBMISSION", "message": str(exc)}) from exc
    except LearnerTextContractError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "QUESTION_TEXT_CONTRACT_UNAVAILABLE",
                "message": str(exc),
            },
        ) from exc

    if result is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "QUESTION_NOT_FOUND", "message": "检查题不存在。"},
        )

    with database.get_connection(db_path) as conn:
        conn.execute("BEGIN;")
        question = get_question(conn, question_id)
    if question is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "QUESTION_NOT_FOUND", "message": "检查题不存在。"},
        )

    return AnswerResponse(
        attemptId=result.attempt_id,
        result=result.result,
        missingPoints=result.missing_points,
        errorReason=result.error_reason,
        weaknessItemId=result.weakness_item_id,
        evaluation={key: value for key, value in result.evaluation.items() if key in {"interactionMode", "matchRatio"}},
        observation=result.observation,
        explanation=question["explanation"] or "",
        sourceRefs=_question_source_refs(question),
    )


# ---------------------------------------------------------------------------
# Weakness Items API
# ---------------------------------------------------------------------------


class SourceRefItem2(BaseModel):
    page: int
    excerpt: str
    chunkId: str


class WeaknessItemResponse(BaseModel):
    id: str
    documentId: str
    learningUnitId: str
    questionId: str
    attemptId: str
    concept: str
    missingPoint: str
    errorReason: str
    sourceRefs: list[SourceRefItem2]
    reviewStatus: str


class WeaknessItemListResponse(BaseModel):
    documentId: str
    items: list[WeaknessItemResponse]
    total: int


@router.get(
    "/documents/{document_id}/weakness-items",
    response_model=WeaknessItemListResponse,
)
def get_weakness_items(document_id: str) -> WeaknessItemListResponse:
    db_path = database.get_default_database_path()
    with database.get_connection(db_path) as conn:
        conn.execute("BEGIN;")
        doc = get_document(conn, document_id)
        if doc is None:
            raise HTTPException(
                status_code=404,
                detail={"code": "DOCUMENT_NOT_FOUND", "message": "文档不存在。"},
            )
        rows = list_current_weakness_items(conn, document_id)

    items = []
    for row in rows:
        sr_json = row["source_refs_json"]
        items.append(
            WeaknessItemResponse(
                id=row["id"],
                documentId=row["document_id"],
                learningUnitId=row["learning_unit_id"],
                questionId=row["question_id"],
                attemptId=row["attempt_id"],
                concept=row["concept"] or "",
                missingPoint=row["missing_point"] or "",
                errorReason=row["error_reason"] or "",
                sourceRefs=[
                    SourceRefItem2(page=sr["page"], excerpt=sr["excerpt"], chunkId=sr["chunkId"])
                    for sr in json.loads(sr_json)
                ]
                if sr_json
                else [],
                reviewStatus=row["review_status"],
            )
        )

    return WeaknessItemListResponse(
        documentId=document_id,
        items=items,
        total=len(items),
    )


@router.get(
    "/weakness-items/{weakness_item_id}",
    response_model=WeaknessItemResponse,
)
def get_weakness_detail(weakness_item_id: str) -> WeaknessItemResponse:
    db_path = database.get_default_database_path()
    with database.get_connection(db_path) as conn:
        conn.execute("BEGIN;")
        row = get_weakness_item(conn, weakness_item_id)
        if row is not None:
            require_current_unit(conn, row["learning_unit_id"])

    if row is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "WEAKNESS_NOT_FOUND", "message": "未掌握点不存在。"},
        )

    sr_json = row["source_refs_json"]
    return WeaknessItemResponse(
        id=row["id"],
        documentId=row["document_id"],
        learningUnitId=row["learning_unit_id"],
        questionId=row["question_id"],
        attemptId=row["attempt_id"],
        concept=row["concept"] or "",
        missingPoint=row["missing_point"] or "",
        errorReason=row["error_reason"] or "",
        sourceRefs=[
            SourceRefItem2(page=sr["page"], excerpt=sr["excerpt"], chunkId=sr["chunkId"])
            for sr in json.loads(sr_json)
        ]
        if sr_json
        else [],
        reviewStatus=row["review_status"],
    )
