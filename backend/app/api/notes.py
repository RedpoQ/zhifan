"""Thin API for notes: validate, call the application layer, map error codes.

This layer never imports ``app.storage`` (architecture gate G10), never holds a
transaction and never writes SQL. It resolves the database path through
``note_service.default_db_path()`` for the same reason.

Router registration is owned by W0 (``app/api/router.py``); until that lands the
router is not reachable through ``app.main:app``. Tests mount it directly.

Write endpoints require ``idempotencyKey``. That is not ceremony: without it a
retried save (timeout, double click, IPC retry) would append another revision
whose content nobody can distinguish from the first, and the client could not
tell whether its write landed.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.services import note_service as service

router = APIRouter(tags=["notes"])

MAX_TITLE_LENGTH = service.MAX_TITLE_LENGTH


class CreateNoteRequest(BaseModel):
    title: str = Field(min_length=1, max_length=MAX_TITLE_LENGTH)
    bodyMarkdown: str = ""
    idempotencyKey: str | None = Field(default=None, max_length=200)
    noteId: str | None = Field(default=None, max_length=200)


class UpdateNoteRequest(BaseModel):
    expectedRevision: int = Field(ge=1)
    idempotencyKey: str = Field(min_length=1, max_length=200)
    title: str | None = Field(default=None, max_length=MAX_TITLE_LENGTH)
    bodyMarkdown: str | None = None


def _call(fn, *args, **kwargs) -> Any:
    try:
        return fn(*args, db_path=service.default_db_path(), **kwargs)
    except service.NoteError as exc:
        detail: dict[str, Any] = {"code": exc.code, "message": str(exc)}
        if exc.details:
            detail["details"] = exc.details
        raise HTTPException(status_code=exc.status, detail=detail) from exc


@router.post("/notes")
def create_note(body: CreateNoteRequest):
    return _call(
        service.create_note,
        title=body.title,
        body_markdown=body.bodyMarkdown,
        idempotency_key=body.idempotencyKey,
        note_id=body.noteId,
    )


@router.get("/notes")
def list_notes(
    includeDeleted: bool = Query(default=False),
    limit: int = Query(default=service.DEFAULT_LIST_LIMIT, ge=1),
    offset: int = Query(default=0, ge=0),
):
    return _call(
        service.list_notes,
        include_deleted=includeDeleted,
        limit=limit,
        offset=offset,
    )


@router.get("/notes/{note_id}")
def get_note(note_id: str, includeDeleted: bool = Query(default=False)):
    return _call(service.get_note, note_id, include_deleted=includeDeleted)


@router.put("/notes/{note_id}")
def update_note(note_id: str, body: UpdateNoteRequest):
    return _call(
        service.update_note,
        note_id,
        expected_revision=body.expectedRevision,
        idempotency_key=body.idempotencyKey,
        title=body.title,
        body_markdown=body.bodyMarkdown,
    )


@router.delete("/notes/{note_id}")
def soft_delete_note(note_id: str, expectedRevision: int | None = Query(default=None, ge=1)):
    return _call(service.soft_delete_note, note_id, expected_revision=expectedRevision)
