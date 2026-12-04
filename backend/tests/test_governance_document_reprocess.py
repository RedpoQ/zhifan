"""Governance prep: document reprocess must not leave unreferenced sidecars.

``docs/ARCHITECTURE_CONTRACT.md`` §4.3/§6 records the debt on
``main@cb714061``: ``_prepare_revision_sidecars`` publishes
``documents/<id>/revisions/<revision>`` before ``replace_document_content``
opens ``BEGIN IMMEDIATE``. When the transaction fails — stale
``expected_revision``, a database error, a failed unit save — only SQLite rolls
back and the published candidate stays behind with no row referencing it.

Everything here drives the normal entry
(``POST /api/documents/{id}/reprocess`` → ``document_processor.reprocess_document``
→ ``replace_document_content``) against an isolated ``tmp_path`` database and
sidecar root. No product data is read or written.

RED (must fail now, must pass after the minimal fix):
``test_stale_revision_failure_leaves_no_unreferenced_candidate``,
``test_database_failure_after_candidate_publish_leaves_no_unreferenced_candidate``.

GREEN guards (must not regress): success keeps current *and* retained evidence,
a commit that applied is never compensated away, and a failed operation touches
neither another document, nor retained revisions, nor another operation's
in-flight candidate.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import document_ingestion, document_processor
from app.services.source_traceability import get_chunk_sources
from app.storage import database, readonly_connection

client = TestClient(app)

HEADING = "# 重处理一致性准备"
BODY = "重处理失败时，本次操作发布的候选修订目录必须由它自己清理；旧证据目录必须保留。"


# --- isolation -----------------------------------------------------------------


@pytest.fixture(autouse=True)
def _isolated_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data_dir = tmp_path / "data"
    db_path = data_dir / "index" / "zhifan.sqlite3"
    monkeypatch.setattr(database, "get_default_data_dir", lambda: data_dir)
    monkeypatch.setattr(database, "get_default_database_path", lambda: db_path)
    return data_dir


def _db_path() -> Path:
    return database.get_default_database_path()


def _document_dir(document_id: str) -> Path:
    return database.get_default_data_dir() / "documents" / document_id


def _read(sql: str, params: tuple[object, ...] = ()) -> list[tuple]:
    with readonly_connection(_db_path()) as connection:
        return [tuple(row) for row in connection.execute(sql, params).fetchall()]


# --- fixtures + observation ----------------------------------------------------


def _upload_markdown(file_name: str = "governance-reprocess.md", title: str = "重处理治理样本") -> str:
    body = f"{HEADING}\n\n{BODY}\n"
    response = client.post(
        "/api/documents/upload",
        files={"file": (file_name, body.encode("utf-8"), "text/markdown")},
        data={"title": title},
    )
    assert response.status_code == 200, response.text
    return str(response.json()["documentId"])


def _reprocess(document_id: str):
    return client.post(f"/api/documents/{document_id}/reprocess")


def _current_revision(document_id: str) -> str:
    rows = _read(
        "SELECT current_content_revision_id FROM documents WHERE id = ?;", (document_id,)
    )
    assert rows, f"document {document_id} is missing"
    return str(rows[0][0])


def _unit_revisions(document_id: str) -> set[str]:
    return {
        str(row[0])
        for row in _read(
            "SELECT DISTINCT content_revision_id FROM learning_units "
            "WHERE document_id = ? AND content_revision_id IS NOT NULL;",
            (document_id,),
        )
    }


def _referenced_revisions(document_id: str) -> set[str]:
    """Retention authority: the current pointer *and* retained learning_units."""
    return _unit_revisions(document_id) | {_current_revision(document_id)}


def _revision_dirs(document_dir: Path) -> set[str]:
    revisions = document_dir / "revisions"
    return (
        {path.name for path in revisions.iterdir() if path.is_dir()}
        if revisions.is_dir()
        else set()
    )


def _files(directory: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in sorted(directory.iterdir()) if p.is_file()}


def _tree(directory: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(directory)): p.read_bytes()
        for p in sorted(directory.rglob("*"))
        if p.is_file()
    }


def _assert_complete_revision(document_dir: Path, revision: str) -> None:
    directory = document_dir / "revisions" / revision
    assert directory.is_dir(), f"revision directory missing: {directory}"
    files = _files(directory)
    assert {"metadata.json", "pages.jsonl", "chunks.jsonl"} <= set(files), (
        f"revision {revision} is incomplete: {sorted(files)}"
    )
    metadata = json.loads(files["metadata.json"].decode("utf-8"))
    assert metadata["contentRevisionId"] == revision
    assert metadata["documentId"] == document_dir.name
    assert "sourceEvidenceFile" in metadata


def _assert_no_unreferenced_revision_dirs(
    document_id: str, *, baseline: set[str] | frozenset[str] = frozenset()
) -> None:
    """No directory published by *this* operation survives without a row.

    ``baseline`` is the revision set that already existed before the operation.
    Since #414 a reprocess creates no chapters, so a revision it supersedes is
    retained as evidence with nothing referencing it; keeping or collecting that
    evidence is a retention policy, not a leftover of the operation under test.
    """
    unreferenced = (
        _revision_dirs(_document_dir(document_id))
        - _referenced_revisions(document_id)
        - set(baseline)
    )
    assert unreferenced == set(), (
        "reprocess left candidate revision directories that no row references: "
        f"{sorted(unreferenced)}. The operation that published a directory must "
        "remove it when its own transaction fails, and must keep every directory "
        "still referenced by documents.current_content_revision_id or "
        "learning_units.content_revision_id."
    )


def _assert_no_staging_leftovers(document_dir: Path) -> None:
    revisions = document_dir / "revisions"
    leftovers = sorted(p.name for p in revisions.glob(".*.tmp")) if revisions.is_dir() else []
    assert leftovers == [], f"staging directories left behind: {leftovers}"


def _document_state(document_id: str) -> dict[str, object]:
    documents = _read(
        "SELECT id, title, file_name, status, page_count, current_content_revision_id "
        "FROM documents WHERE id = ?;",
        (document_id,),
    )
    units = _read(
        "SELECT id, content_revision_id FROM learning_units WHERE document_id = ? ORDER BY id;",
        (document_id,),
    )
    chunks = _read(
        "SELECT id, content FROM chunks WHERE document_id = ? ORDER BY id;", (document_id,)
    )
    return {
        "document": documents[0] if documents else None,
        "units": units,
        "chunks": chunks,
    }


# --- RED 1: stale expected revision -------------------------------------------


def test_stale_revision_failure_leaves_no_unreferenced_candidate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A real concurrent winner commits, then the loser runs with its stale
    ``expected_revision`` and is rejected by ``require_revision``.

    The winner is ordered through ``document_processor``'s own by-value reference
    (the hook runs *after* the loser captured its expected revision and before
    its ``replace_document_content`` starts), so this test does not depend on
    publication order and stays valid if the fix publishes sidecars inside the
    transaction.
    """
    document_id = _upload_markdown()
    document_dir = _document_dir(document_id)
    organized = client.post(f"/api/documents/{document_id}/generate-learning-units")
    assert organized.status_code == 200, organized.text
    units_before = _document_state(document_id)["units"]
    assert units_before, "the reader organized this material before the race"
    baseline_revisions = _revision_dirs(document_dir)
    baseline_root = _files(document_dir)
    original_replace = document_processor.replace_document_content
    winner: dict[str, str] = {}
    raced = False

    def commit_winner_before_loser(document_id_arg: str, *args: object, **kwargs: object):
        nonlocal raced
        if not raced:
            raced = True  # set before the nested call: the winner re-enters this hook
            won = document_processor.reprocess_document(
                document_id, db_path=_db_path(), data_dir=database.get_default_data_dir()
            )
            assert not won.error_message, won.error_message
            winner["revision"] = won.content_revision_id
        return original_replace(document_id_arg, *args, **kwargs)

    monkeypatch.setattr(
        document_processor, "replace_document_content", commit_winner_before_loser
    )
    response = _reprocess(document_id)

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "CONTENT_REVISION_SUPERSEDED"
    winner_revision = winner["revision"]
    assert _current_revision(document_id) == winner_revision
    _assert_complete_revision(document_dir, winner_revision)

    # The rejected operation committed nothing: every chunk row belongs to the
    # winner, and the chapters are exactly the ones the reader organized (#414: a
    # reprocess publishes none of its own).
    state = _document_state(document_id)
    assert state["units"] == units_before
    assert all(winner_revision in str(row[0]) for row in state["chunks"])
    assert _files(document_dir) == baseline_root
    _assert_no_staging_leftovers(document_dir)

    # RED on baseline: the stale candidate survives with no reference.
    _assert_no_unreferenced_revision_dirs(document_id, baseline=baseline_revisions)


# --- RED 2: database failure after the candidate is published ------------------


def test_database_failure_after_candidate_publish_leaves_no_unreferenced_candidate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failing write inside the reprocess transaction rolls SQLite back.

    The already-published candidate is this operation's own product and nothing
    references it, so it must be removed with the rollback.
    """
    document_id = _upload_markdown()
    document_dir = _document_dir(document_id)
    baseline_root = _files(document_dir)
    baseline_state = _document_state(document_id)
    assert _revision_dirs(document_dir) == set()

    def fail_inside_transaction(*args: object, **kwargs: object) -> None:
        raise sqlite3.OperationalError("database is locked (模拟重处理事务失败)")

    monkeypatch.setattr(document_ingestion, "insert_pages", fail_inside_transaction)
    response = _reprocess(document_id)

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "REPROCESS_FAILED"
    assert _document_state(document_id) == baseline_state
    assert _files(document_dir) == baseline_root
    _assert_no_staging_leftovers(document_dir)

    # RED on baseline: the rolled-back operation left its published directory.
    _assert_no_unreferenced_revision_dirs(document_id)


# --- GREEN guard: success keeps current and retained evidence ------------------


def test_successful_reprocess_retains_current_and_retained_revision_evidence() -> None:
    """After two successful reprocesses the newest revision is current and
    complete, the previous one is still referenced by retained learning_units,
    and both it and the initial flat evidence stay readable byte-for-byte."""
    document_id = _upload_markdown()
    document_dir = _document_dir(document_id)
    initial_root = _files(document_dir)
    initial_revision = _current_revision(document_id)
    organized = client.post(f"/api/documents/{document_id}/generate-learning-units")
    assert organized.status_code == 200, organized.text

    first = _reprocess(document_id)
    assert first.status_code == 200, first.text
    first_revision = str(first.json()["contentRevisionId"])
    second = _reprocess(document_id)
    assert second.status_code == 200, second.text
    second_revision = str(second.json()["contentRevisionId"])

    assert first_revision != second_revision
    assert _current_revision(document_id) == second_revision
    _assert_complete_revision(document_dir, second_revision)
    _assert_complete_revision(document_dir, first_revision)
    # #414: the chapters keep the revision they were organized on, so that revision
    # is the retained evidence the reader's chapters still read from.
    assert _unit_revisions(document_id) == {initial_revision}
    assert _files(document_dir) == initial_root

    # The retained revision a chapter still reads from is the one it was organized
    # on (#414: a reprocess publishes no chapters of its own), and its evidence still
    # resolves byte-for-byte.
    initial_chunks = [
        json.loads(line)
        for line in (document_dir / "chunks.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert initial_chunks
    sources = get_chunk_sources(
        document_id, initial_revision, str(initial_chunks[0]["id"]), db_path=_db_path()
    )
    assert sources["status"] == "RESOLVED", sources

    _assert_no_unreferenced_revision_dirs(
        document_id, baseline={initial_revision, first_revision}
    )
    _assert_no_staging_leftovers(document_dir)


# --- GREEN guard: commit applied, caller still sees a failure ------------------


class _CommitReportedAsFailed:
    """Connection proxy: the commit is applied, then reported as an error.

    Stand-in for an unknown commit outcome (error after the WAL was applied):
    the later ``rollback()`` is a no-op and the database already references the
    new revision, so compensation must not delete it.
    """

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def __getattr__(self, name: str) -> object:
        return getattr(self._connection, name)

    def commit(self) -> None:
        self._connection.commit()
        raise sqlite3.OperationalError("模拟提交结果不确定：提交已生效但调用方看到失败")


def test_commit_applied_but_reported_failed_keeps_committed_candidate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document_id = _upload_markdown()
    document_dir = _document_dir(document_id)
    baseline_root = _files(document_dir)
    original_storage_connection = document_ingestion.storage_connection

    @contextmanager
    def uncertain_commit_connection(db_path: object = None) -> Iterator[object]:
        with original_storage_connection(db_path) as connection:
            yield _CommitReportedAsFailed(connection)

    monkeypatch.setattr(
        document_ingestion, "storage_connection", uncertain_commit_connection
    )
    response = _reprocess(document_id)

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "REPROCESS_FAILED"

    committed_revision = _current_revision(document_id)
    assert committed_revision.startswith("revision_")
    _assert_complete_revision(document_dir, committed_revision)
    assert _revision_dirs(document_dir) >= {committed_revision}
    assert _files(document_dir) == baseline_root
    _assert_no_staging_leftovers(document_dir)
    _assert_no_unreferenced_revision_dirs(document_id)


# --- GREEN guards: cleanup is scoped to this operation ------------------------


def test_failed_reprocess_does_not_remove_other_documents_or_retained_revisions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first_id = _upload_markdown("first-governance.md", "治理样本 A")
    first_dir = _document_dir(first_id)
    first = _reprocess(first_id)
    assert first.status_code == 200, first.text
    first_published = str(first.json()["contentRevisionId"])
    first_root = _files(first_dir)

    second_id = _upload_markdown("second-governance.md", "治理样本 B")
    second_dir = _document_dir(second_id)
    second = _reprocess(second_id)
    assert second.status_code == 200, second.text
    second_published = str(second.json()["contentRevisionId"])
    second_tree = _tree(second_dir)
    second_state = _document_state(second_id)

    original_insert_pages = document_ingestion.insert_pages

    def fail_first_document(connection: sqlite3.Connection, rows: list) -> None:
        if rows and str(rows[0]["document_id"]) == first_id:
            raise sqlite3.OperationalError("database is locked (模拟 A 事务失败)")
        original_insert_pages(connection, rows)

    monkeypatch.setattr(document_ingestion, "insert_pages", fail_first_document)
    response = _reprocess(first_id)

    assert response.status_code == 422, response.text
    _assert_complete_revision(first_dir, first_published)
    assert _files(first_dir) == first_root
    assert _current_revision(first_id) == first_published
    assert _tree(second_dir) == second_tree
    assert _document_state(second_id) == second_state
    assert _current_revision(second_id) == second_published


def test_failed_reprocess_keeps_another_operation_in_flight_candidate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unreferenced directory is not automatically garbage.

    Another operation publishes its candidate (complete sidecars) before its own
    transaction commits. A failing operation may only delete the revision *it*
    published; sweeping "everything not currently referenced" would destroy this
    in-flight candidate.
    """
    document_id = _upload_markdown()
    document_dir = _document_dir(document_id)
    initial_revision = _current_revision(document_id)
    foreign = document_dir / "revisions" / "revision_foreign_inflight"
    foreign.mkdir(parents=True)
    (foreign / "metadata.json").write_text(
        json.dumps(
            {
                "documentId": document_id,
                "contentRevisionId": "revision_foreign_inflight",
                "status": "ready",
            }
        ),
        encoding="utf-8",
    )
    foreign_tree = _tree(foreign)

    def fail_inside_transaction(*args: object, **kwargs: object) -> None:
        raise sqlite3.OperationalError("database is locked (模拟并发事务失败)")

    monkeypatch.setattr(document_ingestion, "insert_pages", fail_inside_transaction)
    response = _reprocess(document_id)

    assert response.status_code == 422, response.text
    assert _tree(foreign) == foreign_tree
    assert _current_revision(document_id) == initial_revision


# --- GREEN guards: the failure window starts right after publication ----------


def _fail_second_ingestion_connection(
    monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    """Leave the pre-read working and break only the transaction's connection.

    ``failure`` is ``"open"`` (the publish -> connection step) or ``"begin"``
    (``BEGIN IMMEDIATE`` on that connection).
    """
    original = document_ingestion.storage_connection
    calls = {"n": 0}

    class _BeginFails:
        def __init__(self, connection: sqlite3.Connection) -> None:
            self._connection = connection

        def __getattr__(self, name: str) -> object:
            return getattr(self._connection, name)

        def execute(self, sql: str, *params: object) -> object:
            if sql.strip().upper().startswith("BEGIN"):
                raise sqlite3.OperationalError("cannot start a transaction (模拟 BEGIN 失败)")
            return self._connection.execute(sql, *params)

    @contextmanager
    def flaky_connection(db_path: object = None) -> Iterator[object]:
        calls["n"] += 1
        if calls["n"] == 1:
            with original(db_path) as connection:
                yield connection
            return
        if failure == "open":
            raise sqlite3.OperationalError("unable to open database file (模拟连接打开失败)")
        with original(db_path) as connection:
            yield _BeginFails(connection)

    monkeypatch.setattr(document_ingestion, "storage_connection", flaky_connection)


@pytest.mark.parametrize("failure", ["open", "begin"])
def test_failure_opening_the_transaction_after_publish_leaves_no_candidate(
    monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    """The connection opens (and ``BEGIN IMMEDIATE`` runs) only after the candidate
    is named; failing there must compensate exactly like a failing write."""
    document_id = _upload_markdown()
    document_dir = _document_dir(document_id)
    baseline_root = _files(document_dir)
    baseline_state = _document_state(document_id)
    assert _revision_dirs(document_dir) == set()

    _fail_second_ingestion_connection(monkeypatch, failure)
    response = _reprocess(document_id)

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "REPROCESS_FAILED"
    assert _document_state(document_id) == baseline_state
    assert _files(document_dir) == baseline_root
    _assert_no_staging_leftovers(document_dir)
    _assert_no_unreferenced_revision_dirs(document_id)
