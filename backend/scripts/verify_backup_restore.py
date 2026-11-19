"""Verify a backup round-trip only inside disposable temporary data roots.

Run from the repository root through scripts/backend-python.sh. The source
installation is accepted only below the system temporary root or in a named
sandbox under the ignored `.logs/backup-verify` directory; the restore
destination is created afresh there.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

# A direct script invocation puts backend/scripts, not backend, at sys.path[0].
# Pin imports to this worktree rather than an editable package in another checkout.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import backup_service
from app.storage import database
from app.storage.database import readonly_connection

REPO_ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_ROOT = REPO_ROOT / ".logs" / "backup-verify"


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
        table_names = [
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        return {
            name: int(conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0])
            for name in table_names
        }


def _migration_ledger(db_path: Path) -> list[tuple[str, str | None]]:
    with readonly_connection(db_path) as conn:
        return [
            (str(row[0]), None if row[1] is None else str(row[1]))
            for row in conn.execute(
                "SELECT version, checksum FROM schema_migrations ORDER BY version"
            )
        ]


def _sample_facts(db_path: Path) -> dict[str, str]:
    candidates = ("notes", "documents", "review_sessions")
    result: dict[str, str] = {}
    with readonly_connection(db_path) as conn:
        existing = {
            str(row[0])
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        for table in candidates:
            if table not in existing:
                continue
            rows = conn.execute(f'SELECT * FROM "{table}" ORDER BY rowid LIMIT 5').fetchall()
            payload = json.dumps(
                [tuple(row) for row in rows], ensure_ascii=False, default=str, sort_keys=True
            ).encode("utf-8")
            result[table] = hashlib.sha256(payload).hexdigest()
    return result


def _file_hashes(root: Path) -> dict[str, str]:
    files: dict[str, str] = {}
    for resource_dir in backup_service.FILE_RESOURCE_DIRS:
        base = root / resource_dir
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if path.is_file():
                with path.open("rb") as handle:
                    files[path.relative_to(root).as_posix()] = hashlib.file_digest(
                        handle, "sha256"
                    ).hexdigest()
    return files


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
        record("sampled notes/documents/review facts", restored_samples == source_samples,
               f"{len(source_samples)} populated or present tables match")

        restored_files = _file_hashes(target_root)
        record("file resource counts + hashes", restored_files == source_files,
               f"{len(source_files)} files match")

        # init_database already ran as part of the reused restore implementation;
        # repeat the exact startup path, then explicitly verify the ledger owner.
        database.init_database(target_db)
        expected = database._expected_checksums(database._get_schema_path().read_bytes())
        with database.get_connection(target_db) as conn:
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
            import shutil
            shutil.rmtree(target_root, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data_dir", type=Path, help="disposable source sandbox under the system temp root or .logs/backup-verify")
    args = parser.parse_args(argv)
    try:
        report = verify_round_trip(args.data_dir)
    except Exception as exc:
        print(json.dumps({"status": "FAIL", "error": f"{type(exc).__name__}: {exc}"},
                         ensure_ascii=False, indent=2))
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
