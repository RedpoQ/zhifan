"""Persist and project the immutable checkpoints in a study thread."""
from __future__ import annotations

import sqlite3
import uuid
from collections.abc import Mapping
from typing import Any

from app.services.study_thread_common import load_json
from app.services.study_thread_scope import source_json
from app.storage.study_thread_repository import (
    insert_checkpoint,
    next_checkpoint_sequence,
)


def checkpoint_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "threadId": row["thread_id"],
        "sequence": int(row["sequence"]),
        "entryKind": row["entry_kind"],
        "learnerQuote": row["learner_quote"],
        "source": load_json(row["source_json"], None),
        "evidenceQuote": row["evidence_quote"],
        "checkpointSummary": row["checkpoint_summary"],
        "nextAction": row["next_action"],
        "noteId": row["note_id"],
        "noteRevision": row["note_revision"],
        "reviewSessionId": row["review_session_id"],
        "promptId": row["prompt_id"],
        "responseId": row["response_id"],
        "createdAt": row["created_at"],
    }


def append_checkpoint_in_tx(
    conn: sqlite3.Connection,
    *,
    thread: sqlite3.Row,
    entry_kind: str,
    learner_quote: str | None,
    source: Mapping[str, Any] | None,
    evidence_quote: str | None,
    checkpoint_summary: str | None,
    next_action: str | None,
    note_id: str | None,
    note_revision: int | None,
    review_session_id: str | None,
    prompt_id: str | None,
    response_id: str | None,
    timestamp: str,
) -> sqlite3.Row:
    checkpoint_id = f"thread-checkpoint-{uuid.uuid4().hex}"
    insert_checkpoint(
        conn,
        id=checkpoint_id,
        thread_id=str(thread["id"]),
        sequence=next_checkpoint_sequence(conn, str(thread["id"])),
        entry_kind=entry_kind,
        learner_quote=learner_quote,
        source_json=source_json(source),
        evidence_quote=evidence_quote,
        checkpoint_summary=checkpoint_summary,
        next_action=next_action,
        note_id=note_id,
        note_revision=note_revision,
        review_session_id=review_session_id,
        prompt_id=prompt_id,
        response_id=response_id,
        created_at=timestamp,
    )
    return conn.execute(
        "SELECT * FROM study_thread_checkpoints WHERE id = ?;", (checkpoint_id,)
    ).fetchone()
