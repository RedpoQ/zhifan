"""Backup artifacts must be inspectable where they live, including read-only media.

Since #421 the live database is in WAL mode, and a WAL file copied as an artifact
keeps that header. A plain ``mode=ro`` read of such a file needs to create or
recover ``-wal``/``-shm`` beside it, so inspecting an artifact that sits on a
read-only mount fails with ``attempt to write a readonly database``. Artifacts
have no writer by definition, which is exactly what ``immutable=1`` promises.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from app.storage import database
from app.storage.backup_repository import inspect_sqlite_snapshot


def _wal_database(path: Path) -> None:
    connection = database.get_connection(path)
    try:
        connection.execute(
            "CREATE TABLE documents (id TEXT PRIMARY KEY, file_path TEXT);"
        )
        connection.execute(
            "INSERT INTO documents VALUES ('doc-1', 'documents/doc-1/source.md');"
        )
        connection.commit()
        assert connection.execute("PRAGMA journal_mode;").fetchone()[0] == "wal"
    finally:
        connection.close()


def _artifact_copy(source: Path, target_dir: Path) -> Path:
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / source.name
    shutil.copyfile(source, target)
    return target


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_artifact_on_read_only_media_is_inspectable(tmp_path: Path) -> None:
    live = tmp_path / "live"
    live.mkdir()
    _wal_database(live / "zhifan.sqlite3")
    artifact_dir = tmp_path / "artifact"
    artifact = _artifact_copy(live / "zhifan.sqlite3", artifact_dir)

    os.chmod(artifact_dir, 0o555)
    try:
        snapshot = inspect_sqlite_snapshot(artifact, immutable=True)
    finally:
        os.chmod(artifact_dir, 0o755)

    assert snapshot["integrity"] == "ok"
    assert "documents" in snapshot["tables"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_live_read_keeps_requiring_a_writable_directory(tmp_path: Path) -> None:
    """The artifact exemption must not leak into the live read path.

    A live data directory is writable by definition (migrations and document
    writes need it), so failing loudly there is the honest behaviour; an
    immutable read of a live database would return stale pages to a reader that
    is racing a writer.
    """
    live = tmp_path / "live"
    live.mkdir()
    _wal_database(live / "zhifan.sqlite3")
    read_only = tmp_path / "ro"
    artifact = _artifact_copy(live / "zhifan.sqlite3", read_only)

    os.chmod(read_only, 0o555)
    try:
        with pytest.raises(Exception) as excinfo:
            inspect_sqlite_snapshot(artifact)
    finally:
        os.chmod(read_only, 0o755)

    assert "readonly" in str(excinfo.value).lower() or "read-only" in str(excinfo.value).lower()
