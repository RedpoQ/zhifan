"""Storage primitives for teaching artifacts (contract §6.1).

Two statements, one row each:

* ``insert_artifact`` — the single write of this slice. The artifact is created
  once with ``revision = 1`` and is never updated, so there is no CAS statement
  and no idempotency key here; replay protection belongs to the caller that
  produces the artifact (``artifact.create`` in the agent tool layer).
* ``get_artifact`` — the only read. It is called with a read-only connection
  (§6.2: the GET must not be able to write) but the statement itself does not
  care which connection kind it gets.

``document_json`` is stored and returned verbatim: the component tree is
decoded and degraded by the frontend ``decodeOpenUIArtifact``, and a backend
that "validated" it here would claim an authority the contract gives the
renderer (§6.1). Columns map 1:1 to the table in ``migrations/m0012_artifacts``.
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
