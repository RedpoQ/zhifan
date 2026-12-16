"""Online restore of a published backup artifact into the data root owning a database.

Contract: `docs/ARCHITECTURE_CONTRACT.md` §6 and the #713 owner ruling. This module
owns the restore write path; `backup_service` owns creation, listing, inspection and
the shared artifact/ledger rules, and `backup_offline_service` keeps its own offline
CLI path.

Order of operations, and why:

1. **Refuse before touching anything** — confirmation required, snapshot id valid,
   artifact verified (manifest shape, every hash, `integrity_check`,
   documents↔directories, no foreign-key violations, and no reported problem at all:
   an unverified snapshot is refused 422 `BACKUP_UNVERIFIED`), schema versions known
   to this program, no pending `.restore-previous-*` residue. Every refusal here
   leaves the data root byte-for-byte unchanged.
2. **Take the shared maintenance lock** (`backup_service.maintenance_lock`): the data
   root is held exclusively for the swap and the database is probed with an immediate
   write transaction, so a running writer answers `BACKUP_WRITER_ACTIVE` (409) and a
   concurrent backup/restore answers `BACKUP_BUSY` (409) instead of copying under it.
3. **Stage** the artifact next to the data root (same filesystem), rewrite
   `documents.file_path` in the staged database from the artifact's recorded
   `dataRoot` to this install's data root, and keep a consistent copy of the live
   database plus a `ROLLBACK.json` naming what existed before.
4. **Publish** the file-resource directories and then the database by atomic rename
   (a consistent copy built beside the live file), then run startup migrations.
5. **Roll back** on any failure in steps 3–4, including "there was nothing there
   before", and report any residue instead of claiming a rollback that did not happen.

Only a restore writes `documents.file_path` here; reads never rebase or repair.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import uuid
from collections.abc import Mapping
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.services import backup_service
from app.services.backup_service import (
    DB_RELPATH,
    FILE_RESOURCE_DIRS,
    FK_SAMPLE_LIMIT,
    RESTORE_PREVIOUS_PREFIX,
    RESTORE_STAGING_PREFIX,
    ROLLBACK_NAME,
    SPACE_ERRORS,
    BackupError,
    build_rollback_record,
)
from app.storage import (
    backup_repository as repo,
    database as storage_database,
    migrations,
)

__all__ = ["restore_backup", "restore_backup_in_sandbox"]

CONFIRM_REQUIRED_CODE = "BACKUP_CONFIRM_REQUIRED"


def _sandbox_path_is_allowed(path: Path | str) -> bool:
    candidate = Path(path)
    if not candidate.is_absolute() or ".." in candidate.parts:
        return False
    resolved = candidate.resolve()
    temporary_root = Path(tempfile.gettempdir()).resolve()
    evidence_root = Path(__file__).resolve().parents[3] / ".logs" / "backup-verify"
    allowed_roots = (temporary_root, evidence_root.resolve())
    return any(
        resolved != root and resolved.is_relative_to(root) for root in allowed_roots
    )


def _require_sandbox_restore_paths(
    *, db_path: Path | str | None, backup_root: Path | str | None
) -> None:
    database_file, data_root = backup_service.resolve_paths(db_path)
    source_root = backup_service.backup_root_path(data_root, backup_root)
    if not _sandbox_path_is_allowed(database_file) or not _sandbox_path_is_allowed(
        source_root
    ):
        raise BackupError(
            "BACKUP_RESTORE_REFUSED",
            "沙箱恢复只允许在系统临时目录或备份验证沙箱内执行。",
            403,
            details={
                "databasePath": str(database_file),
                "backupRoot": str(source_root),
            },
        )


def _pending_restore(data_root: Path) -> list[Path]:
    if not data_root.is_dir():
        return []
    return sorted(
        path
        for path in data_root.iterdir()
        if path.is_dir() and path.name.startswith(RESTORE_PREVIOUS_PREFIX)
    )


def _known_versions() -> set[str]:
    return {migrations.BASELINE_VERSION, *(m.version for m in migrations.registered())}


def _require_compatible_versions(verified: Mapping[str, Any]) -> list[str]:
    """Refuse a backup whose schema ledger this program cannot run against."""
    versions = [
        str(value) for value in verified["databaseFacts"]["schemaVersions"] or []
    ]
    if not versions:
        raise BackupError(
            "BACKUP_VERSION_INCOMPATIBLE",
            "备份数据库缺少迁移账本记录，无法验证版本兼容性。",
            422,
        )
    unknown = sorted(set(versions) - _known_versions())
    if unknown:
        raise BackupError(
            "BACKUP_VERSION_INCOMPATIBLE",
            "备份包含当前程序无法识别的更高版本数据库迁移，请升级软件后再恢复。",
            422,
            details={"unknownVersions": unknown},
        )
    return versions


def _rebased_path(
    raw_path: str,
    *,
    source_root: Path | None,
    target_root: Path,
    document_id: str,
    captured: set[str],
) -> str | None:
    """The same source path expressed under ``target_root``, or None to leave it.

    Prefers the artifact's recorded data root. Without one (an older artifact), the
    path is only rebased when its captured ``documents/<id>/...`` tail is named by
    the manifest, so a foreign absolute path is never invented into this root.
    """
    path = Path(raw_path)
    relative: Path | None = None
    if source_root is not None:
        try:
            candidate = path.resolve().relative_to(source_root.resolve())
        except (OSError, ValueError):
            candidate = None
        if (
            candidate is not None
            and candidate.parts
            and candidate.parts[0] in FILE_RESOURCE_DIRS
        ):
            relative = candidate
    if relative is None:
        parts = path.parts
        for index, part in enumerate(parts):
            if (
                part == "documents"
                and index + 1 < len(parts)
                and parts[index + 1] == document_id
            ):
                tail = Path(*parts[index:])
                if tail.as_posix() in captured:
                    relative = tail
                break
    if relative is None:
        return None
    return str(target_root / relative)


def _rebase_document_paths(
    db_file: Path, manifest: Mapping[str, Any], *, target_root: Path
) -> list[dict[str, str]]:
    """Rewrite the staged database's absolute source paths for this data root.

    The restored database is a copy, so this runs before it is published: a crash
    never leaves a half-rebased live database. ``documents.file_path`` is the only
    column rewritten, and rows outside the backup's data root (or already under the
    target root) are left alone.
    """
    raw_root = manifest.get("dataRoot")
    source_root = (
        Path(raw_root) if isinstance(raw_root, str) and raw_root.strip() else None
    )
    captured = {
        str(entry.get("path"))
        for entry in (manifest.get("files") or [])
        if isinstance(entry, Mapping) and entry.get("path") is not None
    }
    rewrites: list[dict[str, str]] = []
    with storage_database.connection(db_file) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        for document_id, raw_path in repo.document_file_paths(conn):
            new_path = _rebased_path(
                raw_path,
                source_root=source_root,
                target_root=target_root,
                document_id=document_id,
                captured=captured,
            )
            if new_path is None or new_path == raw_path:
                continue
            repo.update_document_file_path(
                conn, document_id=document_id, file_path=new_path
            )
            rewrites.append(
                {"documentId": document_id, "from": raw_path, "to": new_path}
            )
        conn.commit()
    return rewrites


def _remove_sqlite_sidecars(db_file: Path) -> None:
    for suffix in ("-wal", "-shm", "-journal"):
        side = Path(f"{db_file}{suffix}")
        if side.exists():
            side.unlink()


def _publish_database(staged_db: Path, database_file: Path) -> None:
    """Publish ``staged_db`` at ``database_file`` without ever truncating it first.

    ``copy_database`` writes page by page, so copying straight over the live file
    means an interruption leaves a half-written database where a working one used to
    be. Building the copy beside the live file and swapping it with ``os.replace``
    (atomic on one filesystem) keeps the invariant that decides whether a failed
    restore is survivable: the live path always names a complete database. Reading
    through SQLite's backup API (instead of moving the staged file) also carries
    any write-ahead log frames the staged copy still holds.
    """
    database_file.parent.mkdir(parents=True, exist_ok=True)
    token = uuid.uuid4().hex[:8]
    temporary = database_file.with_name(f".{database_file.name}.{token}.tmp")
    try:
        repo.copy_database(staged_db, temporary)
        _remove_sqlite_sidecars(database_file)
        os.replace(temporary, database_file)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _rollback(
    *,
    database_file: Path,
    data_root: Path,
    previous: Path,
    existed_before: Mapping[str, bool],
) -> list[str]:
    """Put the previous state back, including "nothing was here"; report failures.

    Restoring only what `previous/` holds is not enough: when the live database
    or a resource directory did not exist before the attempt, the half-restored
    one has to be removed, otherwise the installation is neither the old state
    nor the new one.
    """
    problems: list[str] = []
    db_relpath = DB_RELPATH.as_posix()
    previous_db = previous / DB_RELPATH
    try:
        if previous_db.is_file():
            _publish_database(previous_db, database_file)
        elif not existed_before.get(db_relpath, True) and database_file.is_file():
            _remove_sqlite_sidecars(database_file)
            database_file.unlink()
    except Exception as exc:
        problems.append(f"database rollback failed: {type(exc).__name__}: {exc}")
    for directory in FILE_RESOURCE_DIRS:
        previous_dir = previous / directory
        live = data_root / directory
        try:
            if previous_dir.is_dir():
                if live.exists():
                    os.replace(live, previous / f"{directory}.failed")
                os.replace(previous_dir, live)
            elif not existed_before.get(directory, True) and live.exists():
                shutil.rmtree(live)
        except OSError as exc:
            problems.append(f"{directory} rollback failed: {type(exc).__name__}: {exc}")
    return problems


def _restore(
    snapshot_id: str,
    *,
    confirm: bool,
    db_path: Path | str | None,
    backup_root: Path | str | None,
) -> dict[str, Any]:
    identifier = backup_service.require_snapshot_id(snapshot_id)
    if not confirm:
        raise BackupError(
            CONFIRM_REQUIRED_CODE,
            "恢复会覆盖当前数据，需要显式确认。",
            400,
        )
    database_file, data_root = backup_service.resolve_paths(db_path)
    artifact = backup_service.artifact_dir(
        identifier,
        database_file=database_file,
        data_root=data_root,
        backup_root=backup_root,
    )
    verified = backup_service.verify_artifact(artifact)

    violations = verified["databaseFacts"]["foreignKeyViolations"]
    if violations:
        raise BackupError(
            "BACKUP_FOREIGN_KEYS",
            "备份数据库存在外键引用违规，已拒绝恢复，当前数据未被改动。",
            422,
            details={
                "violations": violations,
                "samples": verified["databaseFacts"]["foreignKeyViolationSamples"],
                "sampleLimit": FK_SAMPLE_LIMIT,
            },
        )
    _require_compatible_versions(verified)
    if not verified["verified"]:
        raise BackupError(
            "BACKUP_UNVERIFIED",
            "备份未通过完整性核对，已拒绝恢复，当前数据未被改动。",
            422,
            details={
                "problems": verified["problems"],
                "problemCount": len(verified["problems"]),
            },
        )

    pending = _pending_restore(data_root)
    if pending:
        raise BackupError(
            "BACKUP_RESTORE_PENDING",
            "上一次恢复未完成，请先按 ROLLBACK.json 处理残留目录。",
            409,
            details={"pendingDirs": [str(path) for path in pending]},
        )

    with backup_service.maintenance_lock(
        data_root, database_file, allow_corrupt_target=True
    ):
        pending = _pending_restore(data_root)
        if pending:
            raise BackupError(
                "BACKUP_RESTORE_PENDING",
                "上一次恢复未完成，请先按 ROLLBACK.json 处理残留目录。",
                409,
                details={"pendingDirs": [str(path) for path in pending]},
            )

        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
        token = uuid.uuid4().hex[:8]
        staging = data_root / f"{RESTORE_STAGING_PREFIX}{stamp}-{token}"
        previous = data_root / f"{RESTORE_PREVIOUS_PREFIX}{stamp}-{token}"
        db_relpath = DB_RELPATH.as_posix()
        rollback_record = build_rollback_record(
            snapshot_id=identifier, data_root=data_root, database_file=database_file
        )
        existed_before = rollback_record["existedBefore"]
        try:
            (staging / "index").mkdir(parents=True)
            shutil.copy2(artifact / DB_RELPATH, staging / DB_RELPATH)
            for directory in FILE_RESOURCE_DIRS:
                if (artifact / directory).is_dir():
                    shutil.copytree(artifact / directory, staging / directory)
            rewrites = _rebase_document_paths(
                staging / DB_RELPATH, verified["manifest"], target_root=data_root
            )
            (previous / "index").mkdir(parents=True)
            if database_file.is_file():
                repo.copy_database(database_file, previous / DB_RELPATH)
            backup_service.write_json(previous / ROLLBACK_NAME, rollback_record)
        except OSError as exc:
            shutil.rmtree(staging, ignore_errors=True)
            shutil.rmtree(previous, ignore_errors=True)
            raise backup_service.as_disk_error(exc, operation="restore") from exc
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            shutil.rmtree(previous, ignore_errors=True)
            raise

        try:
            for directory in FILE_RESOURCE_DIRS:
                live = data_root / directory
                staged = staging / directory
                if live.exists():
                    os.replace(live, previous / directory)
                if staged.is_dir():
                    os.replace(staged, live)
            _publish_database(staging / DB_RELPATH, database_file)
            storage_database.init_database(database_file)
        except BaseException as exc:
            problems = _rollback(
                database_file=database_file,
                data_root=data_root,
                previous=previous,
                existed_before=existed_before,
            )
            if problems:
                residue = [
                    str(path)
                    for path, key in (
                        (database_file, db_relpath),
                        *(
                            (data_root / directory, directory)
                            for directory in FILE_RESOURCE_DIRS
                        ),
                    )
                    if path.exists() and not existed_before.get(key, True)
                ]
                raise BackupError(
                    "BACKUP_RESTORE_FAILED",
                    "恢复失败且自动回滚未完成，请按 ROLLBACK.json 手动恢复。",
                    500,
                    details={
                        "problems": problems,
                        "previousDir": str(previous),
                        "residue": residue,
                    },
                ) from exc
            shutil.rmtree(previous, ignore_errors=True)
            if not existed_before.get(db_relpath, True) and not database_file.exists():
                with suppress(OSError):
                    database_file.parent.rmdir()
            if isinstance(exc, migrations.LedgerDrift):
                raise BackupError(
                    "BACKUP_VERSION_INCOMPATIBLE",
                    "备份数据库的迁移账本与当前程序不兼容，已回滚到恢复前状态。",
                    422,
                    details={
                        "cause": f"{type(exc).__name__}: {exc}",
                        "rolledBack": True,
                    },
                ) from exc
            if isinstance(exc, OSError) and exc.errno in SPACE_ERRORS:
                raise BackupError(
                    "BACKUP_NO_SPACE",
                    "磁盘空间不足，恢复已中止并回滚到恢复前的状态。",
                    507,
                    details={
                        "operation": "restore",
                        "errno": exc.errno,
                        "rolledBack": True,
                    },
                ) from exc
            raise BackupError(
                "BACKUP_RESTORE_FAILED",
                "恢复失败，已回滚到恢复前的状态。",
                500,
                details={"cause": f"{type(exc).__name__}: {exc}", "rolledBack": True},
            ) from exc
        finally:
            shutil.rmtree(staging, ignore_errors=True)

        shutil.rmtree(previous, ignore_errors=True)

    return {
        "snapshotId": identifier,
        "restoredFrom": str(artifact),
        "documents": verified["consistency"]["documents"],
        "schemaVersions": verified["databaseFacts"]["schemaVersions"],
        "migratedTo": backup_service.database_facts(database_file)["schemaVersions"],
        "rebasedDocumentPaths": len(rewrites),
        "verified": verified["verified"],
        "problems": verified["problems"],
    }


def restore_backup(
    snapshot_id: str,
    *,
    confirm: bool = False,
    db_path: Path | str | None = None,
    backup_root: Path | str | None = None,
) -> dict[str, Any]:
    """Restore a published backup into the data root that owns ``db_path``."""
    return _restore(
        snapshot_id, confirm=confirm, db_path=db_path, backup_root=backup_root
    )


def restore_backup_in_sandbox(
    snapshot_id: str,
    *,
    confirm: bool = False,
    db_path: Path | str | None = None,
    backup_root: Path | str | None = None,
) -> dict[str, Any]:
    """Restore only when both roots are confirmed disposable sandboxes.

    This service-layer check is authoritative; the CLI repeats it as an
    additional preflight before making its destination directory.
    """
    _require_sandbox_restore_paths(db_path=db_path, backup_root=backup_root)
    return _restore(
        snapshot_id, confirm=confirm, db_path=db_path, backup_root=backup_root
    )
