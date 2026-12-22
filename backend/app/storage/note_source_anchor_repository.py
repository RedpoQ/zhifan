"""SQL for the note source anchor (m1186), split out of ``note_repository``.

The anchor is one row per note that was excerpted from a learning unit: the
frozen reading location plus the labels that location was cited with. Everything
else about it - which fields a location has, whether it may be written, and
whether it is still readable - belongs to
:mod:`app.services.note_source_anchor`; this module only moves rows.

Kept in its own file because ``note_repository`` is at its registered size
ceiling (gate G11): the table is a new relation, and a new relation is where the
line budget is available.
"""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from typing import Any

_ANCHOR_COLUMNS = (
    "note_id",
    "document_id",
    "learning_unit_id",
    "content_revision_id",
    "block_id",
    "char_start",
    "char_end",
    "quote",
    "chunk_ids_json",
    "page_number",
    "section",
    "document_title",
    "unit_title",
    "created_at",
)


def insert_note_source_anchor(
    conn: sqlite3.Connection,
    *,
    note_id: str,
    anchor: Mapping[str, Any],
    created_at: str,
) -> None:
    """Write the anchor of one note. A second anchor for the same note is refused."""
    conn.execute(
        """
        INSERT INTO note_source_anchors (
          note_id, document_id, learning_unit_id, content_revision_id, block_id,
          char_start, char_end, quote, chunk_ids_json, page_number, section,
          document_title, unit_title, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            note_id,
            anchor["documentId"],
            anchor["learningUnitId"],
            anchor["contentRevisionId"],
            anchor["blockId"],
            int(anchor["charStart"]),
            int(anchor["charEnd"]),
            anchor["quote"],
            json.dumps(list(anchor.get("chunkIds") or []), ensure_ascii=False),
            anchor.get("pageNumber"),
            anchor.get("section"),
            anchor.get("documentTitle") or "",
            anchor.get("unitTitle") or "",
            created_at,
        ),
    )


def get_note_source_anchor(
    conn: sqlite3.Connection, note_id: str
) -> sqlite3.Row | None:
    columns = ", ".join(_ANCHOR_COLUMNS)
    return conn.execute(
        f"SELECT {columns} FROM note_source_anchors WHERE note_id = ?;",
        (note_id,),
    ).fetchone()
