"""Verify a backup round-trip only inside disposable temporary data roots.

Run from the repository root through scripts/backend-python.sh. The source
installation is accepted only below the system temporary root or in a named
sandbox under the script's own sandbox root; the restore destination is created
afresh there. That root is `.logs/backup-verify` in the repository, except on a
Windows UNC checkout, where SQLite cannot address a database beside the share
and the sandbox moves to the system temporary directory instead.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

# A direct script invocation puts backend/scripts, not backend, at sys.path[0].
# Pin imports to this worktree rather than an editable package in another checkout.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import backup_offline_service, backup_service
from app.storage import backup_repository as backup_repo
from app.storage import database
from app.storage.database import readonly_connection

REPO_ROOT = Path(__file__).resolve().parents[2]


def _is_unc_path(path: Path) -> bool:
    """True for a Windows UNC path, including the long ``\\\\?\\UNC\\`` form."""
    raw = os.fspath(path)
    return raw.startswith("\\\\") or raw.startswith("//")


def _evidence_root(repo_root: Path) -> Path:
    """Root of this script's sandbox: drill copies, backup roots, destinations.

    SQLite addresses a database through ``Path.as_uri()``, which turns a UNC
    path into ``file://server/share/...``; the server part is read as a URI
    authority and the file cannot be opened. A UNC checkout therefore keeps the
    same per-run ``mkdtemp`` sandboxes under the system temporary directory,
    which each caller removes in its ``finally``. Every other checkout keeps the
    repository-local default.
    """
    if _is_unc_path(repo_root):
        return Path(tempfile.gettempdir()) / "zhifan-backup-verify"
    return repo_root / ".logs" / "backup-verify"


EVIDENCE_ROOT = _evidence_root(REPO_ROOT)


def _assert_temporary_source(data_root: Path) -> Path:
    root = data_root.resolve(strict=True)
    temporary_root = Path(tempfile.gettempdir()).resolve(strict=True)
    in_temp = root != temporary_root and root.is_relative_to(temporary_root)
    evidence_root = EVIDENCE_ROOT.resolve()
    in_evidence_sandbox = (
        root.is_relative_to(evidence_root)
        and root != evidence_root
        and root.name.startswith("sandbox-")
    )
    if not (in_temp or in_evidence_sandbox):
        raise ValueError("source data directory must be a disposable temporary sandbox")
    if not (root / "index" / "zhifan.sqlite3").is_file():
        raise ValueError("source data directory must contain index/zhifan.sqlite3")
    if root.name.lower() in {"data", "zhifan", "知返"}:
        raise ValueError("source directory name looks like a real data root")
    return root


def _assert_empty_destination(target_root: Path) -> None:
    target_root = target_root.resolve()
    temporary_root = Path(tempfile.gettempdir()).resolve(strict=True)
    evidence_root = EVIDENCE_ROOT.resolve()
    in_temp = target_root != temporary_root and target_root.is_relative_to(temporary_root)
    in_evidence_sandbox = target_root.is_relative_to(evidence_root) and target_root != evidence_root
    if not (in_temp or in_evidence_sandbox):
        raise ValueError("restore destination must be inside a disposable sandbox")
    if target_root.exists() and (not target_root.is_dir() or any(target_root.iterdir())):
        raise ValueError("restore destination must be a new or empty directory")


def _schema_counts(db_path: Path) -> dict[str, int]:
    with readonly_connection(db_path) as conn:
        return backup_repo.table_row_counts(conn)


def _migration_ledger(db_path: Path) -> list[tuple[str, str | None]]:
    with readonly_connection(db_path) as conn:
        return [
            (str(row[0]), None if row[1] is None else str(row[1]))
            for row in conn.execute(
                "SELECT version, checksum FROM schema_migrations ORDER BY version"
            )
        ]


def _sample_facts(db_path: Path) -> dict[str, str]:
    with readonly_connection(db_path) as conn:
        return backup_repo.table_row_digests(conn)


def _document_rows(db_path: Path, *, data_root: Path) -> list[tuple[Any, ...]]:
    """Document rows with ``file_path`` expressed relative to their data root.

    A cross-root restore legitimately rewrites the absolute path column, so the
    identity check compares every other column plus the path *inside* the root.
    """
    with readonly_connection(db_path) as conn:
        rows = conn.execute("SELECT * FROM documents ORDER BY id;").fetchall()
    columns = list(rows[0].keys()) if rows else []
    index = columns.index("file_path") if "file_path" in columns else None
    normalized: list[tuple[Any, ...]] = []
    for row in rows:
        values = list(row)
        if index is not None:
            raw = Path(str(values[index]))
            try:
                values[index] = raw.resolve().relative_to(data_root.resolve()).as_posix()
            except (OSError, ValueError):
                pass
        normalized.append(tuple(values))
    return normalized


def _document_paths_inside(db_path: Path, *, data_root: Path) -> list[str]:
    with readonly_connection(db_path) as conn:
        return [
            str(row[0])
            for row in conn.execute("SELECT file_path FROM documents ORDER BY id;").fetchall()
        ]


def _file_hashes(root: Path) -> dict[str, str]:
    inventory = backup_offline_service.inventory_data_root(root)
    return {entry["path"]: entry["sha256"] for entry in inventory["includedFiles"]}


def restore_artifact_in_sandbox(
    snapshot_id: str, *, backup_root: Path, destination: Path
) -> dict[str, Any]:
    """Restore through the retained implementation after enforcing sandbox bounds."""
    destination = Path(destination).resolve()
    _assert_empty_destination(destination)
    destination.mkdir(parents=True, exist_ok=True)
    return backup_service._restore_backup_for_sandbox(
        snapshot_id,
        confirm=True,
        db_path=destination / "index" / "zhifan.sqlite3",
        backup_root=backup_root,
    )


def _record_check(
    checks: list[dict[str, Any]], name: str, passed: bool, detail: str
) -> None:
    status = "PASS" if passed else "FAIL"
    checks.append({"name": name, "status": status, "detail": detail})
    if not passed:
        raise AssertionError(f"{name}: {detail}")


def verify_round_trip(data_root: Path, *, destination: Path | None = None) -> dict[str, Any]:
    """Create a real backup and restore it into an isolated, empty sandbox."""
    source_root = _assert_temporary_source(Path(data_root))
    source_db = source_root / "index" / "zhifan.sqlite3"
    source_ledger = _migration_ledger(source_db)
    source_counts = _schema_counts(source_db)
    source_samples = _sample_facts(source_db)
    source_documents = _document_rows(source_db, data_root=source_root)
    source_files = _file_hashes(source_root)
    backup = backup_service.create_backup(db_path=source_db)
    artifact = Path(backup["artifactPath"])

    EVIDENCE_ROOT.mkdir(parents=True, exist_ok=True)
    made_destination = destination is None
    target_root = (
        Path(tempfile.mkdtemp(prefix="roundtrip-", dir=EVIDENCE_ROOT))
        if made_destination
        else Path(destination).resolve()
    )
    _assert_empty_destination(target_root)
    target_db = target_root / "index" / "zhifan.sqlite3"
    checks: list[dict[str, Any]] = []

    def record(name: str, passed: bool, detail: str) -> None:
        _record_check(checks, name, passed, detail)

    try:
        restored = restore_artifact_in_sandbox(
            backup["snapshotId"], backup_root=artifact.parent, destination=target_root
        )
        restored_ledger = _migration_ledger(target_db)
        record("schema_migrations version + checksum", restored_ledger == source_ledger,
               f"{len(source_ledger)} ledger rows match")

        restored_counts = _schema_counts(target_db)
        record("business table row counts", restored_counts == source_counts,
               f"{len(source_counts)} tables match")

        restored_samples = _sample_facts(target_db)
        other_tables_match = {
            name: digest for name, digest in restored_samples.items() if name != "documents"
        } == {
            name: digest for name, digest in source_samples.items() if name != "documents"
        }
        record(
            "sampled notes/documents/review facts",
            other_tables_match
            and _document_rows(target_db, data_root=target_root) == source_documents,
            f"{len(source_samples)} populated or present tables match",
        )
        restored_document_paths = _document_paths_inside(target_db, data_root=target_root)
        record(
            "document paths rebased to the restored root",
            all(
                Path(raw).resolve().is_relative_to(target_root.resolve())
                for raw in restored_document_paths
            ),
            f"{len(restored_document_paths)} document rows name files under the target root",
        )

        restored_files = _file_hashes(target_root)
        record("file resource counts + hashes", restored_files == source_files,
               f"{len(source_files)} files match")

        # init_database already ran as part of the reused restore implementation;
        # repeat the exact startup path, then explicitly verify the ledger owner.
        database.init_database(target_db)
        expected = database._expected_checksums(database._get_schema_path().read_bytes())
        with database.connection(target_db) as conn:
            database._verify_ledger(conn, expected)
        record("startup migration/ledger verification", True,
               "init_database and _verify_ledger completed without LedgerDrift")
        record("sandbox restore result", restored["verified"] is True,
               f"snapshot {backup['snapshotId']} verified")
        return {
            "status": "PASS",
            "snapshotId": backup["snapshotId"],
            "source": str(source_root),
            "destination": str(target_root),
            "checks": checks,
        }
    except BaseException as exc:
        checks.append({"name": "round-trip", "status": "FAIL", "detail": f"{type(exc).__name__}: {exc}"})
        raise
    finally:
        if made_destination:
            shutil.rmtree(target_root, ignore_errors=True)


def verify_mutation_round_trip(data_root: Path) -> dict[str, Any]:
    """Run offline backup -> mutate copy -> restore -> verify historical facts match."""
    source_root = _assert_temporary_source(Path(data_root))
    EVIDENCE_ROOT.mkdir(parents=True, exist_ok=True)
    drill_root = Path(tempfile.mkdtemp(prefix="drill-copy-", dir=EVIDENCE_ROOT))
    backup_root = Path(tempfile.mkdtemp(prefix="drill-backups-", dir=EVIDENCE_ROOT))
    checks: list[dict[str, Any]] = []

    def record(name: str, passed: bool, detail: str) -> None:
        _record_check(checks, name, passed, detail)

    try:
        shutil.copytree(source_root, drill_root, dirs_exist_ok=True)
        drill_db = drill_root / "index" / "zhifan.sqlite3"
        expected_ledger = _migration_ledger(drill_db)
        expected_counts = _schema_counts(drill_db)
        expected_digests = _sample_facts(drill_db)
        expected_files = _file_hashes(drill_root)

        backup = backup_offline_service.create_offline_backup(
            db_path=drill_db, backup_root=backup_root
        )
        snapshot_id = backup["snapshotId"]
        record("offline backup created", bool(backup["verified"]), f"snapshot {snapshot_id}")

        precheck = backup_offline_service.verify_offline_backup(
            snapshot_id, data_dir=drill_root, backup_root=backup_root
        )
        record(
            "isolated pre-restore verification",
            bool(precheck["verified"] and precheck["compatible"]),
            f"tables={precheck['tableCount']} files={precheck['fileCount']}",
        )

        with database.connection(drill_db) as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS _drill_post_backup_mutation (id TEXT PRIMARY KEY);"
            )
            conn.execute("INSERT INTO _drill_post_backup_mutation (id) VALUES ('mutated-1');")
            conn.commit()
        extra_dir = drill_root / "documents" / "mutated-doc"
        extra_dir.mkdir(parents=True, exist_ok=True)
        (extra_dir / "source.md").write_text("post-backup mutated file", encoding="utf-8")
        for existing_rev_file in sorted((drill_root / "documents").glob("*/revisions/*/*")):
            if existing_rev_file.is_file():
                existing_rev_file.unlink()
                break
        (drill_root / "wrong_questions").mkdir(parents=True, exist_ok=True)
        (drill_root / "wrong_questions" / "mutated.md").write_text("mutated", encoding="utf-8")
        mutated_digests = _sample_facts(drill_db)
        record(
            "copy mutated after backup",
            mutated_digests != expected_digests or _file_hashes(drill_root) != expected_files,
            "working copy intentionally diverged",
        )

        restored = backup_offline_service.restore_offline_backup(
            snapshot_id, confirm=True, db_path=drill_db, backup_root=backup_root
        )
        record("offline restore executed", bool(restored["verified"]), f"restored {snapshot_id}")
        restored_counts = _schema_counts(drill_db)
        restored_digests = _sample_facts(drill_db)
        restored_files = _file_hashes(drill_root)

        record(
            "schema_migrations preserved",
            _migration_ledger(drill_db) == expected_ledger,
            f"{len(expected_ledger)} migrations match",
        )
        record(
            "dynamic database table counts match",
            restored_counts == expected_counts,
            f"{len(expected_counts)} user tables match",
        )
        record(
            "dynamic database row facts restored byte-for-byte",
            restored_digests == expected_digests,
            f"{len(expected_digests)} table digests match",
        )
        record(
            "documents, revisions, and wrong_questions hashes match",
            restored_files == expected_files and not extra_dir.exists(),
            f"{len(expected_files)} files match",
        )
        return {
            "status": "PASS",
            "snapshotId": snapshot_id,
            "source": str(source_root),
            "checks": checks,
        }
    finally:
        shutil.rmtree(drill_root, ignore_errors=True)
        shutil.rmtree(backup_root, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data_dir", type=Path, help="disposable source sandbox under the system temp root or this script's sandbox root")
    parser.add_argument("--drill", action="store_true", help="run backup -> mutate copy -> offline restore -> verify drill")
    args = parser.parse_args(argv)
    try:
        report = verify_mutation_round_trip(args.data_dir) if args.drill else verify_round_trip(args.data_dir)
    except Exception as exc:
        print(json.dumps({"status": "FAIL", "error": f"{type(exc).__name__}: {exc}"},
                         ensure_ascii=False, indent=2))
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
