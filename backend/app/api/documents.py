from __future__ import annotations

import json
import uuid
from pathlib import Path

from fastapi import APIRouter, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from app.services import document_processor, get_parser
from app.services.answer_service import submit_answer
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
from app.storage import database
from app.storage.repositories import (
    get_document,
    get_learning_unit,
    get_question,
    get_weakness_item,
    list_answer_attempts,
    list_learning_units,
    list_questions,
    list_weakness_items,
)

router = APIRouter()

MAX_FILE_SIZE = 10 * 1024 * 1024  # 10MB
DOCUMENT_PROCESSING_FAILED_MESSAGE = "document processing failed"
LLM_FAILED_MESSAGE = "failed to generate answer"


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
async def upload_document(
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
        raise HTTPException(
            status_code=400,
            detail={"code": "UNSUPPORTED_FILE_TYPE", "message": f"不支持的文件格式: {suffix}"},
        )

    content = await file.read()
    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(
            status_code=413,
            detail={"code": "FILE_TOO_LARGE", "message": "文件大小超过 10MB 限制。"},
        )

    tmp_dir = _get_tmp_dir()
    tmp_filename = f"{uuid.uuid4().hex}{suffix}"
    tmp_path = tmp_dir / tmp_filename

    try:
        tmp_path.write_bytes(content)

        db_path = database.get_default_database_path()
        data_dir = database.get_default_data_dir()

        result = document_processor.process_document(
            tmp_path,
            db_path=db_path,
            data_dir=data_dir,
            title=title,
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
            title=result.title,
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
            title=row["title"],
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
        doc = get_document(conn, document_id)

    if doc is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "DOCUMENT_NOT_FOUND", "message": "文档不存在。"},
        )

    with database.get_connection(db_path) as conn:
        chunk_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM chunks WHERE document_id = ?;",
            (document_id,),
        ).fetchone()
        chunk_count = chunk_row["cnt"] if chunk_row else 0

    return DocumentDetailResponse(
        id=doc["id"],
        title=doc["title"],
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
        doc = get_document(conn, document_id)
        if doc is None:
            raise HTTPException(
                status_code=404,
                detail={"code": "DOCUMENT_NOT_FOUND", "message": "文档不存在。"},
            )

        rows = list_learning_units(conn, document_id)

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


@router.post(
    "/documents/{document_id}/generate-learning-units",
    response_model=GenerateLearningUnitsResponse,
)
def generate_learning_units(document_id: str) -> GenerateLearningUnitsResponse:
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

        # 检查是否已存在 learning units，如果存在则直接返回
        existing_rows = list_learning_units(conn, document_id)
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
        rows = list_learning_units(conn, document_id)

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


# ---------------------------------------------------------------------------
# Questions API
# ---------------------------------------------------------------------------


class QuestionSourceRef(BaseModel):
    page: int
    excerpt: str
    chunkId: str


class QuestionItem(BaseModel):
    id: str
    learningUnitId: str
    type: str
    stem: str
    answer: str
    explanation: str
    sourceRefs: list[QuestionSourceRef]
    difficulty: str | None


class QuestionListResponse(BaseModel):
    learningUnitId: str
    questions: list[QuestionItem]
    total: int


class GenerateQuestionsResponse(BaseModel):
    learningUnitId: str
    generated: int
    questions: list[QuestionItem]


@router.get(
    "/learning-units/{learning_unit_id}/questions",
    response_model=QuestionListResponse,
)
def get_questions(learning_unit_id: str) -> QuestionListResponse:
    db_path = database.get_default_database_path()
    with database.get_connection(db_path) as conn:
        unit = get_learning_unit(conn, learning_unit_id)
        if unit is None:
            raise HTTPException(
                status_code=404,
                detail={"code": "LEARNING_UNIT_NOT_FOUND", "message": "学习单元不存在。"},
            )
        rows = list_questions(conn, learning_unit_id)

    questions = []
    for row in rows:
        sr_json = row["source_refs_json"]
        questions.append(
            QuestionItem(
                id=row["id"],
                learningUnitId=row["learning_unit_id"],
                type=row["type"],
                stem=row["stem"],
                answer=row["answer"],
                explanation=row["explanation"] or "",
                sourceRefs=[
                    QuestionSourceRef(page=sr["page"], excerpt=sr["excerpt"], chunkId=sr["chunkId"])
                    for sr in json.loads(sr_json)
                ]
                if sr_json
                else [],
                difficulty=row["difficulty"],
            )
        )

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
        unit = get_learning_unit(conn, learning_unit_id)
        if unit is None:
            raise HTTPException(
                status_code=404,
                detail={"code": "LEARNING_UNIT_NOT_FOUND", "message": "学习单元不存在。"},
            )

        # 检查是否已存在 questions，如果存在则直接返回
        existing_rows = list_questions(conn, learning_unit_id)
        if existing_rows:
            questions = []
            for row in existing_rows:
                sr_json = row["source_refs_json"]
                questions.append(
                    QuestionItem(
                        id=row["id"],
                        learningUnitId=row["learning_unit_id"],
                        type=row["type"],
                        stem=row["stem"],
                        answer=row["answer"],
                        explanation=row["explanation"] or "",
                        sourceRefs=[
                            QuestionSourceRef(page=sr["page"], excerpt=sr["excerpt"], chunkId=sr["chunkId"])
                            for sr in json.loads(sr_json)
                        ]
                        if sr_json
                        else [],
                        difficulty=row["difficulty"],
                    )
                )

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
        rows = list_questions(conn, learning_unit_id)

    questions = []
    for row in rows:
        sr_json = row["source_refs_json"]
        questions.append(
            QuestionItem(
                id=row["id"],
                learningUnitId=row["learning_unit_id"],
                type=row["type"],
                stem=row["stem"],
                answer=row["answer"],
                explanation=row["explanation"] or "",
                sourceRefs=[
                    QuestionSourceRef(page=sr["page"], excerpt=sr["excerpt"], chunkId=sr["chunkId"])
                    for sr in json.loads(sr_json)
                ]
                if sr_json
                else [],
                difficulty=row["difficulty"],
            )
        )

    return GenerateQuestionsResponse(
        learningUnitId=learning_unit_id,
        generated=len(questions),
        questions=questions,
    )


# ---------------------------------------------------------------------------
# Answer API
# ---------------------------------------------------------------------------


class AnswerRequest(BaseModel):
    answer: str


class AnswerResponse(BaseModel):
    attemptId: str
    result: str
    missingPoints: list[str]
    errorReason: str
    weaknessItemId: str | None


@router.post("/questions/{question_id}/answer", response_model=AnswerResponse)
def answer_question(question_id: str, body: AnswerRequest) -> AnswerResponse:
    answer_text = body.answer.strip()
    if not answer_text:
        raise HTTPException(
            status_code=422,
            detail={"code": "EMPTY_ANSWER", "message": "答案不能为空。"},
        )

    db_path = database.get_default_database_path()
    result = submit_answer(question_id, answer_text, db_path=db_path)

    if result is None:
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
        doc = get_document(conn, document_id)
        if doc is None:
            raise HTTPException(
                status_code=404,
                detail={"code": "DOCUMENT_NOT_FOUND", "message": "文档不存在。"},
            )
        rows = list_weakness_items(conn, document_id)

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
        row = get_weakness_item(conn, weakness_item_id)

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
