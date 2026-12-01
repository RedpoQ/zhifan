"""Tests for offline backup inventory, writer exclusion, pre-restore verification, and drills."""
from __future__ import annotations

import errno
import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from app import version as app_version
from app.services import backup_offline_service as offline
from app.services import backup_service, note_service
from app.storage import backup_repository as backup_repo
from app.storage import database, migrations
from app.storage.repositories import (
    insert_answer_attempt,
    insert_document,
    insert_question,
    insert_review_task,
    insert_weakness_item,
)
from scripts import verify_backup_restore as verifier


def _seed_rich_installation(root: Path) -> tuple[Path, dict[str, str]]:
    db_path = root / "index" / "zhifan.sqlite3"
    database.init_database(db_path)

    doc_dir = root / "documents" / "doc-hist"
    rev_dir = doc_dir / "revisions" / "rev-001"
    rev_dir.mkdir(parents=True)
    source_file = doc_dir / "source.md"
    source_file.write_text("# Binary Search\nMiddle element split.\n", encoding="utf-8")
    (doc_dir / "metadata.json").write_text('{"id":"doc-hist","revision":"rev-001"}', encoding="utf-8")
    (doc_dir / "pages.jsonl").write_text('{"pageNumber":1,"text":"Middle element split."}\n', encoding="utf-8")
    (doc_dir / "chunks.jsonl").write_text('{"id":"c1","content":"Middle element split."}\n', encoding="utf-8")
    (rev_dir / "source.md").write_text("# Binary Search v1\n", encoding="utf-8")
    (rev_dir / "metadata.json").write_text('{"contentRevisionId":"rev-001"}', encoding="utf-8")
    (rev_dir / "pages.jsonl").write_text('{"pageNumber":1,"text":"v1"}\n', encoding="utf-8")
    (rev_dir / "chunks.jsonl").write_text('{"id":"c1","content":"v1"}\n', encoding="utf-8")

    (doc_dir / "revisions" / ".rev-pending.tmp").mkdir(parents=True)
    (doc_dir / "revisions" / ".rev-pending.tmp" / "partial.jsonl").write_text("temp", encoding="utf-8")
    (root / "documents" / "ingestion.log").write_text("debug log line\n", encoding="utf-8")
    (root / "documents" / "secrets.json").write_text('{"secret":"do-not-backup"}\n', encoding="utf-8")

    wrong_dir = root / "wrong_questions"
    wrong_dir.mkdir(parents=True, exist_ok=True)
    (wrong_dir / "export.md").write_text("- missed invariant\n", encoding="utf-8")
    (wrong_dir / "scratch.tmp").write_text("temp scratch\n", encoding="utf-8")

    with database.get_connection(db_path) as conn:
        insert_document(
            conn,
            id="doc-hist",
            title="Algorithms",
            file_name="source.md",
            file_path=str(source_file),
            page_count=1,
            status="ready",
            created_at="2026-11-01T00:00:00Z",
            updated_at="2026-11-01T00:00:00Z",
        )
        conn.execute(
            "UPDATE documents SET current_content_revision_id = 'rev-001' WHERE id = 'doc-hist';"
        )
        conn.execute(
            "INSERT INTO learning_units (id, document_id, title, content_revision_id, created_at, updated_at)"
            " VALUES ('lu-1', 'doc-hist', 'Binary Search', 'rev-001', '2026-11-01T00:00:00Z', '2026-11-01T00:00:00Z');"
        )
        insert_question(
            conn,
            id="q-1",
            learning_unit_id="lu-1",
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
            document_id="doc-hist",
            learning_unit_id="lu-1",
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
            document_id="doc-hist",
            learning_unit_id="lu-1",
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
    return db_path, {"noteId": note["id"], "documentId": "doc-hist"}


def _seed_external_config(config_dir: Path) -> None:
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "config.json").write_text(
        json.dumps({"llm": {"provider": "openai", "api_key": "sk-plaintext-secret"}}),
        encoding="utf-8",
    )
    (config_dir / "secrets.json").write_text('{"secret":"sk-vault"}', encoding="utf-8")
    agent_secrets = config_dir / "agent-providers"
    agent_secrets.mkdir()
    (agent_secrets / "prov-1.json").write_text('{"secret":"sk-provider"}', encoding="utf-8")
    (config_dir / "zhifan-desktop.log").write_text("desktop logs\n", encoding="utf-8")


def test_inventory_and_offline_backup_exclude_secrets_logs_and_temp_files(tmp_path: Path) -> None:
    data_root = tmp_path / "sandbox-data"
    config_dir = tmp_path / "sandbox-config"
    db_path, _ids = _seed_rich_installation(data_root)
    _seed_external_config(config_dir)

    inventory = offline.inventory_data_root(data_root, config_dir=config_dir)
    assert inventory["versionIdentity"]["appVersion"] == app_version.get_version()["version"]
    assert "documents" in inventory["includedTables"]
    assert "note_revisions" in inventory["includedTables"]
    assert any("secrets.json" in item for item in inventory["excludedPaths"])
    assert any("ingestion.log" in item for item in inventory["excludedPaths"])
    assert any("scratch.tmp" in item for item in inventory["excludedPaths"])

    backup = offline.create_offline_backup(db_path=db_path)
    artifact = Path(backup["artifactPath"])
    manifest = json.loads((artifact / backup_service.MANIFEST_NAME).read_text(encoding="utf-8"))

    assert manifest["backupMode"] == "offline"
    assert manifest["versionIdentity"]["appVersion"] == app_version.get_version()["version"]
    assert set(manifest["scope"]["excludedDefaults"]) >= {
        "api_keys",
        "secrets.json",
        "agent-providers",
        "logs",
        "temp_files",
    }
    archived_paths = {entry["path"] for entry in manifest["files"]}
    assert "documents/doc-hist/source.md" in archived_paths
    assert "documents/doc-hist/revisions/rev-001/source.md" in archived_paths
    assert "wrong_questions/export.md" in archived_paths
    assert not any(
        token in path
        for path in archived_paths
        for token in (".tmp", ".log", "secrets.json", "agent-providers")
    )
    assert not (artifact / "documents" / "secrets.json").exists()
    assert not (artifact / "documents" / "ingestion.log").exists()
    assert not (artifact / "wrong_questions" / "scratch.tmp").exists()
    assert backup_service.inspect_backup(backup["snapshotId"], db_path=db_path)["verified"] is True


def test_offline_backup_and_restore_refuse_active_sqlite_writer(tmp_path: Path) -> None:
    data_root = tmp_path / "sandbox-data"
    db_path, _ids = _seed_rich_installation(data_root)
    snapshot = offline.create_offline_backup(db_path=db_path)

    with closing(sqlite3.connect(db_path, isolation_level=None)) as active_writer:
        active_writer.execute("BEGIN IMMEDIATE;")
        with pytest.raises(backup_service.BackupError) as backup_err:
            offline.create_offline_backup(db_path=db_path)
        assert backup_err.value.code == "BACKUP_WRITER_ACTIVE"

        with pytest.raises(backup_service.BackupError) as restore_err:
            offline.restore_offline_backup(
                snapshot["snapshotId"], confirm=True, db_path=db_path
            )
        assert restore_err.value.code == "BACKUP_WRITER_ACTIVE"
        active_writer.execute("ROLLBACK;")


def test_offline_backup_and_restore_discover_tables_without_fixed_business_list(tmp_path: Path) -> None:
    data_root = tmp_path / "sandbox-data"
    db_path, _ids = _seed_rich_installation(data_root)
    with database.get_connection(db_path) as conn:
        conn.execute(
            "CREATE TABLE dom_future_experiment (id TEXT PRIMARY KEY, payload TEXT NOT NULL);"
        )
        conn.execute(
            "INSERT INTO dom_future_experiment (id, payload) VALUES ('exp-1', 'preserved');"
        )
        conn.commit()

    snapshot = offline.create_offline_backup(db_path=db_path)

    with database.get_connection(db_path) as conn:
        conn.execute("DELETE FROM dom_future_experiment;")
        conn.commit()

    restored = offline.restore_offline_backup(snapshot["snapshotId"], confirm=True, db_path=db_path)
    assert restored["verified"] is True

    with database.get_connection(db_path) as conn:
        rows = conn.execute("SELECT id, payload FROM dom_future_experiment").fetchall()
    assert [tuple(row) for row in rows] == [("exp-1", "preserved")]


def test_restore_rejects_corrupt_missing_and_incompatible_backups_without_touching_target(
    tmp_path: Path,
) -> None:
    data_root = tmp_path / "sandbox-data"
    db_path, _ids = _seed_rich_installation(data_root)
    backup_root = tmp_path / "external-backups"
    snapshot = offline.create_offline_backup(db_path=db_path, backup_root=backup_root)
    artifact = Path(snapshot["artifactPath"])

    live_marker = data_root / "wrong_questions" / "live-only.md"
    live_marker.write_text("do not lose live on invalid backup\n", encoding="utf-8")

    manifest_path = artifact / backup_service.MANIFEST_NAME
    original_manifest = manifest_path.read_text(encoding="utf-8")
    bad_ver = json.loads(original_manifest)
    bad_ver["formatVersion"] = 99
    manifest_path.write_text(json.dumps(bad_ver), encoding="utf-8")
    with pytest.raises(backup_service.BackupError) as err_ver:
        offline.restore_offline_backup(
            snapshot["snapshotId"], confirm=True, db_path=db_path, backup_root=backup_root
        )
    assert err_ver.value.code == "BACKUP_UNSUPPORTED"
    assert live_marker.exists()

    no_db_path = json.loads(original_manifest)
    no_db_path["database"].pop("path")
    manifest_path.write_text(json.dumps(no_db_path), encoding="utf-8")
    with pytest.raises(backup_service.BackupError) as err_no_db_path:
        offline.restore_offline_backup(
            snapshot["snapshotId"], confirm=True, db_path=db_path, backup_root=backup_root
        )
    assert err_no_db_path.value.code == "BACKUP_INVALID"

    manifest_path.write_text(original_manifest, encoding="utf-8")
    db_copy = artifact / "index" / "zhifan.sqlite3"
    original_db_bytes = db_copy.read_bytes()
    db_copy.write_bytes(b"corrupted-sqlite-header" + original_db_bytes[23:])
    with pytest.raises(backup_service.BackupError) as err_db:
        offline.restore_offline_backup(
            snapshot["snapshotId"], confirm=True, db_path=db_path, backup_root=backup_root
        )
    assert err_db.value.code == "BACKUP_INVALID"
    assert live_marker.exists()
    db_copy.write_bytes(original_db_bytes)

    missing_file = artifact / "wrong_questions" / "export.md"
    saved_bytes = missing_file.read_bytes()
    missing_file.unlink()
    with pytest.raises(backup_service.BackupError) as err_missing:
        offline.restore_offline_backup(
            snapshot["snapshotId"], confirm=True, db_path=db_path, backup_root=backup_root
        )
    assert err_missing.value.code == "BACKUP_INVALID"
    assert live_marker.exists()
    missing_file.write_bytes(saved_bytes)

    manifest_data = json.loads(original_manifest)
    with closing(sqlite3.connect(db_copy)) as conn:
        conn.execute(
            "INSERT INTO schema_migrations (version, applied_at, checksum)"
            " VALUES ('9999_future_dom_step', '2026-12-01T00:00:00Z', 'deadbeef');"
        )
        conn.commit()
    manifest_data["database"]["sha256"] = backup_repo.file_sha256(db_copy)
    manifest_path.write_text(json.dumps(manifest_data), encoding="utf-8")
    with pytest.raises(backup_service.BackupError) as err_future:
        offline.restore_offline_backup(
            snapshot["snapshotId"], confirm=True, db_path=db_path, backup_root=backup_root
        )
    assert err_future.value.code == "BACKUP_VERSION_INCOMPATIBLE"
    assert live_marker.exists()


def test_restore_upgrades_older_compatible_backup_in_isolation_and_rolls_back_on_swap_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_root = tmp_path / "sandbox-data"
    db_path, _ids = _seed_rich_installation(data_root)
    backup_root = tmp_path / "external-backups"

    old_root = tmp_path / "old-install"
    old_db = old_root / "index" / "zhifan.sqlite3"
    real_registered = migrations.registered
    older_steps = tuple(real_registered()[:-1])
    monkeypatch.setattr(migrations, "registered", lambda: older_steps)
    database.init_database(old_db)
    snapshot = offline.create_offline_backup(db_path=old_db, backup_root=backup_root)
    monkeypatch.setattr(migrations, "registered", real_registered)

    verified = offline.verify_offline_backup(
        snapshot["snapshotId"], backup_root=backup_root
    )
    assert verified["compatible"] is True
    assert verified["requiresMigration"] is True

    live_note = note_service.create_note(
        db_path=db_path,
        title="Live Note Preserved",
        body_markdown="must survive rollback",
        idempotency_key="live-note-rollback",
    )["note"]

    real_copy = backup_repo.copy_database
    copy_calls = 0

    def fail_on_target_db_write(src, dst):
        nonlocal copy_calls
        copy_calls += 1
        if copy_calls == 2:
            raise OSError(errno.ENOSPC, "No space left on device")
        return real_copy(src, dst)

    monkeypatch.setattr(backup_repo, "copy_database", fail_on_target_db_write)
    with pytest.raises(backup_service.BackupError) as err_full:
        offline.restore_offline_backup(
            snapshot["snapshotId"], confirm=True, db_path=db_path, backup_root=backup_root
        )
    assert err_full.value.code == "BACKUP_NO_SPACE"
    assert err_full.value.details["rolledBack"] is True
    assert note_service.get_note(live_note["id"], db_path=db_path)["bodyMarkdown"] == "must survive rollback"

    monkeypatch.setattr(backup_repo, "copy_database", real_copy)
    upgraded = offline.restore_offline_backup(
        snapshot["snapshotId"], confirm=True, db_path=db_path, backup_root=backup_root
    )
    assert upgraded["requiresMigration"] is True
    assert set(upgraded["schemaVersions"]) == {
        database.migrations.BASELINE_VERSION,
        *(m.version for m in real_registered()),
    }


def test_full_backup_mutate_restore_drill_and_cli(tmp_path: Path) -> None:
    data_root = tmp_path / "sandbox-drill"
    _seed_rich_installation(data_root)
    report = verifier.verify_mutation_round_trip(data_root)
    assert report["status"] == "PASS"
    assert all(check["status"] == "PASS" for check in report["checks"])

    backend_dir = Path(__file__).resolve().parents[1]
    completed = subprocess.run(
        [sys.executable, "scripts/backup_cli.py", "inventory", "--data-dir", str(data_root)],
        cwd=backend_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    payload = json.loads(completed.stdout)
    assert payload["dataRoot"] == str(data_root.resolve())


def test_recover_interrupted_restore_restores_previous_state(tmp_path: Path) -> None:
    data_root = tmp_path / "sandbox-recover"
    db_path, ids = _seed_rich_installation(data_root)
    previous_dir = data_root / ".restore-previous-backup_20261201T000000_deadbeef_12345678"
    (previous_dir / "index").mkdir(parents=True)
    backup_repo.copy_database(db_path, previous_dir / "index" / "zhifan.sqlite3")
    (previous_dir / "documents" / "doc-hist").mkdir(parents=True)
    (previous_dir / "documents" / "doc-hist" / "source.md").write_text(
        "# Binary Search\nMiddle element split.\n", encoding="utf-8"
    )
    (previous_dir / "wrong_questions").mkdir(parents=True)
    (previous_dir / "wrong_questions" / "export.md").write_text("- missed invariant\n", encoding="utf-8")
    (previous_dir / "ROLLBACK.json").write_text(
        json.dumps(
            {
                "snapshotId": "backup_20261201T000000_deadbeef",
                "existedBefore": {"database": True, "documents": True, "wrong_questions": True},
            }
        ),
        encoding="utf-8",
    )
    (data_root / "wrong_questions" / "export.md").write_text("partial-swap", encoding="utf-8")

    snapshot = offline.create_offline_backup(db_path=db_path)
    with pytest.raises(backup_service.BackupError) as err_pending:
        offline.restore_offline_backup(snapshot["snapshotId"], confirm=True, db_path=db_path)
    assert err_pending.value.code == "BACKUP_RESTORE_PENDING"

    recovered = offline.recover_interrupted_restore(data_dir=data_root)
    assert recovered["recovered"] is True
    assert not previous_dir.exists()
    assert (data_root / "wrong_questions" / "export.md").read_text(encoding="utf-8") == "- missed invariant\n"
    assert note_service.get_note(ids["noteId"], db_path=db_path)["bodyMarkdown"] == "Revision 2 body"

    bad_prev = data_root / ".restore-previous-backup_20261201T000001_deadbeef_12345678"
    bad_prev.mkdir()
    with pytest.raises(backup_service.BackupError) as err_missing_rollback:
        offline.recover_interrupted_restore(data_dir=data_root)
    assert err_missing_rollback.value.code == "BACKUP_INVALID"
