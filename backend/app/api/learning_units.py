"""Learning-unit resource endpoints: list, generate, hide, merge.

Thin by contract (``docs/ARCHITECTURE_CONTRACT.md`` §3): validate the input, call
the owner in ``app.services.learning_unit_service``, map its typed error onto an
HTTP status. The reads and writes - including "which chapters the navigation tree
shows" - live in that service, not here.

Two chapter operations exist (BA-4):

* ``POST /learning-units/{unit_id}/hide`` soft-hides a chapter (status only, the
  row and its source refs stay), and
* ``POST /learning-units/merge`` folds a chapter into its **previous adjacent**
  chapter of the same document.

Neither deletes a row, so both stay traceable: ``GET
/documents/{id}/learning-units?includeHidden=true`` still lists them with their
status, and ``hiddenCount`` is always reported.
"""

from __future__ import annotations

from typing import Any, Mapping, NoReturn

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.services import learning_unit_service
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


class DueReviewItem(BaseModel):
    """One due FSRS card, exactly as the study-thread owner projects it."""

    cardId: str
    questionId: str | None = None
    learningUnitId: str
    state: str
    dueAt: str | None = None


class LearningUnitItem(BaseModel):
    id: str
    documentId: str
    title: str
    summary: str
    keyPoints: list[str]
    difficulties: list[str]
    sourceRefs: list[SourceRefItem]
    status: str
    #: Additive traceability fields: which revision this chapter came from and
    #: when it last changed (a hidden/merged chapter keeps both).
    contentRevisionId: str | None = None
    createdAt: str | None = None
    updatedAt: str | None = None
    #: Due-review facts for this chapter. ``0`` / ``[]`` / ``None`` is the honest
    #: "nothing due"; the list read fills them from one batched owner query, the
    #: merge response fills the target from the same projection inside its own
    #: transaction, and the generate response carries the defaults so one item
    #: shape serves every endpoint.
    dueReviewCount: int = 0
    #: Legacy alias read by the sidebar (``frontend/src/lib/api-types.ts``). It is
    #: serialized from the same value as ``dueReviewCount`` - never computed twice.
    dueCount: int = 0
    dueItems: list[DueReviewItem] = Field(default_factory=list)
    nextDueAt: str | None = None


class LearningUnitListResponse(BaseModel):
    documentId: str
    units: list[LearningUnitItem]
    total: int
    #: Chapters excluded from the navigation tree (``hidden``/``merged``).
    hiddenCount: int = 0
    visibleTotal: int = 0
    includeHidden: bool = False


class GenerateLearningUnitsResponse(BaseModel):
    documentId: str
    generated: int
    units: list[LearningUnitItem]
    hiddenCount: int = 0


class HideLearningUnitResponse(BaseModel):
    unitId: str
    documentId: str
    status: str
    changed: bool
    hiddenAt: str | None = None


class MergeLearningUnitsRequest(BaseModel):
    targetUnitId: str = Field(min_length=1, max_length=200)
    sourceUnitId: str = Field(min_length=1, max_length=200)


class MergeLearningUnitsResponse(BaseModel):
    targetUnitId: str
    sourceUnitId: str
    documentId: str
    targetStatus: str
    sourceStatus: str
    mergedAt: str
    #: How many source refs the merged chapter contributed beyond the target's own.
    mergedSourceRefs: int
    summaryTruncated: bool
    target: LearningUnitItem


def _raise_learning_unit_error(exc: learning_unit_service.LearningUnitError) -> NoReturn:
    detail: dict[str, Any] = {"code": exc.code, "message": str(exc)}
    if exc.details:
        detail["details"] = exc.details
    raise HTTPException(status_code=exc.status, detail=detail) from exc


def _unit_item(unit: Mapping[str, Any]) -> LearningUnitItem:
    # ``dueCount`` is the same fact as ``dueReviewCount`` under the name the
    # sidebar already reads. One read, two serialized keys: they cannot diverge.
    due_count = int(unit.get("dueReviewCount") or 0)
    return LearningUnitItem(
        id=unit["id"],
        documentId=unit["documentId"],
        title=unit["title"],
        summary=unit["summary"],
        keyPoints=list(unit["keyPoints"]),
        difficulties=list(unit["difficulties"]),
        sourceRefs=[SourceRefItem(**ref) for ref in unit["sourceRefs"]],
        status=unit["status"],
        contentRevisionId=unit.get("contentRevisionId"),
        createdAt=unit.get("createdAt"),
        updatedAt=unit.get("updatedAt"),
        dueReviewCount=due_count,
        dueCount=due_count,
        dueItems=[DueReviewItem(**item) for item in unit.get("dueItems") or []],
        nextDueAt=unit.get("nextDueAt"),
    )


@router.get(
    "/documents/{document_id}/learning-units",
    response_model=LearningUnitListResponse,
)
def get_learning_units(
    document_id: str,
    includeHidden: bool = Query(
        default=False,
        description="也返回已隐藏/已合并的章节（保留可追溯性；默认只返回导航树）。",
    ),
) -> LearningUnitListResponse:
    """The navigation tree. The legacy read entry stays as it is; the product rule
    "which chapters are listed" and the batched due-review projection both belong
    to the service. The due read reuses this same read-only snapshot connection."""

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
        # One batched query for the whole page (no N+1, no second connection).
        due_reviews = learning_unit_service.due_reviews_for_units(
            conn, (str(row["id"]) for row in rows)
        )

    try:
        listing = learning_unit_service.project_learning_units(
            rows,
            document_id=document_id,
            include_hidden=includeHidden,
            due_reviews=due_reviews,
        )
    except learning_unit_service.LearningUnitError as exc:
        _raise_learning_unit_error(exc)
    return LearningUnitListResponse(
        documentId=listing["documentId"],
        units=[_unit_item(unit) for unit in listing["units"]],
        total=listing["total"],
        hiddenCount=listing["hiddenCount"],
        visibleTotal=listing["visibleTotal"],
        includeHidden=listing["includeHidden"],
    )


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
            listing = learning_unit_service.project_learning_units(
                existing_rows, document_id=document_id
            )
            units = [_unit_item(unit) for unit in listing["units"]]
            return GenerateLearningUnitsResponse(
                documentId=document_id,
                generated=len(units),
                units=units,
                hiddenCount=listing["hiddenCount"],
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

    listing = learning_unit_service.project_learning_units(rows, document_id=document_id)
    units = [_unit_item(unit) for unit in listing["units"]]

    return GenerateLearningUnitsResponse(
        documentId=document_id,
        generated=len(units),
        units=units,
        hiddenCount=listing["hiddenCount"],
    )


@router.post(
    "/learning-units/{unit_id}/hide",
    response_model=HideLearningUnitResponse,
)
def hide_learning_unit(unit_id: str) -> HideLearningUnitResponse:
    """Soft-hide one chapter. Idempotent: the second call reports ``changed=False``."""

    db_path = database.get_default_database_path()
    try:
        result = learning_unit_service.hide_learning_unit(unit_id, db_path=db_path)
    except learning_unit_service.LearningUnitError as exc:
        _raise_learning_unit_error(exc)
    return HideLearningUnitResponse(**result)


@router.post(
    "/learning-units/merge",
    response_model=MergeLearningUnitsResponse,
)
def merge_learning_units(request: MergeLearningUnitsRequest) -> MergeLearningUnitsResponse:
    """Merge ``sourceUnitId`` into its previous adjacent chapter ``targetUnitId``."""

    db_path = database.get_default_database_path()
    try:
        result = learning_unit_service.merge_learning_units(
            request.targetUnitId, request.sourceUnitId, db_path=db_path
        )
    except learning_unit_service.LearningUnitError as exc:
        _raise_learning_unit_error(exc)
    return MergeLearningUnitsResponse(
        targetUnitId=result["targetUnitId"],
        sourceUnitId=result["sourceUnitId"],
        documentId=result["documentId"],
        targetStatus=result["targetStatus"],
        sourceStatus=result["sourceStatus"],
        mergedAt=result["mergedAt"],
        mergedSourceRefs=result["mergedSourceRefs"],
        summaryTruncated=result["summaryTruncated"],
        target=_unit_item(result["target"]),
    )
