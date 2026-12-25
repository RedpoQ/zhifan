"""Storage primitives for current artifacts and saved explainer revisions.

Saved revisions use internal keys in the artifact table. Public reads map the
key back to the stable artifact ID, keeping the full stored envelope intact.
"""
from __future__ import annotations

import sqlite3
from typing import Any

#: ``0019``: the verified option binding of a card that practices one question.
CHOICE_COLUMN = "practice_choice_json"

_COLUMNS = (
    "id",
    "kind",
    "title",
    "renderer_kind",
    "schema_version",
    "catalog_version",
    "raw",
    "document_json",
    "sources_json",
    "ephemeral",
    "revision",
    "run_id",
    "practice_question_id",
    f"{CHOICE_COLUMN}",
    "created_at",
    "updated_at",
)


def insert_artifact(
    conn: sqlite3.Connection,
    *,
    artifact_id: str,
    kind: str,
    title: str,
    renderer_kind: str,
    schema_version: int,
    catalog_version: int,
    raw: str,
    document_json: str,
    sources_json: str,
    ephemeral: bool,
    revision: int,
    run_id: str | None,
    created_at: str,
    updated_at: str,
    practice_question_id: str | None = None,
    practice_choice_json: str | None = None,
) -> None:
    """Insert one artifact row. The caller owns the transaction."""
    conn.execute(
        """
        INSERT INTO artifacts
          (id, kind, title, renderer_kind, schema_version, catalog_version,
           raw, document_json, sources_json, ephemeral, revision, run_id,
           practice_question_id, practice_choice_json, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            artifact_id,
            kind,
            title,
            renderer_kind,
            schema_version,
            catalog_version,
            raw,
            document_json,
            sources_json,
            1 if ephemeral else 0,
            revision,
            run_id,
            practice_question_id,
            practice_choice_json,
            created_at,
            updated_at,
        ),
    )


def get_artifact(conn: sqlite3.Connection, artifact_id: str) -> dict[str, Any] | None:
    """The stored artifact, or ``None``. No repair, no backfill."""
    row = conn.execute(
        f"SELECT {', '.join(_COLUMNS)} FROM artifacts WHERE id = ?;",
        (artifact_id,),
    ).fetchone()
    return None if row is None else dict(row)


def get_archived_revision(
    conn: sqlite3.Connection, artifact_id: str, revision: int
) -> dict[str, Any] | None:
    row = get_artifact(conn, f"{artifact_id}@{revision}")
    if row is not None:
        row["id"] = artifact_id
    return row


def list_saved_revisions(
    conn: sqlite3.Connection, artifact_id: str
) -> list[dict[str, Any]]:
    prefix = f"{artifact_id}@"
    rows = conn.execute(
        f"""
        SELECT {', '.join(_COLUMNS)} FROM artifacts
        WHERE id = ? OR substr(id, 1, ?) = ?
        ORDER BY revision ASC, id ASC;
        """,
        (artifact_id, len(prefix), prefix),
    ).fetchall()
    views: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        if "@" in str(item["id"]):
            item["id"] = artifact_id
        views.append(item)
    return views


def refresh_explainer(
    conn: sqlite3.Connection,
    *,
    artifact_id: str,
    revision: int,
    title: str | None,
    document_json: str,
    raw: str,
    sources_json: str | None,
    updated_at: str,
) -> bool:
    """Archive the current envelope and advance it in the caller's transaction.

    ``revision`` is the compare-and-set token the caller read, not an estimate:
    the archive key *and* the live-row update both name it, so a writer whose
    expectation is stale either collides on ``<id>@<revision>`` (another writer
    archived that revision) or matches no live row. Returns whether the live row
    advanced; the caller owns the transaction, so a ``False`` here is answered by
    the caller and not swallowed here.
    """
    archived = conn.execute(
        f"""
        INSERT INTO artifacts ({', '.join(_COLUMNS)})
        SELECT ?, {', '.join(_COLUMNS[1:])} FROM artifacts WHERE id = ?;
        """,
        (f"{artifact_id}@{revision}", artifact_id),
    )
    if archived.rowcount != 1:  # pragma: no cover - the caller re-checked the row
        return False
    updated = conn.execute(
        """
        UPDATE artifacts
           SET title = COALESCE(?, title), document_json = ?, raw = ?,
               sources_json = COALESCE(?, sources_json), updated_at = ?,
               revision = revision + 1
         WHERE id = ? AND revision = ?;
        """,
        (title, document_json, raw, sources_json, updated_at, artifact_id, revision),
    )
    return updated.rowcount == 1
