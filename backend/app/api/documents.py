from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import APIRouter, Form, HTTPException, UploadFile
from pydantic import BaseModel

from app.services import document_processor
from app.storage import database

router = APIRouter()

MAX_FILE_SIZE = 10 * 1024 * 1024  # 10MB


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
                detail={"code": "DOCUMENT_PROCESSING_FAILED", "message": error_msg},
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
