"""Startup recovery for documents stuck in the fake ``parsed`` middle state.

The old two-connection finalization can leave a row at ``status='parsed'`` even
though the source file and metadata.json are complete. Recovery must only run
from ``init_app_state`` and must never publish a row without disk evidence.
"""

from __future__ import annotations

import ast
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.storage import get_connection, init_database

RECOVERY_FUNC = "recover_parsed_documents"


def _recover(db_path: Path, data_dir: Path):
    # Imported lazily so the RED run reports one failure per scenario instead
    # of a single collection error.
    from app.services.document_processor import recover_parsed_documents

    return recover_parsed_documents(db_path=db_path, data_dir=data_dir)


def _seed(tmp_path: Path) -> tuple[Path, Path]:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    init_database(db_path)
    return db_path, data_dir


def _insert_parsed_row(
    db_path: Path,
    data_dir: Path,
    *,
    doc_id: str,
    file_name: str = "notes.md",
    status: str = "parsed",
) -> Path:
    """Lay out a complete document exactly like ingest_parsed_document would."""
    document_dir = data_dir / "documents" / doc_id
    document_dir.mkdir(parents=True, exist_ok=True)
    suffix = Path(file_name).suffix.lower() or ".bin"
    source_path = document_dir / f"source{suffix}"
    content = b"# recovery\n\nrecovery fixture content\n"
    source_path.write_bytes(content)
    (document_dir / f"source-evidence{suffix}").write_bytes(content)
    revision = f"initial_{doc_id}"
    # Deliberately minimal: no contentRevisionId and no sourceEvidenceFile key.
    # A reprocess leaves the root metadata at the initial version (and the C2
    # crash window can omit the evidence key), so recovery must not depend on
    # either of them or compare them with the DB row.
    metadata = {
        "documentId": doc_id,
        "title": "Recovery fixture",
        "fileName": file_name,
        "pageCount": 1,
        "status": status,
    }
    (document_dir / "metadata.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    (document_dir / "pages.jsonl").write_text(
        json.dumps({"documentId": doc_id, "pageNumber": 1, "text": "recovery"}) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    (document_dir / "chunks.jsonl").write_text(
        json.dumps({"documentId": doc_id, "content": "recovery"}) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    with closing(get_connection(db_path)) as conn:
        conn.execute(
            """INSERT INTO documents
               (id, title, file_name, file_path, page_count, status,
                created_at, updated_at, current_content_revision_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);""",
            (
                doc_id,
                "Recovery fixture",
                file_name,
                str(source_path),
                1,
                status,
                "2026-11-09T00:00:00+00:00",
                "2026-11-09T00:00:00+00:00",
                revision,
            ),
        )
        conn.commit()
    return document_dir


def _status(db_path: Path, doc_id: str) -> str | None:
    with closing(get_connection(db_path)) as conn:
        row = conn.execute(
            "SELECT status FROM documents WHERE id = ?;", (doc_id,)
        ).fetchone()
    return None if row is None else str(row["status"])


def _rewrite_metadata(document_dir: Path, **changes: object) -> None:
    path = document_dir / "metadata.json"
    metadata = json.loads(path.read_text(encoding="utf-8"))
    metadata.update(changes)
    path.write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _is_recovery_call(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    if isinstance(node.func, ast.Name):
        return node.func.id == RECOVERY_FUNC
    if isinstance(node.func, ast.Attribute):
        return node.func.attr == RECOVERY_FUNC
    return False


# R1 -------------------------------------------------------------------------


def test_r1_complete_evidence_advances_parsed_to_ready(tmp_path: Path) -> None:
    db_path, data_dir = _seed(tmp_path)
    doc_id = "doc_r1"
    _insert_parsed_row(db_path, data_dir, doc_id=doc_id)
    with closing(get_connection(db_path)) as conn:
        before = conn.execute(
            "SELECT updated_at FROM documents WHERE id = ?;", (doc_id,)
        ).fetchone()["updated_at"]

    summary = _recover(db_path, data_dir)

    assert summary.scanned == 1
    assert summary.advanced == 1
    assert summary.skipped == 0
    assert summary.failed == 0
    assert _status(db_path, doc_id) == "ready"
    # Only the status column may be written (no updated_at/error_code columns).
    with closing(get_connection(db_path)) as conn:
        after = conn.execute(
            "SELECT updated_at FROM documents WHERE id = ?;", (doc_id,)
        ).fetchone()["updated_at"]
    assert after == before


# R2 -------------------------------------------------------------------------


def test_r2_missing_content_file_is_left_as_parsed(tmp_path: Path) -> None:
    db_path, data_dir = _seed(tmp_path)
    doc_id = "doc_r2"
    document_dir = _insert_parsed_row(db_path, data_dir, doc_id=doc_id)
    (document_dir / "source.md").unlink()
    leftover = document_dir / ".staging.tmp"
    leftover.mkdir()

    summary = _recover(db_path, data_dir)  # must not raise: startup survives

    assert summary.scanned == 1
    assert summary.advanced == 0
    assert summary.skipped >= 1
    assert summary.failed == 0
    assert _status(db_path, doc_id) == "parsed"
    assert any(doc_id in issue for issue in summary.issues)
    # Recovery deletes nothing: no document dir and no .tmp leftovers.
    assert document_dir.is_dir()
    assert leftover.is_dir()


# R3 -------------------------------------------------------------------------


def test_r3_corrupt_or_mismatched_metadata_is_left_as_parsed(tmp_path: Path) -> None:
    db_path, data_dir = _seed(tmp_path)
    ids = ("doc_r3_corrupt", "doc_r3_bad_id", "doc_r3_no_id")

    corrupt = _insert_parsed_row(db_path, data_dir, doc_id=ids[0])
    (corrupt / "metadata.json").write_text(
        "{not-json", encoding="utf-8", newline="\n"
    )
    bad_id = _insert_parsed_row(db_path, data_dir, doc_id=ids[1])
    _rewrite_metadata(bad_id, documentId="doc_someone_else")
    no_id = _insert_parsed_row(db_path, data_dir, doc_id=ids[2])
    _rewrite_metadata(no_id, documentId=None)  # cannot obtain this document's id

    summary = _recover(db_path, data_dir)  # must not raise: startup survives

    assert summary.scanned == 3
    assert summary.advanced == 0
    assert summary.skipped == 3
    assert summary.failed == 0
    for doc_id in ids:
        assert _status(db_path, doc_id) == "parsed"
        assert any(doc_id in issue for issue in summary.issues)


# R4 -------------------------------------------------------------------------


def test_r4_second_run_is_a_no_op(tmp_path: Path) -> None:
    db_path, data_dir = _seed(tmp_path)
    doc_id = "doc_r4"
    _insert_parsed_row(db_path, data_dir, doc_id=doc_id)

    first = _recover(db_path, data_dir)
    assert first.advanced == 1

    second = _recover(db_path, data_dir)

    assert second.scanned == 0
    assert second.advanced == 0
    assert second.skipped == 0
    assert second.failed == 0
    assert _status(db_path, doc_id) == "ready"


# R5 -------------------------------------------------------------------------


def test_r5_already_ready_and_concurrent_writer_are_no_ops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path, data_dir = _seed(tmp_path)

    # A row that was already ready before the call is not even scanned.
    _insert_parsed_row(db_path, data_dir, doc_id="doc_r5_ready", status="ready")
    first = _recover(db_path, data_dir)
    assert first.scanned == 0
    assert first.advanced == 0
    assert first.failed == 0
    assert _status(db_path, "doc_r5_ready") == "ready"

    # Another writer flips the row between evidence validation and the CAS.
    doc_id = "doc_r5_race"
    _insert_parsed_row(db_path, data_dir, doc_id=doc_id)
    from app.services import document_processor

    original = document_processor._parsed_document_evidence_issue

    def flip_then_check(*, row, data_dir):
        with closing(get_connection(db_path)) as conn:
            conn.execute(
                "UPDATE documents SET status = 'ready' WHERE id = ?;",
                (str(row["id"]),),
            )
            conn.commit()
        return original(row=row, data_dir=data_dir)

    monkeypatch.setattr(
        document_processor, "_parsed_document_evidence_issue", flip_then_check
    )
    second = _recover(db_path, data_dir)

    assert second.advanced == 0
    assert second.failed == 0
    assert _status(db_path, doc_id) == "ready"


# R6 -------------------------------------------------------------------------


def test_r6_one_document_exception_does_not_block_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path, data_dir = _seed(tmp_path)
    first_id, second_id = "doc_r6_a", "doc_r6_z"
    _insert_parsed_row(db_path, data_dir, doc_id=first_id)
    _insert_parsed_row(db_path, data_dir, doc_id=second_id)

    from app.services import document_processor

    original = document_processor._parsed_document_evidence_issue

    def explode_first(*, row, data_dir):
        if str(row["id"]) == first_id:
            raise RuntimeError("injected evidence failure")
        return original(row=row, data_dir=data_dir)

    monkeypatch.setattr(
        document_processor, "_parsed_document_evidence_issue", explode_first
    )

    summary = _recover(db_path, data_dir)

    assert summary.scanned == 2
    assert summary.failed == 1
    assert summary.advanced == 1
    assert _status(db_path, first_id) == "parsed"
    assert _status(db_path, second_id) == "ready"
    assert any(
        first_id in issue and "RuntimeError" in issue for issue in summary.issues
    )


# R7 -------------------------------------------------------------------------


def test_r7_recovery_is_startup_only_not_read_path() -> None:
    backend_root = Path(__file__).resolve().parents[1]
    app_root = backend_root / "app"
    api_root = app_root / "api"

    api_text_hits = [
        path.relative_to(backend_root).as_posix()
        for path in sorted(api_root.rglob("*.py"))
        if RECOVERY_FUNC in path.read_text(encoding="utf-8")
    ]
    assert api_text_hits == [], (
        f"recovery must not be referenced from the API/read path: {api_text_hits}"
    )

    api_call_hits = []
    for path in sorted(api_root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        api_call_hits.extend(
            path.name for node in ast.walk(tree) if _is_recovery_call(node)
        )
    assert api_call_hits == []

    main_path = app_root / "main.py"
    main_tree = ast.parse(main_path.read_text(encoding="utf-8"), filename=str(main_path))
    init_fn = next(
        node
        for node in main_tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "init_app_state"
    )
    calls_in_startup = [
        node for node in ast.walk(init_fn) if _is_recovery_call(node)
    ]
    calls_in_main = [node for node in ast.walk(main_tree) if _is_recovery_call(node)]
    assert len(calls_in_main) == 1, "exactly one call site in main.py"
    assert len(calls_in_startup) == 1, "the call must live in init_app_state"

    # A single bad document (or a global DB error) must not take startup down.
    call_line = calls_in_startup[0].lineno
    guarded = any(
        isinstance(node, ast.Try)
        and any(
            (child.lineno or 0) <= call_line <= (child.end_lineno or 0)
            for child in node.body
        )
        for node in ast.walk(init_fn)
    )
    assert guarded, "startup must not be blocked by recovery failures"


# Extra: real startup hook + global-failure semantics -------------------------


def test_startup_hook_recovers_without_crashing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path, data_dir = _seed(tmp_path)
    good = "doc_startup_good"
    bad = "doc_startup_bad"
    _insert_parsed_row(db_path, data_dir, doc_id=good)
    bad_dir = _insert_parsed_row(db_path, data_dir, doc_id=bad)
    (bad_dir / "source.md").unlink()

    from app import main
    from app.services import agent_store_sqlite, review_task_service
    from app.services.agent import wiring

    monkeypatch.setattr(main, "get_default_database_path", lambda: db_path)
    monkeypatch.setattr(
        review_task_service,
        "reconcile_all_review_tasks",
        lambda **kwargs: SimpleNamespace(created=0, documents=0),
    )
    monkeypatch.setattr(agent_store_sqlite, "build_store", lambda db_path: object())
    monkeypatch.setattr(
        wiring,
        "build_services",
        lambda **kwargs: SimpleNamespace(
            runs=SimpleNamespace(reconcile_after_restart=lambda: [])
        ),
    )
    monkeypatch.setattr(wiring, "configure", lambda services: services)
    monkeypatch.delenv("ZHIFAN_DESKTOP_MODE", raising=False)

    main.init_app_state()  # incomplete evidence must not crash startup

    assert _status(db_path, good) == "ready"


def test_global_database_failure_is_not_swallowed(tmp_path: Path) -> None:
    db_path = tmp_path / "missing" / "index" / "zhifan.sqlite3"
    with pytest.raises(sqlite3.OperationalError):
        _recover(db_path, tmp_path / "data")


# N1-N3: content readability is probed with a bounded read, not read_bytes() --


def test_n1_large_content_file_is_probed_without_reading_whole_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An 8 MB content file must be judged readable without reading it all."""
    db_path, data_dir = _seed(tmp_path)
    doc_id = "doc_n1_large"
    document_dir = _insert_parsed_row(db_path, data_dir, doc_id=doc_id)
    source_path = document_dir / "source.md"
    large_size = 8 * 1024 * 1024
    with source_path.open("wb") as handle:
        handle.truncate(large_size)  # sparse but real 8 MB file
    assert source_path.stat().st_size == large_size

    from app.services import document_processor

    with closing(get_connection(db_path)) as conn:
        row = conn.execute(
            "SELECT id, file_path FROM documents WHERE id = ?;", (doc_id,)
        ).fetchone()

    # Wrap Path.open so every read() result is counted in bytes. This also
    # catches read_bytes(), which calls self.open(mode='rb') then read() it all.
    total = {"bytes": 0}
    per_path: dict[str, int] = {}
    real_open = Path.open

    class _CountingFile:
        def __init__(self, inner, path: Path) -> None:
            self._inner = inner
            self._path = path

        def read(self, *args, **kwargs):
            data = self._inner.read(*args, **kwargs)
            size = len(data)
            total["bytes"] += size
            key = str(self._path)
            per_path[key] = per_path.get(key, 0) + size
            return data

        def __getattr__(self, name):
            return getattr(self._inner, name)

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            return self._inner.__exit__(*exc_info)

    def counting_open(self, mode="r", *args, **kwargs):
        return _CountingFile(real_open(self, mode, *args, **kwargs), self)

    monkeypatch.setattr(Path, "open", counting_open)

    issue = document_processor._parsed_document_evidence_issue(
        row=row, data_dir=data_dir
    )

    cumulative = total["bytes"]
    content_bytes = per_path.get(str(source_path), 0)
    print(
        f"N1 cumulative bytes read: {cumulative} "
        f"(content file: {content_bytes}; file size: {large_size})"
    )
    assert issue is None, "a readable content file must pass the evidence check"
    assert content_bytes > 0, "the content file must actually be opened and read"
    assert cumulative <= 8 * 1024, (
        f"read {cumulative} bytes; readability probe must stay <= 8 KiB"
    )
    assert cumulative < large_size, "must not read the whole content file"


def test_n2_missing_content_file_returns_missing_issue(tmp_path: Path) -> None:
    db_path, data_dir = _seed(tmp_path)
    doc_id = "doc_n2_missing"
    document_dir = _insert_parsed_row(db_path, data_dir, doc_id=doc_id)
    (document_dir / "source.md").unlink()

    from app.services import document_processor

    with closing(get_connection(db_path)) as conn:
        row = conn.execute(
            "SELECT id, file_path FROM documents WHERE id = ?;", (doc_id,)
        ).fetchone()

    issue = document_processor._parsed_document_evidence_issue(
        row=row, data_dir=data_dir
    )

    assert issue is not None
    assert "missing" in issue


def test_n3_oserror_on_read_returns_unreadable_issue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path, data_dir = _seed(tmp_path)
    doc_id = "doc_n3_unreadable"
    document_dir = _insert_parsed_row(db_path, data_dir, doc_id=doc_id)
    source_path = document_dir / "source.md"

    from app.services import document_processor

    with closing(get_connection(db_path)) as conn:
        row = conn.execute(
            "SELECT id, file_path FROM documents WHERE id = ?;", (doc_id,)
        ).fetchone()
    real_open = Path.open

    def failing_open(self, mode="r", *args, **kwargs):
        if self == source_path:
            raise OSError("injected content read failure")
        return real_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", failing_open)

    issue = document_processor._parsed_document_evidence_issue(
        row=row, data_dir=data_dir
    )
    assert issue is not None
    assert "unreadable" in issue
    assert "injected content read failure" in issue

    summary = _recover(db_path, data_dir)  # must not crash startup
    assert summary.failed == 0
    assert summary.advanced == 0
    assert _status(db_path, doc_id) == "parsed"
