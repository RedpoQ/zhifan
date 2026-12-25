"""Batched read-time relations attached to note snapshots."""
from __future__ import annotations

import sqlite3
from typing import Any

from app.storage.note_repository import (
    list_goal_ids_for_notes,
    list_tags_for_notes,
)
from app.storage.study_thread_repository import list_threads_for_notes


def attach_note_relations(
    conn: sqlite3.Connection, notes: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Attach tags, goal ids, and bound study thread in batched queries."""
    if not notes:
        return notes
    note_ids = [note["id"] for note in notes]
    tags = list_tags_for_notes(conn, note_ids)
    goals = list_goal_ids_for_notes(conn, note_ids)
    threads = list_threads_for_notes(conn, note_ids)
    for note in notes:
        note["tags"] = tags.get(note["id"], [])
        note["goalIds"] = goals.get(note["id"], [])
        note["studyThread"] = threads.get(note["id"])
    return notes
