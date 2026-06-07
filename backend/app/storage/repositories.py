from __future__ import annotations

import sqlite3
from typing import Any


def insert_document(
    conn: sqlite3.Connection,
    *,
    id: str,
    title: str,
    file_name: str,
    file_path: str,
    page_count: int,
    status: str,
    created_at: str,
    updated_at: str,
) -> None:
    conn.execute(
        """
        INSERT INTO documents (
          id,
          title,
          file_name,
          file_path,
          page_count,
          status,
          created_at,
          updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (id, title, file_name, file_path, page_count, status, created_at, updated_at),
    )


def insert_pages(conn: sqlite3.Connection, pages: list[dict[str, Any]]) -> None:
    conn.executemany(
        """
        INSERT INTO pages (
          id,
          document_id,
          page_number,
          text,
          created_at
        ) VALUES (?, ?, ?, ?, ?);
        """,
        [
            (
                page["id"],
                page["document_id"],
                page["page_number"],
                page["text"],
                page["created_at"],
            )
            for page in pages
        ],
    )


def insert_chunks(conn: sqlite3.Connection, chunks: list[dict[str, Any]]) -> None:
    conn.executemany(
        """
        INSERT INTO chunks (
          id,
          document_id,
          page_start,
          page_end,
          section,
          content,
          token_count,
          created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
        """,
        [
            (
                chunk["id"],
                chunk["document_id"],
                chunk["page_start"],
                chunk["page_end"],
                chunk["section"],
                chunk["content"],
                chunk["token_count"],
                chunk["created_at"],
            )
            for chunk in chunks
        ],
    )


def insert_chunks_fts(conn: sqlite3.Connection, chunks: list[dict[str, Any]]) -> None:
    conn.executemany(
        """
        INSERT INTO chunks_fts (
          chunk_id,
          document_id,
          content
        ) VALUES (?, ?, ?);
        """,
        [
            (chunk["id"], chunk["document_id"], chunk["content"])
            for chunk in chunks
        ],
    )


def get_document(conn: sqlite3.Connection, document_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM documents WHERE id = ?;",
        (document_id,),
    ).fetchone()


def list_pages(conn: sqlite3.Connection, document_id: str) -> list[sqlite3.Row]:
    rows = conn.execute(
        """
        SELECT * FROM pages
        WHERE document_id = ?
        ORDER BY page_number ASC;
        """,
        (document_id,),
    ).fetchall()
    return list(rows)


def list_chunks(conn: sqlite3.Connection, document_id: str) -> list[sqlite3.Row]:
    rows = conn.execute(
        """
        SELECT * FROM chunks
        WHERE document_id = ?
        ORDER BY page_start ASC, page_end ASC, id ASC;
        """,
        (document_id,),
    ).fetchall()
    return list(rows)
