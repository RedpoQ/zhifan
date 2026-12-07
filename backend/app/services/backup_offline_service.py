"""Offline consistent backup, isolated pre-restore verification, and atomic recovery."""
from __future__ import annotations

import errno
import json
import os
import re
import shutil
import sqlite3
import tempfile
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterator

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows: the msvcrt branch below runs
    fcntl = None  # type: ignore[assignment]

try:
    import msvcrt
except ImportError:  # pragma: no cover - POSIX: the fcntl branch above runs
    msvcrt = None  # type: ignore[assignment]

from app.services import backup_offline_scope as scope_mod
from app.services import backup_service
from app.services.backup_offline_scope import (
    DEFAULT_EXCLUDED_CATEGORIES,
    inventory_data_root,
)
from app.services.backup_service import BackupError
from app.storage import backup_repository as backup_repo
from app.storage import database as storage_database
from app.storage import migrations

_SNAPSHOT_ID_RE = re.compile(r"^backup_\d{8}T\d{6}_[0-9a-f]{8}$")
_LOCK_FILENAME = ".zhifan-backup.lock"
_LOCK_CONFLICTS = (errno.EACCES, errno.EAGAIN, getattr(errno, "EWOULDBLOCK", 1), getattr(errno, "EDEADLK", 1), getattr(errno, "EDEADLOCK", 1))
_ROLLBACK_FILENAME = backup_service.ROLLBACK_NAME

__all__ = ["DEFAULT_EXCLUDED_CATEGORIES", "create_offline_backup", "inventory_data_root",
           "offline_maintenance_lock", "recover_interrupted_restore", "restore_offline_backup", "verify_offline_backup"]  # noqa: E501


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _snapshot_id() -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    return f"backup_{stamp}_{uuid.uuid4().hex[:8]}"


def _resolve_root_and_db(
    *, data_dir: Path | str | None = None, db_path: Path | str | None = None
) -> tuple[Path, Path]:
    if db_path is not None:
        resolved_db = Path(db_path).resolve()
        return storage_database.infer_data_dir_from_db_path(resolved_db), resolved_db
    if data_dir is not None:
        resolved_root = Path(data_dir).resolve()
        return resolved_root, resolved_root / backup_service.DB_RELPATH
    resolved_db = backup_service.default_db_path().resolve()
    return storage_database.infer_data_dir_from_db_path(resolved_db), resolved_db


def _resolve_backup_root(data_root: Path, backup_root: Path | str | None) -> Path:
    if backup_root is not None:
        return Path(backup_root).resolve()
    return data_root / backup_service.BACKUPS_DIRNAME


def _validate_snapshot_id(snapshot_id: str) -> str:
    if not isinstance(snapshot_id, str) or not _SNAPSHOT_ID_RE.fullmatch(snapshot_id):
        raise BackupError(
            "INVALID_BACKUP_ID",
            "备份标识格式无效。",
            400,
            details={"snapshotId": snapshot_id},
        )
    return snapshot_id


def _map_io_error(exc: OSError, operation: str, *, details: dict[str, Any] | None = None) -> BackupError:
    payload = dict(details or {})
    payload["operation"] = operation
    payload["errno"] = exc.errno
    if exc.errno in (errno.ENOSPC, errno.EDQUOT):
        return BackupError(
            "BACKUP_NO_SPACE",
            "磁盘空间不足，离线备份或恢复未完成。",
            507,
            details=payload,
        )
    return BackupError(
        "BACKUP_IO_ERROR",
        f"离线备份或恢复发生文件系统错误: {exc}",
        500,
        details=payload,
    )


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


@contextmanager
def offline_maintenance_lock(
    data_root: Path, db_path: Path, *, allow_corrupt_target: bool = False
) -> Iterator[None]:
    """Acquire an exclusive data-root lock and verify no live SQLite writer is active."""
    data_root.mkdir(parents=True, exist_ok=True)
    with _data_root_lock(data_root / _LOCK_FILENAME):
        try:
            writable = backup_repo.probe_write_lock(db_path)
        except sqlite3.DatabaseError as exc:
            lowered = str(exc).lower()
            if allow_corrupt_target and (
                "not a database" in lowered or "malformed" in lowered or "corrupt" in lowered
            ):
                writable = True
            else:
                raise BackupError(
                    "BACKUP_INVALID",
                    f"目标数据库无法打开或已损坏: {exc}",
                    422,
                    details={"dbPath": str(db_path)},
                ) from exc
        if not writable:
            raise BackupError(
                "BACKUP_WRITER_ACTIVE",
                "检测到写入进程仍在运行，请先停止全部写入进程后再执行离线备份或恢复。",
                409,
                details={"dbPath": str(db_path)},
            )
        yield


def _busy_error(lock_path: Path) -> BackupError:
    return BackupError("BACKUP_BUSY", "已有离线备份或恢复操作正在进行，请稍后重试。",
                       409, details={"lockPath": str(lock_path)})


@contextmanager
def _data_root_lock(lock_path: Path) -> Iterator[None]:
    """Hold the data root exclusively; a second operation gets BACKUP_BUSY.

    ``flock`` and ``msvcrt.locking`` are OS locks owned by an open handle: exclusive by
    construction, and dropped by the kernel when the holder dies, so a crashed backup
    never leaves the data root locked. The old ``if fcntl is not None`` skipped all of it
    on Windows — the platform this ships on — and let a backup and a restore rewrite the
    same database. With neither primitive the lock file is created atomically instead
    (``O_CREAT | O_EXCL``), though that one outlives a killed holder.
    """
    if fcntl is not None or msvcrt is not None:
        handle = lock_path.open("a+b")
        try:
            if fcntl is not None:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            else:
                # _locking counts from the current position: byte 0 for every holder.
                handle.seek(0, os.SEEK_END)
                if handle.tell() == 0:
                    handle.write(b"\0")
                    handle.flush()
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            handle.close()
            if exc.errno not in _LOCK_CONFLICTS:
                raise
            raise _busy_error(lock_path) from exc
        try:
            yield
        finally:
            if fcntl is not None:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            else:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            handle.close()
        return
    try:
        descriptor = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
    except FileExistsError as exc:
        raise _busy_error(lock_path) from exc
    except OSError as exc:
        raise _map_io_error(exc, "acquire_lock") from exc
    os.write(descriptor, json.dumps({"pid": os.getpid(), "startedAt": _utc_now()}).encode())
    os.close(descriptor)
    try:
        yield
    finally:
        lock_path.unlink(missing_ok=True)


def create_offline_backup(
    *,
    data_dir: Path | str | None = None,
    db_path: Path | str | None = None,
    backup_root: Path | str | None = None,
) -> dict[str, Any]:
    """Create a writer-exclusive offline snapshot with explicit scope and hashes."""
    data_root, resolved_db = _resolve_root_and_db(data_dir=data_dir, db_path=db_path)
    if not resolved_db.is_file():
        raise BackupError(
            "BACKUP_DB_MISSING",
            "找不到数据库文件，无法创建离线备份。",
            404,
            details={"dbPath": str(resolved_db)},
        )
    target_backup_root = _resolve_backup_root(data_root, backup_root)
    snapshot_id = _snapshot_id()
    staging = target_backup_root / f".staging-{snapshot_id}"
    artifact = target_backup_root / snapshot_id

    with offline_maintenance_lock(data_root, resolved_db, allow_corrupt_target=False):
        target_backup_root.mkdir(parents=True, exist_ok=True)
        staging.mkdir(parents=True, exist_ok=False)
        try:
            staged_db = staging / backup_service.DB_RELPATH
            backup_repo.copy_database(resolved_db, staged_db)
            db_snap = backup_repo.inspect_sqlite_snapshot(staged_db, immutable=True)
            if db_snap["integrity"] != "ok":
                raise BackupError(
                    "BACKUP_INVALID",
                    "源数据库完整性校验未通过。",
                    422,
                    details={"integrity": db_snap["integrity"]},
                )

            files, excluded_entries, rejected_links = scope_mod.walk_resources(data_root, copy_to=staging)
            consistency = scope_mod.consistency_summary(
                db_snap=db_snap,
                data_root=data_root,
                archived_paths={item["path"] for item in files},
                rejected_links=rejected_links,
            )
            if not consistency["documentRowsMatchDirs"]:
                # Such a snapshot is one no restore can use.
                raise BackupError(
                    "BACKUP_INCONSISTENT",
                    "资料目录与数据库记录不一致，已放弃本次离线备份。",
                    422,
                    details=consistency,
                )
            created_at = _utc_now()
            db_sha = backup_repo.file_sha256(staged_db)
            db_bytes = staged_db.stat().st_size
            # The verdict of the checks `verify_offline_backup` runs, never a constant.
            # `consistent` stays stricter: a path outside this root makes a snapshot
            # untransportable, not unusable.
            verified = db_snap["integrity"] == "ok" and not db_snap["foreignKeyViolations"]
            ver_identity = scope_mod.version_identity()
            total_bytes = db_bytes + sum(item["bytes"] for item in files)
            manifest = {
                "formatVersion": backup_service.FORMAT_VERSION,
                "backupMode": "offline",
                "snapshotId": snapshot_id,
                "createdAt": created_at,
                "dataRoot": str(data_root),
                "versionIdentity": ver_identity,
                "scope": {
                    "included": [backup_service.DB_RELPATH.as_posix(), *backup_service.FILE_RESOURCE_DIRS],
                    "excludedDefaults": list(DEFAULT_EXCLUDED_CATEGORIES),
                },
                "excludedEntries": excluded_entries,
                "schemaVersions": db_snap["schemaVersions"],
                "sourceAnchor": scope_mod.source_anchor(db_snap, data_root),
                "database": {
                    "path": backup_service.DB_RELPATH.as_posix(),
                    "sha256": db_sha,
                    "bytes": db_bytes,
                    "schemaVersions": db_snap["schemaVersions"],
                    "integrity": db_snap["integrity"],
                    "foreignKeyViolations": db_snap["foreignKeyViolations"],
                    "tableCount": len(db_snap["tables"]),
                },
                "files": files,
                "fileCount": len(files),
                "totalBytes": total_bytes,
                "consistency": consistency,
                "rejectedLinks": rejected_links,
            }
            manifest_path = staging / backup_service.MANIFEST_NAME
            _write_json(manifest_path, manifest)
            manifest_sha = backup_repo.file_sha256(manifest_path)

            os.replace(staging, artifact)
        except BackupError:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        except OSError as exc:
            shutil.rmtree(staging, ignore_errors=True)
            raise _map_io_error(exc, "create_offline_backup", details={"snapshotId": snapshot_id}) from exc
        except Exception:
            shutil.rmtree(staging, ignore_errors=True)
            raise

        try:
            with storage_database.connection(resolved_db) as conn:
                conn.execute("BEGIN IMMEDIATE;")
                if not backup_repo.has_table(conn, "backups"):
                    raise BackupError(
                        "BACKUP_LEDGER_FAILED",
                        "数据库缺少 backups 账本表，无法登记离线备份。",
                        500,
                        details={"snapshotId": snapshot_id},
                    )
                backup_repo.insert_backup(
                    conn,
                    id=snapshot_id,
                    created_at=created_at,
                    format_version=backup_service.FORMAT_VERSION,
                    artifact_path=str(artifact),
                    database_sha256=db_sha,
                    manifest_sha256=manifest_sha,
                    file_count=manifest["fileCount"],
                    total_bytes=total_bytes,
                )
        except BackupError:
            shutil.rmtree(artifact, ignore_errors=True)
            raise
        except OSError as exc:
            shutil.rmtree(artifact, ignore_errors=True)
            raise _map_io_error(exc, "record_backup_ledger", details={"snapshotId": snapshot_id}) from exc
        except Exception as exc:
            shutil.rmtree(artifact, ignore_errors=True)
            raise BackupError(
                "BACKUP_LEDGER_FAILED",
                f"备份账本写入失败: {exc}",
                500,
                details={"snapshotId": snapshot_id},
            ) from exc

    return {
        "snapshotId": snapshot_id,
        "artifactPath": str(artifact),
        "createdAt": created_at,
        "backupMode": "offline",
        "versionIdentity": ver_identity,
        "fileCount": manifest["fileCount"],
        "totalBytes": total_bytes,
        "excludedCount": len(excluded_entries),
        "verified": verified,
        "consistent": consistency["consistent"],
    }


def _isolated_validate_and_upgrade(
    artifact: Path, manifest: dict[str, Any], isolated_root: Path
) -> dict[str, Any]:
    db_entry = manifest["database"]
    artifact_db = artifact / str(db_entry["path"])
    iso_db = isolated_root / backup_service.DB_RELPATH
    iso_db.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(artifact_db, iso_db)
    for resource_dir in backup_service.FILE_RESOURCE_DIRS:
        src_dir = artifact / resource_dir
        dst_dir = isolated_root / resource_dir
        if src_dir.is_dir():
            shutil.copytree(src_dir, dst_dir, symlinks=False)
        else:
            dst_dir.mkdir(parents=True, exist_ok=True)

    try:
        before_snap = backup_repo.inspect_sqlite_snapshot(iso_db, immutable=True)
    except sqlite3.DatabaseError as exc:
        raise BackupError(
            "BACKUP_INVALID",
            f"备份数据库已损坏或不是有效的 SQLite 文件: {exc}",
            422,
        ) from exc

    if before_snap["integrity"] != "ok":
        raise BackupError(
            "BACKUP_INVALID",
            "备份数据库完整性检查失败。",
            422,
            details={"integrity": before_snap["integrity"]},
        )
    if before_snap["foreignKeyViolations"] > 0:
        raise BackupError(
            "BACKUP_FOREIGN_KEYS",
            "备份数据库存在外键引用破坏，已拒绝恢复。",
            422,
            details={"foreignKeyViolations": before_snap["foreignKeyViolations"]},
        )

    known_versions = {migrations.BASELINE_VERSION, *(m.version for m in migrations.registered())}
    versions_before = list(before_snap["schemaVersions"])
    if not versions_before:
        raise BackupError(
            "BACKUP_VERSION_INCOMPATIBLE",
            "备份数据库缺少迁移账本记录，无法验证版本兼容性。",
            422,
        )
    unknown_versions = sorted(set(versions_before) - known_versions)
    if unknown_versions:
        raise BackupError(
            "BACKUP_VERSION_INCOMPATIBLE",
            "备份包含当前程序无法识别的更高版本数据库迁移，请升级软件后再恢复。",
            422,
            details={"unknownVersions": unknown_versions},
        )

    requires_migration = set(versions_before) != known_versions
    try:
        storage_database.init_database(iso_db)
        after_snap = backup_repo.inspect_sqlite_snapshot(iso_db, immutable=True)
    except migrations.LedgerDrift as exc:
        raise BackupError(
            "BACKUP_VERSION_INCOMPATIBLE",
            f"备份迁移校验和与当前版本不兼容: {exc}",
            422,
        ) from exc
    except (migrations.MigrationFailed, sqlite3.DatabaseError) as exc:
        raise BackupError(
            "BACKUP_MIGRATION_FAILED",
            f"备份在隔离目录预迁移失败，未改动目标数据: {exc}",
            422,
        ) from exc

    if after_snap["integrity"] != "ok":
        raise BackupError("BACKUP_INVALID", "隔离预迁移后数据库完整性检查失败。", 422)
    if after_snap["foreignKeyViolations"] > 0:
        raise BackupError(
            "BACKUP_FOREIGN_KEYS",
            "隔离预迁移后发现外键违例，未改动目标数据。",
            422,
            details={"foreignKeyViolations": after_snap["foreignKeyViolations"]},
        )

    docs_base = isolated_root / "documents"
    dir_ids = {
        p.name
        for p in docs_base.iterdir()
        if not scope_mod.is_link(p) and p.is_dir()
    }
    return {
        "schemaVersionsBefore": versions_before,
        "schemaVersionsAfter": after_snap["schemaVersions"],
        "requiresMigration": requires_migration,
        "tableCount": len(after_snap["tables"]),
        "foreignKeyViolations": after_snap["foreignKeyViolations"],
        "documentRowsMatchDirs": set(after_snap["documentIds"]) == dir_ids,
    }


def verify_offline_backup(
    snapshot_id: str,
    *,
    data_dir: Path | str | None = None,
    db_path: Path | str | None = None,
    backup_root: Path | str | None = None,
) -> dict[str, Any]:
    """Verify backup hashes, integrity, FKs, and migration compatibility in an isolated dir."""
    valid_id = _validate_snapshot_id(snapshot_id)
    data_root, _resolved_db = _resolve_root_and_db(data_dir=data_dir, db_path=db_path)
    target_backup_root = _resolve_backup_root(data_root, backup_root)
    artifact = target_backup_root / valid_id

    manifest = scope_mod.verify_manifest_and_hashes(artifact)
    with tempfile.TemporaryDirectory(prefix="zhifan-backup-verify-") as temp_dir:
        iso_report = _isolated_validate_and_upgrade(artifact, manifest, Path(temp_dir))

    return {
        "snapshotId": valid_id,
        "artifactPath": str(artifact),
        "verified": True,
        "compatible": True,
        "versionIdentity": manifest.get("versionIdentity"),
        "schemaVersionsBefore": iso_report["schemaVersionsBefore"],
        "schemaVersionsAfter": iso_report["schemaVersionsAfter"],
        "requiresMigration": iso_report["requiresMigration"],
        "tableCount": iso_report["tableCount"],
        "fileCount": manifest.get("fileCount", 0),
        "documentRowsMatchDirs": iso_report["documentRowsMatchDirs"],
    }


def read_rollback_record(
    path: Path, *, data_root: Path, database_file: Path
) -> dict[str, bool]:
    """Read a ``ROLLBACK.json``, refusing anything that is not the shape it was written in.

    The expected shape is exactly `backup_service.build_rollback_record`'s, so both restore
    paths agree by construction; a misread record deletes a live database.
    """
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BackupError("BACKUP_INVALID", f"恢复回退清单 {_ROLLBACK_FILENAME} 无法读取: {exc}", 422) from exc
    expected = backup_service.build_rollback_record(snapshot_id="", data_root=data_root, database_file=database_file)["existedBefore"]
    existed = payload.get("existedBefore") if isinstance(payload, dict) else None
    shape_ok = (isinstance(payload, dict)
                and payload.get("formatVersion") == backup_service.ROLLBACK_FORMAT_VERSION
                and Path(str(payload.get("dataRoot"))).resolve() == Path(data_root).resolve()
                and isinstance(existed, dict) and set(existed) == set(expected)
                and all(isinstance(value, bool) for value in existed.values()))
    if not shape_ok:
        raise BackupError("BACKUP_INVALID", f"恢复回退清单 {_ROLLBACK_FILENAME} 与当前数据布局不一致，拒绝猜测。",
                          422, details={"expectedPaths": sorted(expected)})
    return dict(existed)


def _pending_previous_dirs(data_root: Path) -> list[Path]:
    if not data_root.is_dir():
        return []
    return sorted(
        path
        for path in data_root.iterdir()
        if path.is_dir() and path.name.startswith(".restore-previous-")
    )


def _remove_transient_sqlite_files(db_path: Path) -> None:
    for suffix in ("-wal", "-shm", "-journal"):
        side = Path(f"{db_path}{suffix}")
        if side.exists():
            side.unlink()


def _replace_database(source_db: Path, target_db: Path) -> None:
    """Put ``source_db``'s content at ``target_db`` without ever removing it first.

    ``copy_database`` writes page by page, so copying straight into the live file means an
    interruption leaves a half-written database where a working one used to be. Swapping
    in a copy built beside it with ``os.replace`` (atomic on one filesystem) keeps the
    invariant that decides whether a failed restore is survivable: the live path always
    names a complete database, the old one or the new one. Stale sqlite sidecars go just
    before the swap (an earlier journal would corrupt another file), and a temporary file
    left by a killed copy is swept here, under the maintenance lock.
    """
    target_db.parent.mkdir(parents=True, exist_ok=True)
    for stale in target_db.parent.glob(f".{target_db.name}.*.tmp"):
        stale.unlink(missing_ok=True)
    staged = target_db.with_name(f".{target_db.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        backup_repo.copy_database(source_db, staged)
        _remove_transient_sqlite_files(target_db)
        os.replace(staged, target_db)
    except BaseException:
        staged.unlink(missing_ok=True)
        raise


def _rollback_target(
    *,
    data_root: Path,
    target_db: Path,
    previous_dir: Path,
    existed_before: dict[str, Any],
) -> list[str]:
    residue: list[str] = []
    db_key = backup_service.DB_RELPATH.as_posix()
    try:
        prev_db = previous_dir / backup_service.DB_RELPATH
        if not existed_before[db_key]:
            # No database before the attempt: putting the state back means removing it.
            _remove_transient_sqlite_files(target_db)
            if target_db.exists():
                target_db.unlink()
        elif prev_db.is_file():
            _replace_database(prev_db, target_db)
    except (OSError, sqlite3.Error) as exc:
        residue.append(f"database:{exc}")

    for resource_dir in backup_service.FILE_RESOURCE_DIRS:
        live_dir = data_root / resource_dir
        prev_res = previous_dir / resource_dir
        try:
            if not existed_before[resource_dir]:
                if live_dir.exists():
                    shutil.rmtree(live_dir)
            elif prev_res.is_dir():
                if live_dir.exists():
                    shutil.rmtree(live_dir)
                os.replace(prev_res, live_dir)
        except OSError as exc:
            residue.append(f"{resource_dir}:{exc}")

    if not residue:
        shutil.rmtree(previous_dir, ignore_errors=True)
    return residue


def _commit_target_swap(
    *,
    data_root: Path,
    target_db: Path,
    staging_dir: Path,
    previous_dir: Path,
) -> None:
    if target_db.is_file():
        prev_db = previous_dir / backup_service.DB_RELPATH
        # Copy before touching sidecars so uncheckpointed WAL state lands in prev_db, then
        # publish atomically: an interrupted copy leaves prev_db absent, not truncated.
        _replace_database(target_db, prev_db)
    else:
        _remove_transient_sqlite_files(target_db)

    for resource_dir in backup_service.FILE_RESOURCE_DIRS:
        live_dir = data_root / resource_dir
        if live_dir.exists():
            os.replace(live_dir, previous_dir / resource_dir)

    for resource_dir in backup_service.FILE_RESOURCE_DIRS:
        staged_dir = staging_dir / resource_dir
        live_dir = data_root / resource_dir
        if staged_dir.is_dir():
            os.replace(staged_dir, live_dir)
        else:
            live_dir.mkdir(parents=True, exist_ok=True)

    staged_db = staging_dir / backup_service.DB_RELPATH
    _replace_database(staged_db, target_db)

    snap = backup_repo.inspect_sqlite_snapshot(target_db, immutable=True)
    if snap["integrity"] != "ok" or snap["foreignKeyViolations"] > 0:
        raise BackupError("BACKUP_INVALID", "恢复写入后数据库验证未通过。", 500)


def restore_offline_backup(
    snapshot_id: str,
    *,
    confirm: bool = False,
    data_dir: Path | str | None = None,
    db_path: Path | str | None = None,
    backup_root: Path | str | None = None,
) -> dict[str, Any]:
    """Verify backup in isolation and restore offline after stopping all writers."""
    if not confirm:
        raise BackupError(
            "BACKUP_CONFIRM_REQUIRED",
            "离线恢复会替换目标数据目录，请显式确认（--confirm / confirm=True）。",
            400,
        )

    valid_id = _validate_snapshot_id(snapshot_id)
    data_root, target_db = _resolve_root_and_db(data_dir=data_dir, db_path=db_path)
    target_backup_root = _resolve_backup_root(data_root, backup_root)
    artifact = target_backup_root / valid_id

    if _pending_previous_dirs(data_root):
        raise BackupError(
            "BACKUP_RESTORE_PENDING",
            "检测到上次未完成的恢复残留（.restore-previous-*），请先执行 recover 回退。",
            409,
        )

    manifest = scope_mod.verify_manifest_and_hashes(artifact)
    if manifest.get("rejectedLinks"):
        raise BackupError(
            "BACKUP_INVALID",
            "备份包含被拒绝的符号链接记录，拒绝恢复。",
            422,
        )

    with tempfile.TemporaryDirectory(prefix="zhifan-restore-stage-") as iso_tmp:
        iso_root = Path(iso_tmp)
        iso_report = _isolated_validate_and_upgrade(artifact, manifest, iso_root)
        if not iso_report["documentRowsMatchDirs"]:
            raise BackupError(
                "BACKUP_INVALID",
                "备份中的文档记录与文档目录不一致，拒绝恢复。",
                422,
            )

        with offline_maintenance_lock(data_root, target_db, allow_corrupt_target=True):
            if _pending_previous_dirs(data_root):
                raise BackupError(
                    "BACKUP_RESTORE_PENDING",
                    "检测到未完成的恢复残留，请先执行 recover。",
                    409,
                )
            token = f"{valid_id}_{uuid.uuid4().hex[:8]}"
            staging_dir = data_root / f".restore-staging-{token}"
            previous_dir = data_root / f".restore-previous-{token}"
            try:
                shutil.copytree(iso_root, staging_dir)
                previous_dir.mkdir(parents=True, exist_ok=False)
                # Written and used from the same dict: recovery reads what this wrote.
                rollback_record = backup_service.build_rollback_record(
                    snapshot_id=valid_id,
                    data_root=data_root,
                    database_file=target_db,
                )
                existed_before = rollback_record["existedBefore"]
                _write_json(previous_dir / _ROLLBACK_FILENAME, rollback_record)
            except OSError as exc:
                shutil.rmtree(staging_dir, ignore_errors=True)
                shutil.rmtree(previous_dir, ignore_errors=True)
                raise _map_io_error(exc, "stage_restore", details={"snapshotId": valid_id}) from exc

            try:
                _commit_target_swap(
                    data_root=data_root,
                    target_db=target_db,
                    staging_dir=staging_dir,
                    previous_dir=previous_dir,
                )
            except Exception as exc:
                shutil.rmtree(staging_dir, ignore_errors=True)
                residue = _rollback_target(
                    data_root=data_root,
                    target_db=target_db,
                    previous_dir=previous_dir,
                    existed_before=existed_before,
                )
                rolled_back = len(residue) == 0
                if isinstance(exc, OSError) and exc.errno in (errno.ENOSPC, errno.EDQUOT):
                    raise BackupError(
                        "BACKUP_NO_SPACE",
                        "磁盘空间不足，离线恢复已回退。",
                        507,
                        details={"rolledBack": rolled_back, "residue": residue},
                    ) from exc
                raise BackupError(
                    "BACKUP_RESTORE_FAILED",
                    f"离线恢复失败，已{'完成回退' if rolled_back else '尝试回退（存在残留）'}: {exc}",
                    500,
                    details={"rolledBack": rolled_back, "residue": residue},
                ) from exc
            except BaseException:
                shutil.rmtree(staging_dir, ignore_errors=True)
                _rollback_target(
                    data_root=data_root,
                    target_db=target_db,
                    previous_dir=previous_dir,
                    existed_before=existed_before,
                )
                raise

            shutil.rmtree(staging_dir, ignore_errors=True)
            shutil.rmtree(previous_dir, ignore_errors=True)

    return {
        "snapshotId": valid_id,
        "dataRoot": str(data_root),
        "verified": True,
        "requiresMigration": iso_report["requiresMigration"],
        "schemaVersions": iso_report["schemaVersionsAfter"],
        "tableCount": iso_report["tableCount"],
        "fileCount": manifest.get("fileCount", 0),
    }


def recover_interrupted_restore(
    *, data_dir: Path | str | None = None, db_path: Path | str | None = None
) -> dict[str, Any]:
    """Recover an interrupted offline restore from .restore-previous-* + ROLLBACK.json."""
    data_root, target_db = _resolve_root_and_db(data_dir=data_dir, db_path=db_path)
    pending = _pending_previous_dirs(data_root)
    if not pending:
        return {"recovered": False, "reason": "no_pending_restore", "dataRoot": str(data_root)}

    recovered_names: list[str] = []
    with offline_maintenance_lock(data_root, target_db, allow_corrupt_target=True):
        pending = _pending_previous_dirs(data_root)
        for previous_dir in reversed(pending):
            rollback_path = previous_dir / _ROLLBACK_FILENAME
            if not rollback_path.is_file():
                raise BackupError(
                    "BACKUP_INVALID",
                    f"恢复残留目录缺少 {_ROLLBACK_FILENAME}，拒绝猜测历史状态。",
                    422,
                    details={"previousDir": previous_dir.name},
                )
            # One shared reader, so the online restore's record is read here too, and a
            # shape it cannot check is refused — reading a missing key as "it was not
            # there" is how a recovery deletes a live database.
            existed_before = read_rollback_record(
                rollback_path, data_root=data_root, database_file=target_db
            )
            residue = _rollback_target(
                data_root=data_root,
                target_db=target_db,
                previous_dir=previous_dir,
                existed_before=existed_before,
            )
            if residue:
                raise BackupError(
                    "BACKUP_RECOVER_FAILED",
                    "崩溃恢复后仍有残留项。",
                    500,
                    details={"residue": residue, "previousDir": previous_dir.name},
                )
            recovered_names.append(previous_dir.name)

        for staging in data_root.glob(".restore-staging-*"):
            if staging.is_dir():
                shutil.rmtree(staging, ignore_errors=True)
    return {"recovered": True, "dataRoot": str(data_root), "recoveredFrom": recovered_names[-1]}
