"""Consistent backup and restore of the SQLite database plus its file resources.

Contract: `docs/ARCHITECTURE_CONTRACT.md` §6 and the implementation plan §5.6.

A Zhifan installation is *two* stores: `index/zhifan.sqlite3` and the sidecar files
under `documents/<document_id>/` (plus the legacy `wrong_questions/` export
directory). They share no transaction, so a backup is only meaningful if both
are captured at one instant and a restore only if both are put back together.

Ordering rules this module implements (the contract's "staging → atomic rename →
then commit the database row, cleaning the published artifact on failure"):

* **backup**: build the whole artifact in `.<id>.staging` on the same filesystem
  → `os.replace` to the final name (atomic publish) → insert the ledger row. If
  the ledger insert fails, the published directory is removed, so `backups`
  never names a directory that does not exist.
* **restore**: verify the artifact (manifest, every file hash, `integrity_check`,
  documents↔directories) → stage it next to the data root → rename the live
  `documents/` aside, rename the staged one in, then commit the database by
  copying the artifact database over the live file with SQLite's backup API →
  run the startup migrations on it. Any failure in that window restores the
  previous database and the previous `documents/` directory before re-raising, so
  a failed restore leaves the installation exactly as it was.

Boundaries: this module never rewrites domain rows (no attempt, revision, sealed
version or document identity is touched); reads use read-only connections and
never write, migrate or repair; nothing here runs on a GET path.

Known limits, stated instead of papered over: a crash *between* the two renames
leaves a `.<ts>.restore-previous` directory behind. The next restore refuses to
run until that directory is dealt with (`BACKUP_RESTORE_PENDING`) rather than
guessing which half is current, and the directory's `ROLLBACK.json` names exactly
what has to be put back.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterable, Mapping

from app.storage import database as storage_database
from app.storage import backup_repository as repo
from app.storage.database import connection, readonly_connection

FORMAT_VERSION = 1
MANIFEST_NAME = "manifest.json"
DB_RELPATH = Path("index") / "zhifan.sqlite3"
BACKUPS_DIRNAME = "backups"
#: File resources that belong to the same snapshot as the database.
FILE_RESOURCE_DIRS = ("documents", "wrong_questions")
STAGING_PREFIX = "."
RESTORE_STAGING_PREFIX = ".restore-staging-"
RESTORE_PREVIOUS_PREFIX = ".restore-previous-"
ROLLBACK_NAME = "ROLLBACK.json"

_SNAPSHOT_ID = re.compile(r"^[A-Za-z0-9_-]{1,120}$")


class BackupError(ValueError):
    """Domain error carrying a contract code, an HTTP status and details."""

    def __init__(
        self,
        code: str,
        message: str,
        status: int = 422,
        *,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        self.code = code
        self.status = status
        self.details = dict(details or {})
        super().__init__(message)


def default_db_path() -> Path:
    """Resolve the active database path for callers that may not import storage.

    The API layer is forbidden from importing ``app.storage`` (gate G10), so it
    asks the application layer instead. The attribute is read at call time so
    tests can monkeypatch the storage module.
    """
    return storage_database.get_default_database_path()


# ---------------------------------------------------------------------------
# Paths and small helpers
# ---------------------------------------------------------------------------


def _resolve(db_path: Path | str | None) -> tuple[Path, Path]:
    """Return ``(database_path, data_root)`` for this call."""
    resolved = Path(db_path) if db_path is not None else default_db_path()
    return resolved, storage_database.infer_data_dir_from_db_path(resolved)


def _backup_root(data_root: Path, backup_root: Path | str | None) -> Path:
    return Path(backup_root) if backup_root is not None else data_root / BACKUPS_DIRNAME


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _new_snapshot_id(now: datetime | None = None) -> str:
    stamp = (now or datetime.now(UTC)).strftime("%Y%m%dT%H%M%S")
    return f"backup_{stamp}_{uuid.uuid4().hex[:8]}"


def _require_snapshot_id(value: object) -> str:
    text = str(value or "")
    if not _SNAPSHOT_ID.match(text):
        raise BackupError("INVALID_BACKUP_ID", "备份标识不合法。", 422)
    return text


def _ledger_rows(database_file: Path) -> dict[str, dict[str, Any]]:
    """The ledger, or nothing when this installation has no database yet.

    A missing database is not a failed query: the artifacts on disk are still
    facts, and the response says ``databasePresent: false`` instead of pretending
    a ledger exists. Read-only either way.
    """
    if not database_file.is_file():
        return {}
    with readonly_connection(database_file) as conn:
        return {row["id"]: row for row in repo.list_backups(conn)}


def _sha256_file(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _file_inventory(root: Path, *, exclude: Iterable[str] = ()) -> list[dict[str, Any]]:
    """Every file under the resource directories, with size and hash."""
    excluded = set(exclude)
    inventory: list[dict[str, Any]] = []
    for directory in FILE_RESOURCE_DIRS:
        base = root / directory
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file() or path.name in excluded:
                continue
            inventory.append(
                {
                    "path": path.relative_to(root).as_posix(),
                    "bytes": path.stat().st_size,
                    "sha256": _sha256_file(path),
                }
            )
    return inventory


def _document_dirs(root: Path) -> list[str]:
    base = root / "documents"
    if not base.is_dir():
        return []
    return sorted(path.name for path in base.iterdir() if path.is_dir())


def _consistency_report(db_file: Path, data_root: Path) -> dict[str, Any]:
    """Does every document row have a directory, and every directory a row?"""
    with readonly_connection(db_file) as conn:
        ids = repo.document_ids(conn)
        foreign_paths = [
            str(row[0])
            for row in conn.execute(
                "SELECT file_path FROM documents ORDER BY id;"
            ).fetchall()
            if not _is_inside(Path(str(row[0])), data_root)
        ]
    db_ids = set(ids)
    dir_ids = set(_document_dirs(data_root))
    missing = sorted(db_ids - dir_ids)
    orphans = sorted(dir_ids - db_ids)
    return {
        "consistent": not missing and not orphans,
        "documents": len(ids),
        "missingDocumentDirs": missing,
        "orphanDocumentDirs": orphans,
        # A file_path outside the data root cannot be captured by this snapshot;
        # recorded so a restore into another machine is not silently half.
        "foreignDocumentPaths": foreign_paths[:50],
        "foreignDocumentPathCount": len(foreign_paths),
    }


def _is_inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
    except (OSError, ValueError):
        return False
    return True


def _database_facts(db_file: Path) -> dict[str, Any]:
    with readonly_connection(db_file) as conn:
        integrity = repo.integrity_check(conn)
        violations = repo.foreign_key_violations(conn)
        versions = repo.applied_schema_versions(conn)
    return {
        "integrity": integrity,
        "foreignKeyViolations": len(violations),
        "schemaVersions": versions,
    }


# ---------------------------------------------------------------------------
# Backup
# ---------------------------------------------------------------------------


def create_backup(
    *,
    db_path: Path | str | None = None,
    backup_root: Path | str | None = None,
) -> dict[str, Any]:
    """Publish a consistent snapshot of the database and its file resources."""
    database_file, data_root = _resolve(db_path)
    if not database_file.is_file():
        raise BackupError(
            "SOURCE_UNAVAILABLE", "数据库不存在，无法备份。", 409,
            details={"databasePath": str(database_file)},
        )
    root = _backup_root(data_root, backup_root)
    root.mkdir(parents=True, exist_ok=True)

    snapshot_id = _new_snapshot_id()
    staging = root / f"{STAGING_PREFIX}{snapshot_id}.staging"
    published = root / snapshot_id
    created_at = _now()

    try:
        staging.mkdir(parents=False)
        (staging / DB_RELPATH.parent).mkdir()
        # 1. A consistent database copy (SQLite online backup, never a file copy).
        repo.copy_database(database_file, staging / DB_RELPATH)
        # 2. The file resources that the database rows reference.
        for directory in FILE_RESOURCE_DIRS:
            source = data_root / directory
            if source.is_dir():
                shutil.copytree(source, staging / directory)
        # 3. Verify the staged copy and describe it before publishing.
        facts = _database_facts(staging / DB_RELPATH)
        if facts["integrity"] != "ok":
            raise BackupError(
                "BACKUP_FAILED",
                "数据库副本未通过完整性检查，已放弃本次备份。",
                500,
                details={"integrity": facts["integrity"]},
            )
        consistency = _consistency_report(staging / DB_RELPATH, staging)
        files = _file_inventory(staging)
        database_sha256 = _sha256_file(staging / DB_RELPATH)
        database_bytes = (staging / DB_RELPATH).stat().st_size
        manifest = {
            "formatVersion": FORMAT_VERSION,
            "snapshotId": snapshot_id,
            "createdAt": created_at,
            "database": {
                "path": DB_RELPATH.as_posix(),
                "bytes": database_bytes,
                "sha256": database_sha256,
                **facts,
            },
            "files": files,
            "fileCount": len(files),
            "fileBytes": sum(entry["bytes"] for entry in files),
            "totalBytes": database_bytes + sum(entry["bytes"] for entry in files),
            "consistency": consistency,
        }
        _write_json(staging / MANIFEST_NAME, manifest)
        manifest_bytes = (staging / MANIFEST_NAME).read_bytes()
        # 4. Atomic publish on the same filesystem.
        os.replace(staging, published)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    # 5. Commit the ledger row; a failure removes the published artifact.
    try:
        with connection(database_file) as conn:
            conn.execute("BEGIN IMMEDIATE")
            repo.insert_backup(
                conn,
                id=snapshot_id,
                created_at=created_at,
                format_version=FORMAT_VERSION,
                artifact_path=str(published),
                database_sha256=database_sha256,
                manifest_sha256=_sha256_bytes(manifest_bytes),
                file_count=manifest["fileCount"],
                total_bytes=manifest["totalBytes"],
            )
            conn.commit()
    except BaseException:
        shutil.rmtree(published, ignore_errors=True)
        raise

    return {
        "snapshotId": snapshot_id,
        "createdAt": created_at,
        "artifactPath": str(published),
        "fileCount": manifest["fileCount"],
        "totalBytes": manifest["totalBytes"],
        "consistent": consistency["consistent"],
        "schemaVersions": facts["schemaVersions"],
    }


def list_backups(
    *,
    db_path: Path | str | None = None,
    backup_root: Path | str | None = None,
) -> dict[str, Any]:
    """List the artifacts on disk, annotated with what the ledger knows.

    Read-only. The filesystem is the authority for "which artifacts exist" and
    the ledger for "which ones this installation recorded": after a restore the
    ledger is the restored database's, so it lists the snapshots taken *before*
    that restore and not the one that was just used. Those artifacts still exist
    and can still be restored, so they are listed with ``inLedger: false``
    instead of silently disappearing. Nothing is repaired or re-recorded here.
    """
    database_file, data_root = _resolve(db_path)
    root = _backup_root(data_root, backup_root)
    rows = _ledger_rows(database_file)

    backups: list[dict[str, Any]] = []
    for row in rows.values():
        artifact = Path(row["artifact_path"])
        backups.append(
            {
                "snapshotId": row["id"],
                "createdAt": row["created_at"],
                "formatVersion": row["format_version"],
                "fileCount": row["file_count"],
                "totalBytes": row["total_bytes"],
                "artifactPath": row["artifact_path"],
                "artifactPresent": artifact.is_dir(),
                "inLedger": True,
            }
        )
    for artifact in _artifacts_on_disk(root):
        if artifact.name in rows:
            continue
        manifest = _read_manifest(artifact)
        backups.append(
            {
                "snapshotId": artifact.name,
                "createdAt": (manifest or {}).get("createdAt"),
                "formatVersion": (manifest or {}).get("formatVersion"),
                "fileCount": (manifest or {}).get("fileCount"),
                "totalBytes": (manifest or {}).get("totalBytes"),
                "artifactPath": str(artifact),
                "artifactPresent": True,
                "inLedger": False,
            }
        )
    backups.sort(key=lambda entry: (str(entry["createdAt"] or ""), entry["snapshotId"]), reverse=True)
    return {
        "backupRoot": str(root),
        "databasePresent": database_file.is_file(),
        "backups": backups,
    }


def _artifacts_on_disk(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    return sorted(
        path
        for path in root.iterdir()
        if path.is_dir()
        and not path.name.startswith(".")
        and _SNAPSHOT_ID.match(path.name)
        and (path / MANIFEST_NAME).is_file()
    )


def _read_manifest(artifact: Path) -> dict[str, Any] | None:
    try:
        manifest = json.loads((artifact / MANIFEST_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return manifest if isinstance(manifest, dict) else None


# ---------------------------------------------------------------------------
# Inspection
# ---------------------------------------------------------------------------


def _artifact_dir(
    snapshot_id: str,
    *,
    database_file: Path,
    data_root: Path,
    backup_root: Path | str | None,
) -> Path:
    root = _backup_root(data_root, backup_root)
    row = _ledger_rows(database_file).get(snapshot_id)
    candidate = Path(row["artifact_path"]) if row is not None else root / snapshot_id
    if not candidate.is_dir():
        raise BackupError(
            "BACKUP_NOT_FOUND",
            "备份不存在或已被移动。",
            404,
            details={"snapshotId": snapshot_id, "artifactPath": str(candidate)},
        )
    return candidate


def _verify_artifact(artifact: Path) -> dict[str, Any]:
    """Full verification: manifest shape, every hash, integrity, references."""
    manifest_path = artifact / MANIFEST_NAME
    if not manifest_path.is_file():
        raise BackupError("BACKUP_INVALID", "备份缺少清单文件。", 422,
                          details={"artifactPath": str(artifact)})
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BackupError("BACKUP_INVALID", "备份清单无法读取。", 422) from exc
    if not isinstance(manifest, dict):
        raise BackupError("BACKUP_INVALID", "备份清单格式不正确。", 422)
    version = manifest.get("formatVersion")
    if not isinstance(version, int) or version > FORMAT_VERSION:
        raise BackupError(
            "BACKUP_UNSUPPORTED",
            "该备份版本不受支持。",
            422,
            details={"formatVersion": version, "supported": FORMAT_VERSION},
        )

    database_entry = manifest.get("database") or {}
    database_file = artifact / str(database_entry.get("path") or DB_RELPATH)
    if not database_file.is_file():
        raise BackupError("BACKUP_INVALID", "备份缺少数据库文件。", 422)
    if _sha256_file(database_file) != database_entry.get("sha256"):
        raise BackupError("BACKUP_INVALID", "备份数据库校验失败。", 422)

    mismatches: list[str] = []
    for entry in manifest.get("files") or []:
        path = artifact / str(entry.get("path"))
        if not path.is_file():
            mismatches.append(f"missing:{entry.get('path')}")
        elif _sha256_file(path) != entry.get("sha256"):
            mismatches.append(f"changed:{entry.get('path')}")
    if mismatches:
        raise BackupError(
            "BACKUP_INVALID",
            "备份文件校验失败。",
            422,
            details={"mismatches": mismatches[:20], "mismatchCount": len(mismatches)},
        )

    facts = _database_facts(database_file)
    if facts["integrity"] != "ok":
        raise BackupError(
            "BACKUP_INVALID", "备份数据库未通过完整性检查。", 422,
            details={"integrity": facts["integrity"]},
        )
    consistency = _consistency_report(database_file, artifact)
    if not consistency["consistent"]:
        # Restoring this would spread the mismatch into the live installation.
        raise BackupError(
            "BACKUP_INCONSISTENT",
            "备份中的资料与数据库记录不一致，已拒绝恢复。",
            422,
            details=consistency,
        )
    return {
        "manifest": manifest,
        "manifestSha256": _sha256_bytes(manifest_path.read_bytes()),
        "databaseFacts": facts,
        "consistency": consistency,
        "fileCount": len(manifest.get("files") or []),
    }


def inspect_backup(
    snapshot_id: str,
    *,
    db_path: Path | str | None = None,
    backup_root: Path | str | None = None,
) -> dict[str, Any]:
    """Verify an artifact without touching the live installation (read-only)."""
    identifier = _require_snapshot_id(snapshot_id)
    database_file, data_root = _resolve(db_path)
    artifact = _artifact_dir(
        identifier,
        database_file=database_file,
        data_root=data_root,
        backup_root=backup_root,
    )
    verified = _verify_artifact(artifact)
    manifest = verified["manifest"]
    return {
        "snapshotId": identifier,
        "artifactPath": str(artifact),
        "formatVersion": manifest.get("formatVersion"),
        "createdAt": manifest.get("createdAt"),
        "fileCount": verified["fileCount"],
        "totalBytes": manifest.get("totalBytes"),
        "consistent": verified["consistency"]["consistent"],
        "documents": verified["consistency"]["documents"],
        "schemaVersions": verified["databaseFacts"]["schemaVersions"],
        "verified": True,
    }


# ---------------------------------------------------------------------------
# Restore
# ---------------------------------------------------------------------------


def _pending_restore(data_root: Path) -> list[Path]:
    return sorted(
        path for path in data_root.iterdir()
        if path.is_dir() and path.name.startswith(RESTORE_PREVIOUS_PREFIX)
    )


def restore_backup(
    snapshot_id: str,
    *,
    confirm: bool = False,
    db_path: Path | str | None = None,
    backup_root: Path | str | None = None,
) -> dict[str, Any]:
    """Replace the live database and file resources with a verified snapshot."""
    identifier = _require_snapshot_id(snapshot_id)
    if not confirm:
        raise BackupError(
            "INVALID_RESTORE_REQUEST",
            "恢复会替换当前数据，需要显式确认。",
            422,
        )
    database_file, data_root = _resolve(db_path)
    artifact = _artifact_dir(
        identifier,
        database_file=database_file,
        data_root=data_root,
        backup_root=backup_root,
    )
    verified = _verify_artifact(artifact)

    pending = _pending_restore(data_root)
    if pending:
        # A previous restore died between its two renames. Refuse to guess.
        raise BackupError(
            "BACKUP_RESTORE_PENDING",
            "上一次恢复未完成，请先按 ROLLBACK.json 处理残留目录。",
            409,
            details={"pendingDirs": [str(path) for path in pending]},
        )

    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    staging = data_root / f"{RESTORE_STAGING_PREFIX}{stamp}"
    previous = data_root / f"{RESTORE_PREVIOUS_PREFIX}{stamp}"
    try:
        # 1. Stage the artifact next to the data root (same filesystem).
        (staging / "index").mkdir(parents=True)
        shutil.copy2(artifact / DB_RELPATH, staging / DB_RELPATH)
        if (artifact / "documents").is_dir():
            shutil.copytree(artifact / "documents", staging / "documents")
        # 2. Keep a consistent copy of what is live now, plus what to put back.
        (previous / "index").mkdir(parents=True)
        if database_file.is_file():
            repo.copy_database(database_file, previous / DB_RELPATH)
        _write_json(
            previous / ROLLBACK_NAME,
            {
                "createdAt": _now(),
                "restoredFrom": identifier,
                "databasePath": str(database_file),
                "documentsPath": str(data_root / "documents"),
                "previousDatabase": (previous / DB_RELPATH).as_posix(),
                "previousDocuments": (previous / "documents").as_posix(),
                "instructions": (
                    "Copy previousDatabase over databasePath and move previousDocuments "
                    "back to documentsPath to undo the interrupted restore."
                ),
            },
        )
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        shutil.rmtree(previous, ignore_errors=True)
        raise

    live_documents = data_root / "documents"
    staged_documents = staging / "documents"
    try:
        # 3. Publish the files first: rename aside, rename in (both atomic).
        if live_documents.exists():
            os.replace(live_documents, previous / "documents")
        if staged_documents.is_dir():
            os.replace(staged_documents, live_documents)
        # 4. Then commit the database, atomically for SQLite.
        if database_file.is_file():
            repo.copy_database(staging / DB_RELPATH, database_file)
        else:
            os.replace(staging / DB_RELPATH, database_file)
        # 5. Migrate the restored database forward (startup-time work, not a GET).
        storage_database.init_database(database_file)
    except BaseException as exc:
        problems = _rollback(
            database_file=database_file,
            data_root=data_root,
            previous=previous,
        )
        if problems:
            raise BackupError(
                "BACKUP_RESTORE_FAILED",
                "恢复失败且自动回滚未完成，请按 ROLLBACK.json 手动恢复。",
                500,
                details={"problems": problems, "previousDir": str(previous)},
            ) from exc
        # The rollback succeeded: the pre-restore copy is no longer needed, and
        # leaving it would trip the pending-restore guard on the next attempt.
        shutil.rmtree(previous, ignore_errors=True)
        raise BackupError(
            "BACKUP_RESTORE_FAILED",
            "恢复失败，已回滚到恢复前的状态。",
            500,
            details={"cause": f"{type(exc).__name__}: {exc}"},
        ) from exc
    finally:
        shutil.rmtree(staging, ignore_errors=True)

    shutil.rmtree(previous, ignore_errors=True)
    return {
        "snapshotId": identifier,
        "restoredFrom": str(artifact),
        "documents": verified["consistency"]["documents"],
        "schemaVersions": verified["databaseFacts"]["schemaVersions"],
        "migratedTo": _database_facts(database_file)["schemaVersions"],
    }


def _rollback(*, database_file: Path, data_root: Path, previous: Path) -> list[str]:
    """Put the previous database and documents back; report what failed."""
    problems: list[str] = []
    previous_db = previous / DB_RELPATH
    if previous_db.is_file():
        try:
            repo.copy_database(previous_db, database_file)
        except Exception as exc:  # noqa: BLE001 - reported, not swallowed
            problems.append(f"database rollback failed: {type(exc).__name__}: {exc}")
    previous_documents = previous / "documents"
    live_documents = data_root / "documents"
    if previous_documents.is_dir():
        try:
            if live_documents.exists():
                os.replace(live_documents, previous / "documents.failed")
            os.replace(previous_documents, live_documents)
        except OSError as exc:
            problems.append(f"documents rollback failed: {type(exc).__name__}: {exc}")
    return problems


__all__ = [
    "BackupError",
    "create_backup",
    "default_db_path",
    "inspect_backup",
    "list_backups",
    "restore_backup",
]
