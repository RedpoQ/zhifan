"""Inventory, exclusion rules, resource copying, and manifest verification for offline backups."""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import stat
from pathlib import Path
from typing import Any

from app import version as app_version
from app.services import backup_service
from app.services.backup_anchor import source_anchor_mismatches
from app.services.backup_service import BackupError
from app.storage import backup_repository as backup_repo

DEFAULT_EXCLUDED_CATEGORIES = (
    "api_keys",
    "secrets.json",
    "agent-providers",
    "logs",
    "temp_files",
    "sqlite_transient_journals",
)
_EXCLUDED_DIR_NAMES = frozenset({"logs", "agent-providers", "__pycache__", ".git"})
_EXCLUDED_FILE_NAMES = frozenset(
    {"secrets.json", ".env", ".zhifan-backup.lock", ".DS_Store", "zhifan-desktop.log"}
)
_EXCLUDED_FILE_SUFFIXES = (".log", ".tmp", ".key", ".secret", ".pem", "-wal", "-shm", "-journal")


def version_identity() -> dict[str, Any]:
    info = app_version.get_version()
    return {
        "appVersion": info["version"],
        "displayVersion": info["display_version"],
        "channel": info["channel"],
        "formatVersion": backup_service.FORMAT_VERSION,
    }


def is_link(path: Path) -> bool:
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    return bool(reparse_flag and (getattr(st, "st_file_attributes", 0) & reparse_flag))


def is_excluded_dir(name: str) -> bool:
    return (
        name in _EXCLUDED_DIR_NAMES
        or name.startswith((".restore-staging-", ".restore-previous-"))
        or name.endswith(".tmp")
    )


def is_excluded_file(name: str) -> bool:
    return name in _EXCLUDED_FILE_NAMES or name.endswith(_EXCLUDED_FILE_SUFFIXES)


def scan_config_exclusions(config_dir: Path | None) -> list[str]:
    if config_dir is None or not config_dir.is_dir():
        return []
    excluded: list[str] = []
    for current, dirnames, filenames in os.walk(config_dir, followlinks=False):
        current_path = Path(current)
        kept_dirs: list[str] = []
        for name in sorted(dirnames):
            candidate = current_path / name
            rel = f"config:{candidate.relative_to(config_dir).as_posix()}"
            if name in {"agent-providers", "logs"}:
                excluded.append(rel)
            elif not is_link(candidate):
                kept_dirs.append(name)
        dirnames[:] = kept_dirs
        for name in sorted(filenames):
            candidate = current_path / name
            rel = f"config:{candidate.relative_to(config_dir).as_posix()}"
            if is_excluded_file(name):
                excluded.append(rel)
            elif name == "config.json":
                excluded.append(f"{rel} (credentials/api_key excluded)")
    return excluded


def walk_resources(
    source_root: Path,
    *,
    copy_to: Path | None = None,
) -> tuple[list[dict[str, Any]], list[str], list[dict[str, str]]]:
    files: list[dict[str, Any]] = []
    excluded: list[str] = []
    rejected: list[dict[str, str]] = []

    for resource_dir in backup_service.FILE_RESOURCE_DIRS:
        source_base = source_root / resource_dir
        target_base = None if copy_to is None else copy_to / resource_dir
        if target_base is not None:
            target_base.mkdir(parents=True, exist_ok=True)
        if not source_base.exists():
            continue
        if is_link(source_base):
            rejected.append({"path": resource_dir, "kind": "directory"})
            continue

        for current, dirnames, filenames in os.walk(source_base, followlinks=False):
            current_path = Path(current)
            kept_dirs: list[str] = []
            for name in sorted(dirnames):
                candidate = current_path / name
                rel = candidate.relative_to(source_root).as_posix()
                if is_link(candidate):
                    rejected.append({"path": rel, "kind": "directory"})
                elif is_excluded_dir(name):
                    excluded.append(rel)
                else:
                    kept_dirs.append(name)
            dirnames[:] = kept_dirs

            for name in sorted(filenames):
                candidate = current_path / name
                rel = candidate.relative_to(source_root).as_posix()
                if is_link(candidate):
                    rejected.append({"path": rel, "kind": "file"})
                elif is_excluded_file(name):
                    excluded.append(rel)
                else:
                    target_file = candidate
                    if target_base is not None:
                        target_file = target_base / candidate.relative_to(source_base)
                        target_file.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(candidate, target_file)
                    files.append(
                        {
                            "path": rel,
                            "bytes": target_file.stat().st_size,
                            "sha256": backup_repo.file_sha256(target_file),
                        }
                    )
    return files, sorted(set(excluded)), rejected


def inventory_data_root(
    data_dir: Path | str, *, config_dir: Path | str | None = None
) -> dict[str, Any]:
    """Read-only inventory of database tables, resource files, exclusions, and version."""
    data_root = Path(data_dir).resolve()
    db_path = data_root / backup_service.DB_RELPATH
    resolved_config = Path(config_dir).resolve() if config_dir is not None else None

    db_info: dict[str, Any] = {"present": db_path.is_file(), "path": str(db_path)}
    included_tables: list[str] = []
    schema_versions: list[str] = []
    if db_path.is_file():
        snap = backup_repo.inspect_sqlite_snapshot(db_path)
        included_tables = list(snap["tables"])
        schema_versions = list(snap["schemaVersions"])
        db_info.update(
            {
                "bytes": db_path.stat().st_size,
                "sha256": backup_repo.file_sha256(db_path),
                "integrity": snap["integrity"],
                "foreignKeyViolations": snap["foreignKeyViolations"],
                "tableCounts": snap["tableCounts"],
            }
        )

    included_files, excluded_paths, rejected_links = walk_resources(data_root)
    excluded_paths = sorted(set(excluded_paths) | set(scan_config_exclusions(resolved_config)))
    return {
        "dataRoot": str(data_root),
        "versionIdentity": version_identity(),
        "schemaVersions": schema_versions,
        "scope": {
            "included": [backup_service.DB_RELPATH.as_posix(), *backup_service.FILE_RESOURCE_DIRS],
            "excludedDefaults": list(DEFAULT_EXCLUDED_CATEGORIES),
        },
        "database": db_info,
        "includedTables": included_tables,
        "includedFiles": included_files,
        "fileCount": len(included_files),
        "totalBytes": sum(item["bytes"] for item in included_files),
        "excludedPaths": excluded_paths,
        "rejectedLinks": rejected_links,
    }


def consistency_summary(
    *,
    db_snap: dict[str, Any],
    data_root: Path,
    archived_paths: set[str],
    rejected_links: list[dict[str, str]],
) -> dict[str, Any]:
    docs_base = data_root / "documents"
    dir_ids = (
        sorted(p.name for p in docs_base.iterdir() if not is_link(p) and p.is_dir())
        if docs_base.exists() and not is_link(docs_base) and docs_base.is_dir()
        else []
    )
    db_ids = set(db_snap["documentIds"])
    dir_set = set(dir_ids)
    missing_dirs = sorted(db_ids - dir_set)
    orphan_dirs = sorted(dir_set - db_ids)
    foreign_paths: list[str] = []
    missing_sources: list[str] = []
    resolved_root = data_root.resolve()
    for raw_path in db_snap["documentFilePaths"]:
        try:
            rel_path = Path(raw_path).resolve().relative_to(resolved_root)
        except (ValueError, OSError):
            foreign_paths.append(raw_path)
            continue
        if not rel_path.parts or rel_path.parts[0] not in backup_service.FILE_RESOURCE_DIRS:
            foreign_paths.append(raw_path)
            continue
        rel = rel_path.as_posix()
        if rel not in archived_paths:
            missing_sources.append(rel)

    rows_match_dirs = not missing_dirs and not orphan_dirs
    consistent = (
        rows_match_dirs
        and db_snap["integrity"] == "ok"
        and db_snap["foreignKeyViolations"] == 0
        and not foreign_paths
        and not missing_sources
        and not rejected_links
    )
    return {
        "documentRowsMatchDirs": rows_match_dirs,
        "missingDocumentDirs": missing_dirs,
        "orphanDocumentDirs": orphan_dirs,
        "foreignPaths": foreign_paths,
        "missingSourceFiles": missing_sources,
        "consistent": consistent,
    }


def source_anchor(db_snap: dict[str, Any], data_root: Path) -> list[dict[str, Any]]:
    resolved_root = data_root.resolve()
    anchor: list[dict[str, Any]] = []
    for doc_id, raw_path in zip(db_snap["documentIds"], db_snap["documentFilePaths"], strict=False):
        path_obj = Path(raw_path)
        sha = (
            backup_repo.file_sha256(path_obj)
            if path_obj.exists() and not is_link(path_obj) and path_obj.is_file()
            else None
        )
        try:
            rel = path_obj.resolve().relative_to(resolved_root).as_posix()
        except (ValueError, OSError):
            rel = raw_path
        anchor.append({"documentId": doc_id, "path": rel, "sha256": sha})
    return anchor


def validate_format_version(manifest: dict[str, Any]) -> int:
    version = manifest.get("formatVersion")
    if (
        isinstance(version, bool)
        or not isinstance(version, int)
        or version < 1
        or version > backup_service.FORMAT_VERSION
    ):
        raise BackupError(
            "BACKUP_UNSUPPORTED",
            "该备份格式版本不受当前程序支持。",
            422,
            details={"formatVersion": version, "supported": backup_service.FORMAT_VERSION},
        )
    return version


def verify_manifest_and_hashes(artifact: Path) -> dict[str, Any]:
    if not artifact.exists() or is_link(artifact) or not artifact.is_dir():
        raise BackupError(
            "BACKUP_NOT_FOUND",
            "找不到指定的备份目录。",
            404,
            details={"artifactPath": str(artifact)},
        )
    manifest_path = artifact / backup_service.MANIFEST_NAME
    if not manifest_path.is_file() or is_link(manifest_path):
        raise BackupError("BACKUP_INVALID", "备份缺少 manifest.json。", 422)
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BackupError("BACKUP_INVALID", "备份清单无法解析。", 422) from exc
    if not isinstance(manifest, dict):
        raise BackupError("BACKUP_INVALID", "备份清单根结构无效。", 422)

    validate_format_version(manifest)
    if not isinstance(manifest.get("dataRoot"), str) or not manifest["dataRoot"].strip():
        raise BackupError("BACKUP_INVALID", "备份清单缺少 dataRoot 字段。", 422)

    db_entry = manifest.get("database")
    if not isinstance(db_entry, dict):
        raise BackupError("BACKUP_INVALID", "备份清单缺少数据库元数据。", 422)
    db_rel = db_entry.get("path")
    if not isinstance(db_rel, str) or not db_rel.strip():
        raise BackupError("BACKUP_INVALID", "备份清单缺少 database.path 字段。", 422)
    resolved_artifact = artifact.resolve()
    db_file = (artifact / db_rel).resolve()
    if not db_file.is_relative_to(resolved_artifact) or is_link(artifact / db_rel) or not db_file.is_file():
        raise BackupError("BACKUP_INVALID", "备份缺少数据库文件。", 422)
    if backup_repo.file_sha256(db_file) != db_entry.get("sha256"):
        raise BackupError("BACKUP_INVALID", "备份数据库校验和不一致。", 422)

    files_raw = manifest.get("files")
    if not isinstance(files_raw, list):
        raise BackupError("BACKUP_INVALID", "备份清单 files 列表无效。", 422)

    mismatches: list[str] = []
    listed_paths: set[str] = set()
    for entry in files_raw:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            raise BackupError("BACKUP_INVALID", "备份文件条目无效。", 422)
        rel = entry["path"]
        raw_target = artifact / rel
        if is_link(raw_target):
            raise BackupError("BACKUP_INVALID", "备份内含非法的符号链接。", 422, details={"path": rel})
        target = raw_target.resolve()
        if not target.is_relative_to(resolved_artifact):
            raise BackupError("BACKUP_INVALID", "备份路径越界。", 422, details={"path": rel})
        listed_paths.add(rel)
        if not target.is_file():
            mismatches.append(f"missing:{rel}")
        elif backup_repo.file_sha256(target) != entry.get("sha256"):
            mismatches.append(f"changed:{rel}")

    actual_paths: set[str] = set()
    for resource_dir in backup_service.FILE_RESOURCE_DIRS:
        base = artifact / resource_dir
        if base.exists():
            if is_link(base):
                raise BackupError("BACKUP_INVALID", "备份目录含非法符号链接。", 422, details={"path": resource_dir})
            for current, dirnames, filenames in os.walk(base, followlinks=False):
                current_path = Path(current)
                for name in [*dirnames, *filenames]:
                    cand = current_path / name
                    if is_link(cand):
                        raise BackupError(
                            "BACKUP_INVALID",
                            "备份内含非法的符号链接。",
                            422,
                            details={"path": cand.relative_to(artifact).as_posix()},
                        )
                for name in filenames:
                    actual_paths.add((current_path / name).relative_to(artifact).as_posix())
    mismatches.extend(f"unlisted:{rel}" for rel in sorted(actual_paths - listed_paths))
    rejected_paths = {
        str(entry.get("path"))
        for entry in (manifest.get("rejectedLinks") or [])
        if isinstance(entry, dict)
    }
    try:
        sources = backup_service.document_sources(
            db_file, source_root=Path(manifest["dataRoot"]), artifact_root=artifact
        )
    except sqlite3.DatabaseError as exc:
        raise BackupError("BACKUP_INVALID", f"备份数据库无法读取: {exc}", 422) from exc
    mismatches.extend(
        f"missing:{path}"
        for path in sources["missing"]
        if path not in rejected_paths and f"missing:{path}" not in mismatches
    )
    mismatches.extend(
        source_anchor_mismatches(
            manifest,
            artifact,
            rejected=rejected_paths,
            required_paths=[
                path for path in sources["present"] if path not in rejected_paths
            ],
        )
    )
    if mismatches:
        raise BackupError(
            "BACKUP_INVALID",
            "备份文件完整性校验失败。",
            422,
            details={"mismatches": mismatches[:20], "mismatchCount": len(mismatches)},
        )
    return manifest
