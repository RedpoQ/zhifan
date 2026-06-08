from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import APIRouter, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from app.services import document_processor
from app.services.llm_client import DeepSeekClient, LLMConfigurationError
from app.services.question_answering import ask_document_question
from app.storage import database
from app.storage.repositories import get_document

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
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(
            status_code=400,
            detail={"code": "UNSUPPORTED_FILE_TYPE", "message": "仅支持 PDF 文件。"},
        )

    content = await file.read()
    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(
            status_code=413,
            detail={"code": "FILE_TOO_LARGE", "message": "文件大小超过 10MB 限制。"},
        )

    tmp_dir = _get_tmp_dir()
    tmp_filename = f"{uuid.uuid4().hex}.pdf"
    tmp_path = tmp_dir / tmp_filename

    try:
        tmp_path.write_bytes(content)

        db_path = database.get_default_database_path()
        data_dir = database.get_default_data_dir()

        result = document_processor.process_pdf_document(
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
