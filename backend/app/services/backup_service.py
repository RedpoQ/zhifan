"""Consistent backup and restore of the SQLite database plus its file resources.

Contract: `docs/ARCHITECTURE_CONTRACT.md` §6, implementation plan §5.6. Creation,
listing and inspection live here; the restore entry point is implemented in
`app/services/backup_restore_service.py` (owner of the write path) and reached
through `restore_backup` below.

A Zhifan installation is *two* stores — `index/zhifan.sqlite3` and the sidecar files
under `documents/<document_id>/` (plus the legacy `wrong_questions/` export directory)
— with no shared transaction: a backup is meaningful only if both are captured at one
instant, a restore only if both are put back together. Ordering rules (the
contract's "staging → atomic rename → then commit the row, cleaning the artifact"):

* **backup**: build the artifact in `.<id>.staging` on the same filesystem →
  `os.replace` to the final name → insert the ledger row; a failed insert removes the
  published directory, so `backups` never names a missing one.
* **restore**: verify the artifact (manifest, every hash, `integrity_check`,
  documents↔directories, schema version and foreign keys) → stage it next to the
  data root → rename every live file-resource directory aside and the staged ones
  in → commit the database with SQLite's backup API → rewrite `documents.file_path`
  for the target data root → run startup migrations. Any failure in that window puts
  the previous database and directories back before re-raising, including when there
  was nothing there before (`existedBefore` in `ROLLBACK.json`).

The snapshot covers `FILE_RESOURCE_DIRS` only, and a symlink or Windows junction
inside them is **refused rather than followed** — following one would copy a foreign
file into the backup; each refused entry is named in the manifest (`rejectedLinks`)
instead of disappearing. `consistent` describes the captured snapshot as a whole
(row↔directory set, every original file present, every path inside it captured);
`verified` is false whenever any problem was found, so a caller cannot mistake "the
manifest hashes match" for "this snapshot is usable". A restore is
refused when the snapshot cannot be trusted as a whole — manifest or database hash
mismatch, `integrity_check` not ok, `documentRowsMatchDirs` false (restoring would
spread a row/directory mismatch), or a non-empty `PRAGMA foreign_key_check`
(`BACKUP_FOREIGN_KEYS`: publishing a database that disagrees with itself would replace a
working installation with a broken one). Creation refuses that mismatch as well
(`BACKUP_INCONSISTENT`). An incomplete snapshot — a missing original file, or a path no
captured directory covers — is reported through `verified: false` and `problems` and
stays restorable: refusing it would lock a user out of the only backup they have.

Disk failures are domain errors: `ENOSPC`/`EDQUOT` becomes `BACKUP_NO_SPACE` (HTTP
507) and any other filesystem `OSError` becomes `BACKUP_IO_ERROR`, so the API never
answers a bare 500 without a code. Boundaries: no domain row is rewritten (no attempt,
revision, sealed version or document identity); reads are read-only and never write,
migrate or repair; nothing runs on a GET path. Known limits, stated plainly: a crash
*between* the renames leaves a `.<ts>.restore-previous` directory behind, and the next
restore refuses to run (`BACKUP_RESTORE_PENDING`) rather than guessing which half is
current; that directory's `ROLLBACK.json` names exactly what to put back — one shape,
built by `build_rollback_record`, so both restore paths act on each other's record and
anything else is refused instead of interpreted. A restore refuses while a live
writer holds the database (`BACKUP_WRITER_ACTIVE`) or another maintenance operation
holds the data-root lock (`BACKUP_BUSY`); a writer that starts inside the swap window
still loses its write, because the exclusion is an explicit lock, not a pause of the
whole application.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import uuid
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.services import os_file_lock
from app.storage import backup_repository as repo, database as storage_database
from app.storage.database import connection, readonly_connection

LOCK_FILENAME = ".zhifan-backup.lock"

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
#: Version of the ``ROLLBACK.json`` shape. Both restore implementations write and
#: read it through `build_rollback_record` / `read_rollback_record`, so the record
#: one of them leaves behind is always the record the other one understands.
ROLLBACK_FORMAT_VERSION = 1
#: Filesystem errnos that mean "the destination is out of room", not "a bug".
SPACE_ERRORS = frozenset({errno.ENOSPC, errno.EDQUOT})
#: How many foreign-key rows a refusal quotes before truncating.
FK_SAMPLE_LIMIT = 20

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


def resolve_paths(db_path: Path | str | None) -> tuple[Path, Path]:
    """Return ``(database_path, data_root)`` for this call."""
    resolved = Path(db_path) if db_path is not None else default_db_path()
    return resolved, storage_database.infer_data_dir_from_db_path(resolved)


def backup_root_path(data_root: Path, backup_root: Path | str | None) -> Path:
    return Path(backup_root) if backup_root is not None else data_root / BACKUPS_DIRNAME


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _new_snapshot_id(now: datetime | None = None) -> str:
    stamp = (now or datetime.now(UTC)).strftime("%Y%m%dT%H%M%S")
    return f"backup_{stamp}_{uuid.uuid4().hex[:8]}"


def require_snapshot_id(value: object) -> str:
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


def write_json(path: Path, payload: Mapping[str, Any]) -> None:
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
    with readonly_connection(db_file, immutable=True) as conn:  # artifact, no writer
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
    rows_match_dirs = not missing and not orphans
    return {
        # The narrow fact that decides whether a restore would spread a mismatch.
        "documentRowsMatchDirs": rows_match_dirs,
        "consistent": rows_match_dirs,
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


def build_rollback_record(
    *, snapshot_id: str, data_root: Path, database_file: Path
) -> dict[str, Any]:
    """The one ``ROLLBACK.json`` shape, whichever restore path writes it.

    Both restore paths write through here and the offline one validates the shape back,
    so a record left by one is a record the other acts on rather than interprets. Keys
    are data-root-relative, and the database is named by its real relative path: a
    record saying ``"database": true`` cannot be checked against a data root at all.
    """
    return {
        "formatVersion": ROLLBACK_FORMAT_VERSION,
        "snapshotId": snapshot_id,
        "startedAt": _now(),
        "dataRoot": str(data_root),
        "existedBefore": {
            DB_RELPATH.as_posix(): database_file.is_file(),
            **{name: (data_root / name).exists() for name in FILE_RESOURCE_DIRS},
        },
    }


def _relative_to(path: Path, root: Path) -> str | None:
    """``path`` relative to ``root`` as a posix string, or None when outside it."""
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return None


def _is_link(path: Path) -> bool:
    """Symlinks, and on Windows junctions, which ``is_symlink`` does not report.

    A link inside the data root is not part of this installation's files: its
    content lives somewhere else, so copying it would put a foreign file into the
    backup and a restore would publish it into the data root.
    """
    try:
        if path.is_symlink():
            return True
        attributes = path.stat(follow_symlinks=False).st_file_attributes
    except (OSError, AttributeError):
        return False
    return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def _copy_resource_tree(
    source: Path,
    target: Path,
    rejected: list[dict[str, str]],
    *,
    root: Path,
) -> None:
    """Copy one resource directory, refusing links instead of following them.

    ``os.walk(followlinks=False)`` never descends into a linked directory, but it
    still lists it, so the walk is where a link is both detected and recorded. A
    refused entry is named in the manifest rather than silently dropped: the
    backup then says what it does not contain.
    """
    target.mkdir(parents=True, exist_ok=True)
    for current, dirnames, filenames in os.walk(source, followlinks=False):
        current_path = Path(current)
        kept: list[str] = []
        for name in sorted(dirnames):
            candidate = current_path / name
            if _is_link(candidate):
                rejected.append(
                    {
                        "path": (candidate.relative_to(root)).as_posix(),
                        "kind": "directory",
                    }
                )
                continue
            kept.append(name)
        dirnames[:] = kept
        for name in sorted(filenames):
            candidate = current_path / name
            if _is_link(candidate):
                rejected.append(
                    {"path": (candidate.relative_to(root)).as_posix(), "kind": "file"}
                )
                continue
            destination = target / candidate.relative_to(source)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(candidate, destination)


def _document_sources(
    db_file: Path,
    *,
    source_root: Path,
    artifact_root: Path | None = None,
) -> dict[str, Any]:
    """Where each document's original file is, relative to the root it came from.

    ``source_root`` is the data root the rows were written against (recorded in
    the manifest as ``dataRoot``); ``artifact_root`` is where the files were
    captured. Passing ``artifact_root`` answers "what does the snapshot actually
    contain", omitting it answers "what does the live installation have" — the
    two answers are compared to detect a file that changed between the database
    snapshot and the copy.

    Only paths under a captured resource directory count: a path outside them is
    reported as ``uncovered`` rather than silently treated as present.
    """
    with readonly_connection(db_file) as conn:
        rows = conn.execute("SELECT id, file_path FROM documents ORDER BY id;").fetchall()
    present: dict[str, str] = {}
    missing: list[str] = []
    uncovered: list[str] = []
    for _document_id, file_path in rows:
        path = Path(str(file_path))
        relative = _relative_to(path, source_root)
        if relative is None:
            continue
        if relative.split("/")[0] not in FILE_RESOURCE_DIRS:
            uncovered.append(relative)
            continue
        candidate = artifact_root / relative if artifact_root is not None else path
        if candidate.is_file():
            present[relative] = _sha256_file(candidate)
        else:
            missing.append(relative)
    return {
        "present": present,
        "missing": sorted(missing),
        "uncovered": sorted(uncovered),
    }


def as_disk_error(exc: OSError, *, operation: str) -> BackupError:
    """Turn a filesystem failure into a domain error that carries a code."""
    if exc.errno in SPACE_ERRORS:
        return BackupError(
            "BACKUP_NO_SPACE",
            "磁盘空间不足，操作已中止，未留下部分结果。",
            507,
            details={"operation": operation, "errno": exc.errno},
        )
    return BackupError(
        "BACKUP_IO_ERROR",
        "读写本地文件失败，操作已中止。",
        500,
        details={"operation": operation, "errno": exc.errno, "reason": str(exc)},
    )


@contextmanager
def maintenance_lock(
    data_root: Path, db_path: Path, *, allow_corrupt_target: bool = False
) -> Iterator[None]:
    """Hold the data root exclusively and verify no live SQLite writer is active.

    The online restore, the offline backup and the offline restore all take this
    one lock, so a second maintenance operation anywhere is refused with
    ``BACKUP_BUSY`` while another process holds it. Inside the lock the database
    is probed with an immediate write transaction; a live writer turns the
    operation into ``BACKUP_WRITER_ACTIVE`` instead of copying under it.
    """
    data_root.mkdir(parents=True, exist_ok=True)
    lock_path = data_root / LOCK_FILENAME
    try:
        claim = os_file_lock.ExclusiveFileLock.acquire(lock_path)
    except os_file_lock.FileLockBusy as exc:
        raise BackupError(
            "BACKUP_BUSY", "已有离线备份或恢复操作正在进行，请稍后重试。",
            409, details={"lockPath": str(lock_path)},
        ) from exc
    except OSError as exc:
        raise as_disk_error(exc, operation="acquire_lock") from exc
    try:
        try:
            writable = repo.probe_write_lock(db_path)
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
    finally:
        claim.release()


def database_facts(db_file: Path, *, immutable: bool = False) -> dict[str, Any]:
    with readonly_connection(db_file, immutable=immutable) as conn:
        integrity = repo.integrity_check(conn)
        violations = repo.foreign_key_violations(conn)
        versions = repo.applied_schema_versions(conn)
    return {
        "integrity": integrity,
        "foreignKeyViolations": len(violations),
        # A count says "something is wrong"; the samples say what, which is what
        # a refusal has to show to be actionable. Truncated, never unbounded.
        "foreignKeyViolationSamples": [list(row) for row in violations[:FK_SAMPLE_LIMIT]],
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
    database_file, data_root = resolve_paths(db_path)
    if not database_file.is_file():
        raise BackupError(
            "SOURCE_UNAVAILABLE", "数据库不存在，无法备份。", 409,
            details={"databasePath": str(database_file)},
        )
    root = backup_root_path(data_root, backup_root)
    root.mkdir(parents=True, exist_ok=True)

    snapshot_id = _new_snapshot_id()
    staging = root / f"{STAGING_PREFIX}{snapshot_id}.staging"
    published = root / snapshot_id
    created_at = _now()

    try:
        staging.mkdir(parents=False)
        (staging / DB_RELPATH.parent).mkdir()
        # 0. Anchor the original files *before* the database snapshot. A file that
        #    changes between these two reads is a torn cross-resource snapshot and
        #    is refused in step 3 instead of being published as if it were one
        #    instant.
        anchor = _document_sources(database_file, source_root=data_root)
        # 1. A consistent database copy (SQLite online backup, never a file copy).
        repo.copy_database(database_file, staging / DB_RELPATH)
        # 2. The file resources that the database rows reference. Links are
        #    refused and named, never followed.
        rejected: list[dict[str, str]] = []
        for directory in FILE_RESOURCE_DIRS:
            source = data_root / directory
            if source.is_dir():
                _copy_resource_tree(source, staging / directory, rejected, root=data_root)
        # 3. Verify the staged copy and describe it before publishing.
        facts = database_facts(staging / DB_RELPATH, immutable=True)
        if facts["integrity"] != "ok":
            raise BackupError(
                "BACKUP_FAILED",
                "数据库副本未通过完整性检查，已放弃本次备份。",
                500,
                details={"integrity": facts["integrity"]},
            )
        staged = _document_sources(
            staging / DB_RELPATH, source_root=data_root, artifact_root=staging
        )
        rejected_paths = {entry["path"] for entry in rejected}
        drifted = sorted(
            path
            for path, digest in anchor["present"].items()
            if path in staged["present"]
            and staged["present"][path] != digest
            and path not in rejected_paths
        )
        if drifted:
            # The database says one thing, the copied files say another: publishing
            # this would be a snapshot of two different moments.
            raise BackupError(
                "BACKUP_DRIFT",
                "备份期间原始资料发生变化，已放弃本次备份；请重试。",
                409,
                details={"changedFiles": drifted[:20], "changedFileCount": len(drifted)},
            )
        expected = set(anchor["present"]) | set(anchor["missing"])
        missing_sources = sorted(
            path
            for path in expected
            if path not in staged["present"] and path not in rejected_paths
        )
        consistency = _consistency_report(staging / DB_RELPATH, staging)
        consistency["missingSourceFiles"] = missing_sources
        consistency["uncoveredDocumentPaths"] = anchor["uncovered"]
        consistency["rejectedLinks"] = sorted(rejected_paths)
        consistency["consistent"] = (
            consistency["documentRowsMatchDirs"]
            and not missing_sources
            and not anchor["uncovered"]
        )
        if not consistency["documentRowsMatchDirs"]:
            # Publishing a snapshot whose rows and directories already disagree only
            # fills the backup list with an artifact a restore must refuse.
            raise BackupError(
                "BACKUP_INCONSISTENT",
                "资料目录与数据库记录不一致，已放弃本次备份。",
                422,
                details=consistency,
            )
        problems: list[dict[str, Any]] = []
        problems += [{"code": "BACKUP_MISSING_SOURCE", "path": p} for p in missing_sources]
        problems += [
            {"code": "BACKUP_UNCOVERED_PATH", "path": p} for p in anchor["uncovered"]
        ]
        if facts["foreignKeyViolations"]:
            problems.append(
                {
                    "code": "BACKUP_FOREIGN_KEYS",
                    "violations": facts["foreignKeyViolations"],
                }
            )
        files = _file_inventory(staging)
        database_sha256 = _sha256_file(staging / DB_RELPATH)
        database_bytes = (staging / DB_RELPATH).stat().st_size
        manifest = {
            "formatVersion": FORMAT_VERSION,
            "snapshotId": snapshot_id,
            "createdAt": created_at,
            # The root the rows were written against; without it a restore cannot
            # tell an artifact's file from a foreign one.
            "dataRoot": str(data_root),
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
            # What the snapshot claims about the original files it captured, so a
            # later verification can detect a database/file mismatch on its own.
            "sourceAnchor": anchor["present"],
            "rejectedLinks": rejected,
            "consistency": consistency,
            "problems": problems,
        }
        write_json(staging / MANIFEST_NAME, manifest)
        manifest_bytes = (staging / MANIFEST_NAME).read_bytes()
        # 4. Atomic publish on the same filesystem.
        os.replace(staging, published)
    except OSError as exc:
        shutil.rmtree(staging, ignore_errors=True)
        raise as_disk_error(exc, operation="backup") from exc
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
        "rejectedLinks": rejected,
        "missingSourceFiles": missing_sources,
        "problems": problems,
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
    database_file, data_root = resolve_paths(db_path)
    root = backup_root_path(data_root, backup_root)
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


def artifact_dir(
    snapshot_id: str,
    *,
    database_file: Path,
    data_root: Path,
    backup_root: Path | str | None,
) -> Path:
    root = backup_root_path(data_root, backup_root)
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


def verify_artifact(artifact: Path) -> dict[str, Any]:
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
    listed_paths: set[str] = set()
    for entry in manifest.get("files") or []:
        relative = str(entry.get("path") or "")
        path = artifact / relative
        listed_paths.add(relative)
        if not path.is_file():
            mismatches.append(f"missing:{relative}")
        elif _sha256_file(path) != entry.get("sha256"):
            mismatches.append(f"changed:{relative}")
    actual_paths = {entry["path"] for entry in _file_inventory(artifact)}
    mismatches.extend(f"unlisted:{path}" for path in sorted(actual_paths - listed_paths))
    if mismatches:
        raise BackupError(
            "BACKUP_INVALID",
            "备份文件校验失败。",
            422,
            details={"mismatches": mismatches[:20], "mismatchCount": len(mismatches)},
        )

    facts = database_facts(database_file, immutable=True)
    if facts["integrity"] != "ok":
        raise BackupError(
            "BACKUP_INVALID", "备份数据库未通过完整性检查。", 422,
            details={"integrity": facts["integrity"]},
        )
    consistency = _consistency_report(database_file, artifact)
    if not consistency["documentRowsMatchDirs"]:
        # Restoring this would spread the mismatch into the live installation.
        raise BackupError(
            "BACKUP_INCONSISTENT",
            "备份中的资料与数据库记录不一致，已拒绝恢复。",
            422,
            details=consistency,
        )

    # Everything below is a reason *not* to call this snapshot verified. Some of
    # them are only reported (a missing original file, an uncovered path: the
    # snapshot is incomplete but the rows still agree), and one is fatal to a
    # restore (foreign-key violations, refused in `restore_backup`).
    problems: list[dict[str, Any]] = []
    rejected = {
        str(entry.get("path")) for entry in (manifest.get("rejectedLinks") or [])
    }
    source_root_value = manifest.get("dataRoot")
    source_root = Path(source_root_value) if isinstance(source_root_value, str) else None
    if source_root is not None:
        sources = _document_sources(
            database_file, source_root=source_root, artifact_root=artifact
        )
        missing_sources = [path for path in sources["missing"] if path not in rejected]
        consistency["missingSourceFiles"] = missing_sources
        consistency["uncoveredDocumentPaths"] = sources["uncovered"]
        consistency["rejectedLinks"] = sorted(rejected)
        # `consistent` describes the captured snapshot, so a document whose
        # original file is not in it makes the snapshot inconsistent even though
        # the row/directory sets still match.
        consistency["consistent"] = (
            consistency["documentRowsMatchDirs"]
            and not missing_sources
            and not sources["uncovered"]
        )
        problems += [
            {"code": "BACKUP_MISSING_SOURCE", "path": path} for path in missing_sources
        ]
        problems += [
            {"code": "BACKUP_UNCOVERED_PATH", "path": path}
            for path in sources["uncovered"]
        ]
        # The anchor is the only fact that ties the database snapshot to the file
        # contents; without it a file from another moment looks like a valid one.
        anchor = manifest.get("sourceAnchor") or {}
        if isinstance(anchor, dict):
            for path, digest in sorted(anchor.items()):
                if path in rejected:
                    continue
                candidate = artifact / str(path)
                if candidate.is_file() and _sha256_file(candidate) != digest:
                    problems.append({"code": "BACKUP_DRIFT", "path": str(path)})
    else:
        # An artifact written before the manifest recorded its data root cannot be
        # checked against the rows' absolute paths; say so instead of claiming ok.
        problems.append({"code": "BACKUP_UNKNOWN_DATA_ROOT"})
    if facts["foreignKeyViolations"]:
        problems.append(
            {"code": "BACKUP_FOREIGN_KEYS", "violations": facts["foreignKeyViolations"]}
        )
    return {
        "manifest": manifest,
        "manifestSha256": _sha256_bytes(manifest_path.read_bytes()),
        "databaseFacts": facts,
        "consistency": consistency,
        "fileCount": len(manifest.get("files") or []),
        "verified": not problems,
        "problems": problems,
    }


def inspect_backup(
    snapshot_id: str,
    *,
    db_path: Path | str | None = None,
    backup_root: Path | str | None = None,
) -> dict[str, Any]:
    """Verify an artifact without touching the live installation (read-only)."""
    identifier = require_snapshot_id(snapshot_id)
    database_file, data_root = resolve_paths(db_path)
    artifact = artifact_dir(
        identifier,
        database_file=database_file,
        data_root=data_root,
        backup_root=backup_root,
    )
    verified = verify_artifact(artifact)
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
        "verified": verified["verified"],
        "problems": verified["problems"],
        "rejectedLinks": list(manifest.get("rejectedLinks") or []),
    }


def restore_backup(
    snapshot_id: str,
    *,
    confirm: bool = False,
    db_path: Path | str | None = None,
    backup_root: Path | str | None = None,
) -> dict[str, Any]:
    """Restore a published backup into the data root that owns ``db_path``."""
    from app.services import backup_restore_service

    return backup_restore_service.restore_backup(
        snapshot_id, confirm=confirm, db_path=db_path, backup_root=backup_root
    )


def _restore_backup_for_sandbox(
    snapshot_id: str,
    *,
    confirm: bool = False,
    db_path: Path | str | None = None,
    backup_root: Path | str | None = None,
) -> dict[str, Any]:
    """Retained sandbox entry: restore only inside a disposable temporary root."""
    from app.services import backup_restore_service

    return backup_restore_service.restore_backup_in_sandbox(
        snapshot_id, confirm=confirm, db_path=db_path, backup_root=backup_root
    )


__all__ = [
    "BackupError",
    "create_backup",
    "default_db_path",
    "inspect_backup",
    "list_backups",
    "restore_backup",
]
