"""W1-07 constraint tests: replay, concurrent revisions, rollback, identity.

These are *constraint* tests, not domain tests: each one pins a property that
must hold across the persistence layer and calls the real implementation
(services, migrations, files). Nothing here re-implements the logic it checks,
so a change that breaks the property fails here for the same reason it would
break the product.

The four properties (implementation plan W1-07):

1. a replay does not record the same fact twice;
2. two writers racing on one revision produce exactly one winner;
3. a failed write leaves no partial state behind;
4. a backup/restore round trip preserves old identities (documents, revisions,
   attempts, review tasks, sealed versions, notes) byte for byte.
"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from app.services import backup_service, note_service
from app.services.backup_service import create_backup, restore_backup
from app.services.note_service import NoteError
from app.storage import database
from app.storage.repositories import (
    insert_answer_attempt,
    insert_question,
    insert_review_task,
    insert_weakness_item,
)
from tests.test_goal_objective_model import db as goal_db  # noqa: F401 - fixture
from tests.test_goal_objective_model import goal, objective


def _count(db_path: Path, table: str) -> int:
    with database.get_connection(db_path) as conn:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def _dump(db_path: Path, tables: tuple[str, ...]) -> dict[str, list[tuple]]:
    with database.get_connection(db_path) as conn:
        return {
            table: [
                tuple(row)
                for row in conn.execute(f'SELECT * FROM "{table}" ORDER BY rowid')
            ]
            for table in tables
        }


# ---------------------------------------------------------------------------
# 1. A replay does not record the same fact twice
# ---------------------------------------------------------------------------


def test_replayed_note_creation_does_not_create_a_second_note(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    request = dict(
        db_path=db_path,
        title="二分查找笔记",
        body_markdown="第一次保存的正文",
        idempotency_key="create-note-1",
    )

    first = note_service.create_note(**request)
    replay = note_service.create_note(**request)

    assert replay["status"] == "already_applied"
    assert replay["note"]["id"] == first["note"]["id"]
    assert replay["note"]["revision"] == first["note"]["revision"] == 1
    assert _count(db_path, "notes") == 1
    assert _count(db_path, "note_revisions") == 1


def test_backup_replay_creates_a_new_snapshot_but_never_a_duplicate_row(
    tmp_path: Path,
) -> None:
    """Backing up twice is two snapshots; the ledger must not double-record one."""
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    database.init_database(db_path)

    first = create_backup(db_path=db_path)
    second = create_backup(db_path=db_path)

    assert first["snapshotId"] != second["snapshotId"]
    ids = [
        row[0]
        for row in database.get_connection(db_path).execute("SELECT id FROM backups")
    ]
    assert sorted(ids) == sorted([first["snapshotId"], second["snapshotId"]])
    assert len(ids) == len(set(ids))


@pytest.mark.skip(reason="0.1 B2 disables restore; retained implementation tests await explicit re-enablement")
def test_restoring_the_same_snapshot_twice_is_idempotent(tmp_path: Path) -> None:
    data_root = tmp_path / "data"
    db_path = data_root / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    snapshot = create_backup(db_path=db_path)

    first = restore_backup(snapshot["snapshotId"], confirm=True, db_path=db_path)
    second = restore_backup(snapshot["snapshotId"], confirm=True, db_path=db_path)

    assert first["documents"] == second["documents"] == 0
    assert _count(db_path, "backups") == 0, "the artifact predates its own ledger row"
    assert not [path for path in data_root.iterdir() if path.name.startswith(".restore")]


# ---------------------------------------------------------------------------
# 2. Two writers racing on one revision: exactly one winner
# ---------------------------------------------------------------------------


def test_concurrent_note_saves_have_exactly_one_winner(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    created = note_service.create_note(db_path=db_path, title="并发", body_markdown="base")
    note = created["note"]

    def attempt(index: int):
        try:
            return note_service.update_note(
                note["id"],
                expected_revision=1,
                idempotency_key=f"save-{index}",
                db_path=db_path,
                body_markdown=f"正文 {index}",
            )
        except NoteError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = [future.result() for future in [pool.submit(attempt, n) for n in range(4)]]

    winners = [result for result in results if isinstance(result, dict)]
    assert len(winners) == 1
    assert [result for result in results if result == "REVISION_CONFLICT"] != []

    stored = note_service.get_note(note["id"], db_path=db_path)
    assert stored["revision"] == 2
    assert stored["bodyMarkdown"] == winners[0]["note"]["bodyMarkdown"]
    assert _count(db_path, "note_revisions") == 2


def test_concurrent_snapshot_saves_have_exactly_one_winner(tmp_path: Path) -> None:
    from app.services import workspace_snapshot_service as snapshots

    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    saved = snapshots.save_snapshot(
        snapshots.CURRENT_WORKSPACE_ALIAS,
        expected_revision=0,
        schema_version=snapshots.SUPPORTED_SCHEMA_VERSION,
        payload={"viewStates": {}},
        db_path=db_path,
    )

    def attempt(index: int):
        try:
            return snapshots.save_snapshot(
                saved["workspaceId"],
                expected_revision=1,
                schema_version=snapshots.SUPPORTED_SCHEMA_VERSION,
                payload={"viewStates": {"pane_1": {"scroll": index}}},
                db_path=db_path,
            )
        except snapshots.WorkspaceError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = [future.result() for future in [pool.submit(attempt, n) for n in range(4)]]

    assert len([result for result in results if isinstance(result, dict)]) == 1
    assert snapshots.get_snapshot(saved["workspaceId"], db_path=db_path)["revision"] == 2


# ---------------------------------------------------------------------------
# 3. A failed write leaves no partial state
# ---------------------------------------------------------------------------


def test_a_conflicting_note_save_leaves_the_revision_trail_untouched(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    note = note_service.create_note(db_path=db_path, title="回滚", body_markdown="base")["note"]
    before = _dump(db_path, ("notes", "note_revisions"))

    with pytest.raises(NoteError) as raised:
        note_service.update_note(
            note["id"],
            expected_revision=7,
            idempotency_key="stale-save",
            db_path=db_path,
            body_markdown="不应写入",
        )

    assert raised.value.code == "REVISION_CONFLICT"
    assert _dump(db_path, ("notes", "note_revisions")) == before


def test_a_failed_backup_publishes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.storage import backup_repository

    data_root = tmp_path / "data"
    db_path = data_root / "index" / "zhifan.sqlite3"
    database.init_database(db_path)

    def _explode(*args, **kwargs):
        raise RuntimeError("injected ledger failure")

    monkeypatch.setattr(backup_repository, "insert_backup", _explode)
    with pytest.raises(RuntimeError):
        create_backup(db_path=db_path)
    monkeypatch.undo()

    assert _count(db_path, "backups") == 0
    assert list((data_root / "backups").iterdir()) == []


# ---------------------------------------------------------------------------
# 4. A round trip preserves old identities
# ---------------------------------------------------------------------------

IDENTITY_TABLES = (
    "documents",
    "learning_units",
    "questions",
    "answer_attempts",
    "weakness_items",
    "review_tasks",
    "goals",
    "goal_versions",
    "objectives",
    "objective_versions",
    "goal_objective_bindings",
    "notes",
    "note_revisions",
)


def _seed_history(db_path: Path) -> dict[str, str]:
    """A small but real chain of old facts, created through the public services."""
    objective_version = objective(db_path)
    goal_version = goal(db_path, objective_version)
    with database.get_connection(db_path) as conn:
        insert_question(
            conn,
            id="question-1",
            learning_unit_id="d1-u1",
            type="concept_recall",
            stem="什么是二分查找？",
            answer="有序区间折半",
            explanation="",
            source_refs_json="[]",
            difficulty=None,
            created_at="t",
        )
        insert_answer_attempt(
            conn,
            id="attempt-1",
            question_id="question-1",
            user_answer="从头找",
            result="wrong",
            missing_points_json="[]",
            error_reason="",
            source_refs_json="[]",
            created_at="t",
        )
        insert_weakness_item(
            conn,
            id="weakness-1",
            document_id="d1",
            learning_unit_id="d1-u1",
            question_id="question-1",
            attempt_id="attempt-1",
            concept="二分查找",
            missing_point="折半",
            error_reason="",
            source_refs_json="[]",
            review_status="pending",
            created_at="t",
            updated_at="t",
        )
        insert_review_task(
            conn,
            id="task-1",
            weakness_item_id="weakness-1",
            document_id="d1",
            learning_unit_id="d1-u1",
            question_id="question-1",
            source_attempt_id="attempt-1",
            action_type="review_learning_unit",
            status="pending",
            created_at="t",
        )
        conn.commit()
    note = note_service.create_note(db_path=db_path, title="历史笔记", body_markdown="正文")["note"]
    return {
        "objectiveVersionId": objective_version["id"],
        "goalVersionId": goal_version["id"],
        "noteId": note["id"],
    }


@pytest.mark.skip(reason="0.1 B2 disables restore; retained implementation tests await explicit re-enablement")
def test_restore_preserves_old_identities_and_sealed_versions(goal_db: Path) -> None:
    data_root = goal_db.parent.parent
    identities = _seed_history(goal_db)
    before = _dump(goal_db, IDENTITY_TABLES)

    snapshot = create_backup(db_path=goal_db)

    # Move the live installation on: new rows, new revisions, deleted note.
    with database.get_connection(goal_db) as conn:
        conn.execute(
            "INSERT INTO documents(id, title, file_name, file_path, status, created_at,"
            " updated_at, current_content_revision_id)"
            " VALUES ('d3', '后来加的', 'x.md', '/x.md', 'ready', 't', 't', 'r3')"
        )
        conn.execute(
            "INSERT INTO learning_units(id, document_id, title, content_revision_id,"
            " created_at, updated_at) VALUES ('d3-u1', 'd3', '单元', 'r3', 't', 't')"
        )
        conn.commit()
    note_service.update_note(
        identities["noteId"],
        expected_revision=1,
        idempotency_key="mutate-after-backup",
        db_path=goal_db,
        body_markdown="备份之后改的正文",
    )
    assert _dump(goal_db, IDENTITY_TABLES) != before

    restore_backup(snapshot["snapshotId"], confirm=True, db_path=goal_db)

    assert _dump(goal_db, IDENTITY_TABLES) == before
    assert _count(goal_db, "documents") == 2, "the document added later is gone"
    with database.get_connection(goal_db) as conn:
        sealed = conn.execute(
            "SELECT sealed_at FROM goal_versions WHERE id = ?",
            (identities["goalVersionId"],),
        ).fetchone()
        attempt = conn.execute(
            "SELECT user_answer, result FROM answer_attempts WHERE id = 'attempt-1'"
        ).fetchone()
    assert sealed[0] is not None, "the sealed version is still sealed"
    assert (attempt[0], attempt[1]) == ("从头找", "wrong")

    # Every restored row still has its document directory, and the row added
    # after the backup is gone together with its directory.
    with database.get_connection(goal_db) as conn:
        row_ids = {row[0] for row in conn.execute("SELECT id FROM documents")}
    for document_id in row_ids:
        assert (data_root / "documents" / document_id / "metadata.json").is_file()
    assert not (data_root / "documents" / "d3").exists()


@pytest.mark.skip(reason="0.1 B2 disables restore; retained implementation tests await explicit re-enablement")
def test_restore_keeps_the_document_directory_set_equal_to_the_rows(goal_db: Path) -> None:
    """The cross-resource invariant a backup/restore must not break."""
    _seed_history(goal_db)
    snapshot = create_backup(db_path=goal_db)
    restore_backup(snapshot["snapshotId"], confirm=True, db_path=goal_db)

    with database.get_connection(goal_db) as conn:
        row_ids = {row[0] for row in conn.execute("SELECT id FROM documents")}
    dir_ids = {
        path.name for path in (goal_db.parent.parent / "documents").iterdir() if path.is_dir()
    }
    assert row_ids == dir_ids
    manifest = json.loads(
        (Path(snapshot["artifactPath"]) / "manifest.json").read_text(encoding="utf-8")
    )
    # The invariant this test is about: rows and directories agree, which is what
    # lets a restore run at all. This fixture seeds document rows whose original
    # file was never written, so the snapshot is honestly not `consistent` as a
    # whole — that part is pinned in test_backup_service.py.
    assert manifest["consistency"]["documentRowsMatchDirs"] is True
    assert manifest["consistency"]["missingDocumentDirs"] == []
    assert manifest["consistency"]["orphanDocumentDirs"] == []
    assert manifest["consistency"]["consistent"] is False
    assert manifest["consistency"]["missingSourceFiles"] == [
        "documents/d1/notes.md",
        "documents/d2/notes.md",
    ]
    assert backup_service.FORMAT_VERSION == manifest["formatVersion"]
