"""Learning-unit resource endpoints: list and generate."""

from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.services.learning_unit_service import (
    generate_learning_units_for_document,
    save_learning_units,
)
from app.storage import connection, database, readonly_connection
from app.storage.history import require_revision
from app.storage.repositories import get_document, list_current_learning_units

router = APIRouter()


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
    with readonly_connection(db_path) as conn:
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

@router.post(
    "/documents/{document_id}/generate-learning-units",
    response_model=GenerateLearningUnitsResponse,
)
def generate_learning_units(document_id: str) -> GenerateLearningUnitsResponse:
    db_path = database.get_default_database_path()

    with connection(db_path) as conn:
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
    with connection(db_path) as conn:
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
