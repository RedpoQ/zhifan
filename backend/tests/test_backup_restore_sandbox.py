from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.services import backup_service
from app.services.note_service import create_note
from app.storage import database
from app.storage.repositories import insert_document
from scripts import verify_backup_restore as sandbox_verifier
from scripts.verify_backup_restore import restore_artifact_in_sandbox, verify_round_trip


@pytest.fixture()
def sandbox_source(tmp_path: Path) -> tuple[Path, Path]:
    """Build a disposable data root and hand its database to the test *closed*.

    The connection deliberately goes through ``database.connection`` instead of
    ``with database.get_connection(...)``: ``sqlite3.Connection.__exit__`` commits
    on the way out but never closes, so the writable handle outlived this fixture.
    A live handle keeps ``index/zhifan.sqlite3-wal`` and ``index/zhifan.sqlite3-shm``
    on disk, and the last reference is only dropped by the cyclic collector, so
    those sidecars disappeared at a moment no test controls. ``_tree_files`` reads
    the tree byte by byte, so a snapshot taken across that close failed with a
    vanished ``-shm`` instead of an assertion about the restore.
    """
    root = tmp_path / "sandbox-source"
    db_path = root / "index" / "zhifan.sqlite3"
    database.init_database(db_path)
    doc_dir = root / "documents" / "doc-roundtrip"
    doc_dir.mkdir(parents=True)
    file_path = doc_dir / "source.bin"
    file_path.write_bytes(b"sandbox attachment bytes")
    with database.connection(db_path) as conn:
        insert_document(
            conn,
            id="doc-roundtrip",
            title="Sandbox target title",
            file_name="source.bin",
            file_path=str(file_path),
            page_count=1,
            status="ready",
            created_at="2026-11-15T00:00:00Z",
            updated_at="2026-11-15T00:00:00Z",
        )
        conn.commit()
    create_note(
        db_path=db_path,
        title="Sandbox note",
        body_markdown="Sandbox note body for round-trip verification.",
        idempotency_key="sandbox-backup-roundtrip-note",
    )
    return root, db_path


def _backup(source: Path, db_path: Path) -> tuple[str, Path]:
    summary = backup_service.create_backup(db_path=db_path)
    return summary["snapshotId"], Path(summary["artifactPath"])


def _tree_files(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    }


def test_sandbox_round_trip_checks_database_facts_and_files(sandbox_source) -> None:
    root, _db_path = sandbox_source

    report = verify_round_trip(root)

    assert report["status"] == "PASS"
    assert [item["status"] for item in report["checks"]] == ["PASS"] * 6
    assert not Path(report["destination"]).exists(), "temporary restored sandbox must be cleaned"


def test_schema_ledger_mismatch_fails_the_round_trip(sandbox_source, monkeypatch) -> None:
    root, _db_path = sandbox_source
    real_ledger = sandbox_verifier._migration_ledger
    call_count = 0

    def mismatched_ledger(db_path: Path):
        nonlocal call_count
        call_count += 1
        rows = real_ledger(db_path)
        if call_count == 2:
            return [*rows, ("9999_injected", "mismatch")]
        return rows

    monkeypatch.setattr(sandbox_verifier, "_migration_ledger", mismatched_ledger)

    with pytest.raises(AssertionError, match="schema_migrations version \\+ checksum"):
        verify_round_trip(root)


def test_record_check_failure_survives_optimized_python() -> None:
    code = (
        "from scripts.verify_backup_restore import _record_check; "
        "checks = []; "
        "_record_check(checks, 'injected mismatch', False, 'not equal')"
    )
    completed = subprocess.run(
        [sys.executable, "-O", "-c", code],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode != 0
    assert "injected mismatch" in completed.stderr


def test_manifest_omission_is_rejected_without_partial_restore(sandbox_source, tmp_path: Path) -> None:
    root, db_path = sandbox_source
    snapshot_id, artifact = _backup(root, db_path)
    manifest_path = artifact / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"].pop()
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8", newline="\n")
    destination = tmp_path / "restore-target"

    with pytest.raises(backup_service.BackupError) as raised:
        restore_artifact_in_sandbox(snapshot_id, backup_root=artifact.parent, destination=destination)

    assert raised.value.code == "BACKUP_INVALID"
    assert not (destination / "index" / "zhifan.sqlite3").exists()
    assert not (destination / "documents").exists()
    assert not list(destination.glob(".restore-*"))


def test_hash_mismatch_is_rejected(sandbox_source, tmp_path: Path) -> None:
    root, db_path = sandbox_source
    snapshot_id, artifact = _backup(root, db_path)
    resource = next(path for path in (artifact / "documents").rglob("*") if path.is_file())
    resource.write_bytes(resource.read_bytes() + b"x")
    destination = tmp_path / "restore-target"

    with pytest.raises(backup_service.BackupError) as raised:
        restore_artifact_in_sandbox(snapshot_id, backup_root=artifact.parent, destination=destination)

    assert raised.value.code == "BACKUP_INVALID"
    assert not (destination / "index" / "zhifan.sqlite3").exists()
    assert not list(destination.glob(".restore-*"))


def test_nonempty_restore_destination_is_rejected_untouched(sandbox_source, tmp_path: Path) -> None:
    root, db_path = sandbox_source
    snapshot_id, artifact = _backup(root, db_path)
    destination = tmp_path / "restore-target"
    destination.mkdir()
    sentinel = destination / "keep.txt"
    sentinel.write_text("preserve", encoding="utf-8")

    with pytest.raises(ValueError, match="new or empty"):
        restore_artifact_in_sandbox(snapshot_id, backup_root=artifact.parent, destination=destination)

    assert _tree_files(destination) == {"keep.txt": b"preserve"}
    assert _tree_files(root)["documents/doc-roundtrip/source.bin"] == b"sandbox attachment bytes"


def test_mid_restore_failure_cleans_staging_and_preserves_source(
    sandbox_source, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, db_path = sandbox_source
    snapshot_id, artifact = _backup(root, db_path)
    source_before = _tree_files(root)
    destination = tmp_path / "restore-target"

    def fail_startup(_path):
        raise RuntimeError("injected sandbox restore failure")

    monkeypatch.setattr(database, "init_database", fail_startup)
    with pytest.raises(backup_service.BackupError) as raised:
        restore_artifact_in_sandbox(snapshot_id, backup_root=artifact.parent, destination=destination)

    assert raised.value.code == "BACKUP_RESTORE_FAILED"
    assert raised.value.details["rolledBack"] is True
    assert _tree_files(root) == source_before
    assert not (destination / "index" / "zhifan.sqlite3").exists()
    assert not (destination / "documents").exists()
    assert not list(destination.glob(".restore-*"))


def test_non_temporary_source_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "ordinary-data"
    database.init_database(root / "index" / "zhifan.sqlite3")
    temporary_root = tmp_path / "different"
    temporary_root.mkdir()
    monkeypatch.setattr("scripts.verify_backup_restore.tempfile.gettempdir", lambda: str(temporary_root))

    with pytest.raises(ValueError, match="disposable temporary sandbox"):
        verify_round_trip(root)

    assert not (root / "backups").exists()


@pytest.mark.parametrize("unsafe_kind", ["relative", "parent", "symlink", "prefix", "environment"])
def test_service_restore_refuses_untrusted_paths_without_creating_artifacts(
    sandbox_source,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    unsafe_kind: str,
) -> None:
    root, db_path = sandbox_source
    snapshot_id, artifact = _backup(root, db_path)
    destination = tmp_path / "restore-target"
    source_root = artifact.parent
    service_db = destination / "index" / "zhifan.sqlite3"
    service_backup_root = source_root

    if unsafe_kind == "relative":
        service_backup_root = Path("relative-backup-root")
    elif unsafe_kind == "parent":
        service_backup_root = source_root / "nested" / ".."
    elif unsafe_kind == "symlink":
        outside_root = Path(__file__).resolve().parents[2] / "data"
        if not outside_root.exists():
            pytest.skip("repository data root is absent; do not create or touch it")
        link = tmp_path / "data-link"
        link.symlink_to(outside_root, target_is_directory=True)
        service_backup_root = link
    elif unsafe_kind == "prefix":
        service_backup_root = Path(__file__).resolve().parents[2] / "data-evil"
    else:
        outside_root = Path(__file__).resolve().parents[2] / "data"
        monkeypatch.setenv("ZHIFAN_TEST_RESTORE_ROOT", str(outside_root))
        service_backup_root = Path(os.path.expandvars("$ZHIFAN_TEST_RESTORE_ROOT"))

    source_before = _tree_files(root)

    def stop_before_restore(_artifact: Path):
        raise backup_service.BackupError("TEST_STOP", "stop before any file operation")

    monkeypatch.setattr(backup_service, "_verify_artifact", stop_before_restore)
    with pytest.raises(backup_service.BackupError) as raised:
        backup_service._restore_backup_for_sandbox(
            snapshot_id,
            confirm=True,
            db_path=service_db,
            backup_root=service_backup_root,
        )

    assert raised.value.code == "BACKUP_RESTORE_REFUSED"
    assert not destination.exists()
    assert _tree_files(root) == source_before


def test_failed_preflight_does_not_leave_restore_artifacts(sandbox_source, tmp_path: Path) -> None:
    root, db_path = sandbox_source
    snapshot_id, artifact = _backup(root, db_path)
    destination = tmp_path / "restore-target"
    destination.mkdir()
    (destination / "sentinel").write_text("keep", encoding="utf-8")
    original = _tree_files(destination)

    with pytest.raises(ValueError):
        restore_artifact_in_sandbox(snapshot_id, backup_root=artifact.parent, destination=destination)

    assert _tree_files(destination) == original
    assert not list(root.glob(".restore-staging-*"))
    assert not list(root.glob(".restore-previous-*"))
