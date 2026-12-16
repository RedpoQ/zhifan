"""A15: offline restore and migration verification in isolated temporary roots."""
from __future__ import annotations

import errno
import hashlib
import json
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.services import (
    backup_offline_service as offline,
    backup_service,
    document_query_service,
    fsrs_card_service,
    note_service,
)
from app.storage import backup_repository as backup_repo, database, migrations
from app.storage.repositories import (
    insert_answer_attempt,
    insert_document,
    insert_question,
    insert_review_task,
    insert_weakness_item,
)

DOCUMENT_ID = "doc-hist"
UNIT_ID = "lu-1"
CARD_ID = "card-1"


def _seed_installation(root: Path) -> dict[str, str]:
    db_path = root / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    doc_dir = root / "documents" / DOCUMENT_ID
    rev_dir = doc_dir / "revisions" / "rev-001"
    rev_dir.mkdir(parents=True)
    source_file = doc_dir / "source.md"
    source_file.write_text("# Binary Search\nMiddle element split.\n", encoding="utf-8")
    attachment = doc_dir / "attachment.bin"
    attachment.write_bytes(b"\x00\x01offline-attachment\xff")
    (doc_dir / "metadata.json").write_text(
        json.dumps({"id": DOCUMENT_ID, "revision": "rev-001"}), encoding="utf-8"
    )
    (doc_dir / "pages.jsonl").write_text(
        json.dumps({"pageNumber": 1, "text": "Middle element split."}) + "\n",
        encoding="utf-8",
    )
    (doc_dir / "chunks.jsonl").write_text(
        json.dumps({"id": "c1", "content": "Middle element split."}) + "\n",
        encoding="utf-8",
    )
    (rev_dir / "source.md").write_text("# Binary Search v1\n", encoding="utf-8")
    (rev_dir / "metadata.json").write_text(
        json.dumps({"contentRevisionId": "rev-001"}), encoding="utf-8"
    )
    (doc_dir / "ingestion.log").write_text("debug log\n", encoding="utf-8")
    (doc_dir / "secrets.json").write_text(
        '{"secret":"do-not-backup"}', encoding="utf-8"
    )
    (doc_dir / "revisions" / ".rev-pending.tmp").mkdir(parents=True)
    (doc_dir / "revisions" / ".rev-pending.tmp" / "partial.jsonl").write_text(
        "temp", encoding="utf-8"
    )
    wrong_dir = root / "wrong_questions"
    wrong_dir.mkdir(parents=True, exist_ok=True)
    (wrong_dir / "export.md").write_text("- missed invariant\n", encoding="utf-8")
    (wrong_dir / "scratch.tmp").write_text("temp scratch\n", encoding="utf-8")

    with database.connection(db_path) as conn:
        insert_document(
            conn,
            id=DOCUMENT_ID,
            title="Algorithms",
            file_name="source.md",
            file_path=str(source_file),
            page_count=1,
            status="ready",
            created_at="2026-11-01T00:00:00Z",
            updated_at="2026-11-01T00:00:00Z",
        )
        conn.execute(
            "UPDATE documents SET current_content_revision_id = 'rev-001'"
            " WHERE id = ?;",
            (DOCUMENT_ID,),
        )
        conn.execute(
            "INSERT INTO learning_units (id, document_id, title,"
            " content_revision_id, created_at, updated_at)"
            " VALUES (?, ?, 'Binary Search', 'rev-001',"
            " '2026-11-01T00:00:00Z', '2026-11-01T00:00:00Z');",
            (UNIT_ID, DOCUMENT_ID),
        )
        insert_question(
            conn,
            id="q-1",
            learning_unit_id=UNIT_ID,
            type="concept_recall",
            stem="What invariant holds?",
            answer="sorted",
            explanation="",
            source_refs_json="[]",
            difficulty=None,
            created_at="2026-11-01T00:00:00Z",
        )
        insert_answer_attempt(
            conn,
            id="att-1",
            question_id="q-1",
            user_answer="linear scan",
            result="wrong",
            missing_points_json="[]",
            error_reason="not logarithmic",
            source_refs_json="[]",
            created_at="2026-11-01T00:00:00Z",
        )
        insert_weakness_item(
            conn,
            id="wk-1",
            document_id=DOCUMENT_ID,
            learning_unit_id=UNIT_ID,
            question_id="q-1",
            attempt_id="att-1",
            concept="Binary Search",
            missing_point="sorted precondition",
            error_reason="linear scan",
            source_refs_json="[]",
            review_status="pending",
            created_at="2026-11-01T00:00:00Z",
            updated_at="2026-11-01T00:00:00Z",
        )
        insert_review_task(
            conn,
            id="rt-1",
            weakness_item_id="wk-1",
            document_id=DOCUMENT_ID,
            learning_unit_id=UNIT_ID,
            question_id="q-1",
            source_attempt_id="att-1",
            action_type="review_learning_unit",
            status="pending",
            created_at="2026-11-01T00:00:00Z",
        )
        conn.commit()

    note = note_service.create_note(
        db_path=db_path,
        title="Binary Search Note",
        body_markdown="Revision 1 body",
        idempotency_key="note-rev-1",
    )["note"]
    note_service.update_note(
        note["id"],
        expected_revision=1,
        body_markdown="Revision 2 body",
        idempotency_key="note-rev-2",
        db_path=db_path,
    )
    fsrs_card_service.create_card(
        UNIT_ID,
        db_path=db_path,
        card_id=CARD_ID,
        now=datetime(2026, 11, 1, tzinfo=UTC),
    )
    fsrs_card_service.record_rating(
        CARD_ID,
        3,
        db_path=db_path,
        now=datetime(2026, 11, 2, tzinfo=UTC),
        attempt_id="att-1",
    )
    return {
        "dbPath": str(db_path),
        "noteId": str(note["id"]),
        "attachmentRelative": f"documents/{DOCUMENT_ID}/attachment.bin",
        "sourceRelative": f"documents/{DOCUMENT_ID}/source.md",
        "revisionRelative": f"documents/{DOCUMENT_ID}/revisions/rev-001/source.md",
    }


def _db_facts(db_path: Path) -> dict[str, object] | None:
    if not db_path.is_file():
        return None
    inspected = backup_repo.inspect_sqlite_snapshot(db_path)
    with database.readonly_connection(db_path) as conn:
        counts = backup_repo.table_row_counts(conn)
        digests = backup_repo.table_row_digests(conn)
    return {
        "integrity": inspected["integrity"],
        "foreignKeyViolations": inspected["foreignKeyViolations"],
        "schemaVersions": inspected["schemaVersions"],
        "tableCounts": counts,
        "tableDigests": digests,
    }


def _state(root: Path) -> dict[str, object]:
    db_rel = backup_service.DB_RELPATH.as_posix()
    files = {}
    if root.is_dir():
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            relative = path.relative_to(root).as_posix()
            if relative == backup_service.LOCK_FILENAME:
                continue
            if relative.startswith(f"{db_rel}-"):
                continue
            if relative == db_rel:
                continue
            files[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
    return {"files": files, "database": _db_facts(root / backup_service.DB_RELPATH)}


def _manifest_hashes(artifact: Path) -> dict[str, str]:
    manifest = json.loads(
        (artifact / backup_service.MANIFEST_NAME).read_text(encoding="utf-8")
    )
    return {entry["path"]: entry["sha256"] for entry in manifest["files"]}


def test_offline_restore_into_a_fresh_machine_keeps_history_and_attachments(
    tmp_path: Path,
) -> None:
    source = tmp_path / "machine-a" / "data"
    ids = _seed_installation(source)
    backup_root = tmp_path / "machine-a" / "external-backups"
    source_db = Path(ids["dbPath"])
    source_before = _state(source)
    snapshot = offline.create_offline_backup(db_path=source_db, backup_root=backup_root)
    snapshot_id = snapshot["snapshotId"]
    artifact = Path(snapshot["artifactPath"])
    source_after_backup = _state(source)
    manifest_hashes = _manifest_hashes(artifact)

    moved_backup_root = tmp_path / "machine-b" / "backups"
    moved_backup_root.mkdir(parents=True)
    shutil.copytree(artifact, moved_backup_root / snapshot_id)
    shutil.rmtree(backup_root)
    target = tmp_path / "machine-b" / "data"

    restored = offline.restore_offline_backup(
        snapshot_id,
        confirm=True,
        data_dir=target,
        backup_root=moved_backup_root,
    )

    assert restored["verified"] is True
    assert restored["requiresMigration"] is False
    assert restored["schemaVersions"] == source_before["database"]["schemaVersions"]
    target_db = target / backup_service.DB_RELPATH
    assert _db_facts(target_db) == source_before["database"]
    assert _state(source) == source_after_backup, (
        "the source machine must stay untouched"
    )
    assert [p.name for p in target.iterdir() if p.name.startswith(".restore")] == []

    attachment_sha = hashlib.sha256(
        (target / ids["attachmentRelative"]).read_bytes()
    ).hexdigest()
    assert attachment_sha == manifest_hashes[ids["attachmentRelative"]]
    assert attachment_sha == hashlib.sha256(
        (source / ids["attachmentRelative"]).read_bytes()
    ).hexdigest()
    assert (
        hashlib.sha256((target / ids["revisionRelative"]).read_bytes()).hexdigest()
        == manifest_hashes[ids["revisionRelative"]]
    )
    assert not (target / f"documents/{DOCUMENT_ID}/secrets.json").exists()
    assert not (target / f"documents/{DOCUMENT_ID}/ingestion.log").exists()
    assert not (target / "wrong_questions" / "scratch.tmp").exists()
    assert not (artifact / f"documents/{DOCUMENT_ID}/secrets.json").exists()
    assert not (artifact / "wrong_questions" / "scratch.tmp").exists()

    documents = document_query_service.list_documents(db_path=target_db)
    assert [document["documentId"] for document in documents] == [DOCUMENT_ID]
    note = note_service.get_note(ids["noteId"], db_path=target_db)
    assert (note["title"], note["bodyMarkdown"], note["revision"]) == (
        "Binary Search Note",
        "Revision 2 body",
        2,
    )
    with database.readonly_connection(target_db) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM note_revisions WHERE note_id = ?;", (ids["noteId"],)
        ).fetchone()[0] == 2
        assert conn.execute(
            "SELECT status FROM review_tasks WHERE id = 'rt-1';"
        ).fetchone()[0] == "pending"
        assert conn.execute(
            "SELECT COUNT(*) FROM answer_attempts WHERE id = 'att-1';"
        ).fetchone()[0] == 1
    card = fsrs_card_service.get_card(CARD_ID, db_path=target_db)
    reviews = fsrs_card_service.list_reviews(CARD_ID, db_path=target_db)
    assert card is not None and card["review_count"] == 1
    assert len(reviews) == 1 and reviews[0]["rating"] == 3


def test_offline_restore_mid_swap_failure_keeps_live_database_and_attachments(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "source"
    source_ids = _seed_installation(source)
    backup_root = tmp_path / "external-backups"
    snapshot = offline.create_offline_backup(
        db_path=Path(source_ids["dbPath"]), backup_root=backup_root
    )
    snapshot_id = snapshot["snapshotId"]

    target = tmp_path / "target"
    _seed_installation(target)
    target_db = target / backup_service.DB_RELPATH
    live_attachment = target / source_ids["attachmentRelative"]
    live_attachment.write_bytes(b"live attachment written after the snapshot")
    live_note = note_service.create_note(
        db_path=target_db,
        title="Live Note",
        body_markdown="keep me on rollback",
        idempotency_key="live-note-1",
    )["note"]
    before = _state(target)

    real_copy = backup_repo.copy_database
    calls = 0

    def failing_copy(src: Path, dst: Path) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError(errno.ENOSPC, "injected swap failure")
        return real_copy(src, dst)

    monkeypatch.setattr(backup_repo, "copy_database", failing_copy)
    with pytest.raises(backup_service.BackupError) as raised:
        offline.restore_offline_backup(
            snapshot_id, confirm=True, data_dir=target, backup_root=backup_root
        )

    assert (raised.value.code, raised.value.status) == ("BACKUP_NO_SPACE", 507)
    assert raised.value.details["rolledBack"] is True
    assert _state(target) == before
    assert live_attachment.read_bytes() == (
        b"live attachment written after the snapshot"
    )
    live_note_now = note_service.get_note(live_note["id"], db_path=target_db)
    assert live_note_now["bodyMarkdown"] == "keep me on rollback"
    assert not [p for p in target.iterdir() if p.name.startswith(".restore")]

    monkeypatch.setattr(backup_repo, "copy_database", real_copy)
    restored = offline.restore_offline_backup(
        snapshot_id, confirm=True, data_dir=target, backup_root=backup_root
    )
    manifest_hashes = _manifest_hashes(Path(snapshot["artifactPath"]))
    assert restored["verified"] is True
    assert (
        hashlib.sha256(live_attachment.read_bytes()).hexdigest()
        == manifest_hashes[source_ids["attachmentRelative"]]
    )
    with database.readonly_connection(target_db) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM notes WHERE id = ?;", (live_note["id"],)
        ).fetchone()[0] == 0
    restored_note = note_service.get_note(source_ids["noteId"], db_path=target_db)
    assert restored_note["bodyMarkdown"] == "Revision 2 body"
    assert not [p for p in target.iterdir() if p.name.startswith(".restore")]


@pytest.mark.real_migrations
def test_offline_restore_upgrade_failure_and_success_on_older_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_registered = migrations.registered
    older_steps = tuple(real_registered()[:-1])
    old_root = tmp_path / "old-install"
    monkeypatch.setattr(migrations, "registered", lambda: older_steps)
    old_ids = _seed_installation(old_root)
    backup_root = tmp_path / "external-backups"
    snapshot = offline.create_offline_backup(
        db_path=Path(old_ids["dbPath"]), backup_root=backup_root
    )
    snapshot_id = snapshot["snapshotId"]
    manifest_hashes = _manifest_hashes(Path(snapshot["artifactPath"]))
    monkeypatch.setattr(migrations, "registered", real_registered)

    target = tmp_path / "target"
    _seed_installation(target)
    target_db = target / backup_service.DB_RELPATH
    live_note = note_service.create_note(
        db_path=target_db,
        title="Live Note",
        body_markdown="untouched on failed upgrade",
        idempotency_key="live-note-upgrade",
    )["note"]
    before = _state(target)

    def failing_apply(_conn) -> None:
        raise RuntimeError("injected upgrade failure")

    injected = migrations.Migration(
        version="9999_injected_upgrade_failure",
        name="injected_upgrade_failure",
        apply=failing_apply,
    )
    monkeypatch.setattr(
        migrations, "registered", lambda: (*real_registered(), injected)
    )
    with pytest.raises(backup_service.BackupError) as failed:
        offline.restore_offline_backup(
            snapshot_id, confirm=True, data_dir=target, backup_root=backup_root
        )
    assert (failed.value.code, failed.value.status) == ("BACKUP_MIGRATION_FAILED", 422)
    assert _state(target) == before
    assert not [p for p in target.iterdir() if p.name.startswith(".restore")]

    monkeypatch.setattr(migrations, "registered", real_registered)
    upgraded = offline.restore_offline_backup(
        snapshot_id, confirm=True, data_dir=target, backup_root=backup_root
    )
    assert upgraded["requiresMigration"] is True
    assert set(upgraded["schemaVersions"]) == {
        migrations.BASELINE_VERSION,
        *(m.version for m in real_registered()),
    }
    upgraded_attachment_sha = hashlib.sha256(
        (target / old_ids["attachmentRelative"]).read_bytes()
    ).hexdigest()
    assert upgraded_attachment_sha == manifest_hashes[old_ids["attachmentRelative"]]
    restored_note = note_service.get_note(old_ids["noteId"], db_path=target_db)
    assert restored_note["bodyMarkdown"] == "Revision 2 body"
    with database.readonly_connection(target_db) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM notes WHERE id = ?;", (live_note["id"],)
        ).fetchone()[0] == 0
    assert _db_facts(target_db)["integrity"] == "ok"
    assert not [p for p in target.iterdir() if p.name.startswith(".restore")]


def test_offline_restore_refuses_path_escape_identity_mismatch_and_anchor_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "source"
    ids = _seed_installation(source)
    backup_root = tmp_path / "backup-root"
    source_db = Path(ids["dbPath"])
    snapshot = offline.create_offline_backup(db_path=source_db, backup_root=backup_root)
    snapshot_id = snapshot["snapshotId"]
    artifact = Path(snapshot["artifactPath"])
    target = tmp_path / "target"
    _seed_installation(target)
    before = _state(target)

    def copy_artifact(name: str) -> Path:
        root = tmp_path / name
        root.mkdir()
        shutil.copytree(artifact, root / snapshot_id)
        return root

    db_escape_root = copy_artifact("db-escape")
    manifest_path = db_escape_root / snapshot_id / backup_service.MANIFEST_NAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["database"]["path"] = "../outside.sqlite3"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(backup_service.BackupError) as db_escape:
        offline.restore_offline_backup(
            snapshot_id, confirm=True, data_dir=target, backup_root=db_escape_root
        )
    assert db_escape.value.code == "BACKUP_INVALID"

    file_escape_root = copy_artifact("file-escape")
    manifest_path = file_escape_root / snapshot_id / backup_service.MANIFEST_NAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    outside = tmp_path / "outside.txt"
    outside.write_text("outside the artifact root\n", encoding="utf-8")
    manifest["files"].append(
        {
            "path": "../outside.txt",
            "bytes": outside.stat().st_size,
            "sha256": hashlib.sha256(outside.read_bytes()).hexdigest(),
        }
    )
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(backup_service.BackupError) as file_escape:
        offline.restore_offline_backup(
            snapshot_id, confirm=True, data_dir=target, backup_root=file_escape_root
        )
    assert file_escape.value.code == "BACKUP_INVALID"

    identity_root = copy_artifact("identity-swap")
    other_root = tmp_path / "other-install"
    other_db = other_root / "index" / "zhifan.sqlite3"
    database.init_database(other_db)
    artifact_db = identity_root / snapshot_id / backup_service.DB_RELPATH
    backup_repo.copy_database(other_db, artifact_db)
    manifest_path = identity_root / snapshot_id / backup_service.MANIFEST_NAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["database"]["sha256"] = backup_repo.file_sha256(artifact_db)
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(backup_service.BackupError) as identity:
        offline.restore_offline_backup(
            snapshot_id, confirm=True, data_dir=target, backup_root=identity_root
        )
    assert identity.value.code == "BACKUP_INVALID"
    assert _state(target) == before

    drift_root = copy_artifact("anchor-drift")
    drift_db = drift_root / snapshot_id / backup_service.DB_RELPATH
    assert drift_db.is_file()
    archived_source = drift_root / snapshot_id / ids["sourceRelative"]
    payload = b"document source swapped with hashes kept in sync\n"
    archived_source.write_bytes(payload)
    manifest_path = drift_root / snapshot_id / backup_service.MANIFEST_NAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for entry in manifest["files"]:
        if entry["path"] == ids["sourceRelative"]:
            entry["bytes"] = len(payload)
            entry["sha256"] = hashlib.sha256(payload).hexdigest()
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(backup_service.BackupError) as drift:
        offline.restore_offline_backup(
            snapshot_id, confirm=True, data_dir=target, backup_root=drift_root
        )
    assert drift.value.code == "BACKUP_INVALID"
    assert f"drifted:{ids['sourceRelative']}" in drift.value.details["mismatches"]
    assert _state(target) == before

    monkeypatch.chdir(tmp_path)
    verified = offline.verify_offline_backup(
        snapshot_id, data_dir=Path("source"), backup_root=Path("backup-root")
    )
    assert verified["verified"] is True
    restored = offline.restore_offline_backup(
        snapshot_id,
        confirm=True,
        data_dir=Path("relative-target"),
        backup_root=Path("backup-root"),
    )
    assert restored["dataRoot"] == str((tmp_path / "relative-target").resolve())
    assert (tmp_path / "relative-target" / backup_service.DB_RELPATH).is_file()


def test_offline_recovery_restores_previous_documents_and_attachments(
    tmp_path: Path,
) -> None:
    root = tmp_path / "recover-root"
    ids = _seed_installation(root)
    db_path = Path(ids["dbPath"])
    before = _state(root)

    previous = root / ".restore-previous-backup_20261201T000000_deadbeef_12345678"
    (previous / "index").mkdir(parents=True)
    backup_repo.copy_database(db_path, previous / backup_service.DB_RELPATH)
    shutil.copytree(root / "documents", previous / "documents")
    shutil.copytree(root / "wrong_questions", previous / "wrong_questions")
    (previous / backup_service.ROLLBACK_NAME).write_text(
        json.dumps(
            backup_service.build_rollback_record(
                snapshot_id="backup_20261201T000000_deadbeef",
                data_root=root,
                database_file=db_path,
            )
        ),
        encoding="utf-8",
    )
    shutil.rmtree(root / "documents")
    staging = root / ".restore-staging-backup_20261201T000000_deadbeef_12345678"
    (staging / "documents" / "new-doc").mkdir(parents=True)
    (staging / "documents" / "new-doc" / "source.md").write_text(
        "partial", encoding="utf-8"
    )

    recovered = offline.recover_interrupted_restore(data_dir=root)

    assert recovered["recovered"] is True
    assert not previous.exists() and not staging.exists()
    assert _state(root) == before
    assert (root / ids["attachmentRelative"]).read_bytes() == (
        b"\x00\x01offline-attachment\xff"
    )
    assert not (root / "documents" / "new-doc").exists()


def test_legacy_v1_offline_artifact_without_source_anchor_is_still_restorable(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source"
    ids = _seed_installation(source)
    backup_root = tmp_path / "external-backups"
    snapshot = offline.create_offline_backup(
        db_path=Path(ids["dbPath"]), backup_root=backup_root
    )
    snapshot_id = snapshot["snapshotId"]
    artifact = Path(snapshot["artifactPath"])
    manifest_path = artifact / backup_service.MANIFEST_NAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["formatVersion"] == backup_service.FORMAT_VERSION >= 2
    manifest["formatVersion"] = 1
    manifest.pop("sourceAnchor")
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    verified = offline.verify_offline_backup(
        snapshot_id, data_dir=source, backup_root=backup_root
    )
    assert verified["verified"] is True
    target = tmp_path / "target"
    restored = offline.restore_offline_backup(
        snapshot_id, confirm=True, data_dir=target, backup_root=backup_root
    )
    assert restored["verified"] is True
    assert (target / backup_service.DB_RELPATH).is_file()


def test_offline_restore_refuses_missing_or_malformed_source_anchor(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source"
    ids = _seed_installation(source)
    backup_root = tmp_path / "external-backups"
    snapshot = offline.create_offline_backup(
        db_path=Path(ids["dbPath"]), backup_root=backup_root
    )
    snapshot_id = snapshot["snapshotId"]
    artifact = Path(snapshot["artifactPath"])
    target = tmp_path / "target"
    _seed_installation(target)
    before = _state(target)

    def entry_without_sha(manifest: dict) -> None:
        manifest["sourceAnchor"][0].pop("sha256")

    def entry_with_bad_sha(manifest: dict) -> None:
        manifest["sourceAnchor"][0]["sha256"] = "not-a-sha256"

    mutations = {
        "anchor-missing": lambda m: m.pop("sourceAnchor"),
        "anchor-null": lambda m: m.__setitem__("sourceAnchor", None),
        "anchor-wrong-type": lambda m: m.__setitem__("sourceAnchor", "broken"),
        "anchor-empty-object": lambda m: m.__setitem__("sourceAnchor", {}),
        "anchor-empty-list": lambda m: m.__setitem__("sourceAnchor", []),
        "anchor-entry-missing-sha": entry_without_sha,
        "anchor-entry-bad-sha": entry_with_bad_sha,
    }
    for name, mutate in mutations.items():
        root = tmp_path / name
        root.mkdir()
        shutil.copytree(artifact, root / snapshot_id)
        manifest_path = root / snapshot_id / backup_service.MANIFEST_NAME
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        assert manifest["formatVersion"] == backup_service.FORMAT_VERSION >= 2
        mutate(manifest)
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

        with pytest.raises(backup_service.BackupError) as verify_err:
            offline.verify_offline_backup(
                snapshot_id, data_dir=target, backup_root=root
            )
        assert verify_err.value.code == "BACKUP_INVALID", name
        with pytest.raises(backup_service.BackupError) as restore_err:
            offline.restore_offline_backup(
                snapshot_id, confirm=True, data_dir=target, backup_root=root
            )
        assert restore_err.value.code == "BACKUP_INVALID", name
        assert _state(target) == before, name


def test_offline_restore_refuses_anchor_whose_archived_source_is_missing(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source"
    ids = _seed_installation(source)
    backup_root = tmp_path / "external-backups"
    snapshot = offline.create_offline_backup(
        db_path=Path(ids["dbPath"]), backup_root=backup_root
    )
    snapshot_id = snapshot["snapshotId"]
    artifact = Path(snapshot["artifactPath"])
    root = tmp_path / "missing-anchor-source"
    root.mkdir()
    shutil.copytree(artifact, root / snapshot_id)
    source_relative = ids["sourceRelative"]
    (root / snapshot_id / source_relative).unlink()
    manifest_path = root / snapshot_id / backup_service.MANIFEST_NAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"] = [
        entry for entry in manifest["files"] if entry["path"] != source_relative
    ]
    manifest["fileCount"] = len(manifest["files"])
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    target = tmp_path / "target"
    _seed_installation(target)
    before = _state(target)

    with pytest.raises(backup_service.BackupError) as verify_err:
        offline.verify_offline_backup(snapshot_id, data_dir=target, backup_root=root)
    assert verify_err.value.code == "BACKUP_INVALID"
    assert f"drifted:{source_relative}" in verify_err.value.details["mismatches"]
    with pytest.raises(backup_service.BackupError) as restore_err:
        offline.restore_offline_backup(
            snapshot_id, confirm=True, data_dir=target, backup_root=root
        )
    assert restore_err.value.code == "BACKUP_INVALID"
    assert _state(target) == before
