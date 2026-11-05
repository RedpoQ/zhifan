"""Consistent backup and restore of SQLite plus its file resources.

Contract: `docs/ARCHITECTURE_CONTRACT.md` §6 — staging → atomic rename → commit
the database row, cleaning the published artifact on failure; restore puts the
database and the files back together or leaves the installation untouched.

These tests use the real service, the real migrations and real files: nothing is
mocked except the two failures that cannot be provoked otherwise (a ledger write
that fails, and a migration step that raises).
"""

from __future__ import annotations

import json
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


def test_backup_records_an_inconsistent_installation_instead_of_hiding_it(
    install: tuple[Path, Path],
) -> None:
    db_path, data_root = install
    shutil.rmtree(data_root / "documents" / "doc_1")

    summary = create_backup(db_path=db_path)

    manifest = json.loads(
        (Path(summary["artifactPath"]) / "manifest.json").read_text(encoding="utf-8")
    )
    assert summary["consistent"] is False
    assert manifest["consistency"]["missingDocumentDirs"] == ["doc_1"]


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
    shutil.rmtree(data_root / "documents" / "doc_1")
    summary = create_backup(db_path=db_path)

    with pytest.raises(BackupError) as raised:
        inspect_backup(summary["snapshotId"], db_path=db_path)

    assert raised.value.code == "BACKUP_INCONSISTENT"
    assert raised.value.details["missingDocumentDirs"] == ["doc_1"]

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
    db_path, _data_root = install
    summary = create_backup(db_path=db_path)

    with pytest.raises(BackupError) as raised:
        restore_backup(summary["snapshotId"], db_path=db_path)

    assert (raised.value.code, raised.value.status) == ("INVALID_RESTORE_REQUEST", 422)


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
