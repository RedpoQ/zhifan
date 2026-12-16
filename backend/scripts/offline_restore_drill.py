"""Repeatable offline backup and restore drill on disposable temporary data roots.

The drill builds synthetic installations with documents, sidecars, notes,
attempts, review tasks and FSRS history, then exercises the existing offline
capabilities through the CLI and service boundaries. It never touches the
repository data root, real user configuration, credentials, paid models, a
browser, or a desktop window. Every root it reads or writes is created below a
fresh per-run directory inside the supplied evidence root.

Run from the repository root through the backend interpreter wrapper:

    bash scripts/backend-python.sh scripts/offline_restore_drill.py --report report.json

The JSON report records L1 fault scenarios, the L2 cross-root CLI restore with
before/after snapshots, reopened assets, known unrecoverable items and failed
checks. Exit code is zero only when every check passes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import (
    backup_offline_service as offline,
    backup_service,
    document_processor,
    document_query_service,
    document_reading,
    fsrs_card_service,
    learning_unit_service,
    note_service,
    recall_service,
    review_task_service,
)
from app.storage import backup_repository as backup_repo
from app.storage import database, migrations
from app.storage.repositories import (
    insert_answer_attempt,
    insert_question,
    insert_review_task,
    insert_weakness_item,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = REPO_ROOT / "backend"
BACKUP_CLI = BACKEND_ROOT / "scripts" / "backup_cli.py"
DEFAULT_EVIDENCE_ROOT = REPO_ROOT / ".logs" / "offline-restore-drill"
LOCK_FILENAME = ".zhifan-backup.lock"
DB_RELPATH = Path("index") / "zhifan.sqlite3"
SIDECAR_SUFFIXES = ("-wal", "-shm", "-journal")
LOCK_HOLDER_SCRIPT = """
import sys
from pathlib import Path

backend_dir, data_root = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(backend_dir))
from app.services import backup_offline_service as offline

with offline.offline_maintenance_lock(data_root, data_root / "index" / "zhifan.sqlite3"):
    print("LOCKED", flush=True)
    sys.stdin.readline()
"""

WRITER_HOLDER_SCRIPT = """
import sqlite3
import sys
from pathlib import Path

data_root = Path(sys.argv[1])
db_file = data_root / "index" / "zhifan.sqlite3"
conn = sqlite3.connect(f"{db_file.resolve().as_uri()}?mode=rw", uri=True, isolation_level=None)
conn.execute("BEGIN IMMEDIATE;")
print("LOCKED", flush=True)
sys.stdin.readline()
conn.execute("ROLLBACK;")
conn.close()
"""

CRASHING_RESTORE_SCRIPT = """
import os
import sys
from pathlib import Path

backend_dir, target, backup_root, snapshot_id = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4]
sys.path.insert(0, str(backend_dir))
from app.services import backup_offline_service as offline

real_replace = os.replace
state = {"calls": 0}


def crashing_replace(src, dst):
    real_replace(src, dst)
    state["calls"] += 1
    if state["calls"] == 2:
        os._exit(137)


os.replace = crashing_replace
try:
    offline.restore_offline_backup(
        snapshot_id, confirm=True, data_dir=target, backup_root=backup_root
    )
except BaseException as exc:
    print(f"NO_CRASH {type(exc).__name__}: {exc}", flush=True)
    raise SystemExit(2)
print("NO_CRASH completed", flush=True)
raise SystemExit(3)
"""


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _isolated_env(home: Path, data_root: Path) -> dict[str, str]:
    home.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["HOME"] = str(home)
    env["USERPROFILE"] = str(home)
    env["APPDATA"] = str(home)
    env["XDG_CONFIG_HOME"] = str(home / ".config")
    env["ZHIFAN_IPC_DATA_DIR"] = str(data_root)
    return env


def _run_cli(args: list[str], case_dir: Path) -> tuple[int, dict[str, Any]]:
    env = _isolated_env(case_dir / "cli-home", case_dir / "cli-data")
    completed = subprocess.run(
        [sys.executable, str(BACKUP_CLI), *args],
        cwd=BACKEND_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    payload: dict[str, Any]
    try:
        payload = json.loads(completed.stdout)
    except ValueError:
        payload = {"status": "UNPARSED", "stdout": completed.stdout, "stderr": completed.stderr}
    return completed.returncode, payload


def _database_facts(db_path: Path) -> dict[str, Any] | None:
    if not db_path.is_file():
        return None
    inspected = backup_repo.inspect_sqlite_snapshot(db_path)
    with database.readonly_connection(db_path) as conn:
        counts = backup_repo.table_row_counts(conn)
        digests = backup_repo.table_row_digests(conn)
    return {
        "fileSha256": backup_repo.file_sha256(db_path),
        "integrity": inspected["integrity"],
        "foreignKeyViolations": inspected["foreignKeyViolations"],
        "schemaVersions": inspected["schemaVersions"],
        "tableCounts": counts,
        "tableDigests": digests,
    }


def _snapshot(root: Path) -> dict[str, Any]:
    if not root.exists():
        return {"tree": [], "files": {}, "database": None}
    tree: list[str] = []
    files: dict[str, str] = {}
    db_path = root / DB_RELPATH
    db_rel = DB_RELPATH.as_posix()
    for current, dirnames, filenames in os.walk(root, followlinks=False):
        current_path = Path(current)
        dirnames.sort()
        filenames.sort()
        for dirname in dirnames:
            relative = (current_path / dirname).relative_to(root).as_posix()
            tree.append(f"{relative}/")
        for name in filenames:
            path = current_path / name
            relative = path.relative_to(root).as_posix()
            if relative == LOCK_FILENAME:
                continue
            if relative.startswith(f"{db_rel}-") and relative.endswith(SIDECAR_SUFFIXES):
                continue
            tree.append(relative)
            if relative != db_rel:
                files[relative] = _sha256_file(path)
    return {
        "tree": sorted(tree),
        "files": dict(sorted(files.items())),
        "database": _database_facts(db_path),
    }


def _check(checks: list[dict[str, Any]], name: str, passed: bool, detail: str) -> None:
    checks.append({"name": name, "status": "PASS" if passed else "FAIL", "detail": detail})


def _scenario(name: str, checks: list[dict[str, Any]], evidence: dict[str, Any],
              boundaries: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {
        "id": name,
        "status": "PASS" if checks and all(item["status"] == "PASS" for item in checks) else "FAIL",
        "checks": checks,
        "evidence": evidence,
        "boundaries": boundaries or [],
    }


def _table_view(snapshot: dict[str, Any], excluded: set[str] | None = None) -> dict[str, Any]:
    database_facts = snapshot.get("database")
    if database_facts is None:
        return {"tables": {}, "digests": {}}
    ignored = excluded or set()
    return {
        "counts": {
            name: value for name, value in database_facts["tableCounts"].items() if name not in ignored
        },
        "digests": {
            name: value for name, value in database_facts["tableDigests"].items() if name not in ignored
        },
    }


def _state_signature(snapshot: dict[str, Any]) -> dict[str, Any]:
    database_facts = snapshot.get("database")
    logical_database = None
    if database_facts is not None:
        logical_database = {
            key: value
            for key, value in database_facts.items()
            if key != "fileSha256"
        }
    return {
        "tree": snapshot.get("tree", []),
        "files": snapshot.get("files", {}),
        "database": logical_database,
    }


def _state_matches(left: dict[str, Any], right: dict[str, Any]) -> bool:
    return _state_signature(left) == _state_signature(right)


def _seed_installation(root: Path, workspace: Path) -> dict[str, Any]:
    root.mkdir(parents=True, exist_ok=True)
    workspace.mkdir(parents=True, exist_ok=True)
    db_path = root / DB_RELPATH
    database.init_database(db_path)
    source_dir = workspace / "synthetic-source"
    source_dir.mkdir(parents=True, exist_ok=True)
    source_md = source_dir / "binary-search.md"
    source_md.write_text(
        "# Binary Search\n\n"
        "Middle element split keeps logarithmic search.\n\n"
        "## Invariants\n\n"
        "Sorted precondition and a bounded interval.\n",
        encoding="utf-8",
        newline="\n",
    )
    processed = document_processor.process_document(
        source_md, db_path=db_path, data_dir=root, title="Algorithms"
    )
    if processed.status != "ready" or not processed.document_id:
        raise RuntimeError(f"synthetic document ingestion failed: {processed}")
    document_id = processed.document_id
    units = learning_unit_service.generate_learning_units_for_document(document_id, db_path=db_path)
    learning_unit_service.save_learning_units(document_id, units, db_path=db_path)
    with database.readonly_connection(db_path) as conn:
        unit_row = conn.execute(
            "SELECT id, content_revision_id FROM learning_units WHERE document_id = ? ORDER BY id LIMIT 1",
            (document_id,),
        ).fetchone()
        document_row = dict(
            conn.execute("SELECT * FROM documents WHERE id = ?", (document_id,)).fetchone()
        )
    if unit_row is None:
        raise RuntimeError("synthetic learning unit was not saved")
    unit_id = str(unit_row["id"])
    document_dir = Path(document_row["file_path"]).parent
    attachment = document_dir / "attachment.bin"
    attachment.write_bytes(b"synthetic attachment bytes\n")
    (document_dir / "ingestion.log").write_text("diagnostic log\n", encoding="utf-8")
    (document_dir / "secrets.json").write_text('{"secret":"do-not-copy"}', encoding="utf-8")
    temp_dir = document_dir / "revisions" / ".rev-pending.tmp"
    temp_dir.mkdir(parents=True, exist_ok=True)
    (temp_dir / "partial.jsonl").write_text("temp\n", encoding="utf-8")
    wrong_dir = root / "wrong_questions"
    wrong_dir.mkdir(parents=True, exist_ok=True)
    (wrong_dir / "export.md").write_text("- missed invariant\n", encoding="utf-8")
    (wrong_dir / "scratch.tmp").write_text("temp scratch\n", encoding="utf-8")
    with database.connection(db_path) as conn:
        insert_question(
            conn,
            id="q-1",
            learning_unit_id=unit_id,
            type="concept_recall",
            stem="What invariant holds?",
            answer="sorted",
            explanation="",
            source_refs_json="[]",
            difficulty=None,
            created_at="2026-11-01T00:00:00Z",
        )
        insert_answer_attempt(
            conn,
            id="att-1",
            question_id="q-1",
            user_answer="linear scan",
            result="wrong",
            missing_points_json="[]",
            error_reason="not logarithmic",
            source_refs_json="[]",
            created_at="2026-11-01T00:00:00Z",
        )
        insert_weakness_item(
            conn,
            id="wk-1",
            document_id=document_id,
            learning_unit_id=unit_id,
            question_id="q-1",
            attempt_id="att-1",
            concept="Binary Search",
            missing_point="sorted precondition",
            error_reason="linear scan",
            source_refs_json="[]",
            review_status="pending",
            created_at="2026-11-01T00:00:00Z",
            updated_at="2026-11-01T00:00:00Z",
        )
        insert_review_task(
            conn,
            id="rt-1",
            weakness_item_id="wk-1",
            document_id=document_id,
            learning_unit_id=unit_id,
            question_id="q-1",
            source_attempt_id="att-1",
            action_type="review_learning_unit",
            status="pending",
            created_at="2026-11-01T00:00:00Z",
        )
        conn.commit()
    note = note_service.create_note(
        db_path=db_path,
        title="Binary Search Note",
        body_markdown="Revision 1 body",
        idempotency_key="note-rev-1",
    )["note"]
    note_service.update_note(
        note["id"],
        expected_revision=1,
        body_markdown="Revision 2 body",
        idempotency_key="note-rev-2",
        db_path=db_path,
    )
    fsrs_card_service.create_card(
        unit_id,
        db_path=db_path,
        card_id="card-1",
        now=datetime(2026, 11, 1, tzinfo=UTC),
    )
    fsrs_card_service.record_rating(
        "card-1",
        3,
        db_path=db_path,
        now=datetime(2026, 11, 2, tzinfo=UTC),
        attempt_id="att-1",
    )
    return {
        "sourceDb": db_path,
        "sourceFile": Path(document_row["file_path"]),
        "documentDir": document_dir,
        "documentId": document_id,
        "learningUnitId": unit_id,
        "questionId": "q-1",
        "attemptId": "att-1",
        "reviewTaskId": "rt-1",
        "noteId": str(note["id"]),
        "cardId": "card-1",
        "attachmentPath": attachment,
        "excludedRelativePaths": sorted(
            [
                (document_dir / "ingestion.log").relative_to(root).as_posix(),
                (document_dir / "secrets.json").relative_to(root).as_posix(),
                (document_dir / "revisions" / ".rev-pending.tmp" / "partial.jsonl")
                .relative_to(root)
                .as_posix(),
                (wrong_dir / "scratch.tmp").relative_to(root).as_posix(),
            ]
        ),
    }


def _backup_via_cli(source: Path, backup_root: Path, case_dir: Path) -> tuple[int, dict[str, Any]]:
    code, payload = _run_cli(
        ["backup", "--data-dir", str(source), "--backup-root", str(backup_root)],
        case_dir,
    )
    return code, payload


def _restore_via_cli(
    snapshot_id: str, target: Path, backup_root: Path, case_dir: Path
) -> tuple[int, dict[str, Any]]:
    code, payload = _run_cli(
        [
            "restore",
            snapshot_id,
            "--data-dir",
            str(target),
            "--backup-root",
            str(backup_root),
            "--confirm",
        ],
        case_dir,
    )
    return code, payload


def _pending_restore_dirs(root: Path) -> list[str]:
    if not root.is_dir():
        return []
    return sorted(
        path.name
        for path in root.iterdir()
        if path.is_dir() and path.name.startswith((".restore-previous-", ".restore-staging-"))
    )


def _has_published_artifacts(backup_root: Path) -> bool:
    if not backup_root.is_dir():
        return False
    return any(
        path.name.startswith("backup_") and path.is_dir()
        for path in backup_root.iterdir()
    )


def _l1_lock_conflict(workdir: Path) -> dict[str, Any]:
    case = workdir / "l1-lock-conflict"
    case.mkdir(parents=True)
    source = case / "source"
    _seed_installation(source, case / "seed")
    backups = case / "backups"
    backups.mkdir()
    checks: list[dict[str, Any]] = []
    before = _snapshot(source)
    env = _isolated_env(case / "home", source)
    holder = subprocess.Popen(
        [sys.executable, "-c", LOCK_HOLDER_SCRIPT, str(BACKEND_ROOT), str(source)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    try:
        ready = holder.stdout.readline().strip() if holder.stdout else ""
        _check(checks, "lock holder acquired offline maintenance lock", ready == "LOCKED", f"holder={ready}")
        code, payload = _backup_via_cli(source, backups, case)
        _check(
            checks,
            "concurrent offline backup is refused with BACKUP_BUSY",
            code == 1 and payload.get("code") == "BACKUP_BUSY",
            f"exit={code} code={payload.get('code')}",
        )
        _check(
            checks,
            "lock conflict publishes no backup artifact",
            not _has_published_artifacts(backups),
            f"backupRootEntries={sorted(path.name for path in backups.iterdir())}",
        )
    finally:
        if holder.stdin:
            holder.stdin.write("release\n")
            holder.stdin.flush()
            holder.stdin.close()
        holder.wait(timeout=60)
    after_lock = _snapshot(source)
    _check(checks, "source root unchanged after lock conflict", before == after_lock, "before and after snapshots match")

    writer = subprocess.Popen(
        [sys.executable, "-c", WRITER_HOLDER_SCRIPT, str(source)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    try:
        ready = writer.stdout.readline().strip() if writer.stdout else ""
        _check(checks, "sqlite writer acquired immediate transaction", ready == "LOCKED", f"writer={ready}")
        code, payload = _backup_via_cli(source, backups, case)
        _check(
            checks,
            "active sqlite writer is refused with BACKUP_WRITER_ACTIVE",
            code == 1 and payload.get("code") == "BACKUP_WRITER_ACTIVE",
            f"exit={code} code={payload.get('code')}",
        )
    finally:
        if writer.stdin:
            writer.stdin.write("release\n")
            writer.stdin.flush()
            writer.stdin.close()
        writer.wait(timeout=60)
    after_writer = _snapshot(source)
    _check(checks, "source root unchanged after writer refusal", before == after_writer, "before and after snapshots match")
    return _scenario("l1_lock_conflict", checks, {"sourceSnapshot": before})


def _corrupt_manifest_json(artifact: Path) -> None:
    (artifact / backup_service.MANIFEST_NAME).write_text("{broken", encoding="utf-8")


def _corrupt_database_with_matching_manifest(artifact: Path) -> None:
    db_file = artifact / DB_RELPATH
    raw = bytearray(db_file.read_bytes())
    raw[:16] = b"corrupted-header"
    db_file.write_bytes(bytes(raw))
    manifest_path = artifact / backup_service.MANIFEST_NAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["database"]["sha256"] = backup_repo.file_sha256(db_file)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")


def _corrupt_archived_file(artifact: Path) -> None:
    target = next(
        path
        for path in sorted((artifact / "documents").rglob("*"))
        if path.is_file()
    )
    target.write_bytes(target.read_bytes() + b"x")


def _unsupported_format(artifact: Path) -> None:
    manifest_path = artifact / backup_service.MANIFEST_NAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["formatVersion"] = 99
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")


def _l1_corrupt_input(workdir: Path) -> dict[str, Any]:
    case = workdir / "l1-corrupt-input"
    case.mkdir(parents=True)
    source = case / "source"
    _seed_installation(source, case / "seed-source")
    backups = case / "backups"
    code, backup = _backup_via_cli(source, backups, case)
    if code != 0:
        raise RuntimeError(f"seed backup failed: {backup}")
    snapshot_id = str(backup["snapshotId"])
    source_after_backup = _snapshot(source)
    target = case / "target"
    _seed_installation(target, case / "seed-target")
    target_before = _snapshot(target)
    checks: list[dict[str, Any]] = []
    mutations: list[tuple[str, Callable[[Path], None], str]] = [
        ("manifest-json", _corrupt_manifest_json, "BACKUP_INVALID"),
        ("database-bytes", _corrupt_database_with_matching_manifest, "BACKUP_INVALID"),
        ("archived-file-hash", _corrupt_archived_file, "BACKUP_INVALID"),
        ("format-version", _unsupported_format, "BACKUP_UNSUPPORTED"),
    ]
    for label, mutate, expected_code in mutations:
        corrupt_root = case / f"backups-{label}"
        shutil.copytree(backups, corrupt_root)
        mutate(corrupt_root / snapshot_id)
        code, payload = _restore_via_cli(snapshot_id, target, corrupt_root, case)
        _check(
            checks,
            f"{label} restore refused with {expected_code}",
            code == 1 and payload.get("code") == expected_code,
            f"exit={code} code={payload.get('code')}",
        )
        _check(
            checks,
            f"{label} leaves target byte-equivalent and residue-free",
            _state_matches(_snapshot(target), target_before) and not _pending_restore_dirs(target),
            f"residue={_pending_restore_dirs(target)}",
        )
    _check(
        checks,
        "source root unchanged after refused corrupt inputs",
        _snapshot(source) == source_after_backup,
        "before and after snapshots match",
    )
    return _scenario(
        "l1_corrupt_input",
        checks,
        {"snapshotId": snapshot_id, "targetSnapshot": target_before},
    )


def _l1_cross_root_paths(workdir: Path) -> dict[str, Any]:
    case = workdir / "l1-cross-root-paths"
    case.mkdir(parents=True)
    source = case / "source"
    _seed_installation(source, case / "seed")
    backups = case / "backups"
    code, backup = _backup_via_cli(source, backups, case)
    if code != 0:
        raise RuntimeError(f"seed backup failed: {backup}")
    snapshot_id = str(backup["snapshotId"])
    checks: list[dict[str, Any]] = []
    target = case / "target"
    _seed_installation(target, case / "seed-target")
    target_before = _snapshot(target)

    escape_root = case / "backups-escape"
    shutil.copytree(backups, escape_root)
    artifact = escape_root / snapshot_id
    manifest_path = artifact / backup_service.MANIFEST_NAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    escape_file = case / "outside-secret.txt"
    escape_file.write_text("outside artifact\n", encoding="utf-8")
    manifest["files"].append(
        {"path": "../outside-secret.txt", "bytes": escape_file.stat().st_size, "sha256": _sha256_file(escape_file)}
    )
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    code, payload = _restore_via_cli(snapshot_id, target, escape_root, case)
    _check(
        checks,
        "manifest path escaping the artifact root is refused",
        code == 1 and payload.get("code") == "BACKUP_INVALID",
        f"exit={code} code={payload.get('code')}",
    )
    _check(
        checks,
        "path escape refusal leaves target unchanged",
        _state_matches(_snapshot(target), target_before) and not _pending_restore_dirs(target),
        f"residue={_pending_restore_dirs(target)}",
    )

    foreign_case = case / "foreign-source"
    foreign_source = foreign_case / "source"
    foreign_target = foreign_case / "target"
    foreign_backups = foreign_case / "backups"
    foreign_source.mkdir(parents=True)
    foreign_db = foreign_source / DB_RELPATH
    database.init_database(foreign_db)
    outside_doc = foreign_case / "outside.md"
    outside_doc.write_text("# Outside\n\nbytes stay outside the data root.\n", encoding="utf-8")
    doc_dir = foreign_source / "documents" / "doc-foreign"
    doc_dir.mkdir(parents=True)
    (doc_dir / "inside.txt").write_text("inside only\n", encoding="utf-8")
    with database.connection(foreign_db) as conn:
        conn.execute(
            "INSERT INTO documents (id, title, file_name, file_path, page_count, status, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "doc-foreign",
                "Foreign",
                "outside.md",
                str(outside_doc),
                1,
                "ready",
                "2026-11-01T00:00:00Z",
                "2026-11-01T00:00:00Z",
            ),
        )
        conn.commit()
    code, foreign_backup = _backup_via_cli(foreign_source, foreign_backups, foreign_case)
    artifact = Path(str(foreign_backup.get("artifactPath", "")))
    manifest = (
        json.loads((artifact / backup_service.MANIFEST_NAME).read_text(encoding="utf-8"))
        if artifact.is_dir()
        else {}
    )
    foreign_paths = manifest.get("consistency", {}).get("foreignPaths", [])
    _check(
        checks,
        "foreign document path is recorded in manifest consistency",
        code == 0 and str(outside_doc.resolve()) in foreign_paths,
        f"exit={code} foreignPaths={foreign_paths}",
    )
    _check(
        checks,
        "foreign path snapshot is reported not consistent",
        manifest.get("consistency", {}).get("consistent") is False and foreign_backup.get("consistent") is False,
        f"consistent={foreign_backup.get('consistent')}",
    )
    foreign_snapshot_id = str(foreign_backup.get("snapshotId", ""))
    code, restored = _restore_via_cli(foreign_snapshot_id, foreign_target, foreign_backups, foreign_case)
    destination_files = _snapshot(foreign_target)["files"]
    _check(
        checks,
        "foreign path restore completes without copying the outside file",
        code == 0
        and restored.get("verified") is True
        and "documents/doc-foreign/inside.txt" in destination_files
        and not any("outside-secret" in key or key.endswith("outside.md") for key in destination_files),
        f"exit={code} files={sorted(destination_files)}",
    )
    boundaries = [
        {
            "id": "foreign_document_path_not_refused",
            "observed": True,
            "detail": (
                "A documents.file_path outside the data root is recorded in "
                "manifest consistency.foreignPaths and consistent=false, yet offline backup "
                "still publishes and restore accepts it; the restored row keeps the absolute "
                "outside path."
            ),
            "snapshotId": foreign_snapshot_id,
        }
    ]
    return _scenario(
        "l1_cross_root_paths",
        checks,
        {"snapshotId": snapshot_id, "foreignSnapshotId": foreign_snapshot_id},
        boundaries,
    )


def _l1_upgrade_failure(workdir: Path) -> dict[str, Any]:
    case = workdir / "l1-upgrade-failure"
    case.mkdir(parents=True)
    source = case / "source"
    _seed_installation(source, case / "seed-source")
    backups = case / "backups"
    code, backup = _backup_via_cli(source, backups, case)
    if code != 0:
        raise RuntimeError(f"seed backup failed: {backup}")
    snapshot_id = str(backup["snapshotId"])
    target = case / "target"
    _seed_installation(target, case / "seed-target")
    target_before = _snapshot(target)
    checks: list[dict[str, Any]] = []
    real_registered = migrations.registered

    def failing_apply(conn):
        raise RuntimeError("injected migration step failure")

    failing_step = migrations.Migration(
        version="9999_injected_upgrade_failure",
        name="injected_upgrade_failure",
        apply=failing_apply,
    )

    def with_failing_step():
        return (*real_registered(), failing_step)

    error_code = None
    error_message = ""
    details: dict[str, Any] = {}
    with mock.patch.object(migrations, "registered", with_failing_step):
        try:
            offline.restore_offline_backup(
                snapshot_id,
                confirm=True,
                data_dir=target,
                backup_root=backups,
            )
        except backup_service.BackupError as exc:
            error_code = exc.code
            error_message = str(exc)
            details = dict(exc.details)
    _check(
        checks,
        "failing upgrade step is refused with BACKUP_MIGRATION_FAILED",
        error_code == "BACKUP_MIGRATION_FAILED",
        f"code={error_code} message={error_message}",
    )
    _check(
        checks,
        "failed upgrade leaves target unchanged and residue-free",
        _state_matches(_snapshot(target), target_before) and not _pending_restore_dirs(target),
        f"residue={_pending_restore_dirs(target)}",
    )

    future_root = case / "backups-future-version"
    shutil.copytree(backups, future_root)
    future_artifact = future_root / snapshot_id
    future_db = future_artifact / DB_RELPATH
    with _ArtifactSqliteConnection(future_db) as conn:
        conn.execute(
            "INSERT INTO schema_migrations (version, applied_at, checksum) VALUES (?, ?, ?)",
            ("9999_future_schema", "2026-12-01T00:00:00Z", "deadbeef"),
        )
        conn.commit()
    manifest_path = future_artifact / backup_service.MANIFEST_NAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["database"]["sha256"] = backup_repo.file_sha256(future_db)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    code, payload = _restore_via_cli(snapshot_id, target, future_root, case)
    _check(
        checks,
        "newer unknown schema version is refused with BACKUP_VERSION_INCOMPATIBLE",
        code == 1 and payload.get("code") == "BACKUP_VERSION_INCOMPATIBLE",
        f"exit={code} code={payload.get('code')}",
    )
    _check(
        checks,
        "future version refusal leaves target unchanged",
        _state_matches(_snapshot(target), target_before) and not _pending_restore_dirs(target),
        f"residue={_pending_restore_dirs(target)}",
    )
    return _scenario(
        "l1_upgrade_failure",
        checks,
        {"snapshotId": snapshot_id, "details": details},
    )


class _ArtifactSqliteConnection:
    """Open an artifact SQLite file directly; scripts are outside app/storage."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.conn = None

    def __enter__(self):
        import sqlite3

        self.conn = sqlite3.connect(self.path)
        return self.conn

    def __exit__(self, *exc_info: object) -> bool:
        if self.conn is not None:
            self.conn.close()
        return False


def _l1_interruption_recovery(workdir: Path) -> dict[str, Any]:
    case = workdir / "l1-interruption-recovery"
    case.mkdir(parents=True)
    source = case / "source"
    _seed_installation(source, case / "seed-source")
    backups = case / "backups"
    code, backup = _backup_via_cli(source, backups, case)
    if code != 0:
        raise RuntimeError(f"seed backup failed: {backup}")
    snapshot_id = str(backup["snapshotId"])
    target = case / "target"
    _seed_installation(target, case / "seed-target")
    target_before = _snapshot(target)
    checks: list[dict[str, Any]] = []
    env = _isolated_env(case / "home", target)
    crashing = subprocess.run(
        [
            sys.executable,
            "-c",
            CRASHING_RESTORE_SCRIPT,
            str(BACKEND_ROOT),
            str(target),
            str(backups),
            snapshot_id,
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    _check(
        checks,
        "simulated crash exits mid-swap with status 137",
        crashing.returncode == 137,
        f"exit={crashing.returncode} stdout={crashing.stdout.strip()} stderr={crashing.stderr.strip()[:200]}",
    )
    pending_after_crash = _pending_restore_dirs(target)
    _check(
        checks,
        "interrupted swap leaves explicit restore residue",
        any(name.startswith(".restore-previous-") for name in pending_after_crash)
        and any(name.startswith(".restore-staging-") for name in pending_after_crash),
        f"pending={pending_after_crash}",
    )
    partial_snapshot = _snapshot(target)
    _check(
        checks,
        "interrupted swap is detectably partial, not silently complete",
        partial_snapshot != target_before
        and not any(key.startswith("documents/") for key in partial_snapshot["tree"]),
        f"tree={partial_snapshot['tree'][:8]}",
    )
    code, pending_payload = _restore_via_cli(snapshot_id, target, backups, case)
    _check(
        checks,
        "a second restore refuses while residue is pending",
        code == 1 and pending_payload.get("code") == "BACKUP_RESTORE_PENDING",
        f"exit={code} code={pending_payload.get('code')}",
    )
    _check(
        checks,
        "pending refusal adds no new mixed state",
        _state_matches(_snapshot(target), partial_snapshot),
        f"pending={_pending_restore_dirs(target)}",
    )
    code, recovered = _run_cli(["recover", "--data-dir", str(target)], case)
    _check(
        checks,
        "recover command completes from ROLLBACK.json",
        code == 0 and recovered.get("recovered") is True,
        f"exit={code} recovered={recovered.get('recovered')}",
    )
    _check(
        checks,
        "recover restores pre-restore snapshot byte-equivalently",
        _state_matches(_snapshot(target), target_before) and not _pending_restore_dirs(target),
        f"pending={_pending_restore_dirs(target)}",
    )
    code, retried = _restore_via_cli(snapshot_id, target, backups, case)
    _check(
        checks,
        "restore succeeds after recovery and leaves no residue",
        code == 0 and retried.get("verified") is True and not _pending_restore_dirs(target),
        f"exit={code} pending={_pending_restore_dirs(target)}",
    )
    return _scenario(
        "l1_interruption_recovery",
        checks,
        {"snapshotId": snapshot_id, "pendingAfterCrash": pending_after_crash},
    )


def _l2_cli_cross_root_restore(workdir: Path) -> dict[str, Any]:
    case = workdir / "l2-cross-root-cli"
    case.mkdir(parents=True)
    source = case / "source"
    ids = _seed_installation(source, case / "seed-source")
    source_before = _snapshot(source)
    backups = case / "backups"
    destination = case / "destination"
    checks: list[dict[str, Any]] = []
    boundaries: list[dict[str, Any]] = []

    code, inventory = _run_cli(["inventory", "--data-dir", str(source)], case)
    _check(
        checks,
        "inventory lists synthetic database and files",
        code == 0
        and inventory.get("database", {}).get("present") is True
        and "notes" in inventory.get("includedTables", [])
        and inventory.get("fileCount", 0) >= 1,
        f"exit={code} files={inventory.get('fileCount')}",
    )
    code, backup = _backup_via_cli(source, backups, case)
    snapshot_id = str(backup.get("snapshotId", ""))
    artifact = Path(str(backup.get("artifactPath", "")))
    source_after_backup = _snapshot(source)
    _check(
        checks,
        "offline backup CLI publishes a verified consistent snapshot",
        code == 0 and backup.get("verified") is True and backup.get("consistent") is True and artifact.is_dir(),
        f"exit={code} verified={backup.get('verified')} consistent={backup.get('consistent')}",
    )
    source_tables_before = _table_view(source_before, {"backups"})
    source_tables_after_backup = _table_view(source_after_backup, {"backups"})
    _check(
        checks,
        "backup changes source only by adding its ledger row and lock file",
        source_tables_before == source_tables_after_backup
        and source_before["files"] == source_after_backup["files"]
        and source_before["database"]["schemaVersions"] == source_after_backup["database"]["schemaVersions"]
        and source_after_backup["database"]["tableCounts"]["backups"]
        == source_before["database"]["tableCounts"]["backups"] + 1,
        f"backups={source_before['database']['tableCounts'].get('backups')}->"
        f"{source_after_backup['database']['tableCounts'].get('backups')}",
    )
    code, inspected = _run_cli(
        ["inspect", snapshot_id, "--data-dir", str(source), "--backup-root", str(backups)],
        case,
    )
    _check(
        checks,
        "inspect CLI reports snapshot verified",
        code == 0 and inspected.get("verified") is True,
        f"exit={code} verified={inspected.get('verified')}",
    )
    code, verified = _run_cli(
        ["verify", snapshot_id, "--data-dir", str(source), "--backup-root", str(backups)],
        case,
    )
    _check(
        checks,
        "verify CLI validates compatibility in isolation",
        code == 0 and verified.get("verified") is True and verified.get("compatible") is True,
        f"exit={code} compatible={verified.get('compatible')}",
    )
    code, restored = _restore_via_cli(snapshot_id, destination, backups, case)
    source_after_restore = _snapshot(source)
    _check(
        checks,
        "restore CLI succeeds into a different temporary data root",
        code == 0 and restored.get("verified") is True and not _pending_restore_dirs(destination),
        f"exit={code} verified={restored.get('verified')}",
    )
    _check(
        checks,
        "original source root is unchanged by cross-root restore",
        source_after_restore == source_after_backup,
        "source snapshots before/after restore match",
    )
    manifest = json.loads((artifact / backup_service.MANIFEST_NAME).read_text(encoding="utf-8"))
    archived = {entry["path"]: entry["sha256"] for entry in manifest["files"]}
    destination_snapshot = _snapshot(destination)
    _check(
        checks,
        "restored file resources match manifest hashes exactly",
        {key: value for key, value in destination_snapshot["files"].items() if not key.startswith("index/")}
        == archived,
        f"files={len(archived)}",
    )
    dest_database = destination_snapshot["database"]
    source_database = source_before["database"]
    _check(
        checks,
        "restored database reproduces pre-backup counts and table digests",
        dest_database is not None
        and dest_database["integrity"] == "ok"
        and dest_database["foreignKeyViolations"] == 0
        and dest_database["schemaVersions"] == source_database["schemaVersions"]
        and dest_database["tableCounts"] == source_database["tableCounts"]
        and dest_database["tableDigests"] == source_database["tableDigests"],
        f"tables={len(source_database['tableCounts']) if source_database else 0}",
    )
    excluded_absent = all(
        excluded not in destination_snapshot["files"]
        and excluded not in archived
        and not (artifact / excluded).exists()
        for excluded in ids["excludedRelativePaths"]
    ) and not any(
        ".tmp" in Path(relative.rstrip("/")).parts
        for relative in destination_snapshot["tree"]
    )
    _check(
        checks,
        "excluded secrets, logs and temporary files are absent from artifact and destination",
        excluded_absent,
        f"excluded={ids['excludedRelativePaths']}",
    )
    boundaries.append(
        {
            "id": "excluded_categories_not_recoverable",
            "observed": True,
            "detail": (
                "api keys, secrets.json, .env, agent-providers, logs, temporary files and "
                "sqlite transient journals are excluded from the artifact by design."
            ),
            "examples": ids["excludedRelativePaths"],
        }
    )
    boundaries.append(
        {
            "id": "snapshot_ledger_row_not_inside_own_artifact",
            "observed": True,
            "detail": (
                "The source database records the new backup ledger row after the artifact copy; "
                "the restored database therefore has the pre-backup ledger count."
            ),
            "sourceBackupsCount": source_after_backup["database"]["tableCounts"].get("backups"),
            "restoredBackupsCount": dest_database["tableCounts"].get("backups") if dest_database else None,
        }
    )

    dest_db = destination / DB_RELPATH
    documents = document_query_service.list_documents(db_path=dest_db)
    source_documents = document_query_service.list_documents(db_path=ids["sourceDb"])
    reopened_source_reading = document_reading.read_learning_unit(
        ids["documentId"], ids["learningUnitId"], db_path=ids["sourceDb"]
    )
    reopened_destination_reading = document_reading.read_learning_unit(
        ids["documentId"], ids["learningUnitId"], db_path=dest_db
    )
    _check(
        checks,
        "reopened destination lists the same documents",
        documents == source_documents and len(documents) == 1,
        f"documents={len(documents)}",
    )
    with database.readonly_connection(dest_db) as conn:
        restored_path = str(
            conn.execute(
                "SELECT file_path FROM documents WHERE id = ?",
                (ids["documentId"],),
            ).fetchone()[0]
        )
    path_points_to_source = Path(restored_path).resolve() == ids["sourceFile"].resolve()
    path_inside_source_root = Path(restored_path).resolve().is_relative_to(source.resolve())
    _check(
        checks,
        "restored source file path still names the original absolute path",
        path_points_to_source,
        f"restoredPath={restored_path}",
    )
    _check(
        checks,
        "destination read resolves while original source root is present (reads through source path)",
        reopened_destination_reading == reopened_source_reading
        and reopened_destination_reading.get("status") == "RESOLVED"
        and path_inside_source_root,
        f"status={reopened_destination_reading.get('status')} resolvedPath={restored_path}",
    )
    note = note_service.get_note(ids["noteId"], db_path=dest_db)
    notes = note_service.list_notes(db_path=dest_db)
    _check(
        checks,
        "reopened destination returns the latest note revision",
        note.get("bodyMarkdown") == "Revision 2 body"
        and note.get("revision") == 2
        and notes.get("total") == 1
        and len(notes.get("items", [])) == 1,
        f"revision={note.get('revision')} notes={notes.get('total')}",
    )
    history = recall_service.list_history(ids["documentId"], db_path=dest_db)
    _check(
        checks,
        "reopened destination returns the answer attempt history",
        [entry["attemptId"] for entry in history["attempts"]] == [ids["attemptId"]],
        f"attempts={[entry['attemptId'] for entry in history['attempts']]}",
    )
    tasks = review_task_service.list_review_tasks_for_document(ids["documentId"], db_path=dest_db)
    _check(
        checks,
        "reopened destination returns the review task",
        [task.id for task in tasks] == [ids["reviewTaskId"]] and tasks[0].status == "pending",
        f"tasks={[task.id for task in tasks]}",
    )
    card = fsrs_card_service.get_card(ids["cardId"], db_path=dest_db)
    reviews = fsrs_card_service.list_reviews(ids["cardId"], db_path=dest_db)
    _check(
        checks,
        "reopened destination returns FSRS card and review history",
        card is not None
        and card.get("review_count") == 1
        and len(reviews) == 1
        and reviews[0].get("rating") == 3
        and reviews[0].get("attempt_id") == ids["attemptId"],
        f"reviews={len(reviews)}",
    )
    attachment_relative = Path(ids["attachmentPath"]).resolve().relative_to(source.resolve())
    source_attachment_sha256 = _sha256_file(ids["attachmentPath"])
    isolated_source = case / "source-isolated-for-read"
    source.rename(isolated_source)
    try:
        source_present_during_isolated_read = source.exists()
        target_attachment = destination / attachment_relative
        target_attachment_sha256 = (
            _sha256_file(target_attachment) if target_attachment.is_file() else None
        )
        independent_reading = document_reading.read_learning_unit(
            ids["documentId"], ids["learningUnitId"], db_path=dest_db
        )
    finally:
        isolated_source.rename(source)
    source_after_isolation_cycle = _snapshot(source)
    independent_status = independent_reading.get("status")
    independent_blocks = independent_reading.get("blocks", [])
    target_attachment_manifest_sha256 = archived.get(attachment_relative.as_posix())
    attachment_matches = (
        target_attachment_sha256 is not None
        and target_attachment_sha256 == source_attachment_sha256
        and target_attachment_sha256 == target_attachment_manifest_sha256
    )
    _check(
        checks,
        "source root was absent during isolated read and restored afterwards",
        source_present_during_isolated_read is False
        and source.is_dir()
        and not isolated_source.exists()
        and source_after_isolation_cycle == source_after_backup,
        f"presentDuringRead={source_present_during_isolated_read} restored={source.is_dir()}",
    )
    _check(
        checks,
        "target attachment reads from destination root and matches source and manifest hashes",
        attachment_matches,
        f"targetSha256={target_attachment_sha256} sourceSha256={source_attachment_sha256}",
    )
    _check(
        checks,
        "destination read with original source root isolated reports UNLOCATABLE, not readable",
        independent_status == "UNLOCATABLE"
        and independent_blocks == []
        and independent_reading.get("status") != "RESOLVED",
        f"status={independent_status} blocks={len(independent_blocks)}",
    )
    boundaries.append(
        {
            "id": "document_file_path_not_rewritten_across_roots",
            "observed": path_points_to_source and independent_status == "UNLOCATABLE",
            "detail": (
                "Offline restore to a different root copies documents and sidecars, but does "
                "not rewrite documents.file_path. With the original source root present, a "
                "read against the restored database resolves by reading the source root "
                "absolute path, so it is evidence of old-source availability only, not of "
                "target readability. With the drill-created source root temporarily renamed "
                "away, read_learning_unit reports UNLOCATABLE and no blocks; this is the "
                "known cross-root limitation and is counted as a limitation, not a readable "
                "PASS. Target files themselves remain intact and hash-verified at the "
                "destination root."
            ),
            "restoredPath": restored_path,
            "sourcePath": str(ids["sourceFile"]),
            "destinationRoot": str(destination),
            "readStatusWithSourcePresent": reopened_destination_reading.get("status"),
            "readStatusWithSourceRootIsolated": independent_status,
        }
    )
    file_integrity = {
        "manifestFilesMatched": (
            {
                key: value
                for key, value in destination_snapshot["files"].items()
                if not key.startswith("index/")
            }
            == archived
        ),
        "targetAttachmentRelativePath": attachment_relative.as_posix(),
        "targetAttachmentSha256": target_attachment_sha256,
        "sourceAttachmentSha256": source_attachment_sha256,
        "manifestAttachmentSha256": target_attachment_manifest_sha256,
        "targetAttachmentMatchesSourceAndManifest": attachment_matches,
    }
    source_availability = {
        "sourceRoot": str(source),
        "readStatusWithSourcePresent": reopened_destination_reading.get("status"),
        "blocksWithSourcePresent": len(reopened_destination_reading.get("blocks", [])),
        "resolvedPath": restored_path,
        "resolvedPathInsideSourceRoot": path_inside_source_root,
        "note": (
            "Reads with the original source root present resolve through the source "
            "absolute path; this proves old-source availability, not target readability."
        ),
    }
    independent_read = {
        "sourceRootPresentDuringRead": source_present_during_isolated_read,
        "readStatusWithSourceRootIsolated": independent_status,
        "blocksWithSourceRootIsolated": len(independent_blocks),
        "limitations": independent_reading.get("limitations", []),
        "readableFromTargetRoot": independent_status == "RESOLVED",
        "note": (
            "With the drill-created source root temporarily renamed and restored in a "
            "finally block, the restored database reports UNLOCATABLE because "
            "documents.file_path still names the source root. UNLOCATABLE is not counted "
            "as readable PASS."
        ),
    }
    return _scenario(
        "l2_cli_cross_root_restore",
        checks,
        {
            "snapshotId": snapshot_id,
            "artifactPath": str(artifact),
            "sourceSnapshot": source_before,
            "sourceAfterRestoreSnapshot": source_after_restore,
            "destinationSnapshot": destination_snapshot,
            "manifestFiles": archived,
            "reopened": {
                "documents": documents,
                "note": {"id": note.get("id"), "revision": note.get("revision")},
                "attempts": [entry["attemptId"] for entry in history["attempts"]],
                "reviewTasks": [task.id for task in tasks],
                "fsrsReviews": reviews,
            },
            "fileIntegrity": file_integrity,
            "sourceAvailability": source_availability,
            "independentRead": independent_read,
        },
        boundaries,
    )


def _safe_evidence_root(path: Path) -> Path:
    resolved = path.resolve()
    if resolved.name.lower() in {"data", "zhifan", "知返"}:
        raise ValueError("evidence root must be a disposable log directory, not a data root")
    return resolved


def run_drill(*, evidence_root: Path | None = None, keep_workdir: bool = False) -> dict[str, Any]:
    root = _safe_evidence_root(evidence_root or DEFAULT_EVIDENCE_ROOT)
    root.mkdir(parents=True, exist_ok=True)
    workdir = Path(tempfile.mkdtemp(prefix="run-", dir=root))
    started = datetime.now(UTC)
    try:
        l1 = [
            _l1_lock_conflict(workdir),
            _l1_corrupt_input(workdir),
            _l1_cross_root_paths(workdir),
            _l1_upgrade_failure(workdir),
            _l1_interruption_recovery(workdir),
        ]
        l2 = _l2_cli_cross_root_restore(workdir)
        scenarios = [*l1, l2]
        failed = [item["id"] for item in scenarios if item["status"] != "PASS"]
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, capture_output=True, text=True, check=False
        )
        tree = subprocess.run(
            ["git", "rev-parse", "HEAD^{tree}"], cwd=REPO_ROOT, capture_output=True, text=True, check=False
        )
        status = subprocess.run(
            ["git", "status", "--porcelain"], cwd=REPO_ROOT, capture_output=True, text=True, check=False
        )
        report = {
            "status": "PASS" if not failed else "FAIL",
            "failedScenarios": failed,
            "generatedAt": datetime.now(UTC).isoformat(timespec="seconds"),
            "elapsedSeconds": round((datetime.now(UTC) - started).total_seconds(), 3),
            "environment": {
                "platform": sys.platform,
                "python": sys.version.split()[0],
                "candidateHead": head.stdout.strip() if head.returncode == 0 else None,
                "candidateTree": tree.stdout.strip() if tree.returncode == 0 else None,
                "worktreeDirty": bool(status.stdout.strip()) if status.returncode == 0 else None,
            },
            "scenarios": scenarios,
            "boundaries": [boundary for scenario in scenarios for boundary in scenario["boundaries"]],
            "notRun": [
                {
                    "target": "real Windows machine transfer and desktop reopen",
                    "reason": "this drill runs only on isolated temporary roots with the CLI; no desktop window or real Windows environment was used",
                },
                {
                    "target": "online restore API",
                    "reason": "online restore remains intentionally disabled and is outside #828 scope",
                },
            ],
            "workdir": str(workdir) if keep_workdir else None,
        }
        return report
    finally:
        if not keep_workdir:
            shutil.rmtree(workdir, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-root", type=Path, default=DEFAULT_EVIDENCE_ROOT)
    parser.add_argument("--report", type=Path, default=None)
    parser.add_argument("--keep-workdir", action="store_true")
    args = parser.parse_args(argv)
    report = run_drill(evidence_root=args.evidence_root, keep_workdir=args.keep_workdir)
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
