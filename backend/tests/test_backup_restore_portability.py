"""#713: a restored data root is portable, readable and reversible.

Covers the restore contract the owner opened on 2026-12-12:

* a restore into a *different* data root rewrites ``documents.file_path`` so the
  learning unit, its attachment and the note/review schedule stay readable after
  the original data root is deleted (#837 found the old absolute path broke them);
* attachment bytes/hashes match the snapshot after the cross-root restore;
* a failed restore mid-swap rolls the live root back without residue;
* the restore refuses while a writer holds the database or another maintenance
  operation holds the data-root lock, and refuses an unknown future schema version.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
from pathlib import Path

import pytest

from app.services import (
    backup_service,
    document_reading,
    fsrs_card_service,
    note_service,
)
from app.storage import database, migrations
from app.storage.repositories import (
    insert_answer_attempt,
    insert_document,
    insert_learning_unit,
    insert_question,
    insert_review_task,
    insert_weakness_item,
)

DOCUMENT_ID = "doc-portable"
UNIT_ID = "lu-portable"
NOTE_TITLE = "Portable note"


def _seed_installation(root: Path) -> dict[str, str]:
    """A rich installation: sidecars for one PDF unit, note history, review data."""
    db_path = root / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    document_dir = root / "documents" / DOCUMENT_ID
    document_dir.mkdir(parents=True)
    source = document_dir / "handout.pdf"
    source.write_bytes(b"%PDF-1.4 portable attachment bytes")

    metadata = {
        "documentId": DOCUMENT_ID,
        "title": "Handout",
        "fileName": "handout.pdf",
        "pageCount": 1,
        "status": "ready",
        "contentRevisionId": "rev-1",
    }
    (document_dir / "metadata.json").write_text(json.dumps(metadata), encoding="utf-8")
    (document_dir / "pages.jsonl").write_text(
        json.dumps(
            {
                "id": "page-1",
                "documentId": DOCUMENT_ID,
                "pageNumber": 1,
                "text": "Middle element split invariant.",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (document_dir / "chunks.jsonl").write_text(
        json.dumps(
            {
                "id": "chunk-1",
                "documentId": DOCUMENT_ID,
                "contentRevisionId": "rev-1",
                "pageStart": 1,
                "pageEnd": 1,
                "section": "Intro",
                "content": "Middle element split invariant.",
                "tokenCount": 4,
            }
        )
        + "\n",
        encoding="utf-8",
    )

    with database.connection(db_path) as conn:
        insert_document(
            conn,
            id=DOCUMENT_ID,
            title="Handout",
            file_name="handout.pdf",
            file_path=str(source),
            page_count=1,
            status="ready",
            created_at="2026-12-01T00:00:00Z",
            updated_at="2026-12-01T00:00:00Z",
        )
        conn.execute(
            "UPDATE documents SET current_content_revision_id = 'rev-1' WHERE id = ?;",
            (DOCUMENT_ID,),
        )
        insert_learning_unit(
            conn,
            id=UNIT_ID,
            document_id=DOCUMENT_ID,
            title="Binary search invariant",
            summary=None,
            key_points_json="[]",
            difficulties_json="[]",
            source_refs_json=json.dumps([{"chunkId": "chunk-1"}]),
            content_revision_id="rev-1",
            status="active",
            created_at="2026-12-01T00:00:00Z",
            updated_at="2026-12-01T00:00:00Z",
        )
        insert_question(
            conn,
            id="q-portable",
            learning_unit_id=UNIT_ID,
            type="concept_recall",
            stem="What invariant holds?",
            answer="sorted",
            explanation="",
            source_refs_json="[]",
            difficulty=None,
            created_at="2026-12-01T00:00:00Z",
        )
        insert_answer_attempt(
            conn,
            id="att-portable",
            question_id="q-portable",
            user_answer="linear scan",
            result="wrong",
            missing_points_json="[]",
            error_reason="not logarithmic",
            source_refs_json="[]",
            created_at="2026-12-01T00:00:00Z",
        )
        insert_weakness_item(
            conn,
            id="wk-portable",
            document_id=DOCUMENT_ID,
            learning_unit_id=UNIT_ID,
            question_id="q-portable",
            attempt_id="att-portable",
            concept="Binary Search",
            missing_point="sorted precondition",
            error_reason="linear scan",
            source_refs_json="[]",
            review_status="pending",
            created_at="2026-12-01T00:00:00Z",
            updated_at="2026-12-01T00:00:00Z",
        )
        insert_review_task(
            conn,
            id="rt-portable",
            weakness_item_id="wk-portable",
            document_id=DOCUMENT_ID,
            learning_unit_id=UNIT_ID,
            question_id="q-portable",
            source_attempt_id="att-portable",
            action_type="review_learning_unit",
            status="pending",
            created_at="2026-12-01T00:00:00Z",
        )
        conn.commit()

    note = note_service.create_note(
        db_path=db_path,
        title=NOTE_TITLE,
        body_markdown="First revision body",
        idempotency_key="portable-note-1",
    )["note"]
    note_service.update_note(
        note["id"],
        expected_revision=1,
        body_markdown="Second revision body",
        idempotency_key="portable-note-2",
        db_path=db_path,
    )
    fsrs_card_service.create_card(UNIT_ID, db_path=db_path, card_id="card-portable")
    return {
        "dbPath": str(db_path),
        "documentPath": str(source),
        "noteId": note["id"],
        "cardId": "card-portable",
        "sourceSha256": hashlib.sha256(source.read_bytes()).hexdigest(),
    }


def _copy_artifact(source_backup_root: Path, target_root: Path, snapshot_id: str) -> None:
    artifact = target_root / "backups" / snapshot_id
    artifact.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source_backup_root / snapshot_id, artifact)


def _manifest_file_hash(snapshot_id: str, artifact_root: Path, relative: str) -> str:
    manifest = json.loads((artifact_root / snapshot_id / "manifest.json").read_text(encoding="utf-8"))
    entries = {entry["path"]: entry["sha256"] for entry in manifest["files"]}
    return entries[relative]


def test_cross_root_restore_is_readable_after_the_old_root_is_deleted(tmp_path: Path) -> None:
    source_root = tmp_path / "source" / "data"
    ids = _seed_installation(source_root)
    summary = backup_service.create_backup(db_path=Path(ids["dbPath"]))
    snapshot_id = summary["snapshotId"]

    target_root = tmp_path / "target" / "data"
    target_db = target_root / "index" / "zhifan.sqlite3"
    _copy_artifact(source_root / "backups", target_root, snapshot_id)
    # A live installation that the restore overwrites.
    database.init_database(target_db)
    live_note = note_service.create_note(
        db_path=target_db, title="Live only", body_markdown="must disappear"
    )["note"]
    card_before = fsrs_card_service.get_card(ids["cardId"], db_path=Path(ids["dbPath"]))
    assert card_before is not None

    restored = backup_service.restore_backup(
        snapshot_id, confirm=True, db_path=target_db
    )

    assert restored["documents"] == 1
    assert restored["rebasedDocumentPaths"] == 1
    assert restored["verified"] is True
    with sqlite3.connect(target_db) as conn:
        stored_path = conn.execute(
            "SELECT file_path FROM documents WHERE id = ?;", (DOCUMENT_ID,)
        ).fetchone()[0]
        assert Path(stored_path).resolve().is_relative_to(target_root.resolve())
        assert Path(stored_path).is_file()
        assert conn.execute(
            "SELECT COUNT(*) FROM notes WHERE id = ?;", (live_note["id"],)
        ).fetchone()[0] == 0

    # Attachment bytes and hash match the snapshot exactly.
    restored_attachment = Path(stored_path)
    assert hashlib.sha256(restored_attachment.read_bytes()).hexdigest() == ids["sourceSha256"]
    assert _manifest_file_hash(
        snapshot_id, target_root / "backups", f"documents/{DOCUMENT_ID}/handout.pdf"
    ) == ids["sourceSha256"]

    # Delete the original data root: reading must not depend on it.
    shutil.rmtree(source_root)
    assert not Path(ids["documentPath"]).exists()

    reading = document_reading.read_learning_unit(
        DOCUMENT_ID, UNIT_ID, db_path=target_db
    )
    assert reading["status"] in {"RESOLVED", "PAGE_SCOPE"}
    assert reading["blocks"], "the restored unit must keep readable content"
    assert "Middle element split" in reading["blocks"][0]["text"]

    stored_note = note_service.get_note(ids["noteId"], db_path=target_db)
    assert stored_note["bodyMarkdown"] == "Second revision body"
    assert stored_note["title"] == NOTE_TITLE
    with sqlite3.connect(target_db) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM note_revisions WHERE note_id = ?;", (ids["noteId"],)
        ).fetchone()[0] == 2
        assert conn.execute(
            "SELECT status FROM review_tasks WHERE id = 'rt-portable';"
        ).fetchone()[0] == "pending"
        assert conn.execute(
            "SELECT COUNT(*) FROM answer_attempts WHERE id = 'att-portable';"
        ).fetchone()[0] == 1
    card_after = fsrs_card_service.get_card(ids["cardId"], db_path=target_db)
    assert card_after == card_before


def test_failed_cross_root_restore_rolls_back_and_leaves_no_residue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source_root = tmp_path / "source" / "data"
    ids = _seed_installation(source_root)
    summary = backup_service.create_backup(db_path=Path(ids["dbPath"]))
    snapshot_id = summary["snapshotId"]

    target_root = tmp_path / "target" / "data"
    target_db = target_root / "index" / "zhifan.sqlite3"
    _copy_artifact(source_root / "backups", target_root, snapshot_id)
    database.init_database(target_db)
    live_note = note_service.create_note(
        db_path=target_db, title="Live only", body_markdown="keep me on rollback"
    )["note"]

    def _boom(conn):
        raise RuntimeError("injected migration failure")

    real_registered = migrations.registered
    monkeypatch.setattr(
        migrations,
        "registered",
        lambda: (
            *real_registered(),
            migrations.Migration(version="9999_injected", name="injected", apply=_boom),
        ),
    )

    with pytest.raises(backup_service.BackupError) as raised:
        backup_service.restore_backup(snapshot_id, confirm=True, db_path=target_db)

    assert raised.value.code == "BACKUP_RESTORE_FAILED"
    assert raised.value.details["rolledBack"] is True
    assert "problems" not in raised.value.details
    assert note_service.get_note(live_note["id"], db_path=target_db)["bodyMarkdown"] == (
        "keep me on rollback"
    )
    assert not (target_root / "documents" / DOCUMENT_ID).exists()
    assert [
        path.name for path in target_root.iterdir() if path.name.startswith(".restore")
    ] == []


def test_restore_refuses_an_unknown_future_schema_version(tmp_path: Path) -> None:
    source_root = tmp_path / "source" / "data"
    ids = _seed_installation(source_root)
    summary = backup_service.create_backup(db_path=Path(ids["dbPath"]))
    snapshot_id = summary["snapshotId"]

    target_root = tmp_path / "target" / "data"
    target_db = target_root / "index" / "zhifan.sqlite3"
    _copy_artifact(source_root / "backups", target_root, snapshot_id)
    database.init_database(target_db)
    live_note = note_service.create_note(
        db_path=target_db, title="Live only", body_markdown="untouched"
    )["note"]

    artifact = target_root / "backups" / snapshot_id
    artifact_db = artifact / "index" / "zhifan.sqlite3"
    artifact_conn = sqlite3.connect(artifact_db)
    try:
        artifact_conn.execute(
            "INSERT INTO schema_migrations(version, applied_at, checksum)"
            " VALUES ('9999_future', 't', 'x');"
        )
        artifact_conn.commit()
    finally:
        artifact_conn.close()
    assert not Path(f"{artifact_db}-wal").exists()
    manifest_path = artifact / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["database"]["sha256"] = hashlib.sha256(artifact_db.read_bytes()).hexdigest()
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(backup_service.BackupError) as raised:
        backup_service.restore_backup(snapshot_id, confirm=True, db_path=target_db)

    assert (raised.value.code, raised.value.status) == ("BACKUP_VERSION_INCOMPATIBLE", 422)
    assert raised.value.details["unknownVersions"] == ["9999_future"]
    assert note_service.get_note(live_note["id"], db_path=target_db)["bodyMarkdown"] == "untouched"
    assert not (target_root / "documents" / DOCUMENT_ID).exists()


def test_restore_refuses_while_another_maintenance_operation_holds_the_root(
    tmp_path: Path,
) -> None:
    source_root = tmp_path / "source" / "source"
    ids = _seed_installation(source_root)
    summary = backup_service.create_backup(db_path=Path(ids["dbPath"]))
    snapshot_id = summary["snapshotId"]
    target_root = tmp_path / "target" / "data"
    target_db = target_root / "index" / "zhifan.sqlite3"
    _copy_artifact(source_root / "backups", target_root, snapshot_id)
    database.init_database(target_db)
    live_note = note_service.create_note(
        db_path=target_db, title="Live", body_markdown="not harmed"
    )["note"]

    with backup_service.maintenance_lock(target_root, target_db):
        with pytest.raises(backup_service.BackupError) as raised:
            backup_service.restore_backup(snapshot_id, confirm=True, db_path=target_db)

    assert (raised.value.code, raised.value.status) == ("BACKUP_BUSY", 409)
    assert raised.value.details["lockPath"] == str(target_root / ".zhifan-backup.lock")
    assert note_service.get_note(live_note["id"], db_path=target_db)["bodyMarkdown"] == "not harmed"
    assert not (target_root / "documents" / DOCUMENT_ID).exists()
