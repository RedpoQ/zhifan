"""Tests for offline backup inventory, writer exclusion, pre-restore verification, and drills."""
from __future__ import annotations

import errno
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
from contextlib import closing
from pathlib import Path

import pytest

from app import version as app_version
from app.services import backup_offline_service as offline
from app.services import backup_service, note_service, os_file_lock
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

    with database.connection(db_path) as conn:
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
    with database.connection(db_path) as conn:
        conn.execute(
            "CREATE TABLE dom_future_experiment (id TEXT PRIMARY KEY, payload TEXT NOT NULL);"
        )
        conn.execute(
            "INSERT INTO dom_future_experiment (id, payload) VALUES ('exp-1', 'preserved');"
        )
        conn.commit()

    snapshot = offline.create_offline_backup(db_path=db_path)

    with database.connection(db_path) as conn:
        conn.execute("DELETE FROM dom_future_experiment;")
        conn.commit()

    restored = offline.restore_offline_backup(snapshot["snapshotId"], confirm=True, db_path=db_path)
    assert restored["verified"] is True

    with database.connection(db_path) as conn:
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


@pytest.mark.real_migrations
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


def _connection_is_closed(conn: sqlite3.Connection) -> bool:
    try:
        conn.execute("SELECT 1;")
    except sqlite3.ProgrammingError:
        return True
    return False


def test_the_drill_holds_no_open_database_handle_when_the_restore_swaps_the_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unclosed sqlite3 handle breaks the restore on Windows only.

    SQLite keeps ``-wal``/``-shm`` beside the database while a handle is open,
    and the drill's post-backup mutation step is the only writer it owns. On
    Windows the restore then cannot unlink them (WinError 32); on POSIX the
    unlink succeeds with the handle still open, so only an explicit check of
    the handles catches a regression back to a bare ``get_connection``.
    """
    data_root = tmp_path / "sandbox-drill-handles"
    _seed_rich_installation(data_root)

    created: list[sqlite3.Connection] = []
    real_get_connection = database.get_connection

    def tracking_get_connection(db_path=None, *, create=True):
        conn = real_get_connection(db_path, create=create)
        created.append(conn)
        return conn

    monkeypatch.setattr(database, "get_connection", tracking_get_connection)

    open_at_restore: list[int] = []
    real_restore = offline.restore_offline_backup

    def probing_restore(snapshot_id: str, **kwargs):
        open_at_restore.extend(
            index for index, conn in enumerate(created) if not _connection_is_closed(conn)
        )
        return real_restore(snapshot_id, **kwargs)

    monkeypatch.setattr(offline, "restore_offline_backup", probing_restore)

    report = verifier.verify_mutation_round_trip(data_root)

    assert report["status"] == "PASS"
    assert created, "the drill must still open its working copy"
    assert open_at_restore == [], "a handle was still open when the restore swapped the copy"
    assert [conn for conn in created if not _connection_is_closed(conn)] == []


def test_a_unc_checkout_keeps_the_drill_sandbox_off_the_share() -> None:
    """SQLite reads a UNC root as a URI authority, so the sandbox moves to temp."""
    share_repo = Path("//fileserver/team/zhifan-learning")

    evidence_root = verifier._evidence_root(share_repo)

    assert evidence_root == Path(tempfile.gettempdir()) / "zhifan-backup-verify"
    assert not verifier._is_unc_path(evidence_root)
    assert verifier._is_unc_path(share_repo)


def test_evidence_sandbox_stays_repository_local_off_a_share() -> None:
    repo_root = Path("/opt/checkouts/zhifan-learning")

    assert verifier._evidence_root(repo_root) == repo_root / ".logs" / "backup-verify"
    assert verifier.EVIDENCE_ROOT == verifier._evidence_root(verifier.REPO_ROOT)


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
            backup_service.build_rollback_record(
                snapshot_id="backup_20261201T000000_deadbeef",
                data_root=data_root,
                database_file=db_path,
            )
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


def test_recovery_refuses_a_rollback_record_it_cannot_check_against_the_root(
    tmp_path: Path,
) -> None:
    """A record it cannot check is refused, not interpreted into a delete.

    `existedBefore` used to be written with a `database` key by one restore path and
    with `index/zhifan.sqlite3` by the other. Reading the wrong one left every key
    missing, and a missing key read as "it did not exist" means deleting the live
    database. The shape is now shared and validated, so a foreign shape stops the
    recovery before it touches anything.
    """
    data_root = tmp_path / "sandbox-recover-shape"
    db_path, ids = _seed_rich_installation(data_root)
    previous_dir = data_root / ".restore-previous-backup_20261201T000000_deadbeef_12345678"
    (previous_dir / "index").mkdir(parents=True)
    backup_repo.copy_database(db_path, previous_dir / "index" / "zhifan.sqlite3")
    rollback_path = previous_dir / "ROLLBACK.json"

    state = backup_service.build_rollback_record(
        snapshot_id="backup_20261201T000000_deadbeef",
        data_root=data_root,
        database_file=db_path,
    )["existedBefore"]
    for broken in (
        {"snapshotId": "backup_20261201T000000_deadbeef", "existedBefore": {"database": True}},
        {
            "formatVersion": backup_service.ROLLBACK_FORMAT_VERSION,
            "dataRoot": str(data_root),
            "existedBefore": {**state, "extra": True},
        },
        {
            "formatVersion": backup_service.ROLLBACK_FORMAT_VERSION + 1,
            "dataRoot": str(data_root),
            "existedBefore": state,
        },
        {
            "formatVersion": backup_service.ROLLBACK_FORMAT_VERSION,
            "dataRoot": str(tmp_path / "some-other-root"),
            "existedBefore": state,
        },
    ):
        rollback_path.write_text(json.dumps(broken), encoding="utf-8")
        with pytest.raises(backup_service.BackupError) as refused:
            offline.recover_interrupted_restore(data_dir=data_root)
        assert refused.value.code == "BACKUP_INVALID"
        assert previous_dir.exists(), "a refused record must not be acted on"
        assert note_service.get_note(ids["noteId"], db_path=db_path)["bodyMarkdown"] == (
            "Revision 2 body"
        )


# ---------------------------------------------------------------------------
# D-27.1 — the maintenance lock is exclusive on Windows too
# ---------------------------------------------------------------------------


def test_a_second_operation_is_refused_when_the_platform_has_no_fcntl(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without ``fcntl`` the lock must still be a lock, not a skipped branch.

    ``fcntl`` does not exist on Windows, which is the platform this ships on, so
    the branch that used to be skipped is the branch that runs in production. The
    two primitives are removed here to prove the exclusion does not depend on
    either of them: the second operation has to be told ``BACKUP_BUSY`` while the
    first one holds the data root, in both directions.
    """
    monkeypatch.setattr(os_file_lock, "fcntl", None, raising=False)
    monkeypatch.setattr(os_file_lock, "msvcrt", None, raising=False)

    data_root = tmp_path / "sandbox-data"
    db_path, _ids = _seed_rich_installation(data_root)
    snapshot = offline.create_offline_backup(db_path=db_path)

    holding = threading.Event()
    release = threading.Event()
    real_walk = offline.scope_mod.walk_resources

    blocked = {"count": 0}

    def blocking_walk(*args, **kwargs):
        # Only the first caller is held: the point of the test is that the second
        # one is refused at the lock, not that it waits behind this hook.
        if blocked["count"] == 0:
            blocked["count"] += 1
            holding.set()
            assert release.wait(20), "the holder was never released"
        return real_walk(*args, **kwargs)

    monkeypatch.setattr(offline.scope_mod, "walk_resources", blocking_walk)
    results: dict[str, dict] = {}

    def hold_the_lock() -> None:
        results["backup"] = offline.create_offline_backup(db_path=db_path)

    worker = threading.Thread(target=hold_the_lock, name="backup-holder")
    worker.start()
    try:
        assert holding.wait(20), "the first operation never reached its locked section"
        for second in (
            lambda: offline.create_offline_backup(db_path=db_path),
            lambda: offline.restore_offline_backup(
                snapshot["snapshotId"], confirm=True, db_path=db_path
            ),
        ):
            with pytest.raises(backup_service.BackupError) as busy:
                second()
            assert busy.value.code == "BACKUP_BUSY"
            assert busy.value.status == 409
    finally:
        release.set()
        worker.join(30)

    assert not worker.is_alive()
    assert results["backup"]["snapshotId"]

    monkeypatch.setattr(offline.scope_mod, "walk_resources", real_walk)
    restored = offline.restore_offline_backup(
        snapshot["snapshotId"], confirm=True, db_path=db_path
    )
    assert restored["verified"] is True


def test_the_windows_lock_is_a_non_blocking_byte_range_on_the_shared_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Windows branch calls ``msvcrt.locking`` on the same lock file, one byte.

    A recorder pins only the call shape: same lock file, one byte at offset 0,
    ``LK_NBLCK`` so a second holder fails instead of waiting, ``LK_UNLCK`` on
    release, and a conflict errno turned into ``BACKUP_BUSY``. It cannot show that
    two holders really conflict — that is
    ``test_two_windows_processes_cannot_hold_the_data_root_lock`` below.
    """
    calls: list[tuple[int, int]] = []
    holder: dict[str, object] = {}

    class FakeMsvcrt:
        LK_UNLCK = 2
        LK_NBLCK = 4

        @staticmethod
        def locking(fd: int, mode: int, nbytes: int) -> None:
            calls.append((mode, nbytes))
            if mode == FakeMsvcrt.LK_NBLCK and holder.get("busy"):
                raise OSError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(os_file_lock, "fcntl", None, raising=False)
    monkeypatch.setattr(os_file_lock, "msvcrt", FakeMsvcrt, raising=False)
    data_root = tmp_path / "sandbox-windows-lock"
    data_root.mkdir()
    db_path = data_root / "index" / "zhifan.sqlite3"

    holder["busy"] = True
    with pytest.raises(backup_service.BackupError) as busy:
        with offline.offline_maintenance_lock(data_root, db_path):
            pass
    assert busy.value.code == "BACKUP_BUSY"
    assert calls == [(FakeMsvcrt.LK_NBLCK, 1)]

    calls.clear()
    holder["busy"] = False
    with offline.offline_maintenance_lock(data_root, db_path):
        pass
    assert calls == [(FakeMsvcrt.LK_NBLCK, 1), (FakeMsvcrt.LK_UNLCK, 1)]


# Run through ``python -c`` so each holder is its own OS process, which is the case
# the lock exists for: a backup in one process must exclude a restore in another.
# ``msvcrt.locking`` is a real, unmocked primitive here.
_WINDOWS_LOCK_CHILD = '''
import json
import sys
from pathlib import Path

backend_dir, data_root, mode = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
sys.path.insert(0, str(backend_dir))

from app.services import backup_offline_service as offline
from app.services.backup_service import BackupError

db_path = data_root / "index" / "zhifan.sqlite3"
try:
    with offline.offline_maintenance_lock(data_root, db_path):
        print(json.dumps({"held": True}), flush=True)
        if mode == "hold":
            # The lock is held until this process leaves the block; stdin EOF is
            # the parent's way of saying "release now".
            sys.stdin.read()
except BackupError as exc:
    print(json.dumps({"code": exc.code, "status": exc.status}), flush=True)
    raise SystemExit(0)
print(json.dumps({"released": True}), flush=True)
'''


def _run_windows_lock_child(data_root: Path, mode: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-c",
            _WINDOWS_LOCK_CHILD,
            str(Path(__file__).resolve().parent.parent),
            str(data_root),
            mode,
        ],
        capture_output=True,
        text=True,
        timeout=180,
    )


@pytest.mark.skipif(
    sys.platform != "win32", reason="msvcrt.locking exists only on Windows"
)
def test_two_windows_processes_cannot_hold_the_data_root_lock(tmp_path: Path) -> None:
    """The Windows branch really excludes a second holder, in both directions.

    The recorder test above proves which arguments are passed to ``msvcrt``; it
    cannot prove that two holders conflict, because it decides the answer itself.
    Here a second OS process runs the production lock code against the same lock
    file, with no stand-in for ``msvcrt``: while this process holds the data root
    the child is refused, and while the child holds it this process is refused.
    The refusal is ``BACKUP_BUSY`` with status 409, which the API turns into 409.

    This runs only on Windows. The development and CI environment is Linux, so it
    skips there; see ``.logs/t6/report-fix.md`` for the Windows command.
    """
    data_root = tmp_path / "sandbox-windows-processes"
    db_path = data_root / "index" / "zhifan.sqlite3"

    # Direction 1: this process holds, the child process is refused.
    with offline.offline_maintenance_lock(data_root, db_path):
        refused = _run_windows_lock_child(data_root, "try")
    assert refused.returncode == 0, refused.stderr
    assert json.loads(refused.stdout.splitlines()[-1]) == {
        "code": "BACKUP_BUSY",
        "status": 409,
    }, refused.stdout

    # Direction 2: the child process holds, this process is refused, and the lock
    # is available again once the child has really exited.
    holder = subprocess.Popen(
        [
            sys.executable,
            "-c",
            _WINDOWS_LOCK_CHILD,
            str(Path(__file__).resolve().parent.parent),
            str(data_root),
            "hold",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert json.loads(holder.stdout.readline()) == {"held": True}, "child never locked"
        with pytest.raises(backup_service.BackupError) as busy:
            with offline.offline_maintenance_lock(data_root, db_path):
                pass
        assert busy.value.code == "BACKUP_BUSY"
        assert busy.value.status == 409
    finally:
        try:
            holder.stdin.close()
        except OSError:
            pass
        holder.wait(timeout=180)
    assert holder.returncode == 0

    with offline.offline_maintenance_lock(data_root, db_path):
        pass


def test_the_posix_lock_is_a_non_blocking_flock_on_the_same_file(
    tmp_path: Path,
) -> None:
    """The POSIX branch is unchanged in intent: flock, immediate, on that file."""
    data_root = tmp_path / "sandbox-posix-lock"
    db_path = data_root / "index" / "zhifan.sqlite3"

    with offline.offline_maintenance_lock(data_root, db_path):
        with pytest.raises(backup_service.BackupError) as busy:
            with offline.offline_maintenance_lock(data_root, db_path):
                pass
        assert busy.value.code == "BACKUP_BUSY"
        assert busy.value.details["lockPath"] == str(data_root / ".zhifan-backup.lock")

    with offline.offline_maintenance_lock(data_root, db_path):
        pass


# ---------------------------------------------------------------------------
# D-27.2 — a failed swap never removes the live database
# ---------------------------------------------------------------------------


def test_an_interrupted_swap_leaves_the_live_database_complete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The live database is copied aside and swapped, never deleted first.

    The injected failure is the one that used to be fatal: the copy of the live
    database is interrupted half way. The old rollback then read that truncated
    copy back over the (already deleted) live file, so a failed restore replaced a
    working installation with a broken one. What has to hold now is that the live
    file is still a complete database holding the pre-restore rows.
    """
    data_root = tmp_path / "sandbox-interrupted-swap"
    db_path, ids = _seed_rich_installation(data_root)
    snapshot = offline.create_offline_backup(db_path=db_path)
    live_note = note_service.create_note(
        db_path=db_path,
        title="Written After The Backup",
        body_markdown="must survive a failed swap",
        idempotency_key="live-after-backup",
    )["note"]

    def interrupted_copy(src, dst):
        Path(dst).parent.mkdir(parents=True, exist_ok=True)
        Path(dst).write_bytes(b"SQLite format 3\x00" + b"\x00" * 512)
        raise OSError(errno.EIO, "injected interruption during the swap")

    monkeypatch.setattr(backup_repo, "copy_database", interrupted_copy)
    with pytest.raises(backup_service.BackupError) as failed:
        offline.restore_offline_backup(
            snapshot["snapshotId"], confirm=True, db_path=db_path
        )
    assert failed.value.code == "BACKUP_RESTORE_FAILED"
    assert failed.value.details["rolledBack"] is True

    monkeypatch.undo()
    assert backup_repo.inspect_sqlite_snapshot(db_path)["integrity"] == "ok"
    assert note_service.get_note(live_note["id"], db_path=db_path)["bodyMarkdown"] == (
        "must survive a failed swap"
    )
    assert note_service.get_note(ids["noteId"], db_path=db_path)["bodyMarkdown"] == "Revision 2 body"
    assert not [path for path in data_root.iterdir() if path.name.startswith(".restore-")]


# ---------------------------------------------------------------------------
# D-27.3 — one ROLLBACK.json shape, read across both restore implementations
# ---------------------------------------------------------------------------


def test_the_online_restore_record_is_read_by_offline_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The record one service writes is the record the other one reads.

    Both restore paths leave ``.restore-previous-*`` + ``ROLLBACK.json`` behind, so
    they have to agree on the key set and on the path base. They did not: one named
    the database by its relative path and the other called it ``database``, and a
    missing key was read as "it did not exist", which deletes a live database.
    This drives the real online restore, then recovers with the offline one.
    """
    target_root = tmp_path / "sandbox-target"
    target_db, target_ids = _seed_rich_installation(target_root)
    source_root = tmp_path / "sandbox-source"
    source_db, _source_ids = _seed_rich_installation(source_root)
    snapshot = backup_service.create_backup(db_path=source_db)
    artifact = Path(snapshot["artifactPath"])

    real_copy = backup_repo.copy_database
    calls = {"n": 0}

    def failing_copy(src, dst):
        calls["n"] += 1
        if calls["n"] >= 2:
            raise OSError(errno.EIO, "injected swap failure")
        return real_copy(src, dst)

    monkeypatch.setattr(backup_repo, "copy_database", failing_copy)
    with pytest.raises(backup_service.BackupError) as failed:
        backup_service._restore_backup_for_sandbox(
            snapshot["snapshotId"],
            confirm=True,
            db_path=target_db,
            backup_root=artifact.parent,
        )
    assert failed.value.code == "BACKUP_RESTORE_FAILED"

    previous = [
        path for path in target_root.iterdir() if path.name.startswith(".restore-previous-")
    ]
    assert len(previous) == 1, "the failed restore has to leave its record behind"
    record = json.loads((previous[0] / "ROLLBACK.json").read_text(encoding="utf-8"))
    expected = backup_service.build_rollback_record(
        snapshot_id="", data_root=target_root, database_file=target_db
    )["existedBefore"]
    assert set(record["existedBefore"]) == set(expected)
    assert offline.read_rollback_record(
        previous[0] / "ROLLBACK.json", data_root=target_root, database_file=target_db
    ) == record["existedBefore"]

    monkeypatch.setattr(backup_repo, "copy_database", real_copy)
    recovered = offline.recover_interrupted_restore(data_dir=target_root)
    assert recovered["recovered"] is True
    assert not previous[0].exists()
    assert note_service.get_note(target_ids["noteId"], db_path=target_db)["bodyMarkdown"] == (
        "Revision 2 body"
    )


# ---------------------------------------------------------------------------
# D-27.4 — an inconsistent snapshot is not published
# ---------------------------------------------------------------------------


def test_offline_backup_refuses_an_installation_whose_rows_and_directories_disagree(
    tmp_path: Path,
) -> None:
    data_root = tmp_path / "sandbox-inconsistent"
    db_path, _ids = _seed_rich_installation(data_root)
    shutil.rmtree(data_root / "documents" / "doc-hist")

    with pytest.raises(backup_service.BackupError) as raised:
        offline.create_offline_backup(db_path=db_path)

    assert raised.value.code == "BACKUP_INCONSISTENT"
    assert raised.value.details["missingDocumentDirs"] == ["doc-hist"]
    backups_root = data_root / backup_service.BACKUPS_DIRNAME
    assert not list(backups_root.glob(".staging-*")), "staging must be cleaned up"
    assert not [path for path in backups_root.iterdir() if path.is_dir()]
