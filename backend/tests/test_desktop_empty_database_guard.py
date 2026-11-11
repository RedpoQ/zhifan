"""Desktop first-launch guard: a missing database must not hide existing data.

Regression tests for the P3 defect: a packaged desktop app resolves its data
root beside the executable, so a first launch that finds no database used to
create an empty one and silently ignore the user's real data in an older
package folder.

Acceptance, one test group per criterion:

1. no legacy data anywhere       -> startup initializes a fresh database;
2. legacy data in a known place  -> startup refuses and names the old location;
3. explicit override             -> startup proceeds at the requested path.

The production seam is used as-is: the decision lives in
``app.main._initialize_startup_database`` and the implementation in
``app.storage.database.guard_missing_database_startup``. Nothing here
re-implements the scan. Every candidate root is created under ``tmp_path`` and
``APPDATA`` is removed, so the bounded scan can only ever look inside the test's
own directory tree.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.storage import database
from app.storage.database import (
    EMPTY_DATABASE_OVERRIDE_ENV,
    EmptyDatabaseStartupError,
    guard_missing_database_startup,
    init_database,
)

CURRENT_PACKAGE = "zhifan-desktop-current"
OLDER_PACKAGE = "zhifan-desktop-20260101"


@pytest.fixture(autouse=True)
def isolated_guard_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """No inherited desktop mode, override flag or APPDATA legacy probe."""
    monkeypatch.delenv("ZHIFAN_DESKTOP_MODE", raising=False)
    monkeypatch.delenv(EMPTY_DATABASE_OVERRIDE_ENV, raising=False)
    monkeypatch.delenv("APPDATA", raising=False)


def _data_root(tmp_path: Path, package: str) -> Path:
    """The data root a packaged app would resolve: ``<package>/data``."""
    return tmp_path / "packages" / package / "data"


def _db_path(data_root: Path) -> Path:
    return data_root / "index" / "zhifan.sqlite3"


def _current_db_path(tmp_path: Path) -> Path:
    return _db_path(_data_root(tmp_path, CURRENT_PACKAGE))


def _seed_legacy_database(tmp_path: Path, package: str = OLDER_PACKAGE) -> Path:
    """A real database in an older package folder, i.e. genuine prior data."""
    legacy_db = _db_path(_data_root(tmp_path, package))
    init_database(legacy_db)
    assert legacy_db.is_file()
    return legacy_db


def _table_names(db_path: Path) -> set[str]:
    connection = sqlite3.connect(db_path)
    try:
        return {
            row[0]
            for row in connection.execute(
                "select name from sqlite_master where type = 'table'"
            )
        }
    finally:
        connection.close()


# ---------------------------------------------------------------------------
# Criterion 1: no legacy data -> a normal first start that initializes the DB
# ---------------------------------------------------------------------------


def test_fresh_package_initializes_database_when_no_legacy_data_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app import main

    monkeypatch.setenv("ZHIFAN_DESKTOP_MODE", "1")
    db_path = _current_db_path(tmp_path)

    initialized = main._initialize_startup_database(db_path)

    assert initialized == db_path
    assert db_path.is_file()
    # A schema was applied, not just an empty file created.
    assert {"documents", "review_tasks", "weakness_items"} <= _table_names(db_path)


def test_placeholder_documents_directory_is_not_legacy_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A packaged ``documents/.gitkeep`` must not look like user data."""
    from app import main

    monkeypatch.setenv("ZHIFAN_DESKTOP_MODE", "1")
    documents = _data_root(tmp_path, CURRENT_PACKAGE) / "documents"
    documents.mkdir(parents=True)
    (documents / ".gitkeep").write_text("", encoding="utf-8")
    db_path = _current_db_path(tmp_path)

    main._initialize_startup_database(db_path)

    assert db_path.is_file()


# ---------------------------------------------------------------------------
# Criterion 2: legacy data in a known location -> refuse and name the location
# ---------------------------------------------------------------------------


def test_sibling_package_database_refuses_startup_and_reports_old_path(
    tmp_path: Path,
) -> None:
    legacy_db = _seed_legacy_database(tmp_path)
    legacy_root = legacy_db.parent.parent
    db_path = _current_db_path(tmp_path)

    with pytest.raises(EmptyDatabaseStartupError) as excinfo:
        guard_missing_database_startup(db_path)

    message = str(excinfo.value)
    assert str(legacy_root) in message, "the old data root must be named"
    assert str(legacy_db) in message, "the evidence (old DB file) must be named"
    assert str(db_path) in message, "the refused target must be named"
    assert EMPTY_DATABASE_OVERRIDE_ENV in message, "the escape hatch must be documented"
    assert not db_path.exists(), "the guard must not create a database"


def test_legacy_documents_without_database_refuse_startup(tmp_path: Path) -> None:
    """Data is more than the SQLite file: documents alone are prior user data."""
    legacy_documents = _data_root(tmp_path, OLDER_PACKAGE) / "documents"
    legacy_documents.mkdir(parents=True)
    legacy_source = legacy_documents / "note.md"
    legacy_source.write_text("# kept\n", encoding="utf-8")
    db_path = _current_db_path(tmp_path)

    with pytest.raises(EmptyDatabaseStartupError) as excinfo:
        guard_missing_database_startup(db_path)

    message = str(excinfo.value)
    assert str(legacy_documents.parent) in message
    assert str(legacy_source) in message
    assert not db_path.exists()


def test_desktop_startup_refuses_to_initialize_over_legacy_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The refusal reaches the real startup entry point, not only the helper."""
    from app import main

    legacy_db = _seed_legacy_database(tmp_path)
    db_path = _current_db_path(tmp_path)
    monkeypatch.setenv("ZHIFAN_DESKTOP_MODE", "1")
    monkeypatch.setattr(main, "get_default_database_path", lambda: db_path)

    with pytest.raises(EmptyDatabaseStartupError) as excinfo:
        main.init_app_state()

    assert str(legacy_db.parent.parent) in str(excinfo.value)
    assert not db_path.exists(), "startup must fail before creating an empty database"


# ---------------------------------------------------------------------------
# Criterion 3: explicit override -> forced startup at the requested path
# ---------------------------------------------------------------------------


def test_override_env_forces_startup_at_the_requested_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app import main

    legacy_db = _seed_legacy_database(tmp_path)
    requested_data_root = tmp_path / "explicit-choice" / "data"
    requested_db = _db_path(requested_data_root)
    monkeypatch.setenv("ZHIFAN_DESKTOP_MODE", "1")
    monkeypatch.setenv(EMPTY_DATABASE_OVERRIDE_ENV, "1")

    initialized = main._initialize_startup_database(requested_db)

    assert initialized == requested_db
    assert requested_db.is_file(), "the explicit path is the one that gets a database"
    assert "documents" in _table_names(requested_db)
    assert _current_db_path(tmp_path).exists() is False
    # The legacy data is untouched: the guard never moves or rewrites data.
    assert legacy_db.is_file()


def test_override_env_alone_skips_the_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(EMPTY_DATABASE_OVERRIDE_ENV, "1")

    def explode(current_data_root: Path) -> None:  # pragma: no cover - must not run
        raise AssertionError(f"the scan must not run under the override: {current_data_root}")

    monkeypatch.setattr(database, "_scan_legacy_data_roots_with_timeout", explode)

    guard_missing_database_startup(_current_db_path(tmp_path))


# ---------------------------------------------------------------------------
# Guard rails: the decision point must not fire outside desktop packaging, and
# an existing database must short-circuit the scan.
# ---------------------------------------------------------------------------


def test_existing_database_short_circuits_the_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_legacy_database(tmp_path)
    db_path = _current_db_path(tmp_path)
    init_database(db_path)

    def explode(current_data_root: Path) -> None:  # pragma: no cover - must not run
        raise AssertionError(f"an existing database must not be scanned: {current_data_root}")

    monkeypatch.setattr(database, "_scan_legacy_data_roots_with_timeout", explode)

    guard_missing_database_startup(db_path)  # must simply return


def test_non_desktop_startup_never_runs_the_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HTTP/dev/test startup keeps the pre-P3 behavior; only packaging opts in."""
    from app import main

    db_path = _current_db_path(tmp_path)

    def explode(db_path: Path) -> None:  # pragma: no cover - must not run
        raise AssertionError(f"the guard must stay desktop-only: {db_path}")

    monkeypatch.setattr(main, "guard_missing_database_startup", explode)

    initialized = main._initialize_startup_database(db_path)

    assert initialized == db_path
    assert db_path.is_file()
