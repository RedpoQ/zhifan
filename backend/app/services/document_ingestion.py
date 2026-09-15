from __future__ import annotations

import json
import os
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
from . import learning_unit_service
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


@dataclass(slots=True)
class ReplacedDocument:
    documentId: str
    title: str
    fileName: str
    pageCount: int
    chunkCount: int
    deletedCounts: dict[str, int]


class NoChunksError(ValueError):
    """Raised before persistence when a reprocess yields no learnable chunks."""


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


def _stored_source_path(document_dir: Path, file_name: str) -> Path:
    suffix = Path(file_name).suffix.lower() or ".bin"
    return document_dir / f"source{suffix}"


def _copy_source_file(source_path: Path, document_dir: Path, file_name: str) -> Path:
    target_path = _stored_source_path(document_dir, file_name)
    source = Path(source_path)
    try:
        if target_path.exists() and source.resolve() == target_path.resolve():
            return target_path
    except OSError:
        pass
    shutil.copy2(source, target_path)
    return target_path


def _build_page_rows(document_id: str, parsed_doc: ParsedDocument) -> list[dict[str, object]]:
    return [
        {
            "id": f"{document_id}-page-{page.pageNumber:04d}",
            "documentId": document_id,
            "pageNumber": page.pageNumber,
            "text": page.text,
        }
        for page in parsed_doc.pages
    ]


def _build_chunk_rows(document_id: str, parsed_doc: ParsedDocument) -> list[dict[str, object]]:
    chunks = chunk_pages(parsed_doc.pages, headings=parsed_doc.headings)
    return [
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


def _write_document_sidecars(
    document_dir: Path,
    *,
    document_id: str,
    parsed_doc: ParsedDocument,
    status: str,
    page_rows: list[dict[str, object]],
    chunk_rows: list[dict[str, object]],
    output_paths: dict[str, Path] | None = None,
) -> None:
    metadata = {
        "documentId": document_id,
        "title": parsed_doc.title,
        "fileName": parsed_doc.fileName,
        "pageCount": parsed_doc.pageCount,
        "status": status,
    }
    paths = output_paths or {
        "metadata": document_dir / "metadata.json",
        "pages": document_dir / "pages.jsonl",
        "chunks": document_dir / "chunks.jsonl",
    }
    _write_json(paths["metadata"], metadata)
    _write_jsonl(paths["pages"], page_rows)
    _write_jsonl(paths["chunks"], chunk_rows)


def _write_document_sidecars_atomically(
    document_dir: Path,
    *,
    document_id: str,
    parsed_doc: ParsedDocument,
    status: str,
    page_rows: list[dict[str, object]],
    chunk_rows: list[dict[str, object]],
) -> None:
    """Stage all sidecars, then replace the published files outside SQLite.

    The three sidecars are separate files, so the small backup/restore window
    keeps a failed replacement from leaving a partially published set.  All
    temporary and backup files live beside the published files.  Backups are
    removed only after a complete publish, or are left in place when recovery
    itself fails so the old sidecar remains recoverable.
    """
    final_paths = {
        "metadata": document_dir / "metadata.json",
        "pages": document_dir / "pages.jsonl",
        "chunks": document_dir / "chunks.jsonl",
    }
    token = uuid.uuid4().hex
    temporary_paths = {
        name: path.with_name(f".{path.name}.{token}.tmp")
        for name, path in final_paths.items()
    }
    backup_paths = {
        name: path.with_name(f".{path.name}.{token}.bak")
        for name, path in final_paths.items()
    }
    backed_up: list[tuple[Path, Path]] = []
    published: list[Path] = []
    publish_succeeded = False

    try:
        _write_document_sidecars(
            document_dir,
            document_id=document_id,
            parsed_doc=parsed_doc,
            status=status,
            page_rows=page_rows,
            chunk_rows=chunk_rows,
            output_paths=temporary_paths,
        )

        for name, final_path in final_paths.items():
            if final_path.exists():
                os.replace(final_path, backup_paths[name])
                backed_up.append((final_path, backup_paths[name]))

        for name, final_path in final_paths.items():
            os.replace(temporary_paths[name], final_path)
            published.append(final_path)
        publish_succeeded = True
    except Exception:
        for final_path in published:
            try:
                final_path.unlink()
            except OSError:
                pass

        for final_path, backup_path in reversed(backed_up):
            try:
                if backup_path.exists():
                    os.replace(backup_path, final_path)
            except OSError:
                pass
        raise
    finally:
        for path in temporary_paths.values():
            try:
                path.unlink()
            except OSError:
                pass
        if publish_succeeded:
            for path in backup_paths.values():
                try:
                    path.unlink()
                except OSError:
                    pass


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
    page_rows = _build_page_rows(document_id, parsed_doc)
    chunk_rows = _build_chunk_rows(document_id, parsed_doc)

    try:
        stored_source_path = _copy_source_file(source_pdf_path, document_dir, parsed_doc.fileName)
        _write_document_sidecars(
            document_dir,
            document_id=document_id,
            parsed_doc=parsed_doc,
            status=status,
            page_rows=page_rows,
            chunk_rows=chunk_rows,
        )

        with get_connection(target_db_path) as connection:
            try:
                connection.execute("BEGIN;")
                insert_document(
                    connection,
                    id=document_id,
                    title=parsed_doc.title,
                    file_name=parsed_doc.fileName,
                    file_path=str(stored_source_path),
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


def replace_document_content(
    document_id: str,
    parsed_doc: ParsedDocument,
    source_file_path: Path,
    *,
    db_path: Path | None = None,
    data_dir: Path | None = None,
) -> ReplacedDocument:
    target_db_path, storage_root = _resolve_paths(db_path, data_dir)
    ensure_storage_dirs(storage_root)
    init_database(target_db_path)

    document_dir = storage_root / "documents" / document_id
    document_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    page_rows = _build_page_rows(document_id, parsed_doc)
    chunk_rows = _build_chunk_rows(document_id, parsed_doc)
    if not chunk_rows:
        raise NoChunksError("文档没有可学习的 chunk，无法生成学习单元。")

    # Source copying and all sidecar IO happen before the destructive database
    # transaction.  A filesystem failure therefore leaves the old learning
    # chain untouched and can be retried safely.
    stored_source_path = _copy_source_file(source_file_path, document_dir, parsed_doc.fileName)
    _write_document_sidecars_atomically(
        document_dir,
        document_id=document_id,
        parsed_doc=parsed_doc,
        status="ready",
        page_rows=page_rows,
        chunk_rows=chunk_rows,
    )

    with get_connection(target_db_path) as connection:
        counts_row = connection.execute(
            """
            SELECT
              (SELECT COUNT(*) FROM chunks WHERE document_id = ?) AS chunks_count,
              (SELECT COUNT(*) FROM learning_units WHERE document_id = ?) AS learning_units_count,
              (
                SELECT COUNT(*)
                FROM questions q
                JOIN learning_units lu ON lu.id = q.learning_unit_id
                WHERE lu.document_id = ?
              ) AS questions_count,
              (
                SELECT COUNT(*)
                FROM answer_attempts a
                JOIN questions q ON q.id = a.question_id
                JOIN learning_units lu ON lu.id = q.learning_unit_id
                WHERE lu.document_id = ?
              ) AS answer_attempts_count,
              (SELECT COUNT(*) FROM weakness_items WHERE document_id = ?) AS weakness_items_count,
              (SELECT COUNT(*) FROM review_tasks WHERE document_id = ?) AS review_tasks_count,
              (
                SELECT COUNT(*)
                FROM review_validation_attempts rva
                JOIN review_tasks rt ON rt.id = rva.review_task_id
                WHERE rt.document_id = ?
              ) AS review_validation_attempts_count
            """,
            (
                document_id, document_id, document_id, document_id,
                document_id, document_id, document_id,
            ),
        ).fetchone()
        deleted_counts = {
            "chunks": int(counts_row["chunks_count"] or 0),
            "learningUnits": int(counts_row["learning_units_count"] or 0),
            "questions": int(counts_row["questions_count"] or 0),
            "answerAttempts": int(counts_row["answer_attempts_count"] or 0),
            "weaknessItems": int(counts_row["weakness_items_count"] or 0),
            "reviewTasks": int(counts_row["review_tasks_count"] or 0),
            "reviewValidationAttempts": int(
                counts_row["review_validation_attempts_count"] or 0
            ),
        }

        try:
            connection.execute("BEGIN;")
            connection.execute(
                """
                DELETE FROM review_validation_attempts
                WHERE review_task_id IN (
                  SELECT id FROM review_tasks WHERE document_id = ?
                );
                """,
                (document_id,),
            )
            connection.execute(
                "DELETE FROM review_tasks WHERE document_id = ?;",
                (document_id,),
            )
            connection.execute(
                "DELETE FROM weakness_items WHERE document_id = ?;",
                (document_id,),
            )
            connection.execute(
                """
                DELETE FROM answer_attempts
                WHERE question_id IN (
                  SELECT q.id
                  FROM questions q
                  JOIN learning_units lu ON lu.id = q.learning_unit_id
                  WHERE lu.document_id = ?
                );
                """,
                (document_id,),
            )
            connection.execute(
                """
                DELETE FROM questions
                WHERE learning_unit_id IN (
                  SELECT id FROM learning_units WHERE document_id = ?
                );
                """,
                (document_id,),
            )
            connection.execute(
                "DELETE FROM learning_units WHERE document_id = ?;",
                (document_id,),
            )
            connection.execute(
                "DELETE FROM chunks_fts WHERE document_id = ?;",
                (document_id,),
            )
            connection.execute(
                "DELETE FROM chunks WHERE document_id = ?;",
                (document_id,),
            )
            connection.execute(
                "DELETE FROM pages WHERE document_id = ?;",
                (document_id,),
            )
            connection.execute(
                """
                UPDATE documents
                SET title = ?,
                    file_name = ?,
                    file_path = ?,
                    page_count = ?,
                    status = ?,
                    updated_at = ?
                WHERE id = ?;
                """,
                (
                    parsed_doc.title,
                    parsed_doc.fileName,
                    str(stored_source_path),
                    parsed_doc.pageCount,
                    "ready",
                    timestamp,
                    document_id,
                ),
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

            generated_units = learning_unit_service.generate_learning_units_for_connection(
                document_id,
                connection,
            )
            if not generated_units:
                raise NoChunksError("文档没有可学习的 chunk，无法生成学习单元。")
            learning_unit_service.save_learning_units(
                document_id,
                generated_units,
                connection=connection,
            )
            connection.commit()
        except Exception:
            connection.rollback()
            raise

    return ReplacedDocument(
        documentId=document_id,
        title=parsed_doc.title,
        fileName=parsed_doc.fileName,
        pageCount=parsed_doc.pageCount,
        chunkCount=len(chunk_rows),
        deletedCounts=deleted_counts,
    )
