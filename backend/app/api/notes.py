"""Thin API for notes, their organization and full-text search.

This layer never imports ``app.storage`` (architecture gate G10), never holds a
transaction and never writes SQL. It resolves the database path through
``note_service.default_db_path()`` for the same reason.

Route order matters: the static ``/notes/search``, ``/notes/link-candidates``,
``/notes/folders`` and ``/notes/tags`` paths are declared before
``/notes/{note_id}`` so a note id can never shadow them.

``POST /notes/with-external-record`` is the single command that writes one
external learning record, one confirmed note and their link; the transaction
and the ordering live in ``external_capture_service``, so this module still only
validates, calls the application layer and maps errors.

Body updates and saves with an external source require ``idempotencyKey``. It
lets a retried save return the result without creating another revision.
Organization writes (folder moves, tag and goal links) are set operations and
need no key: applying them twice is the same state, and they never touch the
body or its revision.
"""
from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Path, Query
from pydantic import BaseModel, Field

from app.services import external_capture_service as capture, note_service as service

router = APIRouter(tags=["notes"])

MAX_TITLE_LENGTH = service.MAX_TITLE_LENGTH
MAX_FOLDER_NAME_LENGTH = service.MAX_FOLDER_NAME_LENGTH
MAX_TAG_NAME_LENGTH = service.MAX_TAG_NAME_LENGTH
MAX_SEARCH_QUERY_LENGTH = service.MAX_SEARCH_QUERY_LENGTH
ExternalRecordId = Annotated[str, Path(min_length=1, max_length=service.MAX_ID_LENGTH)]


class CreateNoteRequest(BaseModel):
    title: str = Field(min_length=1, max_length=MAX_TITLE_LENGTH)
    bodyMarkdown: str = ""
    idempotencyKey: str | None = Field(default=None, max_length=200)
    noteId: str | None = Field(default=None, max_length=200)
    externalRecordId: str | None = Field(default=None, min_length=1, max_length=service.MAX_ID_LENGTH)


class UpdateNoteRequest(BaseModel):
    expectedRevision: int = Field(ge=1)
    idempotencyKey: str = Field(min_length=1, max_length=200)
    title: str | None = Field(default=None, max_length=MAX_TITLE_LENGTH)
    bodyMarkdown: str | None = None
    externalRecordId: str | None = Field(default=None, min_length=1, max_length=service.MAX_ID_LENGTH)


class CreateFolderRequest(BaseModel):
    name: str = Field(min_length=1, max_length=MAX_FOLDER_NAME_LENGTH)
    parentId: str | None = Field(default=None, max_length=200)
    folderId: str | None = Field(default=None, max_length=200)


class RenameFolderRequest(BaseModel):
    name: str = Field(min_length=1, max_length=MAX_FOLDER_NAME_LENGTH)


class MoveNoteRequest(BaseModel):
    """``folderId = null`` is the explicit "move to 未整理" action."""

    folderId: str | None = Field(default=None, max_length=200)


class CreateTagRequest(BaseModel):
    name: str = Field(min_length=1, max_length=MAX_TAG_NAME_LENGTH)
    tagId: str | None = Field(default=None, max_length=200)


class SetTagsRequest(BaseModel):
    tagIds: list[str] = Field(default_factory=list, max_length=200)


class SetGoalsRequest(BaseModel):
    goalIds: list[str] = Field(default_factory=list, max_length=200)


class AttachExternalSourceRequest(BaseModel):
    expectedRevision: int = Field(ge=1)


class SaveExternalNoteRequest(BaseModel):
    """One pasted excerpt plus the note the learner confirms, saved together.

    ``bodyMarkdown`` is optional: omitted means the note starts from ``rawText``
    itself (exact whitespace and line endings), which is what the note action
    offers by default.
    """

    rawText: str = Field(min_length=1)
    idempotencyKey: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=MAX_TITLE_LENGTH)
    bodyMarkdown: str | None = None
    platform: str | None = None
    sourceUrl: str | None = None
    occurredOn: str | None = Field(default=None, max_length=10)
    timezone: str | None = Field(default=None, max_length=64)
    reportedAt: str | None = Field(default=None, max_length=64)


def _call(fn, *args, **kwargs) -> Any:
    try:
        return fn(*args, db_path=service.default_db_path(), **kwargs)
    except service.NoteError as exc:
        detail: dict[str, Any] = {"code": exc.code, "message": str(exc)}
        if exc.details:
            detail["details"] = exc.details
        raise HTTPException(status_code=exc.status, detail=detail) from exc


def _capture(fn, *args, **kwargs) -> Any:
    try:
        return fn(*args, db_path=capture.default_db_path(), **kwargs)
    except capture.ExternalCaptureError as exc:
        detail: dict[str, Any] = {"code": exc.code, "message": str(exc)}
        if exc.details:
            detail["details"] = exc.details
        raise HTTPException(status_code=exc.status, detail=detail) from exc


# ---------------------------------------------------------------------------
# Search and organization: static paths first
# ---------------------------------------------------------------------------


@router.get("/notes/link-candidates")
def note_link_candidates(label: str = Query(min_length=1, max_length=MAX_TITLE_LENGTH)):
    return _call(service.link_candidates, label=label)


@router.get("/notes/search")
def search_notes(
    q: str = Query(min_length=1, max_length=MAX_SEARCH_QUERY_LENGTH),
    limit: int = Query(default=service.DEFAULT_SEARCH_LIMIT, ge=1),
    offset: int = Query(default=0, ge=0),
):
    return _call(service.search_notes, query=q, limit=limit, offset=offset)


@router.post("/notes/folders")
def create_note_folder(body: CreateFolderRequest):
    return _call(
        service.create_note_folder,
        name=body.name,
        parent_id=body.parentId,
        folder_id=body.folderId,
    )


@router.get("/notes/folders")
def list_note_folders():
    return _call(service.list_note_folders)


@router.put("/notes/folders/{folder_id}")
def rename_note_folder(folder_id: str, body: RenameFolderRequest):
    return _call(service.rename_note_folder, folder_id, name=body.name)


@router.delete("/notes/folders/{folder_id}")
def delete_note_folder(folder_id: str):
    return _call(service.delete_note_folder, folder_id)


@router.post("/notes/tags")
def create_note_tag(body: CreateTagRequest):
    return _call(service.create_note_tag, name=body.name, tag_id=body.tagId)


@router.get("/notes/tags")
def list_note_tags():
    return _call(service.list_note_tags)


@router.delete("/notes/tags/{tag_id}")
def delete_note_tag(tag_id: str):
    return _call(service.delete_note_tag, tag_id)


# ---------------------------------------------------------------------------
# Notes
# ---------------------------------------------------------------------------


@router.post("/notes")
def create_note(body: CreateNoteRequest):
    return _call(
        service.create_note,
        title=body.title,
        body_markdown=body.bodyMarkdown,
        idempotency_key=body.idempotencyKey,
        note_id=body.noteId,
        external_record_id=body.externalRecordId,
    )


@router.post("/notes/with-external-record")
def save_note_with_external_record(body: SaveExternalNoteRequest):
    return _capture(
        capture.save_external_note,
        raw_text=body.rawText,
        idempotency_key=body.idempotencyKey,
        title=body.title,
        body_markdown=body.bodyMarkdown,
        platform=body.platform,
        source_url=body.sourceUrl,
        occurred_on=body.occurredOn,
        timezone=body.timezone,
        reported_at=body.reportedAt,
    )


@router.get("/notes")
def list_notes(
    includeDeleted: bool = Query(default=False),
    folderId: str | None = Query(default=None, max_length=200),
    unfiled: bool = Query(default=False),
    limit: int = Query(default=service.DEFAULT_LIST_LIMIT, ge=1),
    offset: int = Query(default=0, ge=0),
):
    return _call(
        service.list_notes,
        include_deleted=includeDeleted,
        folder_id=folderId,
        unfiled=unfiled,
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
        external_record_id=body.externalRecordId,
    )


@router.delete("/notes/{note_id}")
def soft_delete_note(note_id: str, expectedRevision: int | None = Query(default=None, ge=1)):
    return _call(service.soft_delete_note, note_id, expected_revision=expectedRevision)


@router.put("/notes/{note_id}/folder")
def move_note_to_folder(note_id: str, body: MoveNoteRequest):
    return _call(service.move_note_to_folder, note_id, folder_id=body.folderId)


@router.put("/notes/{note_id}/tags")
def set_note_tags(note_id: str, body: SetTagsRequest):
    return _call(service.set_note_tags, note_id, tag_ids=body.tagIds)


@router.put("/notes/{note_id}/goals")
def set_note_goals(note_id: str, body: SetGoalsRequest):
    return _call(service.set_note_goals, note_id, goal_ids=body.goalIds)


@router.put("/notes/{note_id}/external-sources/{record_id}")
def attach_external_source(note_id: str, record_id: ExternalRecordId, body: AttachExternalSourceRequest):
    return _call(
        service.set_note_external_source,
        note_id,
        record_id,
        attached=True,
        expected_revision=body.expectedRevision,
    )


@router.delete("/notes/{note_id}/external-sources/{record_id}")
def detach_external_source(note_id: str, record_id: ExternalRecordId, expectedRevision: int = Query(ge=1)):
    return _call(
        service.set_note_external_source,
        note_id,
        record_id,
        attached=False,
        expected_revision=expectedRevision,
    )


@router.get("/notes/{note_id}/links")
def list_note_links(note_id: str):
    """Outgoing ``[[label]]`` links of the current revision, with resolution status."""
    return _call(service.list_note_links, note_id)


@router.get("/notes/{note_id}/backlinks")
def list_note_backlinks(note_id: str):
    """Notes that link here from their current revision."""
    return _call(service.list_note_backlinks, note_id)
