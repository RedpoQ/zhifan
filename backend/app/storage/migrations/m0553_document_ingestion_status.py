"""Converge the first-ingest status using the persisted chunk content."""
from __future__ import annotations

import sqlite3

from . import Migration


def apply(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        UPDATE documents
        SET status = CASE WHEN EXISTS (
            SELECT 1 FROM chunks
            WHERE chunks.document_id = documents.id
              AND trim(chunks.content, char(9, 10, 11, 12, 13, 32)) <> ''
        ) THEN 'ready' ELSE 'failed' END
        WHERE status = 'parsed'
        """
    )


MIGRATION = Migration(
    version="0553_document_ingestion_status", name="document_ingestion_status", apply=apply,
)
