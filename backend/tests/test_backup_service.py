"""Consistent backup and restore of SQLite plus its file resources.

Contract: `docs/ARCHITECTURE_CONTRACT.md` §6 — staging → atomic rename → commit
the database row, cleaning the published artifact on failure; restore puts the
database and the files back together or leaves the installation untouched.

These tests use the real service, the real migrations and real files: nothing is
mocked except the two failures that cannot be provoked otherwise (a ledger write
that fails, and a migration step that raises).
"""

from __future__ import annotations

import errno
import json
import os
import shutil
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from app.services import backup_service as service
from app.services.backup_service import (
    BackupError,
    create_backup,
    inspect_backup,
    list_backups,
    restore_backup,
)
from app.storage import database, migrations
from app.storage import backup_repository as backup_repo
from app.storage.repositories import insert_document


@pytest.fixture()
def install(tmp_path: Path) -> tuple[Path, Path]:
    """A minimal but real installation: database plus one document directory."""
    data_root = tmp_path / "data"
    db_path = data_root / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    _seed_document(data_root, db_path, "doc_1", payload=b"v1")
    return db_path, data_root


def _seed_document(
    data_root: Path, db_path: Path, document_id: str, *, payload: bytes = b"v1"
) -> Path:
    document_dir = data_root / "documents" / document_id
    document_dir.mkdir(parents=True, exist_ok=True)
    (document_dir / "source.pdf").write_bytes(payload)
    (document_dir / "metadata.json").write_text(
        json.dumps({"id": document_id}), encoding="utf-8"
    )
    with database.get_connection(db_path) as conn:
        insert_document(
            conn,
            id=document_id,
            title="资料",
            file_name="a.pdf",
            file_path=str(document_dir / "source.pdf"),
            page_count=1,
            status="ready",
            created_at="t",
            updated_at="t",
        )
        conn.commit()
    return document_dir


def _document_ids(db_path: Path) -> list[str]:
    with database.get_connection(db_path) as conn:
        return [row[0] for row in conn.execute("SELECT id FROM documents ORDER BY id")]


def _ledger_ids(db_path: Path) -> list[str]:
    with database.get_connection(db_path) as conn:
        return [row[0] for row in conn.execute("SELECT id FROM backups ORDER BY id")]


def _fingerprint_tree(root: Path) -> dict[str, str]:
    """Every file under ``root`` and its hash — "the data root did not change".

    SQLite's ``-shm`` file is a transient shared-memory index rewritten by any
    read connection, so it is not part of the data that must stay unchanged.
    """
    return {
        path.relative_to(root).as_posix(): service._sha256_file(path)
        for path in sorted(root.rglob("*"))
        if path.is_file() and not path.name.endswith("-shm")
    }


# ---------------------------------------------------------------------------
# Migration
# ---------------------------------------------------------------------------


def test_migration_0011_registers_and_is_repeatable(install: tuple[Path, Path]) -> None:
    db_path, _data_root = install
    versions = [
        row[0]
        for row in database.get_connection(db_path).execute(
            "SELECT version FROM schema_migrations ORDER BY version"
        )
    ]

    assert versions == list(migrations.baseline_and_steps())
    assert "0011_backups" in versions
    # 0010 belongs to W4's note links; the backup ledger follows it.
    assert versions.index("0010_note_links") < versions.index("0011_backups")
    assert "backups" in migrations.created_tables()

    database.init_database(db_path)
    database.init_database(db_path)

    assert [
        row[0]
        for row in database.get_connection(db_path).execute(
            "SELECT version FROM schema_migrations ORDER BY version"
        )
    ] == versions


# ---------------------------------------------------------------------------
# Backup
# ---------------------------------------------------------------------------


def test_backup_publishes_one_artifact_and_records_it(install: tuple[Path, Path]) -> None:
    db_path, data_root = install

    summary = create_backup(db_path=db_path)

    artifact = Path(summary["artifactPath"])
    assert artifact.parent == data_root / "backups"
    assert artifact.is_dir()
    assert (artifact / "manifest.json").is_file()
    assert (artifact / "index" / "zhifan.sqlite3").is_file()
    assert (artifact / "documents" / "doc_1" / "source.pdf").read_bytes() == b"v1"
    assert summary["consistent"] is True
    assert summary["fileCount"] == 2

    manifest = json.loads((artifact / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["formatVersion"] == service.FORMAT_VERSION
    assert manifest["snapshotId"] == summary["snapshotId"]
    assert len(manifest["database"]["sha256"]) == 64
    assert manifest["consistency"]["consistent"] is True
    assert {entry["path"] for entry in manifest["files"]} == {
        "documents/doc_1/source.pdf",
        "documents/doc_1/metadata.json",
    }

    assert _ledger_ids(db_path) == [summary["snapshotId"]]
    # No staging directory survives a successful backup.
    assert [path.name for path in (data_root / "backups").iterdir()] == [summary["snapshotId"]]


def test_backup_copies_a_consistent_database_not_a_file_copy(
    install: tuple[Path, Path],
) -> None:
    db_path, _data_root = install

    summary = create_backup(db_path=db_path)

    copied = Path(summary["artifactPath"]) / "index" / "zhifan.sqlite3"
    with sqlite3.connect(copied) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0] == len(
            migrations.baseline_and_steps()
        )


def test_backup_refuses_an_installation_whose_rows_and_directories_disagree(
    install: tuple[Path, Path],
) -> None:
    db_path, data_root = install
    shutil.rmtree(data_root / "documents" / "doc_1")

    # Publishing an artifact whose rows and directories already disagree produces a
    # snapshot that can never be restored (the restore refuses exactly this), so the
    # snapshot is refused where it is made and the staging copy is removed.
    with pytest.raises(BackupError) as raised:
        create_backup(db_path=db_path)

    assert raised.value.code == "BACKUP_INCONSISTENT"
    assert raised.value.details["missingDocumentDirs"] == ["doc_1"]
    assert _ledger_ids(db_path) == []
    assert list((data_root / "backups").iterdir()) == [], "staging must not survive"


def test_backup_removes_the_published_artifact_when_the_ledger_write_fails(
    install: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path, data_root = install

    def _explode(*args, **kwargs):
        raise RuntimeError("injected ledger failure")

    monkeypatch.setattr(backup_repo, "insert_backup", _explode)

    with pytest.raises(RuntimeError, match="injected ledger failure"):
        create_backup(db_path=db_path)

    monkeypatch.undo()
    assert _ledger_ids(db_path) == []
    assert list((data_root / "backups").iterdir()) == [], "no artifact may survive"


def test_backup_of_a_missing_database_is_refused(tmp_path: Path) -> None:
    missing = tmp_path / "data" / "index" / "zhifan.sqlite3"

    with pytest.raises(BackupError) as raised:
        create_backup(db_path=missing)

    assert raised.value.code == "SOURCE_UNAVAILABLE"
    assert not missing.exists()


def test_concurrent_backups_publish_distinct_artifacts(
    install: tuple[Path, Path],
) -> None:
    db_path, data_root = install

    with ThreadPoolExecutor(max_workers=2) as pool:
        summaries = [
            future.result()
            for future in [pool.submit(create_backup, db_path=db_path) for _ in range(2)]
        ]

    ids = {summary["snapshotId"] for summary in summaries}
    assert len(ids) == 2
    assert set(_ledger_ids(db_path)) == ids
    assert {path.name for path in (data_root / "backups").iterdir()} == ids


# ---------------------------------------------------------------------------
# Listing and inspection
# ---------------------------------------------------------------------------


def test_list_reports_ledger_and_on_disk_artifacts(install: tuple[Path, Path]) -> None:
    db_path, _data_root = install
    summary = create_backup(db_path=db_path)

    listing = list_backups(db_path=db_path)

    assert [entry["snapshotId"] for entry in listing["backups"]] == [summary["snapshotId"]]
    assert listing["backups"][0]["inLedger"] is True
    assert listing["backups"][0]["artifactPresent"] is True


def test_inspect_verifies_every_file(install: tuple[Path, Path]) -> None:
    db_path, _data_root = install
    summary = create_backup(db_path=db_path)

    inspected = inspect_backup(summary["snapshotId"], db_path=db_path)

    assert inspected["verified"] is True
    assert inspected["documents"] == 1
    assert inspected["consistent"] is True
    assert inspected["schemaVersions"] == list(migrations.baseline_and_steps())


def test_inspect_rejects_a_tampered_artifact(install: tuple[Path, Path]) -> None:
    db_path, _data_root = install
    summary = create_backup(db_path=db_path)
    artifact = Path(summary["artifactPath"])
    (artifact / "documents" / "doc_1" / "source.pdf").write_bytes(b"tampered")

    with pytest.raises(BackupError) as raised:
        inspect_backup(summary["snapshotId"], db_path=db_path)

    assert raised.value.code == "BACKUP_INVALID"
    assert raised.value.details["mismatchCount"] == 1


def test_inspect_refuses_an_artifact_whose_rows_and_files_disagree(
    install: tuple[Path, Path],
) -> None:
    db_path, data_root = install
    summary = create_backup(db_path=db_path)
    artifact = Path(summary["artifactPath"])
    # Creation now refuses to publish this shape, so the mismatch is injected into a
    # published artifact: a document row with no directory behind it.
    artifact_db = artifact / "index" / "zhifan.sqlite3"
    conn = sqlite3.connect(artifact_db)
    try:
        insert_document(
            conn,
            id="doc_2",
            title="孤儿记录",
            file_name="b.pdf",
            file_path=str(data_root / "documents" / "doc_2" / "b.pdf"),
            page_count=1,
            status="ready",
            created_at="t",
            updated_at="t",
        )
        conn.commit()
    finally:
        # A plain `with sqlite3.connect(...)` does not close the connection, and a
        # row left in a `-wal` is invisible to the immutable artifact read below.
        conn.close()
    manifest_path = artifact / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["database"]["sha256"] = backup_repo.file_sha256(artifact_db)
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(BackupError) as raised:
        inspect_backup(summary["snapshotId"], db_path=db_path)

    assert raised.value.code == "BACKUP_INCONSISTENT"
    assert raised.value.details["missingDocumentDirs"] == ["doc_2"]

    with pytest.raises(BackupError) as restore_error:
        restore_backup(summary["snapshotId"], confirm=True, db_path=db_path)
    assert restore_error.value.code == "BACKUP_INCONSISTENT"


def test_snapshot_ids_are_validated_before_touching_the_filesystem(
    install: tuple[Path, Path],
) -> None:
    db_path, _data_root = install

    for bad in ("../etc", "backup/../../x", "", "a" * 200):
        with pytest.raises(BackupError) as raised:
            inspect_backup(bad, db_path=db_path)
        assert raised.value.code == "INVALID_BACKUP_ID"


def test_unknown_snapshot_is_not_found(install: tuple[Path, Path]) -> None:
    db_path, _data_root = install

    with pytest.raises(BackupError) as raised:
        inspect_backup("backup_20260101T000000_deadbeef", db_path=db_path)

    assert raised.value.code == "BACKUP_NOT_FOUND"
    assert raised.value.status == 404


# ---------------------------------------------------------------------------
# Restore
# ---------------------------------------------------------------------------


def test_restore_puts_database_and_files_back_together(install: tuple[Path, Path]) -> None:
    db_path, data_root = install
    summary = create_backup(db_path=db_path)

    # Move the live installation forward: change a file, add a document.
    (data_root / "documents" / "doc_1" / "source.pdf").write_bytes(b"v2")
    _seed_document(data_root, db_path, "doc_2")
    assert _document_ids(db_path) == ["doc_1", "doc_2"]

    restored = restore_backup(summary["snapshotId"], confirm=True, db_path=db_path)

    assert restored["documents"] == 1
    assert _document_ids(db_path) == ["doc_1"]
    assert (data_root / "documents" / "doc_1" / "source.pdf").read_bytes() == b"v1"
    assert not (data_root / "documents" / "doc_2").exists()
    # Restore runs the startup migrations on the restored file.
    assert restored["migratedTo"] == list(migrations.baseline_and_steps())
    # No temporary directories survive.
    assert [
        path.name for path in data_root.iterdir() if path.name.startswith(".restore")
    ] == []


def test_restore_requires_an_explicit_confirmation(install: tuple[Path, Path]) -> None:
    db_path, data_root = install
    summary = create_backup(db_path=db_path)
    source = data_root / "documents" / "doc_1" / "source.pdf"
    source.write_bytes(b"live-v2")
    before = _fingerprint_tree(data_root)

    with pytest.raises(BackupError) as raised:
        restore_backup(summary["snapshotId"], db_path=db_path)

    assert (raised.value.code, raised.value.status) == ("BACKUP_CONFIRM_REQUIRED", 400)
    assert _fingerprint_tree(data_root) == before
    assert source.read_bytes() == b"live-v2"


def test_restore_refuses_while_a_previous_restore_is_unfinished(
    install: tuple[Path, Path],
) -> None:
    db_path, data_root = install
    summary = create_backup(db_path=db_path)
    leftover = data_root / ".restore-previous-20260101T000000"
    leftover.mkdir()

    with pytest.raises(BackupError) as raised:
        restore_backup(summary["snapshotId"], confirm=True, db_path=db_path)

    assert raised.value.code == "BACKUP_RESTORE_PENDING"
    assert raised.value.details["pendingDirs"] == [str(leftover)]


def test_failed_migration_rolls_the_restore_back(
    install: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path, data_root = install
    summary = create_backup(db_path=db_path)

    # Move forward, then make the restored database impossible to migrate.
    (data_root / "documents" / "doc_1" / "source.pdf").write_bytes(b"v2")
    _seed_document(data_root, db_path, "doc_2")
    before_documents = _document_ids(db_path)
    before_bytes = (data_root / "documents" / "doc_1" / "source.pdf").read_bytes()

    def _boom(conn):
        conn.execute("CREATE TABLE should_not_survive (id TEXT)")
        raise RuntimeError("injected migration failure")

    injected = migrations.Migration(version="0011_injected", name="injected", apply=_boom)
    real_registered = migrations.registered
    monkeypatch.setattr(migrations, "registered", lambda: (*real_registered(), injected))

    with pytest.raises(BackupError) as raised:
        restore_backup(summary["snapshotId"], confirm=True, db_path=db_path)

    assert raised.value.code == "BACKUP_RESTORE_FAILED"
    assert "problems" not in raised.value.details, "the rollback itself must succeed"

    assert _document_ids(db_path) == before_documents
    assert (data_root / "documents" / "doc_1" / "source.pdf").read_bytes() == before_bytes
    assert (data_root / "documents" / "doc_2").is_dir()
    tables = {
        row[0]
        for row in database.get_connection(db_path).execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    assert "should_not_survive" not in tables
    assert [
        path.name for path in data_root.iterdir() if path.name.startswith(".restore")
    ] == []


def test_restore_can_be_retried_after_a_failed_attempt(
    install: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path, data_root = install
    summary = create_backup(db_path=db_path)
    (data_root / "documents" / "doc_1" / "source.pdf").write_bytes(b"v2")

    def _boom(conn):
        raise RuntimeError("injected migration failure")

    injected = migrations.Migration(version="0011_injected", name="injected", apply=_boom)
    real_registered = migrations.registered
    monkeypatch.setattr(migrations, "registered", lambda: (*real_registered(), injected))
    with pytest.raises(BackupError):
        restore_backup(summary["snapshotId"], confirm=True, db_path=db_path)
    monkeypatch.undo()

    restored = restore_backup(summary["snapshotId"], confirm=True, db_path=db_path)

    assert restored["documents"] == 1
    assert (data_root / "documents" / "doc_1" / "source.pdf").read_bytes() == b"v1"


# ---------------------------------------------------------------------------
# Read paths
# ---------------------------------------------------------------------------


def test_read_paths_do_not_write_the_database(install: tuple[Path, Path]) -> None:
    db_path, _data_root = install
    summary = create_backup(db_path=db_path)
    before = db_path.read_bytes()

    list_backups(db_path=db_path)
    inspect_backup(summary["snapshotId"], db_path=db_path)

    assert db_path.read_bytes() == before


def test_read_paths_never_create_a_missing_database(tmp_path: Path) -> None:
    missing = tmp_path / "data" / "index" / "zhifan.sqlite3"

    listing = list_backups(db_path=missing)

    # No ledger to read is reported, not invented.
    assert listing["databasePresent"] is False
    assert listing["backups"] == []
    assert not missing.exists()


def test_artifacts_survive_a_restore_in_the_listing(install: tuple[Path, Path]) -> None:
    """The restored database predates its own ledger row, so the list reads disk too."""
    db_path, data_root = install
    summary = create_backup(db_path=db_path)
    restore_backup(summary["snapshotId"], confirm=True, db_path=db_path)

    listing = list_backups(db_path=db_path)

    assert _ledger_ids(db_path) == []
    entries = {entry["snapshotId"]: entry for entry in listing["backups"]}
    assert entries[summary["snapshotId"]]["inLedger"] is False
    assert entries[summary["snapshotId"]]["artifactPresent"] is True
    # And the artifact is still restorable by id, ledger row or not.
    assert restore_backup(summary["snapshotId"], confirm=True, db_path=db_path)["documents"] == 1


def test_restore_works_on_a_fresh_install(tmp_path: Path) -> None:
    """A user copying a backup onto a new machine has no database yet."""
    data_root = tmp_path / "data"
    db_path = data_root / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    _seed_document(data_root, db_path, "doc_1", payload=b"portable")
    summary = create_backup(db_path=db_path)

    # Simulate the new machine: the data root has only the artifact.
    shutil.rmtree(data_root / "documents")
    db_path.unlink()

    restored = restore_backup(summary["snapshotId"], confirm=True, db_path=db_path)

    assert restored["documents"] == 1
    assert _document_ids(db_path) == ["doc_1"]
    assert (data_root / "documents" / "doc_1" / "source.pdf").read_bytes() == b"portable"


def test_an_installation_stamped_at_0009_gains_note_links_then_the_backup_ledger(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Renumbering consequence: a version number is never reused, and a missing
    higher step is applied later, in version order, on the next start."""
    db_path = tmp_path / "data" / "index" / "zhifan.sqlite3"
    real_registered = migrations.registered
    through_0009 = tuple(
        migration for migration in real_registered()
        if migration.version <= "0009_review_feedback"
    )
    monkeypatch.setattr(migrations, "registered", lambda: through_0009)
    database.init_database(db_path)

    def _ledger() -> list[str]:
        with database.get_connection(db_path) as conn:
            return [
                row[0]
                for row in conn.execute("SELECT version FROM schema_migrations ORDER BY version")
            ]

    def _tables() -> set[str]:
        with database.get_connection(db_path) as conn:
            return {
                row[0]
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
            }

    assert _ledger()[-1] == "0009_review_feedback"
    assert "backups" not in _tables() and "note_links" not in _tables()

    # The next start sees the full registry: 0010 and 0011 are both pending.
    monkeypatch.setattr(migrations, "registered", real_registered)
    database.init_database(db_path)

    assert _ledger() == list(migrations.baseline_and_steps())
    assert {"note_links", "backups"} <= _tables()
    with database.get_connection(db_path) as conn:
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []

    # And the backup service works on that upgraded installation.
    summary = create_backup(db_path=db_path)
    assert summary["snapshotId"].startswith("backup_")


# ---------------------------------------------------------------------------
# P1 — restore puts back every file-resource directory, not just documents/
# ---------------------------------------------------------------------------


def _seed_legacy_export(data_root: Path, payload: bytes = b"q1") -> Path:
    legacy = data_root / "wrong_questions" / "export.json"
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_bytes(payload)
    return legacy


def test_restore_puts_wrong_questions_back_into_a_new_root(tmp_path: Path) -> None:
    """Byte-for-byte: a backup that holds wrong_questions/ must restore it too.

    The old behaviour copied the directory into the artifact and then ignored it
    on restore, so a restored installation was the snapshot for the database and
    documents/ but whatever happened to be live for wrong_questions/.
    """
    source_root = tmp_path / "source" / "data"
    source_db = source_root / "index" / "zhifan.sqlite3"
    database.init_database(source_db)
    _seed_document(source_root, source_db, "doc_1", payload=b"v1")
    legacy = _seed_legacy_export(source_root, b'{"exported": "at backup time"}')
    expected = legacy.read_bytes()
    summary = create_backup(db_path=source_db)

    # A different installation: no database, no documents/, no wrong_questions/.
    target_root = tmp_path / "target" / "data"
    artifacts = target_root / "backups"
    artifacts.mkdir(parents=True)
    (target_root / "index").mkdir(parents=True)
    shutil.copytree(Path(summary["artifactPath"]), artifacts / summary["snapshotId"])
    target_db = target_root / "index" / "zhifan.sqlite3"

    restored = restore_backup(summary["snapshotId"], confirm=True, db_path=target_db)

    assert restored["documents"] == 1
    restored_export = target_root / "wrong_questions" / "export.json"
    assert restored_export.is_file(), "the backup contains it, so the restore must publish it"
    assert restored_export.read_bytes() == expected
    assert (target_root / "documents" / "doc_1" / "source.pdf").read_bytes() == b"v1"


def test_restore_replaces_wrong_questions_instead_of_leaving_the_live_one(
    install: tuple[Path, Path],
) -> None:
    db_path, data_root = install
    _seed_legacy_export(data_root, b"at-backup")
    summary = create_backup(db_path=db_path)

    _seed_legacy_export(data_root, b"after-backup")
    restore_backup(summary["snapshotId"], confirm=True, db_path=db_path)

    assert (data_root / "wrong_questions" / "export.json").read_bytes() == b"at-backup"


def test_failed_restore_rolls_back_every_file_resource_directory(
    install: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path, data_root = install
    legacy = _seed_legacy_export(data_root, b"before")
    summary = create_backup(db_path=db_path)
    legacy.write_bytes(b"after")

    def _boom(conn):
        raise RuntimeError("injected migration failure")

    injected = migrations.Migration(version="0011_injected", name="injected", apply=_boom)
    real_registered = migrations.registered
    monkeypatch.setattr(migrations, "registered", lambda: (*real_registered(), injected))

    with pytest.raises(BackupError) as raised:
        restore_backup(summary["snapshotId"], confirm=True, db_path=db_path)

    assert raised.value.code == "BACKUP_RESTORE_FAILED"
    assert legacy.read_bytes() == b"after", "the pre-restore export must come back"
    assert not [path for path in data_root.iterdir() if path.name.startswith(".restore")]


# ---------------------------------------------------------------------------
# P3 — verified/consistent must not paper over a gap
# ---------------------------------------------------------------------------


def test_a_missing_source_file_is_not_reported_as_verified(
    install: tuple[Path, Path],
) -> None:
    db_path, data_root = install
    (data_root / "documents" / "doc_1" / "source.pdf").unlink()

    summary = create_backup(db_path=db_path)

    assert summary["consistent"] is False
    assert summary["missingSourceFiles"] == ["documents/doc_1/source.pdf"]
    assert {"code": "BACKUP_MISSING_SOURCE", "path": "documents/doc_1/source.pdf"} in (
        summary["problems"]
    )
    inspected = inspect_backup(summary["snapshotId"], db_path=db_path)
    assert inspected["verified"] is False
    assert inspected["consistent"] is False
    assert {"code": "BACKUP_MISSING_SOURCE", "path": "documents/doc_1/source.pdf"} in (
        inspected["problems"]
    )

    before = _fingerprint_tree(data_root)
    with pytest.raises(BackupError) as raised:
        restore_backup(summary["snapshotId"], confirm=True, db_path=db_path)
    assert (raised.value.code, raised.value.status) == ("BACKUP_UNVERIFIED", 422)
    assert {"code": "BACKUP_MISSING_SOURCE", "path": "documents/doc_1/source.pdf"} in (
        raised.value.details["problems"]
    )
    assert _fingerprint_tree(data_root) == before
    assert _document_ids(db_path) == ["doc_1"]


def test_foreign_key_violations_are_not_reported_as_verified(
    install: tuple[Path, Path],
) -> None:
    db_path, _data_root = install
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "INSERT INTO pages(id, document_id, page_number, text, created_at)"
            " VALUES ('orphan-page', 'missing-doc', 1, 'text', 't')"
        )
        conn.commit()

    summary = create_backup(db_path=db_path)
    manifest = json.loads(
        (Path(summary["artifactPath"]) / "manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["database"]["foreignKeyViolations"] == 1
    assert {"code": "BACKUP_FOREIGN_KEYS", "violations": 1} in summary["problems"]

    inspected = inspect_backup(summary["snapshotId"], db_path=db_path)
    assert inspected["verified"] is False
    assert any(problem["code"] == "BACKUP_FOREIGN_KEYS" for problem in inspected["problems"])


def test_a_snapshot_taken_while_a_source_file_changes_is_refused(
    install: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The database is copied first and the files second; a change in between is
    a snapshot of two different moments, and publishing it silently is the bug."""
    db_path, data_root = install
    source = data_root / "documents" / "doc_1" / "source.pdf"
    real_copy = backup_repo.copy_database

    def copy_then_change(source_db, target_db):
        real_copy(source_db, target_db)
        if Path(source_db) == db_path:
            source.write_bytes(b"v2-while-copying")

    monkeypatch.setattr(backup_repo, "copy_database", copy_then_change)

    with pytest.raises(BackupError) as raised:
        create_backup(db_path=db_path)

    assert raised.value.code == "BACKUP_DRIFT"
    assert raised.value.status == 409
    assert raised.value.details["changedFiles"] == ["documents/doc_1/source.pdf"]
    assert list((data_root / "backups").iterdir()) == [], "nothing may be published"


def test_an_artifact_whose_database_and_files_disagree_is_not_verified(
    install: tuple[Path, Path],
) -> None:
    """A torn artifact that still passes its own hash checks must not be verified.

    The manifest lists every file's sha256, so a later hand-edit that keeps the
    hashes in sync is invisible to that check. The `sourceAnchor` recorded before
    the database snapshot is what catches it.
    """
    db_path, data_root = install
    summary = create_backup(db_path=db_path)
    artifact = Path(summary["artifactPath"])
    manifest_path = artifact / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    target = "documents/doc_1/source.pdf"
    payload = b"a-different-moment"
    (artifact / target).write_bytes(payload)
    for entry in manifest["files"]:
        if entry["path"] == target:
            entry["bytes"] = len(payload)
            entry["sha256"] = service._sha256_bytes(payload)
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    inspected = inspect_backup(summary["snapshotId"], db_path=db_path)

    assert inspected["verified"] is False
    assert {"code": "BACKUP_DRIFT", "path": target} in inspected["problems"]

    before = _fingerprint_tree(data_root)
    with pytest.raises(BackupError) as raised:
        restore_backup(summary["snapshotId"], confirm=True, db_path=db_path)
    assert (raised.value.code, raised.value.status) == ("BACKUP_UNVERIFIED", 422)
    assert {"code": "BACKUP_DRIFT", "path": target} in raised.value.details["problems"]
    assert _fingerprint_tree(data_root) == before


def test_a_legacy_v1_artifact_without_source_anchor_is_still_verified(
    install: tuple[Path, Path],
) -> None:
    db_path, data_root = install
    summary = create_backup(db_path=db_path)
    manifest_path = Path(summary["artifactPath"]) / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["formatVersion"] == service.FORMAT_VERSION >= 2
    manifest["formatVersion"] = 1
    manifest.pop("sourceAnchor")
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    inspected = inspect_backup(summary["snapshotId"], db_path=db_path)

    assert inspected["verified"] is True
    assert inspected["problems"] == []
    restored = restore_backup(summary["snapshotId"], confirm=True, db_path=db_path)
    assert restored["documents"] == 1
    assert _document_ids(db_path) == ["doc_1"]


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(lambda m: m.pop("sourceAnchor"), id="missing"),
        pytest.param(lambda m: m.__setitem__("sourceAnchor", None), id="null"),
        pytest.param(lambda m: m.__setitem__("sourceAnchor", "broken"), id="wrong-type"),
        pytest.param(lambda m: m.__setitem__("sourceAnchor", {}), id="empty-object"),
        pytest.param(lambda m: m.__setitem__("sourceAnchor", []), id="empty-list"),
        pytest.param(
            lambda m: m.__setitem__(
                "sourceAnchor", {"documents/doc_1/source.pdf": "not-a-sha256"}
            ),
            id="bad-digest",
        ),
        pytest.param(
            lambda m: m.__setitem__(
                "sourceAnchor", [{"path": "documents/doc_1/source.pdf"}]
            ),
            id="entry-missing-sha256",
        ),
    ],
)
def test_a_new_artifact_with_an_invalid_source_anchor_is_not_verified(
    install: tuple[Path, Path], mutate,
) -> None:
    db_path, data_root = install
    summary = create_backup(db_path=db_path)
    manifest_path = Path(summary["artifactPath"]) / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["formatVersion"] == service.FORMAT_VERSION >= 2
    mutate(manifest)
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    inspected = inspect_backup(summary["snapshotId"], db_path=db_path)

    assert inspected["verified"] is False
    assert inspected["problems"]
    before = _fingerprint_tree(data_root)
    with pytest.raises(BackupError) as raised:
        restore_backup(summary["snapshotId"], confirm=True, db_path=db_path)
    assert (raised.value.code, raised.value.status) == ("BACKUP_UNVERIFIED", 422)
    assert _fingerprint_tree(data_root) == before


def test_an_anchor_claiming_a_missing_archived_source_is_not_verified(
    install: tuple[Path, Path],
) -> None:
    db_path, data_root = install
    summary = create_backup(db_path=db_path)
    artifact = Path(summary["artifactPath"])
    target = "documents/doc_1/source.pdf"
    (artifact / target).unlink()
    manifest_path = artifact / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"] = [e for e in manifest["files"] if e["path"] != target]
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    inspected = inspect_backup(summary["snapshotId"], db_path=db_path)

    assert inspected["verified"] is False
    assert {"code": "BACKUP_DRIFT", "path": target} in inspected["problems"]
    before = _fingerprint_tree(data_root)
    with pytest.raises(BackupError) as raised:
        restore_backup(summary["snapshotId"], confirm=True, db_path=db_path)
    assert (raised.value.code, raised.value.status) == ("BACKUP_UNVERIFIED", 422)
    assert {"code": "BACKUP_DRIFT", "path": target} in raised.value.details["problems"]
    assert _fingerprint_tree(data_root) == before


def test_an_artifact_without_a_recorded_data_root_is_not_verified(
    install: tuple[Path, Path],
) -> None:
    """Without `dataRoot` the rows' absolute paths cannot be checked at all."""
    db_path, data_root = install
    summary = create_backup(db_path=db_path)
    manifest_path = Path(summary["artifactPath"]) / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest.pop("dataRoot")
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    inspected = inspect_backup(summary["snapshotId"], db_path=db_path)

    assert inspected["verified"] is False
    assert {"code": "BACKUP_UNKNOWN_DATA_ROOT"} in inspected["problems"]

    before = _fingerprint_tree(data_root)
    with pytest.raises(BackupError) as raised:
        restore_backup(summary["snapshotId"], confirm=True, db_path=db_path)
    assert (raised.value.code, raised.value.status) == ("BACKUP_UNVERIFIED", 422)
    assert {"code": "BACKUP_UNKNOWN_DATA_ROOT"} in raised.value.details["problems"]
    assert _fingerprint_tree(data_root) == before


def test_a_snapshot_with_foreign_key_violations_is_refused_and_changes_nothing(
    install: tuple[Path, Path],
) -> None:
    """A database with FK violations is refused and leaves the live data alone."""
    db_path, data_root = install
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "INSERT INTO pages(id, document_id, page_number, text, created_at)"
            " VALUES ('orphan-page', 'missing-doc', 1, 'text', 't')"
        )
        conn.commit()
    (data_root / "documents" / "doc_1" / "source.pdf").write_bytes(b"live-after-backup")
    summary = create_backup(db_path=db_path)
    # Move the live installation on, so "untouched" is distinguishable from
    # "restored from the snapshot".
    (data_root / "documents" / "doc_1" / "source.pdf").write_bytes(b"live-now")
    before = _fingerprint_tree(data_root)

    with pytest.raises(BackupError) as raised:
        restore_backup(summary["snapshotId"], confirm=True, db_path=db_path)

    assert (raised.value.code, raised.value.status) == ("BACKUP_FOREIGN_KEYS", 422)
    assert _fingerprint_tree(data_root) == before, "nothing under the data root may change"
    assert not [path for path in data_root.iterdir() if path.name.startswith(".restore")]


# ---------------------------------------------------------------------------
# P4 — a failed restore into an empty root must not claim it rolled back
# ---------------------------------------------------------------------------


def test_a_failed_restore_into_a_fresh_root_leaves_nothing_behind(
    install: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path, data_root = install
    summary = create_backup(db_path=db_path)
    db_path.unlink()
    shutil.rmtree(data_root / "documents")

    def _boom(conn):
        raise RuntimeError("injected startup failure")

    real_registered = migrations.registered
    monkeypatch.setattr(migrations, "registered", lambda: (
        *real_registered(),
        migrations.Migration(version="0011_injected", name="injected", apply=_boom),
    ))

    with pytest.raises(BackupError) as raised:
        restore_backup(summary["snapshotId"], confirm=True, db_path=db_path)

    assert raised.value.code == "BACKUP_RESTORE_FAILED"
    assert raised.value.details["rolledBack"] is True
    assert "problems" not in raised.value.details
    assert not db_path.exists(), "there was no database before; a failed restore must not leave one"
    assert not (data_root / "documents").exists(), (
        "there were no documents before; a failed restore must not leave them"
    )
    assert not [path for path in data_root.iterdir() if path.name.startswith(".restore")]


def test_a_failed_restore_that_cannot_clean_up_names_the_residue(
    install: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path, data_root = install
    summary = create_backup(db_path=db_path)
    db_path.unlink()
    shutil.rmtree(data_root / "documents")
    created_documents = data_root / "documents"

    def _boom(conn):
        raise RuntimeError("injected startup failure")

    real_registered = migrations.registered
    monkeypatch.setattr(migrations, "registered", lambda: (
        *real_registered(),
        migrations.Migration(version="0011_injected", name="injected", apply=_boom),
    ))
    real_rmtree = shutil.rmtree

    def rmtree(path, *args, **kwargs):
        if Path(path) == created_documents:
            raise OSError(errno.EACCES, "injected lock")
        return real_rmtree(path, *args, **kwargs)

    monkeypatch.setattr(shutil, "rmtree", rmtree)

    with pytest.raises(BackupError) as raised:
        restore_backup(summary["snapshotId"], confirm=True, db_path=db_path)

    assert raised.value.code == "BACKUP_RESTORE_FAILED"
    assert "problems" in raised.value.details
    assert raised.value.details["residue"] == [str(created_documents)]
    assert created_documents.exists()


# ---------------------------------------------------------------------------
# P5 — a link inside the data root is refused, never followed
# ---------------------------------------------------------------------------


def _make_link(target: Path, link: Path) -> None:
    try:
        os.symlink(target, link, target_is_directory=target.is_dir())
    except (OSError, NotImplementedError):  # pragma: no cover - platform dependent
        pytest.skip("this host does not allow creating a symlink")


def test_a_linked_file_is_refused_and_named_in_the_manifest(
    install: tuple[Path, Path], tmp_path: Path
) -> None:
    db_path, data_root = install
    outside = tmp_path / "outside-secret.txt"
    outside.write_bytes(b"not-part-of-this-installation")
    _make_link(outside, data_root / "documents" / "doc_1" / "external.txt")

    summary = create_backup(db_path=db_path)

    assert summary["rejectedLinks"] == [
        {"path": "documents/doc_1/external.txt", "kind": "file"}
    ]
    artifact = Path(summary["artifactPath"])
    assert not (artifact / "documents" / "doc_1" / "external.txt").exists(), (
        "the file behind the link belongs to another directory and must not travel"
    )
    manifest = json.loads((artifact / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["rejectedLinks"] == summary["rejectedLinks"]
    assert manifest["consistency"]["rejectedLinks"] == ["documents/doc_1/external.txt"]


def test_a_linked_directory_is_refused_and_named_in_the_manifest(
    install: tuple[Path, Path], tmp_path: Path
) -> None:
    db_path, data_root = install
    outside_dir = tmp_path / "outside-dir"
    outside_dir.mkdir()
    (outside_dir / "payload.bin").write_bytes(b"outside")
    _make_link(outside_dir, data_root / "documents" / "doc_1" / "linked")

    summary = create_backup(db_path=db_path)

    assert summary["rejectedLinks"] == [
        {"path": "documents/doc_1/linked", "kind": "directory"}
    ]
    artifact = Path(summary["artifactPath"])
    assert not (artifact / "documents" / "doc_1" / "linked").exists()
    inspected = inspect_backup(summary["snapshotId"], db_path=db_path)
    assert inspected["rejectedLinks"] == summary["rejectedLinks"]


# ---------------------------------------------------------------------------
# P8 — disk failures are domain errors, never a bare 500
# ---------------------------------------------------------------------------


def test_running_out_of_disk_during_backup_is_a_domain_error(
    install: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path, data_root = install

    def full(*args, **kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(shutil, "copy2", full)

    with pytest.raises(BackupError) as raised:
        create_backup(db_path=db_path)

    assert (raised.value.code, raised.value.status) == ("BACKUP_NO_SPACE", 507)
    assert raised.value.details["operation"] == "backup"
    assert list((data_root / "backups").iterdir()) == [], "no staging may survive"


def test_running_out_of_disk_during_restore_is_a_domain_error(
    install: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path, data_root = install
    summary = create_backup(db_path=db_path)
    source = data_root / "documents" / "doc_1" / "source.pdf"
    source.write_bytes(b"v2")

    calls = 0

    def full(*args, **kwargs):
        nonlocal calls
        calls += 1
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(shutil, "copy2", full)

    with pytest.raises(BackupError) as raised:
        restore_backup(summary["snapshotId"], confirm=True, db_path=db_path)

    assert (raised.value.code, raised.value.status) == ("BACKUP_NO_SPACE", 507)
    assert raised.value.details["operation"] == "restore"
    assert calls >= 1, "the restore reached the staging copy before running out of room"
    assert source.read_bytes() == b"v2", "the live installation is untouched"
    assert [path.name for path in data_root.iterdir() if path.name.startswith(".restore")] == []


def test_running_out_of_disk_during_the_database_swap_rolls_back(
    install: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path, data_root = install
    summary = create_backup(db_path=db_path)
    source = data_root / "documents" / "doc_1" / "source.pdf"
    source.write_bytes(b"v2")
    real_copy = backup_repo.copy_database

    def full(source_db, target_db):
        if Path(source_db).parent.parent.name.startswith(service.RESTORE_STAGING_PREFIX):
            raise OSError(errno.ENOSPC, "No space left on device")
        return real_copy(source_db, target_db)

    monkeypatch.setattr(backup_repo, "copy_database", full)

    with pytest.raises(BackupError) as raised:
        restore_backup(summary["snapshotId"], confirm=True, db_path=db_path)

    assert (raised.value.code, raised.value.status) == ("BACKUP_NO_SPACE", 507)
    assert raised.value.details["rolledBack"] is True
    assert source.read_bytes() == b"v2", "the pre-restore document must come back"
    assert _document_ids(db_path) == ["doc_1"]
    assert [path.name for path in data_root.iterdir() if path.name.startswith(".restore")] == []


def test_a_non_space_io_error_is_also_a_domain_error(
    install: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path, data_root = install

    def denied(*args, **kwargs):
        raise OSError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(shutil, "copy2", denied)

    with pytest.raises(BackupError) as raised:
        create_backup(db_path=db_path)

    assert (raised.value.code, raised.value.status) == ("BACKUP_IO_ERROR", 500)
    assert list((data_root / "backups").iterdir()) == []
