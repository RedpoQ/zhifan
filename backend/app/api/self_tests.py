"""HTTP boundary for lightweight timed self-tests (Issue #872).

This module only validates request shapes, calls the Application service and
maps ``SelfTestError`` to its status/code envelope. It never imports
``app.storage``, never opens a connection and never holds a transaction.
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator

from app.services import self_test_service as service
from app.services.self_test_service import SelfTestError

router = APIRouter(tags=["self-tests"])

ScopeKind = Literal["document", "learning_unit"]


def _validate_key(value: str | None) -> str | None:
    if value is not None and not value.strip():
        raise ValueError("幂等标识不能只包含空白字符。")
    return value


class CreateSelfTestRequest(BaseModel):
    scopeKind: ScopeKind
    scopeId: str = Field(min_length=1, max_length=200)
    durationSeconds: int = Field(default=service.DEFAULT_DURATION_SECONDS)
    maxItems: int | None = Field(default=None)
    title: str | None = Field(default=None, max_length=200)
    idempotencyKey: str | None = Field(default=None, max_length=200)

    @field_validator("scopeId")
    @classmethod
    def _require_scope_id(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("自测范围标识不能只包含空白字符。")
        return value

    @field_validator("idempotencyKey")
    @classmethod
    def _require_idempotency_key(cls, value: str | None) -> str | None:
        return _validate_key(value)


class UpdateSelfTestItemRequest(BaseModel):
    answer: str | None = None
    answerPayload: dict[str, Any] | None = None
    markedDoubt: bool | None = None
    skipped: bool | None = None


class SubmitSelfTestRequest(BaseModel):
    idempotencyKey: str | None = Field(default=None, max_length=200)

    @field_validator("idempotencyKey")
    @classmethod
    def _require_idempotency_key(cls, value: str | None) -> str | None:
        return _validate_key(value)


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except SelfTestError as exc:
        raise HTTPException(
            status_code=exc.status,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc


def _db_path():
    return service.default_db_path()


@router.post("/self-tests")
def create_self_test(body: CreateSelfTestRequest):
    return _call(
        service.create_self_test,
        scope_kind=body.scopeKind,
        scope_id=body.scopeId,
        db_path=_db_path(),
        duration_seconds=body.durationSeconds,
        max_items=body.maxItems,
        title=body.title,
        idempotency_key=body.idempotencyKey,
    )


@router.get("/self-tests/{self_test_id}")
def get_self_test(self_test_id: str):
    return _call(service.read_self_test, self_test_id, db_path=_db_path())


@router.post("/self-tests/{self_test_id}/start")
def start_self_test(self_test_id: str):
    return _call(service.start_self_test, self_test_id, db_path=_db_path())


@router.put("/self-tests/{self_test_id}/items/{item_id}")
def update_self_test_item(
    self_test_id: str, item_id: str, body: UpdateSelfTestItemRequest
):
    return _call(
        service.update_self_test_item,
        self_test_id,
        item_id,
        db_path=_db_path(),
        answer=body.answer,
        answer_payload=body.answerPayload,
        marked_doubt=body.markedDoubt,
        skipped=body.skipped,
    )


@router.post("/self-tests/{self_test_id}/submit")
def submit_self_test(self_test_id: str, body: SubmitSelfTestRequest | None = None):
    return _call(
        service.submit_self_test,
        self_test_id,
        db_path=_db_path(),
        idempotency_key=body.idempotencyKey if body is not None else None,
    )
