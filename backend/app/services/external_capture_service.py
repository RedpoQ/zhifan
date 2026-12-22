"""Save one pasted external excerpt together with a note the learner confirmed.

Two actions, two commands: "保存原文" keeps the existing record-only entry
(``activity_service.record_external_learning``) and this module adds the second
one, ``save_external_note``: it writes the external learning record, the note
and the link between them inside **one** SQLite transaction, so a failure
leaves neither an orphan record nor an unlinked note.

Both actions reuse the owner of each fact: ``activity_service`` owns the
external record (its validation, normalisation and dedupe/fingerprint rules),
``note_service`` owns the note and the source link. This module owns only the
ordering, the single commit point and the error vocabulary; it decides no
domain rule of its own and writes no SQL.

The note command is idempotent on the caller's single key: the record stores it
as its ``dedupe_key`` and the note stores it as its ``idempotency_key``, so a
replay returns the same record and the same note. The note body defaults to the
pasted excerpt itself: no summary is generated and nothing here calls a model,
so both actions stay deterministic local writes and work without one.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.services import activity_service, note_service
from app.services.note_service_errors import NoteError
from app.storage import database as storage_database
from app.storage.database import connection

APPLIED = "applied"
ALREADY_APPLIED = "already_applied"


@dataclass(frozen=True, slots=True)
class ExternalNoteWrite:
    activity: dict[str, Any]
    record: dict[str, Any]
    note: dict[str, Any]
    status: str


class ExternalCaptureError(ValueError):
    """One readable failure for the whole command, keeping the owner's code."""

    def __init__(
        self,
        code: str,
        message: str,
        status: int = 422,
        *,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        self.code = code
        self.status = status
        self.details = dict(details or {})
        super().__init__(message)


def default_db_path() -> Path:
    """Resolve the active database path for callers that may not import storage."""
    return storage_database.get_default_database_path()


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _translate(exc: activity_service.ActivityError | NoteError) -> ExternalCaptureError:
    return ExternalCaptureError(
        exc.code,
        str(exc),
        exc.status,
        details=getattr(exc, "details", None),
    )


def save_external_note(
    *,
    db_path: Path | str,
    raw_text: str,
    idempotency_key: str,
    title: str,
    body_markdown: str | None = None,
    occurred_on: str | None = None,
    timezone: str | None = None,
    reported_at: str | None = None,
    platform: str | None = None,
    source_url: str | None = None,
) -> ExternalNoteWrite:
    """Save the excerpt and a note linked to it, or neither of them.

    The note starts from the pasted text itself when the caller states no other
    body: what the learner confirmed is what they pasted, exact whitespace and
    line endings included. It is neither shortened nor summarised here; an
    excerpt over the note-body bound fails through the note owner's own
    validation instead of being truncated into a different note.
    """
    timestamp = _now()
    with connection(Path(db_path)) as conn:
        try:
            conn.execute("BEGIN IMMEDIATE")
            record_write = activity_service.record_external_learning_in_connection(
                conn,
                raw_text=raw_text,
                dedupe_key=idempotency_key,
                occurred_on=occurred_on,
                timezone=timezone,
                reported_at=reported_at,
                platform=platform,
                source_url=source_url,
                timestamp=timestamp,
            )
            note_write = note_service.create_note_with_source_in_tx(
                conn,
                title=title,
                body_markdown=raw_text if body_markdown is None else body_markdown,
                external_record_id=record_write.record["id"],
                idempotency_key=idempotency_key,
                timestamp=timestamp,
            )
            conn.commit()
        except (activity_service.ActivityError, NoteError) as exc:
            conn.rollback()
            raise _translate(exc) from exc
        except Exception:
            conn.rollback()
            raise
    status = (
        APPLIED
        if APPLIED in (record_write.status, note_write["status"])
        else ALREADY_APPLIED
    )
    return ExternalNoteWrite(
        activity=record_write.activity,
        record=record_write.record,
        note=note_write["note"],
        status=status,
    )
