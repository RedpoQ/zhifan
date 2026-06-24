from __future__ import annotations

import json
import shutil
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from app.storage import (
    ensure_storage_dirs,
    get_connection,
    init_database,
    insert_chunks,
    insert_chunks_fts,
    insert_document,
    insert_pages,
)

from .document_parsers import ParsedDocument
from .text_chunker import chunk_pages


@dataclass(slots=True)
class IngestedDocument:
    documentId: str
    title: str
    fileName: str
    pageCount: int
    pageCountWritten: int
    chunkCount: int
    status: str


def _resolve_paths(
    db_path: Path | None,
    data_dir: Path | None,
) -> tuple[Path, Path]:
    if db_path is not None:
        resolved_db_path = Path(db_path)
        resolved_data_dir = Path(data_dir) if data_dir is not None else (
            resolved_db_path.parent.parent
            if resolved_db_path.parent.name == "index"
            else resolved_db_path.parent
        )
        return resolved_db_path, resolved_data_dir

    if data_dir is not None:
        resolved_data_dir = Path(data_dir)
        return resolved_data_dir / "index" / "zhifan.sqlite3", resolved_data_dir

    default_data_dir = ensure_storage_dirs()
    return default_data_dir / "index" / "zhifan.sqlite3", default_data_dir


def _write_json(path: Path, payload: dict[str, object]) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _write_jsonl(path: Path, rows: list[dict[str, object]]) -> None:
    lines = [json.dumps(row, ensure_ascii=False) for row in rows]
    content = "\n".join(lines)
    if content:
        content += "\n"
    path.write_text(content, encoding="utf-8")


def ingest_parsed_document(
    parsed_doc: ParsedDocument,
    source_pdf_path: Path,
    db_path: Path | None = None,
    data_dir: Path | None = None,
) -> IngestedDocument:
    target_db_path, storage_root = _resolve_paths(db_path, data_dir)
    ensure_storage_dirs(storage_root)
    init_database(target_db_path)

    document_id = f"doc_{uuid.uuid4().hex}"
    document_dir = storage_root / "documents" / document_id
    document_dir.mkdir(parents=True, exist_ok=False)

    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    status = "parsed"
    chunks = chunk_pages(parsed_doc.pages, headings=parsed_doc.headings)

    metadata = {
        "documentId": document_id,
        "title": parsed_doc.title,
        "fileName": parsed_doc.fileName,
        "pageCount": parsed_doc.pageCount,
        "status": status,
    }
    page_rows = [
        {
            "id": f"{document_id}-page-{page.pageNumber:04d}",
            "documentId": document_id,
            "pageNumber": page.pageNumber,
            "text": page.text,
        }
        for page in parsed_doc.pages
    ]
    chunk_rows = [
        {
            "id": f"{document_id}-chunk-{index:04d}",
            "documentId": document_id,
            "pageStart": chunk.pageStart,
            "pageEnd": chunk.pageEnd,
            "section": chunk.section,
            "content": chunk.content,
            "tokenCount": chunk.tokenCount,
        }
        for index, chunk in enumerate(chunks, start=1)
    ]

    try:
        _write_json(document_dir / "metadata.json", metadata)
        _write_jsonl(document_dir / "pages.jsonl", page_rows)
        _write_jsonl(document_dir / "chunks.jsonl", chunk_rows)

        with get_connection(target_db_path) as connection:
            try:
                connection.execute("BEGIN;")
                insert_document(
                    connection,
                    id=document_id,
                    title=parsed_doc.title,
                    file_name=parsed_doc.fileName,
                    file_path=str(Path(source_pdf_path)),
                    page_count=parsed_doc.pageCount,
                    status=status,
                    created_at=timestamp,
                    updated_at=timestamp,
                )
                insert_pages(
                    connection,
                    [
                        {
                            "id": row["id"],
                            "document_id": row["documentId"],
                            "page_number": row["pageNumber"],
                            "text": row["text"],
                            "created_at": timestamp,
                        }
                        for row in page_rows
                    ],
                )
                insert_chunks(
                    connection,
                    [
                        {
                            "id": row["id"],
                            "document_id": row["documentId"],
                            "page_start": row["pageStart"],
                            "page_end": row["pageEnd"],
                            "section": row["section"],
                            "content": row["content"],
                            "token_count": row["tokenCount"],
                            "created_at": timestamp,
                        }
                        for row in chunk_rows
                    ],
                )
                insert_chunks_fts(
                    connection,
                    [
                        {
                            "id": row["id"],
                            "document_id": row["documentId"],
                            "content": row["content"],
                        }
                        for row in chunk_rows
                    ],
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
    except Exception:
        if document_dir.exists():
            shutil.rmtree(document_dir)
        raise

    return IngestedDocument(
        documentId=document_id,
        title=parsed_doc.title,
        fileName=parsed_doc.fileName,
        pageCount=parsed_doc.pageCount,
        pageCountWritten=len(page_rows),
        chunkCount=len(chunk_rows),
        status=status,
    )
