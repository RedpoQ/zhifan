"""Weakness-item resource endpoints: list and detail."""

from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.storage import database, readonly_connection
from app.storage.history import require_current_unit
from app.storage.repositories import (
    get_document,
    get_weakness_item,
    list_current_weakness_items,
)

router = APIRouter()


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
    with readonly_connection(db_path) as conn:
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
    with readonly_connection(db_path) as conn:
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
