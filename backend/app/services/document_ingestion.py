from __future__ import annotations

import hashlib
import json
import os
import shutil
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from app.storage import (
    # Aliased because two call sites bind the connection to a local `connection`.
    connection as storage_connection,
    ensure_storage_dirs,
    init_database,
    insert_chunks,
    insert_chunks_fts,
    insert_document,
    insert_pages,
    list_learning_units,
    readonly_connection,
)

from app.storage.history import require_revision, ensure_instrument_snapshot

from .document_parsers import ParseError, ParsedDocument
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
    retainedCounts: dict[str, int]
    contentRevisionId: str
    learningUnitTitles: list[str]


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


def _build_page_rows(document_id: str, parsed_doc: ParsedDocument, revision: str = "") -> list[dict[str, object]]:
    return [
        {
            "id": f"{document_id}{'-' + revision if revision else ''}-page-{page.pageNumber:04d}",
            "documentId": document_id,
            "pageNumber": page.pageNumber,
            "text": page.text,
        }
        for page in parsed_doc.pages
    ]


def _build_chunk_rows(document_id: str, parsed_doc: ParsedDocument, revision: str = "") -> list[dict[str, object]]:
    chunks = chunk_pages(parsed_doc.pages, headings=parsed_doc.headings, blocks=parsed_doc.blocks)
    return [
        {
            "id": f"{document_id}{'-' + revision if revision else ''}-chunk-{index:04d}",
            "documentId": document_id,
            "pageStart": chunk.pageStart,
            "pageEnd": chunk.pageEnd,
            "section": chunk.section,
            "content": chunk.content,
            "tokenCount": chunk.tokenCount,
            "contentRevisionId": revision,
            "sourceStatus": "RESOLVED" if chunk.sourceSegments else "UNLOCATABLE",
            "sourceSegments": [
                {**segment, "documentId": document_id, "contentRevisionId": revision,
                 "sourceSha256": parsed_doc.sourceSha256}
                for segment in chunk.sourceSegments
            ],
            "overBudget": len(chunk.content) > 1000,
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


def _write_source_evidence(directory: Path, parsed_doc: ParsedDocument, source_path: Path) -> None:
    """Keep immutable original bytes beside the revision's derived sidecars."""
    if parsed_doc.blocks is None:
        return  # Legacy formats have no new exact locator contract.
    data = source_path.read_bytes()
    if hashlib.sha256(data).hexdigest() != parsed_doc.sourceSha256:
        raise ParseError("原始资料在解析后发生变化，请重试；不能发布不匹配的来源。")
    name = "source-evidence" + source_path.suffix.lower()
    (directory / name).write_bytes(data)
    metadata_path = directory / "metadata.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    metadata["sourceEvidenceFile"] = name
    _write_json(metadata_path, metadata)


def _candidate_is_referenced(
    db_path: Path, document_id: str, revision: str
) -> bool | None:
    """Read the retention authority for a published candidate revision.

    ``True``/``False`` mean the database was read successfully; ``None`` means the
    state could not be established. Only a definite ``False`` allows deleting the
    files, so an unknown commit outcome never destroys possibly committed data.
    """
    try:
        with readonly_connection(db_path) as connection:
            current = connection.execute(
                "SELECT current_content_revision_id FROM documents WHERE id = ?;",
                (document_id,),
            ).fetchone()
            if current is not None and current[0] == revision:
                return True
            retained = connection.execute(
                "SELECT 1 FROM learning_units WHERE content_revision_id = ? LIMIT 1;",
                (revision,),
            ).fetchone()
            return retained is not None
    except Exception:  # noqa: BLE001 - unknown state must keep the files
        return None


def _discard_unreferenced_candidate(
    db_path: Path, *, document_id: str, revision: str, candidate: Path
) -> None:
    """Remove the candidate revision this failed operation published.

    Scope is exactly ``candidate``: the current revision, retained revisions and
    other operations' in-flight candidates are never touched. Cleanup failures are
    swallowed so they cannot replace the original error.
    """
    if candidate.name != revision:
        return
    if _candidate_is_referenced(db_path, document_id, revision) is not False:
        return
    shutil.rmtree(candidate, ignore_errors=True)


def _prepare_revision_sidecars(
    document_dir: Path, revision: str, *, document_id: str,
    parsed_doc: ParsedDocument, page_rows: list[dict[str, object]],
    chunk_rows: list[dict[str, object]], source_file_path: Path,
) -> Path:
    revisions = document_dir / "revisions"
    revisions.mkdir(parents=True, exist_ok=True)
    staging = revisions / f".{revision}.tmp"
    candidate = revisions / revision
    staging.mkdir(exist_ok=False)
    try:
        _write_document_sidecars(staging, document_id=document_id, parsed_doc=parsed_doc,
                                status="ready", page_rows=page_rows, chunk_rows=chunk_rows)
        metadata_path = staging / "metadata.json"
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        metadata.update(contentRevisionId=revision,
                        sourceFingerprint=hashlib.sha256(source_file_path.read_bytes()).hexdigest())
        _write_json(metadata_path, metadata)
        _write_source_evidence(staging, parsed_doc, source_file_path)
        # Candidate must be available as a complete set before SQLite can name it.
        os.replace(staging, candidate)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return candidate


@dataclass(slots=True)
class ExistingSourceDocument:
    """The material that already owns these exact source bytes."""

    documentId: str
    title: str
    fileName: str
    chunkCount: int


def source_sha256(path: Path | str) -> str:
    """Content fingerprint of one source file.

    The same value ``metadata.json`` records as ``sourceFingerprint`` and the one
    ``source_traceability`` verifies against the retained evidence bytes, so a
    caller that needs "are these the same material" has exactly one function.
    """

    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        while block := source.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def find_document_with_same_source(
    fingerprint: str,
    source_size: int,
    *,
    db_path: Path | str,
) -> ExistingSourceDocument | None:
    """Return the document whose current stored source has these exact bytes.

    Material identity is the content fingerprint, and the evidence is the bytes
    the database already names as this document's current source
    (``documents.file_path``) - the same value ``metadata.json``
    ``sourceFingerprint`` records. A second import of the same file therefore
    reports the existing material instead of creating a copy; nothing here
    guesses identity from file names, folders or titles, and this is a read: it
    opens the read-only connection and never repairs or writes.

    Only an unreadable stored source is skipped, because it cannot be shown to
    be different; the caller then imports the file as a new material.
    """

    if not fingerprint or source_size < 0:
        return None
    db_file = Path(db_path)
    if not db_file.is_file():
        # A fresh data root has nothing to be identical to; the database is
        # created by the import that follows, not by a read.
        return None
    with readonly_connection(db_file) as connection:
        rows = connection.execute(
            "SELECT id, title, file_name, file_path FROM documents "
            "ORDER BY created_at, id;"
        ).fetchall()
        for row in rows:
            stored_path = Path(str(row["file_path"]))
            try:
                if not stored_path.is_file() or stored_path.stat().st_size != source_size:
                    continue
                if source_sha256(stored_path) != fingerprint:
                    continue
            except OSError:
                continue
            chunk_count = connection.execute(
                "SELECT COUNT(*) FROM chunks WHERE document_id = ?;",
                (row["id"],),
            ).fetchone()[0]
            return ExistingSourceDocument(
                documentId=str(row["id"]),
                title=str(row["title"]),
                fileName=str(row["file_name"]),
                chunkCount=int(chunk_count),
            )
    return None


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
    revision = f"initial_{uuid.uuid4().hex}"
    page_rows = _build_page_rows(document_id, parsed_doc)
    chunk_rows = _build_chunk_rows(document_id, parsed_doc, revision)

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

        metadata_path = document_dir / "metadata.json"
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        metadata["sourceFingerprint"] = hashlib.sha256(stored_source_path.read_bytes()).hexdigest()
        metadata["contentRevisionId"] = revision
        _write_json(metadata_path, metadata)
        _write_source_evidence(document_dir, parsed_doc, stored_source_path)

        with storage_connection(target_db_path) as connection:
            try:
                connection.execute("BEGIN IMMEDIATE;")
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
                    current_content_revision_id=revision,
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
    expected_revision: str | None = None,
) -> ReplacedDocument:
    target_db_path, storage_root = _resolve_paths(db_path, data_dir)
    ensure_storage_dirs(storage_root)
    init_database(target_db_path)

    document_dir = storage_root / "documents" / document_id
    document_dir.mkdir(parents=True, exist_ok=True)

    with storage_connection(target_db_path) as conn:
        doc = conn.execute("SELECT * FROM documents WHERE id = ?", (document_id,)).fetchone()
        if doc is None:
            raise FileNotFoundError("文档不存在。")
        expected_revision = expected_revision or doc["current_content_revision_id"]
        stored_source_path = Path(doc["file_path"])
    if source_file_path.resolve() != stored_source_path.resolve():
        raise ValueError("reprocess must use the stored source")
    revision = f"revision_{uuid.uuid4().hex}"
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    page_rows = _build_page_rows(document_id, parsed_doc, revision)
    chunk_rows = _build_chunk_rows(document_id, parsed_doc, revision)
    if not chunk_rows:
        raise NoChunksError("文档没有可学习的 chunk，无法生成学习单元。")

    candidate = _prepare_revision_sidecars(
        document_dir, revision, document_id=document_id, parsed_doc=parsed_doc,
        page_rows=page_rows, chunk_rows=chunk_rows, source_file_path=source_file_path,
    )
    # The candidate is published but no row references it yet, so every failure from
    # opening the connection through COMMIT must remove it again -- unless the commit
    # outcome cannot be established (see _discard_unreferenced_candidate).
    committed = False
    unit_titles: list[str] = []
    try:
        with storage_connection(target_db_path) as connection:
            connection.execute("BEGIN IMMEDIATE;")
            require_revision(connection, document_id, expected_revision)
            # Finalize all recoverable old instruments before current chunks disappear.
            for question in connection.execute(
                """SELECT q.* FROM questions q
                JOIN learning_units lu ON lu.id = q.learning_unit_id
                WHERE lu.document_id = ? AND q.instrument_snapshot_json IS NULL""",
                (document_id,),
            ).fetchall():
                ensure_instrument_snapshot(connection, question)
            counts_row = connection.execute(
                """
                SELECT
                  (SELECT COUNT(*) FROM chunks WHERE document_id = ?) AS chunks_count,
                  (SELECT COUNT(*) FROM pages WHERE document_id = ?) AS pages_count,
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
                    document_id, document_id, document_id, document_id,
                ),
            ).fetchone()
            deleted_counts = {"pages": int(counts_row["pages_count"]), "chunks": int(counts_row["chunks_count"])}
            retained_counts = {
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

                # Reprocess rebuilds readable material only (#414): the chapters the
                # reader already has are not regenerated, rewritten or re-anchored,
                # so an unorganized material stays unorganized. Their own revision is
                # retained, so they stay readable from the retained sidecars.
                connection.execute("UPDATE documents SET current_content_revision_id = ? WHERE id = ?",
                                   (revision, document_id))
                unit_titles = [
                    str(row["title"])
                    for row in list_learning_units(connection, document_id)
                ]
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        # Reached only after COMMIT returned: this operation is committed.
        committed = True
    except BaseException:
        if not committed:
            _discard_unreferenced_candidate(
                target_db_path,
                document_id=document_id,
                revision=revision,
                candidate=candidate,
            )
        raise

    return ReplacedDocument(
        documentId=document_id,
        title=parsed_doc.title,
        fileName=parsed_doc.fileName,
        pageCount=parsed_doc.pageCount,
        chunkCount=len(chunk_rows),
        deletedCounts={**deleted_counts, **{key: 0 for key in retained_counts}},
        retainedCounts=retained_counts,
        contentRevisionId=revision,
        learningUnitTitles=unit_titles,
    )
